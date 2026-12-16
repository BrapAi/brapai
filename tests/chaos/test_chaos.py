"""Seeded subprocess crash tests for durable recovery invariants."""

import random
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest

from brapai.checkpoint import CheckpointManager
from brapai.events import EventLog
from brapai.runs import RunManager
from brapai.store import Durability, Store

_SECRET = "password=supersecretvalue123"
_FAULT_POINTS = ("intent_result", "checkpoint", "approval", "multi_event")

_CRASH_WORKER = """
import os, sys
point, database, run_id, keyed_id, durability = sys.argv[1:]
if point == "intent_result":
    from brapai.runs import RunManager
    RunManager(database, durability).begin_step(keyed_id)
    os._exit(71)
elif point == "checkpoint":
    import brapai.checkpoint as checkpoint
    original = checkpoint._append_event
    def crash_after_append(*args, **kwargs):
        original(*args, **kwargs)
        os._exit(71)
    checkpoint._append_event = crash_after_append
    checkpoint.CheckpointManager(database, durability).save_checkpoint(run_id, {"cursor": 2})
elif point == "approval":
    from brapai.approvals import ApprovalManager
    ApprovalManager(database, durability=durability).request(
        run_id, "send_email", {"password": "password=supersecretvalue123"}
    )
    os._exit(71)
else:
    import brapai.checkpoint as checkpoint
    original = checkpoint._append_event
    def crash_after_first_event(*args, **kwargs):
        original(*args, **kwargs)
        os._exit(71)
    checkpoint._append_event = crash_after_first_event
    checkpoint.CheckpointManager(database, durability).resume(run_id)
"""

_RESUME_WORKER = """
import sys
from brapai.checkpoint import CheckpointManager
from brapai.runs import RunManager
database, run_id, keyed_id, durability = sys.argv[1:]
plan = CheckpointManager(database, durability).resume(run_id)
manager = RunManager(database, durability)
for step in plan.retry_safe_steps:
    manager.complete_step(step.step_id, {"recovered": True})
for step in plan.ready_steps:
    manager.begin_step(step.step_id)
    manager.complete_step(step.step_id, {"recovered": True})
"""


def _trial(database: Path, point: str, durability: Durability) -> None:
    manager = RunManager(database, durability)
    run_id = manager.start_run("seeded crash recovery")
    keyed_id = manager.add_step(run_id, "keyed", idempotent=True, idempotency_key="stable-key")
    review_id = manager.add_step(run_id, "uncertain side effect", idempotent=False)
    manager.begin_step(review_id)
    if point != "intent_result":
        manager.begin_step(keyed_id)

    crashed = subprocess.run(
        [
            sys.executable,
            "-c",
            _CRASH_WORKER,
            point,
            str(database),
            run_id,
            keyed_id,
            durability,
        ],
        capture_output=True,
        check=False,
        text=True,
        timeout=30,
    )
    assert crashed.returncode == 71, crashed.stderr

    resumed = subprocess.run(
        [sys.executable, "-c", _RESUME_WORKER, str(database), run_id, keyed_id, durability],
        capture_output=True,
        check=False,
        text=True,
        timeout=30,
    )
    assert resumed.returncode == 0, resumed.stderr

    log = EventLog(database, durability)
    events = list(log.iter_events(run_id))
    assert log.verify_chain(run_id).ok
    assert [event.seq for event in events] == list(range(1, len(events) + 1))
    results = [event for event in events if event.type == "step.result"]
    assert sum(event.step_id == keyed_id for event in results) == 1
    assert all(event.step_id != review_id for event in results)
    plan = CheckpointManager(database, durability).resume(run_id)
    assert review_id in {step.step_id for step in plan.needs_review_steps}
    connection = sqlite3.connect(database)
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert (
            connection.execute(
                "SELECT status FROM steps WHERE step_id = ?", (review_id,)
            ).fetchone()[0]
            == "uncertain"
        )
        if point == "approval":
            assert (
                connection.execute(
                    "SELECT COUNT(*) FROM approvals WHERE status = 'pending'"
                ).fetchone()[0]
                == 1
            )
    finally:
        connection.close()

    for candidate in (database, Path(f"{database}-wal")):
        if candidate.exists():
            assert _SECRET.encode() not in candidate.read_bytes()


def _run_chaos_trials(count: int, seed: int, directory: Path, durability: Durability) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    points = list(_FAULT_POINTS)
    points.extend(rng.choice(_FAULT_POINTS) for _ in range(count - len(points)))
    rng.shuffle(points)
    for index, point in enumerate(points):
        _trial(directory / f"trial-{index}.sqlite", point, durability)
    covered = ",".join(sorted(set(points)))
    print(f"CHAOS SUMMARY mode={durability} trials={count} kill_points={covered} violations=0")


@pytest.mark.parametrize("durability", ("strict", "balanced"))
def test_seeded_quick_crash_trials(tmp_path: Path, durability: Durability) -> None:
    """Run 30 deterministic crash/recovery trials per durability mode."""
    _run_chaos_trials(30, 8675309, tmp_path / durability, durability)


@pytest.mark.slow
@pytest.mark.parametrize("durability", ("strict", "balanced"))
def test_seeded_full_crash_trials(tmp_path: Path, durability: Durability) -> None:
    """Run 500 deterministic crash/recovery trials per durability mode."""
    _run_chaos_trials(500, 8675309, tmp_path / durability, durability)


@pytest.mark.parametrize("durability", ("strict", "balanced"))
def test_four_process_writers_preserve_chain(tmp_path: Path, durability: Durability) -> None:
    """Concurrent subprocess writers append a continuous hash chain in both modes."""
    database = tmp_path / f"concurrent-{durability}.sqlite"
    run_id = RunManager(database, durability).start_run("concurrent chaos writers")
    writer = """
import sys
from brapai.events import EventLog
log = EventLog(sys.argv[1], sys.argv[3])
for index in range(25):
    log.append(sys.argv[2], "chaos.writer", {"writer": int(sys.argv[4]), "index": index})
"""
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", writer, str(database), run_id, durability, str(index)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for index in range(4)
    ]
    for process in processes:
        stdout, stderr = process.communicate(timeout=30)
        assert process.returncode == 0, f"{stdout}\n{stderr}"
    events = list(EventLog(database, durability).iter_events(run_id))
    assert len(events) == 101
    assert EventLog(database, durability).verify_chain(run_id).ok


@pytest.mark.parametrize("durability", ("strict", "balanced"))
def test_locked_database_waits_within_busy_timeout(tmp_path: Path, durability: Durability) -> None:
    """A contending writer waits within the busy timeout in both modes."""
    database = tmp_path / f"locked-{durability}.sqlite"
    run_id = RunManager(database, durability).start_run("busy timeout")
    lock_acquired = threading.Event()

    def release_lock() -> None:
        blocker_store = Store(database, durability)
        blocker = blocker_store.connect()
        blocker.execute("BEGIN IMMEDIATE")
        lock_acquired.set()
        time.sleep(0.15)
        blocker.rollback()
        blocker_store.release(blocker)

    releaser = threading.Thread(target=release_lock)
    releaser.start()
    assert lock_acquired.wait(timeout=5)
    started = time.perf_counter()
    EventLog(database, durability).append(run_id, "lock.released", {})
    elapsed = time.perf_counter() - started
    releaser.join(timeout=5)

    assert not releaser.is_alive()
    assert elapsed >= 0.1
    assert EventLog(database, durability).verify_chain(run_id).ok


@pytest.mark.parametrize("durability", ("strict", "balanced"))
def test_tail_loss_preserves_intent_and_routes_side_effect_to_review(
    tmp_path: Path, durability: Durability
) -> None:
    """A lost ordinary tail leaves the durable intent and never retries uncertain work."""
    database = tmp_path / f"tail-{durability}.sqlite"
    runs = RunManager(database, durability)
    run_id = runs.start_run("tail loss")
    step_id = runs.add_step(run_id, "external side effect", idempotent=False)
    runs.begin_step(step_id)
    side_effect = tmp_path / f"effect-{durability}.txt"
    side_effect.write_text("performed once\n", encoding="utf-8")
    log = EventLog(database, durability)
    log.append(run_id, "run.progress", {"progress": 1})
    intent = next(
        event
        for event in log.iter_events(run_id)
        if event.type == "step.intent" and event.step_id == step_id
    )

    lost_tail = tmp_path / f"tail-copy-{durability}.sqlite"
    with (
        closing(sqlite3.connect(database)) as source,
        closing(sqlite3.connect(lost_tail)) as target,
    ):
        source.backup(target)
    with closing(sqlite3.connect(lost_tail)) as connection, connection:
        connection.execute("DROP TRIGGER events_no_delete")
        connection.execute("DELETE FROM events WHERE run_id = ? AND seq > ?", (run_id, intent.seq))

    recovered_log = EventLog(lost_tail, durability)
    assert recovered_log.verify_chain(run_id).ok
    recovered_events = list(recovered_log.iter_events(run_id))
    assert any(
        event.type == "step.intent" and event.step_id == step_id for event in recovered_events
    )
    plan = CheckpointManager(lost_tail, durability).resume(run_id)
    assert step_id in {step.step_id for step in plan.needs_review_steps}
    assert step_id not in {step.step_id for step in plan.retry_safe_steps}
    assert side_effect.read_text(encoding="utf-8") == "performed once\n"


def test_balanced_loss_of_step_result_requires_review(tmp_path: Path) -> None:
    """A lost NORMAL-synced result cannot cause a non-idempotent action to rerun."""
    database = tmp_path / "balanced-result.sqlite"
    runs = RunManager(database, "balanced")
    run_id = runs.start_run("balanced result loss")
    step_id = runs.add_step(run_id, "external side effect", idempotent=False)
    runs.begin_step(step_id)
    runs.complete_step(step_id, {"effect": "performed"})
    intent = next(
        event
        for event in EventLog(database, "balanced").iter_events(run_id)
        if event.type == "step.intent" and event.step_id == step_id
    )

    lost_tail = tmp_path / "balanced-result-copy.sqlite"
    with (
        closing(sqlite3.connect(database)) as source,
        closing(sqlite3.connect(lost_tail)) as target,
    ):
        source.backup(target)
    with closing(sqlite3.connect(lost_tail)) as connection, connection:
        connection.execute("DROP TRIGGER events_no_delete")
        connection.execute(
            "DELETE FROM events WHERE run_id = ? AND type = 'step.result'", (run_id,)
        )
        connection.execute("UPDATE steps SET status = 'running' WHERE step_id = ?", (step_id,))

    log = EventLog(lost_tail, "balanced")
    assert log.verify_chain(run_id).ok
    plan = CheckpointManager(lost_tail, "balanced").resume(run_id)
    assert step_id in {step.step_id for step in plan.needs_review_steps}
    assert not any(
        event.type == "step.intent" and event.step_id == step_id and event.seq > intent.seq
        for event in log.iter_events(run_id)
    )
