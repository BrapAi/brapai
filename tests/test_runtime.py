import asyncio
import sqlite3
import threading

import pytest

from brapai.guard.policy import Policy
from brapai.runtime import Reply, Runtime, Stop
from brapai.store import Store


def test_concurrent_wal_upgrade_retries_before_migration(tmp_path, monkeypatch):
    path = tmp_path / "startup.db"
    owner = sqlite3.connect(path)
    try:
        owner.execute("BEGIN IMMEDIATE")
        waits = []

        def release_writer(delay):
            waits.append(delay)
            owner.rollback()

        monkeypatch.setattr("brapai.store.time.sleep", release_writer)
        Store(path)
        assert waits == [0.01]
        assert owner.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    finally:
        owner.close()


def test_operation_survives_race_and_restart(tmp_path, monkeypatch):
    def connect(scope="billing"):
        return Runtime(
            "invoice", tmp_path / "shared.db", Policy(), {"read_file": "key"}, operation_scope=scope
        )

    calls = []
    barrier = threading.Barrier(2, timeout=10)

    def synchronize(runtime):
        reserve = runtime.session.runs.reserve_operation

        def concurrent(*args):
            barrier.wait()
            return reserve(*args)

        monkeypatch.setattr(runtime.session.runs, "reserve_operation", concurrent)
        return runtime

    async def dispatch(data):
        calls.append(data)
        return Reply(1)

    async def scenario():
        args = {"key": "unique", "path": "invoice"}
        results = await asyncio.gather(
            *(synchronize(connect()).execute("read_file", args, dispatch) for _ in range(2))
        )
        assert len(calls) == 1
        assert sum(isinstance(r, Reply) for r in results) == 1
        assert next(r.code for r in results if isinstance(r, Stop)) in {
            "IN_PROGRESS",
            "DUPLICATE",
            "UNCERTAIN",
        }
        restarted = connect()
        assert (await restarted.execute("read_file", args, dispatch)).code == "DUPLICATE"
        changed = dict(args, path="changed")
        assert (await restarted.execute("read_file", changed, dispatch)).code == "BLOCK"
        assert len(calls) == 1
        assert (await connect("other").execute("read_file", args, dispatch)).value == 1
        assert len(calls) == 2

    asyncio.run(scenario())


def test_crash_after_reservation_requires_reconciliation(tmp_path):
    db = tmp_path / "crash.sqlite"
    first = Runtime("invoice", db, Policy(), {"read_file": "key"})
    args = {"key": "reconcile"}
    step = first._prepare("read_file", args)
    assert isinstance(step, str)
    run = first.session.run_id
    second = Runtime("invoice", db, Policy(), {"read_file": "key"})
    assert second._prepare("read_file", args).code == "IN_PROGRESS"
    second.session.runs.resume(run)
    assert second._prepare("read_file", args).code == "UNCERTAIN"
    second.session.runs.resolve_uncertain_step(step, completed=True, evidence="fixture confirmed")
    assert second._prepare("read_file", args).code == "DUPLICATE"


def test_intent_failure_rolls_back_entire_reservation(tmp_path, monkeypatch):
    rt = Runtime("invoice", tmp_path / "rollback.sqlite", Policy(), {"read_file": "key"})
    args = {"key": "rollback"}

    def fail(*args):
        raise RuntimeError("simulated storage failure")

    with monkeypatch.context() as patch:
        patch.setattr(rt.session.runs, "_record_intent", fail)
        with pytest.raises(RuntimeError, match="simulated"):
            rt._prepare("read_file", args)
    assert not rt.session.runs.ready_steps(rt.session.run_id)
    assert isinstance(rt._prepare("read_file", args), str)


def test_concurrent_and_uncertain(tmp_path):
    runtime = Runtime("invoice", tmp_path / "runs.db", Policy(), {"read_file": "key"})
    calls = []
    args = {"key": "one", "path": "sample"}

    async def scenario():
        entered = asyncio.Event()
        done = asyncio.Event()

        async def dispatch(data):
            calls.append(data)
            entered.set()
            await done.wait()
            return Reply(1, "An example invoice with sample line items")

        running = asyncio.create_task(runtime.execute("read_file", args, dispatch))
        await asyncio.wait_for(entered.wait(), 5)
        for data, code in [
            (args, "IN_PROGRESS"),
            (dict(args, path="changed"), "BLOCK"),
            ({}, "BLOCK"),
        ]:
            stopped = await runtime.execute("read_file", data, dispatch)
            assert isinstance(stopped, Stop) and stopped.code == code
        done.set()
        assert (await running).value == 1
        assert (await runtime.execute("read_file", args, dispatch)).code == "DUPLICATE"
        assert len(calls) == 1
        assert runtime.session.engine.taint_index.detect("example invoice with sample", Policy())

        async def interrupted(data):
            calls.append(data)
            raise TimeoutError

        for _ in range(2):
            result = await runtime.execute("read_file", {"key": "two"}, interrupted)
            assert result.code == "UNCERTAIN"
            assert runtime.session.runs.get_step(result.reference).status == "uncertain"
        assert len(calls) == 2

    asyncio.run(scenario())


def test_permissions_and_isolation(tmp_path):
    db = tmp_path / "local.db"
    with pytest.raises(ValueError):
        Runtime("invoice", db, Policy(mode="shadow"), {})
    policy = Policy(
        blocked_tools=["delete_file"],
        destination_allowlist=["local"],
        parameter_allowlist={"path": ["allowed"]},
        max_steps_per_run=1,
    )
    with pytest.raises(ValueError):
        Runtime("invoice", db, policy, {})

    def make():
        return Runtime(
            "invoice", db, policy, {"read_file": None, "delete_file": None}, {"read_file": "target"}
        )

    first, second = make(), make()
    calls = []

    async def dispatch(data):
        calls.append(data)
        return Reply(42)

    async def scenario():
        for tool, data in [
            ("delete_file", {}),
            ("unknown", {}),
            ("read_file", {}),
            ("read_file", {"target": "local", "path": "other"}),
        ]:
            assert (await first.execute(tool, data, dispatch)).code == "BLOCK"
        assert not calls
        data = {"target": "local", "path": "allowed"}
        assert (await first.execute("read_file", data, dispatch)).value == 42
        assert (await second.execute("read_file", data, dispatch)).value == 42
        held = await first.execute("read_file", data, dispatch)
        assert held.code == "HOLD"
        assert len(calls) == 2
        first.session.approvals.approve(held.reference)
        assert (await first.execute("read_file", data, dispatch)).value == 42
        assert (await first.execute("read_file", data, dispatch)).code == "HOLD"
        assert len(calls) == 3

    asyncio.run(scenario())
