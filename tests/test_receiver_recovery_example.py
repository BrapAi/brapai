"""The public synthetic receiver walkthrough runs through its script entry point."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("mode", ["hold", "review", "matrix"])
def test_receiver_recovery_example(tmp_path: Path, mode: str) -> None:
    working = tmp_path / "clean café"
    working.mkdir()
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    # The fixture temp directory must also live under this path, so the
    # empty-directory assertion checks actual cleanup on each platform.
    for variable in ("TMPDIR", "TEMP", "TMP"):
        env[variable] = str(working)
    command = [sys.executable, str(ROOT / "examples" / "receiver_recovery.py")]
    if mode == "review":
        command.append("--record-verified-completion")
    elif mode == "matrix":
        command.append("--boundary-matrix")
    result = subprocess.run(
        command,
        cwd=working,
        env=env,
        check=False,
        capture_output=True,
        encoding="utf-8",
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    expected = [
        "Before recovery: step=running, receiver effects=1, result recorded=no",
        "After recovery: step=uncertain, review required, receiver effects=1",
        "Bound retry refused: receiver effects still 1",
        (
            "Verified synthetic completion recorded: step=done, receiver effects=1"
            if mode == "review"
            else "Unresolved outcome remains held; no automatic reconciliation"
        ),
        "Historical uncertainty events=1; audit chain verified",
    ]
    if mode == "matrix":
        expected = [
            "before-intent: pending->pending; receiver effects=0; intent/result/uncertain=0/0/0; "
            "repeat resume preserved evidence; pending, not dispatched",
            "intent-before-dispatch: running->uncertain; receiver effects=0; "
            "intent/result/uncertain=1/0/1; repeat resume preserved evidence; bound retry refused",
            "dispatch-before-commit: running->uncertain; receiver effects=0; "
            "intent/result/uncertain=1/0/1; repeat resume preserved evidence; bound retry refused",
            "commit-before-receipt: running->uncertain; receiver effects=1; "
            "intent/result/uncertain=1/0/1; repeat resume preserved evidence; bound retry refused",
            "Matrix audit chains verified; no resolution inferred from missing receipts",
        ]
    assert result.stdout.splitlines() == expected
    assert not list(working.iterdir())
