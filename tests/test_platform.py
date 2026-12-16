"""Platform robustness, interruptions, and diagnostics report coverage."""

import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from brapai import cli
from brapai.checkpoint import CheckpointManager
from brapai.doctor import _is_network_path, _redact_paths, diagnose
from brapai.events import EventLog
from brapai.guard.engine import GuardEngine
from brapai.guard.types import ActionContext
from brapai.runs import RunManager
from brapai.sdk import Session


def test_database_in_unicode_path_with_spaces_and_large_inputs(tmp_path: Path) -> None:
    directory = tmp_path / "München data with spaces"
    directory.mkdir()
    database = directory / "brapai.sqlite"
    runs = RunManager(database)
    run_id = runs.start_run("Goal " + ("long " * 60_000))
    assert EventLog(database).verify_chain(run_id).ok

    decision = GuardEngine(time_budget_seconds=1.0).evaluate(
        ActionContext(
            "summarize",
            "read_file",
            {"content": "argument " * 60_000},
        )
    )
    assert decision.action == "hold"
    assert {"FAILSAFE", "R008"}.intersection(decision.rule_ids)
    integrity = sqlite3.connect(database)
    try:
        assert integrity.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        integrity.close()


def test_database_open_error_is_reported_without_traceback(tmp_path: Path, capsys) -> None:
    missing_parent = tmp_path / "does not exist"
    assert cli.main(["--db", str(missing_parent / "brapai.sqlite"), "runs"]) == 1
    assert "unable to open database file" in capsys.readouterr().err.lower()


def test_database_waits_for_a_writer_in_another_process(tmp_path: Path) -> None:
    database = tmp_path / "cross-process-lock.sqlite"
    run_id = RunManager(database).start_run("cross-process lock")
    marker = tmp_path / "lock-held"
    lock_script = (
        "import sqlite3, sys, time\n"
        "connection = sqlite3.connect(sys.argv[1], timeout=1)\n"
        "connection.execute('BEGIN IMMEDIATE')\n"
        "with open(sys.argv[2], 'w', encoding='utf-8'):\n"
        "    pass\n"
        "time.sleep(0.25)\n"
        "connection.rollback()\n"
        "connection.close()\n"
    )
    locker = subprocess.Popen(
        [sys.executable, "-c", lock_script, str(database), str(marker)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 5
        while not marker.exists() and locker.poll() is None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert marker.exists(), "writer process did not acquire the database lock"

        started = time.perf_counter()
        EventLog(database).append(run_id, "lock.released", {})
        elapsed = time.perf_counter() - started
        stdout, stderr = locker.communicate(timeout=5)

        assert locker.returncode == 0, stdout + stderr
        assert elapsed >= 0.15
        assert EventLog(database).verify_chain(run_id).ok
    finally:
        if locker.poll() is None:
            locker.terminate()
            locker.wait(timeout=5)


def test_doctor_reports_unwritable_and_network_targets(tmp_path: Path, monkeypatch) -> None:
    def deny_write(*args, **kwargs):
        raise PermissionError("write denied")

    monkeypatch.setattr("brapai.doctor.tempfile.NamedTemporaryFile", deny_write)
    checks = diagnose(tmp_path)
    folder_check = next(check for check in checks if check.name == "Target folder")
    assert folder_check.status == "fail"
    assert "not writable" in folder_check.message

    assert _is_network_path(r"\\server\share\brapai")
    network_checks = diagnose(r"\\server\share\brapai")
    network_check = next(check for check in network_checks if check.name == "Network filesystem")
    assert network_check.status == "warn"


def test_doctor_warns_when_disk_space_is_low(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "brapai.doctor.shutil.disk_usage",
        lambda _path: SimpleNamespace(free=50 * 1024 * 1024),
    )
    checks = diagnose(tmp_path)
    disk_check = next(check for check in checks if check.name == "Disk space")
    assert disk_check.status == "warn"
    assert "less than 100 MiB" in disk_check.message


def test_missing_home_does_not_break_redaction(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("HOME", raising=False)
    monkeypatch.delenv("USERPROFILE", raising=False)

    def no_home():
        raise RuntimeError("home directory is unavailable")

    monkeypatch.setattr(Path, "home", no_home)
    assert _redact_paths(f"working in {tmp_path}", tmp_path) == "working in <workdir>"
    checks = diagnose(tmp_path)
    assert any(check.name == "Target folder" and check.status == "pass" for check in checks)


def test_diagnostics_report_is_redacted_and_contains_no_event_data(
    tmp_path: Path,
    capsys,
) -> None:
    database = tmp_path / "event-data.sqlite"
    run_id = RunManager(database).start_run("EVENT_PAYLOAD_MUST_NOT_LEAK")
    EventLog(database).append(run_id, "diagnostic.test", {"body": "EVENT_PAYLOAD_MUST_NOT_LEAK"})
    secret = "NeverLeakPolicyValue"
    policy_path = tmp_path / "policy.json"
    policy_path.write_text(
        json.dumps(
            {
                "sensitive_keywords": [secret],
                "protected_paths": [str(tmp_path)],
            }
        ),
        encoding="utf-8",
    )
    report_path = tmp_path / "diagnostics.json"

    assert (
        cli.main(
            [
                "--db",
                str(database),
                "doctor",
                "--policy",
                str(policy_path),
                "--report",
                str(report_path),
            ]
        )
        == 0
    )
    capsys.readouterr()
    report_text = report_path.read_text(encoding="utf-8")
    report = json.loads(report_text)
    assert report["schema_version"] == 1
    assert report["runtime"]["sqlite"] == sqlite3.sqlite_version
    assert secret not in report_text
    assert "EVENT_PAYLOAD_MUST_NOT_LEAK" not in report_text
    assert str(tmp_path) not in report_text
    assert "events" not in report


def test_keyboard_interrupt_returns_130_and_keeps_event_chain_valid(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    database = tmp_path / "interrupted.sqlite"
    session = Session("interrupt test", database)
    action = session.guard("read_file")(lambda: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        action()
    log = EventLog(database)
    assert log.verify_chain(session.run_id).ok
    plan = CheckpointManager(database).resume(session.run_id)
    assert len(plan.needs_review_steps) == 1

    monkeypatch.setattr(
        cli,
        "create_digest",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(KeyboardInterrupt()),
    )
    assert cli.main(["--db", str(database), "digest", session.run_id]) == 130
    assert "recoverable" in capsys.readouterr().err
    assert log.verify_chain(session.run_id).ok
