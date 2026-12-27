"""Actual interrupted recovery transactions with an independent synthetic receiver."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest

from brapai.checkpoint import CheckpointManager
from brapai.events import EventLog
from brapai.guard.policy import Policy
from brapai.runs import RunManager
from brapai.sdk import Session, current_idempotency_key

TOOL = "append_record"
GOAL = "synthetic receiver"
OPERATION = "synthetic-operation"
RECEIPT = "independent-receipt"


def _wait(path: Path, stop: Path | None = None) -> bool:
    deadline = time.monotonic() + 30
    while not path.exists():
        if stop is not None and stop.exists():
            return False
        if time.monotonic() >= deadline:
            raise TimeoutError(path.name)
        time.sleep(0.01)
    return True


def _signal(path: Path, text: str) -> None:
    """Publish a complete test-only file atomically."""
    temp = path.with_suffix(".tmp")
    temp.write_text(text, encoding="utf-8")
    temp.replace(path)


def _create_receiver(path: Path, keyed: bool) -> None:
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE attempts(operation_id TEXT NOT NULL)")
        conn.execute("CREATE TABLE effects(operation_id TEXT NOT NULL,receipt TEXT NOT NULL)")
        if keyed:
            # This synthetic provider explicitly honors operation identity.
            conn.execute("CREATE UNIQUE INDEX dedup ON effects(operation_id)")
        conn.commit()


def _receiver(folder: Path, journal: Path, mode: str, keyed: bool) -> None:
    """Receiver process records attempts and effects independently of BrapAI."""
    if not _wait(folder / "request", folder / "stop"):
        return
    operation = (folder / "request").read_text(encoding="utf-8")
    with closing(sqlite3.connect(journal)) as conn:
        conn.execute("INSERT INTO attempts VALUES (?)", (operation,))
        conn.commit()
        if mode != "post-dispatch":
            if keyed:
                conn.execute(
                    "INSERT INTO effects VALUES (?,?) ON CONFLICT(operation_id) DO NOTHING",
                    (operation, RECEIPT),
                )
            else:
                conn.execute("INSERT INTO effects VALUES (?,?)", (operation, RECEIPT))
            conn.commit()
    (folder / "boundary").touch()
    if mode == "success":
        _signal(folder / "receipt", RECEIPT)
    else:
        # A real receiver attempt has arrived but the worker will die before
        # any receipt is delivered. The post-dispatch control did not commit.
        _wait(folder / "stop")


def _session(db: Path, run: str, durability: str) -> Session:
    return Session(
        GOAL,
        db,
        Policy(strict_mode=False, capability_map={}, approval_required_tools=[]),
        run_id=run,
        durability=durability,
    )


def _worker(folder: Path, db: Path, run: str, step: str, keyed: bool, durability: str) -> None:
    session = _session(db, run, durability)

    @session.guard(TOOL, step_id=step)
    def dispatch():
        operation = current_idempotency_key() if keyed else OPERATION
        _signal(folder / "request", operation)
        _wait(folder / "receipt")
        result = (folder / "receipt").read_text(encoding="utf-8")
        assert result != operation and result == RECEIPT
        return result

    assert dispatch() == RECEIPT


def _interrupt_resume(db: Path, run: str, marker: Path, kill_at: str, durability: str) -> None:
    """Test-only fault hook after event append while recovery transaction is open."""
    import brapai.checkpoint as module

    append = module._append_event

    def pause_after_event(connection, run_id, event_type, payload, step_id=None):
        event = append(connection, run_id, event_type, payload, step_id)
        if event_type == kill_at:
            assert connection.in_transaction
            marker.touch()
            # Parent kills exactly this child. Unexpected return fails the test.
            _wait(marker.with_suffix(".never"))
        return event

    module._append_event = pause_after_event
    module.CheckpointManager(db, durability).resume(run)
    raise AssertionError("Recovery did not pause at requested event")


def _receiver_rows(path: Path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        return (
            list(conn.execute("SELECT operation_id FROM attempts ORDER BY rowid")),
            list(conn.execute("SELECT operation_id,receipt FROM effects ORDER BY rowid")),
        )


def _ledger(path: Path):
    """Logical durable rows, not physical WAL/database byte-for-byte identity."""
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        return (
            list(conn.execute("SELECT * FROM runs ORDER BY rowid")),
            list(conn.execute("SELECT * FROM steps ORDER BY rowid")),
            list(conn.execute("SELECT * FROM events ORDER BY event_id")),
            list(conn.execute("SELECT * FROM checkpoints ORDER BY rowid")),
            list(conn.execute("SELECT * FROM checkpoint_anchors ORDER BY rowid")),
        )


def _spawn(*args: str):
    return subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _reap(process, *, kill: bool):
    if kill and process.poll() is None:
        process.kill()
    try:
        out, err = process.communicate(timeout=35)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate(timeout=10)
        raise
    assert process.returncode != 0 if kill else process.returncode == 0, (out, err)


def _initial_dispatch(
    folder: Path,
    db: Path,
    journal: Path,
    run: str,
    step: str,
    mode: str,
    keyed: bool,
    durability: str,
) -> None:
    folder.mkdir()
    receiver = _spawn("receiver", str(folder), str(journal), mode, str(int(keyed)))
    worker = _spawn("worker", str(folder), str(db), run, step, str(int(keyed)), durability)
    try:
        _wait(folder / "boundary")
        assert not (folder / "receipt").exists()
        assert worker.poll() is None
    finally:
        try:
            _reap(worker, kill=True)
        finally:
            (folder / "stop").touch()
            _reap(receiver, kill=False)


@pytest.mark.parametrize("durability", ["strict", "balanced"])
@pytest.mark.parametrize(
    "boundary", ["post-dispatch", "commit-before-receipt", "keyed-retry-intent"]
)
def test_interrupted_resume_rolls_back_ledger_and_receiver(tmp_path, durability, boundary):
    db, journal = tmp_path / "agent.sqlite", tmp_path / "receiver.sqlite"
    keyed = boundary == "keyed-retry-intent"
    _create_receiver(journal, keyed)
    manager = RunManager(db, durability)
    run = manager.start_run(GOAL)
    step = manager.add_step(
        run, TOOL, idempotent=keyed, idempotency_key=OPERATION if keyed else None
    )
    CheckpointManager(db, durability).save_checkpoint(run, {"cursor": 0})
    mode = "post-dispatch" if boundary == "post-dispatch" else "committed"
    _initial_dispatch(tmp_path / "first", db, journal, run, step, mode, keyed, durability)

    expected = ([(OPERATION,)], [] if mode == "post-dispatch" else [(OPERATION, RECEIPT)])
    assert _receiver_rows(journal) == expected
    initial_step = manager.get_step(step)
    assert initial_step.status == "running" and initial_step.attempt == 1
    initial_events = list(EventLog(db, durability).iter_events(run))
    assert sum(e.type == "step.intent" for e in initial_events) == 1
    assert not any(
        e.type in ("step.result", "step.uncertain", "run.resumed") for e in initial_events
    )
    before = _ledger(db)

    # Existing chaos stops at the first append. These are later boundaries:
    # after run.resumed or after keyed retry intent append, before COMMIT.
    kill_at = "step.intent" if keyed else "run.resumed"
    marker = tmp_path / "resume-paused"
    recovering = _spawn("resume", str(db), run, str(marker), kill_at, durability)
    try:
        _wait(marker)
        assert recovering.poll() is None
        # An independent reader sees the pre-recovery committed state while
        # the child holds uncommitted uncertainty / resume / retry records.
        assert _ledger(db) == before
        assert _receiver_rows(journal) == expected
    finally:
        _reap(recovering, kill=True)
    assert _ledger(db) == before
    assert _receiver_rows(journal) == expected
    assert EventLog(db, durability).verify_chain(run).ok

    # Only after the old recovery worker has stopped, explicitly resume.
    plan = CheckpointManager(db, durability).resume(run)
    assert plan.state == {"cursor": 0}
    after = list(EventLog(db, durability).iter_events(run))
    assert sum(e.type == "step.uncertain" for e in after) == 1
    assert sum(e.type == "run.resumed" for e in after) == 1
    assert _receiver_rows(journal) == expected

    if keyed:
        assert [s.step_id for s in plan.retry_safe_steps] == [step]
        assert not plan.needs_review_steps
        assert manager.get_step(step).status == "running"
        assert manager.get_step(step).attempt == 2
        assert sum(e.type == "step.intent" for e in after) == 2
        # The synthetic provider explicitly deduplicates. Same stable key,
        # independent attempt count increases to two, effect count stays one.
        folder = tmp_path / "reviewed-keyed-retry"
        folder.mkdir()
        receiver = _spawn("receiver", str(folder), str(journal), "success", "1")
        worker = _spawn("worker", str(folder), str(db), run, step, "1", durability)
        try:
            _reap(worker, kill=False)
        finally:
            (folder / "stop").touch()
            _reap(receiver, kill=False)
        assert manager.get_step(step).status == "done"
        assert manager.get_step(step).attempt == 2
        assert _receiver_rows(journal) == ([(OPERATION,), (OPERATION,)], [(OPERATION, RECEIPT)])
        assert sum(e.type == "step.result" for e in EventLog(db, durability).iter_events(run)) == 1
    else:
        assert [s.step_id for s in plan.needs_review_steps] == [step]
        assert not plan.retry_safe_steps
        assert manager.get_step(step).status == "uncertain"
        assert manager.get_step(step).attempt == 1

        @(_session(db, run, durability).guard(TOOL, step_id=step))
        def retry():
            raise AssertionError("An unresolved non-idempotent operation must not dispatch")

        with pytest.raises(ValueError, match="uncertain"):
            retry()
        assert _receiver_rows(journal) == expected
        assert [s.step_id for s in manager.resume(run).needs_review_steps] == [step]
        assert (
            sum(e.type == "step.uncertain" for e in EventLog(db, durability).iter_events(run)) == 1
        )
        assert manager.get_step(step).attempt == 1

    assert EventLog(db, durability).verify_chain(run).ok
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    print(
        json.dumps(
            {
                "boundary": boundary,
                "durability": durability,
                "kill_at": kill_at,
                "ledger_rollback": True,
                "before_counts": [len(expected[0]), len(expected[1])],
                "after_counts": [len(x) for x in _receiver_rows(journal)],
                "final_status": manager.get_step(step).status,
                "attempt": manager.get_step(step).attempt,
                "chain_ok": True,
            }
        )
    )


if __name__ == "__main__":
    if sys.argv[1] == "receiver":
        _receiver(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], bool(int(sys.argv[5])))
    elif sys.argv[1] == "worker":
        _worker(
            Path(sys.argv[2]),
            Path(sys.argv[3]),
            sys.argv[4],
            sys.argv[5],
            bool(int(sys.argv[6])),
            sys.argv[7],
        )
    elif sys.argv[1] == "resume":
        _interrupt_resume(
            Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4]), sys.argv[5], sys.argv[6]
        )
    else:
        raise ValueError("Unknown fixture subprocess role")
