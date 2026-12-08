"""Phase 3B durability, batching, and checkpoint-resume coverage."""

import random
import sqlite3

import pytest

from brapai import cli
from brapai.checkpoint import CheckpointManager
from brapai.events import EventLog
from brapai.guard.policy import PolicyError, validate_policy_data
from brapai.runs import RunManager, StepSpec
from brapai.sdk import Session
from brapai.store import Store


def test_balanced_mode_syncs_critical_events_and_checkpoints(tmp_path) -> None:
    """Balanced ordinary writes use NORMAL while critical writes and checkpoints use FULL."""
    database = tmp_path / "balanced.sqlite"
    store = Store(database, "balanced")
    runs = RunManager(database, "balanced")
    run_id = runs.start_run("balanced durability")
    step_id = runs.add_step(run_id, "durable intent", idempotent=True, idempotency_key="key")
    runs.begin_step(step_id)

    with store.transaction() as connection:
        assert connection.execute("PRAGMA synchronous").fetchone()[0] == 1
    with store.transaction(durable=True) as connection:
        assert connection.execute("PRAGMA synchronous").fetchone()[0] == 2

    checkpoints = CheckpointManager(database, "balanced")
    saved = checkpoints.save_checkpoint(run_id, {"cursor": 7})
    assert checkpoints.latest_checkpoint(run_id) == saved

    event = EventLog(database, "balanced").append(run_id, "guard.blocked", {"rule": "R001"})
    assert event.type == "guard.blocked"
    assert EventLog(database, "balanced").verify_chain(run_id).ok


def test_connection_lease_survives_temporary_store_reference(tmp_path) -> None:
    """A caller-owned connection remains usable after its temporary Store is collected."""
    connection = Store(tmp_path / "temporary-store.sqlite").connect()
    try:
        assert connection.execute("SELECT 1").fetchone()[0] == 1
    finally:
        connection.close()


def test_append_many_is_atomic_and_rejects_durable_events(tmp_path) -> None:
    """Batch append preserves one contiguous chain and rolls back invalid batches."""
    database = tmp_path / "batch.sqlite"
    run_id = RunManager(database).start_run("batch events")
    events = EventLog(database)
    appended = events.append_many(
        run_id,
        [("progress", {"index": index}) for index in range(10)],
    )
    assert [event.seq for event in appended] == list(range(2, 12))

    with pytest.raises(ValueError, match="durability-critical"):
        events.append_many(run_id, [("progress", {}), ("step.intent", {})])
    with pytest.raises(sqlite3.IntegrityError):
        events.append_many(
            run_id,
            [("progress", {"valid": True}), ("progress", {}, "missing-step")],
        )
    assert len(list(events.iter_events(run_id))) == 11
    assert events.verify_chain(run_id).ok


def test_add_steps_uses_one_batched_event_chain(tmp_path) -> None:
    """Bulk step creation appends every step in sequence and verifies as one chain."""
    database = tmp_path / "steps.sqlite"
    manager = RunManager(database)
    run_id = manager.start_run("forty steps")
    step_ids = manager.add_steps(
        run_id,
        [
            StepSpec(f"step-{index}", idempotent=True, idempotency_key=f"key-{index}")
            for index in range(40)
        ],
    )

    events = list(EventLog(database).iter_events(run_id))
    added = [event for event in events if event.type == "step.added"]
    assert len(step_ids) == len(added) == 40
    assert [event.seq for event in events] == list(range(1, len(events) + 1))
    assert EventLog(database).verify_chain(run_id).ok


def test_randomized_checkpoint_resume_matches_full_replay(tmp_path) -> None:
    """Seeded run shapes yield identical plans with checkpoint and full verification."""
    rng = random.Random(20260314)
    database = tmp_path / "random-resume.sqlite"
    runs = RunManager(database, checkpoint_interval=5)
    checkpoints = CheckpointManager(database, checkpoint_interval=5)

    for trial in range(12):
        run_id = runs.start_run(f"randomized run {trial}")
        step_ids = runs.add_steps(
            run_id,
            [
                StepSpec(
                    f"step-{trial}-{index}",
                    idempotent=True,
                    idempotency_key=f"{trial}:{index}",
                )
                for index in range(rng.randrange(2, 12))
            ],
        )
        checkpoints.save_checkpoint(run_id, {"trial": trial, "cursor": 0})
        complete_count = rng.randrange(len(step_ids) + 1)
        for index, step_id in enumerate(step_ids[:complete_count]):
            runs.begin_step(step_id)
            runs.complete_step(step_id, {"index": index})
            if rng.randrange(3) == 0:
                checkpoints.save_checkpoint(run_id, {"trial": trial, "cursor": index + 1})

        fast_plan = checkpoints.resume(run_id)
        replay_plan = checkpoints._resume(run_id, full_replay=True)
        assert fast_plan == replay_plan

    connection = checkpoints._store.connect()
    try:
        anchors = connection.execute(
            "SELECT COUNT(*) FROM checkpoint_anchors WHERE event_seq % 5 = 0"
        ).fetchone()[0]
        assert anchors > 0
    finally:
        checkpoints._store.release(connection)


def test_mismatched_checkpoint_hash_falls_back_to_full_verification(tmp_path) -> None:
    """A stale saved checkpoint hash triggers full verification without losing state."""
    database = tmp_path / "checkpoint-fallback.sqlite"
    run_id = RunManager(database).start_run("fallback")
    manager = CheckpointManager(database, checkpoint_interval=1)
    saved = manager.save_checkpoint(run_id, {"cursor": 9})
    connection = manager._store.connect()
    try:
        connection.execute(
            "UPDATE checkpoints SET event_hash = ? WHERE checkpoint_id = ?",
            ("f" * 64, saved.checkpoint_id),
        )
    finally:
        manager._store.release(connection)

    assert manager.resume(run_id).state == {"cursor": 9}


def test_resume_verifies_tail_from_manual_checkpoint(tmp_path) -> None:
    """A later automatic anchor cannot hide tampering after a saved checkpoint."""
    database = tmp_path / "checkpoint-tail.sqlite"
    run_id = RunManager(database, checkpoint_interval=3).start_run("checkpoint tail")
    manager = CheckpointManager(database, checkpoint_interval=3)
    manager.save_checkpoint(run_id, {"cursor": 2})
    log = EventLog(database, checkpoint_interval=3)
    for index in range(4):
        log.append(run_id, "progress", {"index": index})

    connection = manager._store.connect()
    try:
        connection.execute("DROP TRIGGER events_no_update")
        connection.execute(
            "UPDATE events SET payload_json = ? WHERE run_id = ? AND seq = 4",
            ('{"tampered":true}', run_id),
        )
    finally:
        manager._store.release(connection)

    with pytest.raises(ValueError, match="invalid event chain"):
        manager.resume(run_id)


def test_policy_validates_durability_configuration() -> None:
    """Configuration accepts the two supported modes and a positive interval only."""
    assert validate_policy_data({"durability": "balanced"}).durability == "balanced"
    with pytest.raises(PolicyError, match="durability"):
        validate_policy_data({"durability": "relaxed"})
    with pytest.raises(PolicyError, match="checkpoint_interval"):
        validate_policy_data({"checkpoint_interval": 0})


def test_session_uses_policy_and_explicit_durability_overrides(tmp_path) -> None:
    """Session defaults come from policy, while constructor overrides take precedence."""
    policy = validate_policy_data({"durability": "balanced", "checkpoint_interval": 7})
    session = Session("balanced", tmp_path / "session.sqlite", policy=policy)
    assert session.durability == "balanced"
    assert session.checkpoint_interval == 7
    assert session.runs._store.durability == "balanced"

    overridden = Session(
        "strict override",
        tmp_path / "override.sqlite",
        policy=policy,
        durability="strict",
        checkpoint_interval=11,
    )
    assert overridden.durability == "strict"
    assert overridden.checkpoint_interval == 11


def test_bench_cli_accepts_durability_after_subcommand(tmp_path, monkeypatch, capsys) -> None:
    """The CLI bench options pass their mode and interval through to the runner."""
    captured = []
    monkeypatch.setattr(cli, "run_benchmarks", lambda *args: captured.append(args) or ({}, "table"))

    assert (
        cli.main(
            [
                "bench",
                "--quick",
                "--durability",
                "balanced",
                "--checkpoint-interval",
                "17",
                "--out",
                str(tmp_path),
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert captured[0][3:] == ("balanced", 17)
