"""Tests for local environment diagnostics."""

import json
from pathlib import Path
from types import SimpleNamespace

from brapai.cli import main
from brapai.diagnostics import diagnose


def test_check_reports_usable_environment(tmp_path: Path, capsys) -> None:
    """A writable directory and valid policy pass the check command."""
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({"mode": "enforce"}), encoding="utf-8")

    assert main(["--db", str(tmp_path / "brapai.sqlite"), "check", "--policy", str(policy)]) == 0
    output = capsys.readouterr().out
    assert "[PASS] Python:" in output
    assert "[PASS] SQLite / WAL:" in output
    assert "[PASS] Target folder:" in output
    assert "[PASS] Policy: valid policy version 1" in output


def test_check_fails_for_invalid_policy(tmp_path: Path, capsys) -> None:
    """An invalid supplied policy makes the command return failure."""
    policy = tmp_path / "invalid.json"
    policy.write_text("{", encoding="utf-8")

    assert main(["check", "--target", str(tmp_path), "--policy", str(policy)]) == 1
    assert "[FAIL] Policy:" in capsys.readouterr().out


def test_check_missing_policy_is_optional(tmp_path: Path) -> None:
    """The built-in policy is used when no file path is supplied."""
    checks = diagnose(tmp_path)
    policy_check = next(check for check in checks if check.name == "Policy")
    assert policy_check.status == "info"


def test_check_warns_when_disk_space_is_low(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "brapai.diagnostics.shutil.disk_usage",
        lambda _path: SimpleNamespace(free=50 * 1024 * 1024),
    )
    checks = diagnose(tmp_path)
    disk_check = next(check for check in checks if check.name == "Disk space")
    assert disk_check.status == "warn"
    assert "less than 100 MiB" in disk_check.message


def test_check_redacts_paths_only_when_requested(tmp_path: Path, capsys) -> None:
    """The opt-in path redaction hides the working directory in diagnostic output."""
    assert main(["--db", str(tmp_path / "brapai.sqlite"), "check", "--redact-paths"]) == 0
    output = capsys.readouterr().out
    assert "[PASS] Target folder: <workdir> is writable" in output
    assert str(tmp_path.resolve()) not in output
