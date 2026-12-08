"""Phase 1 durability, task graph, checkpoint, and resume tests."""

import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from brapai.checkpoint import CheckpointManager
from brapai.events import EventLog
from brapai.runs import RunManager
from brapai.store import Store


def test_events_are_ordered_immutable_and_hash_verified(tmp_path: Path) -> None:
    """Events have contiguous sequences and tampering is detected."""
    database = tmp_path / "events.sqlite"
    run_id = RunManager(database).start_run("verify events")
    log = EventLog(database)

    first = log.append(run_id, "test.one", {"value": 1})
    second = log.append(run_id, "test.two", {"value": 2})

    assert (first.seq, second.seq) == (2, 3)
    assert [event.seq for event in log.iter_events(run_id, after_seq=1)] == [2, 3]
    assert log.verify_chain(run_id).ok

    connection = sqlite3.connect(database)
    try:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("UPDATE events SET type = 'changed' WHERE seq = 2")
        connection.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("DELETE FROM events WHERE seq = 2")
        connection.rollback()
        connection.execute("DROP TRIGGER events_no_update")
        connection.execute("UPDATE events SET payload_json = '{}' WHERE seq = 2")
        connection.commit()
    finally:
        connection.close()

    result = log.verify_chain(run_id)
    assert not result.ok
    assert result.first_bad_seq == 2


def test_ready_steps_respect_dependencies_and_reject_cycles(tmp_path: Path) -> None:
    """Pending steps become ready only when dependencies are done."""
    database = tmp_path / "graph.sqlite"
    manager = RunManager(database)
    run_id = manager.start_run("task graph")
    first = manager.add_step(run_id, "first")
    second = manager.add_step(run_id, "second", depends_on=(first,))

    assert [step.step_id for step in manager.ready_steps(run_id)] == [first]
    with pytest.raises(ValueError, match="dependencies"):
        manager.begin_step(second)
    manager.begin_step(first)
    manager.complete_step(first, {"ok": True})
    assert [step.step_id for step in manager.ready_steps(run_id)] == [second]

    third = manager.add_step(run_id, "third")
    store = Store(database)
    with store.transaction() as connection:
        connection.execute(
            "INSERT INTO step_deps (step_id, depends_on_step_id) VALUES (?, ?)",
            (first, third),
        )
        connection.execute(
            "INSERT INTO step_deps (step_id, depends_on_step_id) VALUES (?, ?)",
            (third, first),
        )
    with pytest.raises(ValueError, match="cycle"):
        manager.add_step(run_id, "reject cycle")


def test_checkpoint_resume_classifies_uncertain_steps(tmp_path: Path) -> None:
    """Only keyed idempotent uncertain steps may be retried automatically."""
    database = tmp_path / "resume.sqlite"
    runs = RunManager(database)
    run_id = runs.start_run("resume")
    unsafe = runs.add_step(run_id, "unsafe")
    keyed = runs.add_step(run_id, "keyed", idempotent=True, idempotency_key="stable-key")
    missing_key = runs.add_step(run_id, "missing key", idempotent=True)
    checkpoint_manager = CheckpointManager(database)
    checkpoint_manager.save_checkpoint(run_id, {"cursor": 7})
    for step_id in (unsafe, keyed, missing_key):
        runs.begin_step(step_id)

    plan = checkpoint_manager.resume(run_id)

    assert plan.state == {"cursor": 7}
    assert {step.step_id for step in plan.retry_safe_steps} == {keyed}
    assert {step.step_id for step in plan.needs_review_steps} == {unsafe, missing_key}
    with pytest.raises(ValueError, match="review"):
        runs.begin_step(unsafe)
    runs.complete_step(keyed, {"retried": True})
    assert checkpoint_manager.latest_checkpoint(run_id) is not None
    assert EventLog(database).verify_chain(run_id).ok


@pytest.fixture(scope="module")
def crash_template(
    tmp_path_factory: pytest.TempPathFactory,
) -> tuple[Path, str, list[str]]:
    """Create one reusable 50-step database snapshot for crash scenarios."""
    database = tmp_path_factory.mktemp("crash-template") / "template.sqlite"
    runs = RunManager(database)
    run_id = runs.start_run("crash recovery")
    steps = [
        runs.add_step(
            run_id,
            f"step-{index}",
            idempotent=index != 0,
            idempotency_key=None if index == 0 else f"key-{index}",
        )
        for index in range(50)
    ]
    CheckpointManager(database).save_checkpoint(run_id, {"next": 0})
    return database, run_id, steps


@pytest.mark.parametrize("crash_index", range(25))
def test_subprocess_crash_recovery_is_conservative(
    crash_template: tuple[Path, str, list[str]],
    crash_index: int,
) -> None:
    """Exercise 25 process exits across a shared 50-step recovery workload."""
    database, run_id, steps = crash_template
    crash_stage = "intent" if crash_index == 0 or crash_index % 2 else "result"
    target_step = steps[crash_index * 2]
    companion_step = steps[crash_index * 2 + 1]
    crash_program = """
import os, sys
from brapai.runs import RunManager
manager = RunManager(sys.argv[1])
step_id, crash_stage = sys.argv[2], sys.argv[3]
manager.begin_step(step_id)
if crash_stage == "intent":
    os._exit(1)
manager.complete_step(step_id, {"ok": True})
os._exit(1)
"""
    crashed = subprocess.run(
        [
            sys.executable,
            "-c",
            crash_program,
            str(database),
            target_step,
            crash_stage,
        ],
        capture_output=True,
        check=False,
        text=True,
    )
    assert crashed.returncode == 1

    resume_program = """
import sys
from brapai.checkpoint import CheckpointManager
from brapai.runs import RunManager
database, run_id, target_id, companion_id = sys.argv[1:5]
plan = CheckpointManager(database).resume(run_id)
manager = RunManager(database)
if target_id in {step.step_id for step in plan.retry_safe_steps}:
    manager.complete_step(target_id, {"ok": True})
if companion_id in {step.step_id for step in plan.ready_steps}:
    manager.begin_step(companion_id)
    manager.complete_step(companion_id, {"ok": True})
"""
    resumed = subprocess.run(
        [
            sys.executable,
            "-c",
            resume_program,
            str(database),
            run_id,
            target_step,
            companion_step,
        ],
        capture_output=True,
        check=False,
        text=True,
    )
    assert resumed.returncode == 0, resumed.stderr

    log = EventLog(database)
    events = list(log.iter_events(run_id))
    assert log.verify_chain(run_id).ok
    plan = CheckpointManager(database).resume(run_id)
    expected_review = {steps[0]}
    assert {step.step_id for step in plan.needs_review_steps} == expected_review
    assert plan.state == {"next": 0}
    results = [event.step_id for event in events if event.type == "step.result"]
    if crash_index == 0:
        assert target_step not in results
    else:
        assert results.count(target_step) == 1
    assert results.count(companion_step) == 1
    if crash_index == 24:
        assert len(results) == 49
        assert {step.step_id for step in plan.done_steps} == set(steps[1:])


def test_resume_event_records_subprocess_recovery_once(tmp_path: Path) -> None:
    """A fresh process records the interrupted step and resume cursor exactly once."""
    database = tmp_path / "resume-event.sqlite"
    manager = RunManager(database)
    run_id = manager.start_run("resume event")
    completed = manager.add_step(run_id, "completed")
    manager.begin_step(completed)
    manager.complete_step(completed, {"ok": True})
    interrupted = manager.add_step(
        run_id,
        "interrupted",
        idempotent=True,
        idempotency_key="resume-key",
    )
    prior_events = list(EventLog(database).iter_events(run_id))
    last_result_seq = max(event.seq for event in prior_events if event.type == "step.result")

    crash_program = """
import os, sys
from brapai.runs import RunManager
RunManager(sys.argv[1]).begin_step(sys.argv[2])
os._exit(17)
"""
    crashed = subprocess.run(
        [sys.executable, "-c", crash_program, str(database), interrupted],
        capture_output=True,
        check=False,
        text=True,
    )
    assert crashed.returncode == 17

    resume_program = """
import sys
from brapai.checkpoint import CheckpointManager
from brapai.runs import RunManager
database, run_id = sys.argv[1:3]
plan = CheckpointManager(database).resume(run_id)
manager = RunManager(database)
for step in plan.retry_safe_steps:
    manager.complete_step(step.step_id, {"recovered": True})
"""
    resumed = subprocess.run(
        [sys.executable, "-c", resume_program, str(database), run_id],
        capture_output=True,
        check=False,
        text=True,
    )
    assert resumed.returncode == 0, resumed.stderr

    events = list(EventLog(database).iter_events(run_id))
    resume_events = [event for event in events if event.type == "run.resumed"]
    assert len(resume_events) == 1
    payload = resume_events[0].payload
    assert isinstance(payload, dict)
    assert payload["resume_count"] == 1
    assert payload["last_completed_seq"] == last_result_seq
    assert payload["crash_count"] == 1
    assert payload["uncertain_steps"] == [
        {
            "step_id": interrupted,
            "name": "interrupted",
            "disposition": "auto-retried",
            "idempotent": True,
            "has_idempotency_key": True,
            "idempotency_key": "resume-key",
        }
    ]
    assert EventLog(database).verify_chain(run_id).ok


def test_concurrent_process_appends_have_contiguous_chain(tmp_path: Path) -> None:
    """Four independent processes can append without sequence collisions."""
    database = tmp_path / "concurrent.sqlite"
    run_id = RunManager(database).start_run("concurrent writers")
    writer_program = """
import sys
from brapai.events import EventLog
log = EventLog(sys.argv[1])
for index in range(500):
    log.append(sys.argv[2], "writer.event", {"writer": int(sys.argv[3]), "index": index})
"""
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", writer_program, str(database), run_id, str(writer)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for writer in range(4)
    ]
    for process in processes:
        stdout, stderr = process.communicate(timeout=50)
        assert process.returncode == 0, f"{stdout}\n{stderr}"

    events = list(EventLog(database).iter_events(run_id))
    assert len(events) == 2001
    assert [event.seq for event in events] == list(range(1, 2002))
    assert EventLog(database).verify_chain(run_id).ok


@pytest.mark.slow
def test_performance_sanity_for_ten_thousand_events(tmp_path: Path) -> None:
    """Appending and validating ten thousand events stays within a broad budget."""
    database = tmp_path / "performance.sqlite"
    run_id = RunManager(database).start_run("performance")
    log = EventLog(database)

    append_started = time.perf_counter()
    for index in range(10_000):
        log.append(run_id, "performance.event", {"index": index})
    append_seconds = time.perf_counter() - append_started

    resume_started = time.perf_counter()
    plan = CheckpointManager(database).resume(run_id)
    resume_seconds = time.perf_counter() - resume_started

    print(f"10,000 appends: {append_seconds:.3f}s; resume: {resume_seconds:.3f}s")
    assert plan.state is None
    assert append_seconds + resume_seconds < 600


def test_opening_current_schema_preserves_existing_data(tmp_path: Path) -> None:
    """Reopening a current database leaves runs, steps, and events intact."""
    database = tmp_path / "existing.sqlite"
    runs = RunManager(database)
    run_id = runs.start_run("preserve")
    step_id = runs.add_step(run_id, "persisted")
    events_before = list(EventLog(database).iter_events(run_id))

    reopened = RunManager(database)
    events_after = list(EventLog(database).iter_events(run_id))

    assert reopened.ready_steps(run_id)[0].step_id == step_id
    assert events_after == events_before
    assert EventLog(database).verify_chain(run_id).ok
