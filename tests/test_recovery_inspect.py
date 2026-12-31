"""Exercise the recovery inspector through the local CLI and an independent fixture."""

import json
import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest

from brapai.cli import main
from brapai.recovery import RecoveryInspectionError, inspect_recovery
from brapai.runs import RunManager


def _snapshot(path):
    with closing(sqlite3.connect(path)) as connection:
        return tuple(connection.iterdump())


def test_recovery_snapshot_and_allowlist(tmp_path, capsys):
    path = tmp_path / "local café.sqlite"
    runs = RunManager(path)
    run = runs.start_run("EXAMPLE_PRIVATE_GOAL")
    other = runs.start_run("EXAMPLE_OTHER_GOAL")
    pending = runs.add_step(run, "EXAMPLE_TOOL")
    running = runs.add_step(run, "EXAMPLE_TOOL", idempotency_key="EXAMPLE_LOCAL_KEY")
    unknown = runs.add_step(run, "EXAMPLE_TOOL")
    done = runs.add_step(run, "EXAMPLE_TOOL")
    failed = runs.add_step(run, "EXAMPLE_TOOL")
    verified = runs.add_step(run, "EXAMPLE_TOOL")
    for step in (running, unknown, done, failed, verified):
        runs.begin_step(step)
    runs.mark_uncertain(unknown)
    runs.complete_step(done, {"receipt": "EXAMPLE_RECEIPT"})
    runs.fail_step(failed, "EXAMPLE_ERROR")
    runs.mark_uncertain(verified)
    runs.resolve_uncertain_step(
        verified, completed=True, evidence="EXAMPLE_EVIDENCE", result="EXAMPLE_RECEIPT"
    )
    runs.enable_operations()
    reserved = runs.reserve_operation(
        other, "EXAMPLE_TOOL", "EXAMPLE_GATEWAY_KEY", "EXAMPLE_DIGEST", {}
    )
    before = _snapshot(path)
    result = subprocess.run(
        [sys.executable, "-m", "brapai.cli", "--db", str(path), "recovery", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    doc = json.loads(result.stdout)
    assert doc["schema_version"] == 1 and doc["read_only"] is True
    entries = {row["step_id"]: row for row in doc["steps"]}
    assert set(entries) == {running, unknown, reserved}
    assert entries[running]["operation_key_present"]
    assert entries[reserved]["gateway_reserved"]
    assert entries[unknown]["uncertainty_events"] == 1
    assert entries[unknown]["local_result_events"] == 0
    assert set(doc["verified_run_ids"]) == {run, other}
    assert "EXAMPLE_" not in result.stdout
    assert main(["--db", str(path), "recovery", "--run-id", run, "--json"]) == 0
    all_output = capsys.readouterr().out
    entries = {row["step_id"]: row for row in json.loads(all_output)["steps"]}
    assert set(entries) == {pending, running, unknown, done, failed, verified}
    assert entries[done]["local_result_events"] == 1
    assert entries[done]["verified_completion_events"] == 0
    assert entries[verified]["verified_completion_events"] == 1
    assert entries[verified]["uncertainty_events"] == 1
    assert entries[failed]["failure_events"] == 1
    assert entries[pending]["intent_events"] == 0
    assert "EXAMPLE_" not in all_output
    assert main(["--db", str(path), "recovery", "--step-id", verified]) == 0
    human = capsys.readouterr().out
    assert verified in human and unknown not in human and "EXAMPLE_" not in human
    assert before == _snapshot(path)


def test_missing_and_failure_are_read_only(tmp_path, capsys):
    path = tmp_path / "missing.sqlite"
    assert main(["--db", str(path), "recovery", "--json"]) == 1
    assert not path.exists()
    assert not capsys.readouterr().out
    runs = RunManager(path)
    run = runs.start_run("EXAMPLE_GOAL")
    step = runs.add_step(run, "Test")
    runs.begin_step(step)
    with pytest.raises(RecoveryInspectionError, match="not found"):
        inspect_recovery(path, step_id="00000000-0000-0000-0000-000000000000")
    with pytest.raises(RecoveryInspectionError, match="Invalid local"):
        inspect_recovery(path, step_id="EXAMPLE_PRIVATE_INPUT")
    with pytest.raises(RecoveryInspectionError, match="either"):
        inspect_recovery(path, run_id=run, step_id=step)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("UPDATE schema_version SET version=4")
    old = _snapshot(path)
    assert main(["--db", str(path), "recovery", "--json"]) == 1
    message = capsys.readouterr()
    assert "Unsupported" in message.err and not message.out
    assert old == _snapshot(path)


def test_corrupt_chain_withholds_output(tmp_path, capsys):
    path = tmp_path / "ledger.sqlite"
    runs = RunManager(path)
    run = runs.start_run("EXAMPLE_GOAL")
    step = runs.add_step(run, "Test")
    runs.begin_step(step)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("DROP TRIGGER events_no_update")
        connection.execute("UPDATE events SET hash='EXAMPLE_INVALID_HASH' WHERE run_id=?", (run,))
    before = _snapshot(path)
    assert main(["--db", str(path), "recovery", "--json"]) == 1
    message = capsys.readouterr()
    assert not message.out and "EXAMPLE_" not in message.err
    assert "chain missing or invalid" in message.err
    assert before == _snapshot(path)


@pytest.mark.parametrize("bad_seq", [0, -1, "EXAMPLE_BAD_SEQUENCE", 1.5])
def test_malformed_event_sequence_withholds_output(tmp_path, capsys, bad_seq):
    path = tmp_path / "ledger.sqlite"
    runs = RunManager(path)
    run = runs.start_run("Test")
    step = runs.add_step(run, "Test")
    runs.begin_step(step)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            "INSERT INTO events(run_id,seq,ts,type,step_id,payload_json,prev_hash,hash)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (run, bad_seq, "EXAMPLE_TS", "step.result", step, "{}", "EXAMPLE", "EXAMPLE"),
        )
    before = _snapshot(path)
    assert main(["--db", str(path), "recovery", "--json"]) == 1
    message = capsys.readouterr()
    assert not message.out and "chain missing or invalid" in message.err
    assert "EXAMPLE" not in message.err
    assert before == _snapshot(path)


@pytest.mark.parametrize("broken", ["missing_events", "missing_column", "wrong_gateway"])
def test_empty_selection_still_checks_required_shape(tmp_path, capsys, broken):
    path = tmp_path / "ledger.sqlite"
    RunManager(path)
    assert inspect_recovery(path)["steps"] == []
    with closing(sqlite3.connect(path)) as connection, connection:
        if broken == "missing_events":
            connection.execute("DROP TABLE events")
        elif broken == "missing_column":
            connection.execute("ALTER TABLE events RENAME COLUMN payload_json TO unexpected")
        else:
            connection.execute("CREATE VIEW gateway_operations AS SELECT step_id FROM steps")
    before = _snapshot(path)
    assert main(["--db", str(path), "recovery", "--json"]) == 1
    message = capsys.readouterr()
    assert not message.out and "Invalid recovery database schema" in message.err
    assert before == _snapshot(path)
