"""Tests for local environment diagnostics."""

import json
from pathlib import Path

from brapai.cli import main
from brapai.doctor import diagnose


def test_doctor_reports_usable_environment(tmp_path: Path, capsys) -> None:
    """A writable directory and valid policy pass the doctor command."""
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({"mode": "enforce"}), encoding="utf-8")

    assert main(["--db", str(tmp_path / "brapai.sqlite"), "doctor", "--policy", str(policy)]) == 0
    output = capsys.readouterr().out
    assert "[PASS] Python:" in output
    assert "[PASS] SQLite / WAL:" in output
    assert "[PASS] Target folder:" in output
    assert "[PASS] Policy: valid policy version 1" in output


def test_doctor_fails_for_invalid_policy(tmp_path: Path, capsys) -> None:
    """An invalid supplied policy makes the command return failure."""
    policy = tmp_path / "invalid.json"
    policy.write_text("{", encoding="utf-8")

    assert main(["doctor", "--target", str(tmp_path), "--policy", str(policy)]) == 1
    assert "[FAIL] Policy:" in capsys.readouterr().out


def test_doctor_missing_policy_is_optional(tmp_path: Path) -> None:
    """The built-in policy is used when no file path is supplied."""
    checks = diagnose(tmp_path)
    policy_check = next(check for check in checks if check.name == "Policy")
    assert policy_check.status == "info"
