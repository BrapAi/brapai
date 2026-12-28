"""Evidence coverage is independent of caller status and does not resolve the ledger."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from examples.receiver_evidence import ReceiverRow, classify_evidence

OPERATION = "synthetic-ticket-001"
SUBJECT = "Synthetic incident"
FIRST = ReceiverRow(1, OPERATION, SUBJECT)
SECOND = ReceiverRow(2, OPERATION, SUBJECT)
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("rows", "complete", "authoritative", "expected"),
    [
        (None, False, False, "UNKNOWN"),
        (None, True, True, "UNKNOWN"),
        ((), True, True, "UNKNOWN"),
        ((FIRST,), False, True, "UNKNOWN"),
        ((FIRST, SECOND), False, True, "VERIFIED_DUPLICATE"),
        ((FIRST,), True, True, "VERIFIED_SINGLE"),
        ((FIRST, SECOND), True, True, "VERIFIED_DUPLICATE"),
        ((FIRST, SECOND), True, False, "UNKNOWN"),
        ((FIRST, FIRST), True, True, "UNKNOWN"),
        ((FIRST, ReceiverRow(2, "different-operation", SUBJECT)), True, True, "UNKNOWN"),
        ((FIRST, ReceiverRow(2, OPERATION, "different subject")), True, True, "UNKNOWN"),
        ((ReceiverRow(0, OPERATION, SUBJECT),), True, True, "UNKNOWN"),
        ((ReceiverRow(True, OPERATION, SUBJECT),), True, True, "UNKNOWN"),
        (123, True, True, "UNKNOWN"),
        ((None,), True, True, "UNKNOWN"),
        ((FIRST,), 1, True, "UNKNOWN"),
        ((FIRST,), True, 1, "UNKNOWN"),
    ],
)
def test_evidence_coverage_matrix(rows, complete, authoritative, expected):
    assert (
        classify_evidence(
            rows,
            complete=complete,
            authoritative=authoritative,
            operation_id=OPERATION,
            subject=SUBJECT,
        )
        == expected
    )


def test_receiver_evidence_example(tmp_path: Path) -> None:
    working = tmp_path / "clean café"
    working.mkdir()
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    for variable in ("TMPDIR", "TEMP", "TMP"):
        env[variable] = str(working)
    result = subprocess.run(
        [sys.executable, str(ROOT / "examples" / "receiver_evidence.py")],
        cwd=working,
        env=env,
        capture_output=True,
        check=False,
        encoding="utf-8",
        timeout=40,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "receiver_counts": {"blind": 2, "guarded": 1},
        "receipt_ids": {"blind": [1, 2], "guarded": [1]},
        "guarded_ledger": {
            "dispatches": 1,
            "status": "uncertain",
            "attempt": 1,
            "intent_count": 1,
            "uncertainty_count": 1,
            "result_count": 0,
            "chain_valid": True,
        },
        "evidence_matrix": {
            "blind_missing": "UNKNOWN",
            "blind_partial": "UNKNOWN",
            "blind_partial_duplicate": "VERIFIED_DUPLICATE",
            "blind_complete": "VERIFIED_DUPLICATE",
            "untrusted_observations": "UNKNOWN",
            "guarded_missing": "UNKNOWN",
            "guarded_partial": "UNKNOWN",
            "guarded_complete": "VERIFIED_SINGLE",
            "conflicting_subject": "UNKNOWN",
            "repeated_receipt": "UNKNOWN",
            "empty_readback": "UNKNOWN",
        },
    }
    assert not list(working.iterdir())
