"""Evidence coverage is independent of caller status and does not resolve the ledger."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from examples.receiver_evidence import (
    ReceiverPage,
    ReceiverRow,
    classify_evidence,
    classify_paginated_evidence,
)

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


def page(
    rows: tuple[ReceiverRow, ...] = (),
    cursor: str | None = None,
    next_cursor: str | None = None,
    *,
    snapshot: str = "s1",
    settled: bool = True,
    authoritative: bool = True,
    operation: str = OPERATION,
    subject: str = SUBJECT,
) -> ReceiverPage:
    return ReceiverPage(
        snapshot, cursor, next_cursor, operation, subject, rows, authoritative, settled
    )


@pytest.mark.parametrize(
    ("pages", "expected"),
    [
        (None, "UNKNOWN"),
        ((), "UNKNOWN"),
        ((page(),), "UNKNOWN"),
        ((page((FIRST,)),), "VERIFIED_SINGLE"),
        ((page((FIRST,), next_cursor="p2"), page(cursor="p2")), "VERIFIED_SINGLE"),
        ((page(next_cursor="p2"), page((FIRST,), "p2")), "VERIFIED_SINGLE"),
        ((page((FIRST,), next_cursor="p2"),), "UNKNOWN"),
        ((page((FIRST,), settled=False),), "UNKNOWN"),
        ((page((FIRST,), next_cursor="p2"), page(cursor="p2", settled=False)), "UNKNOWN"),
        ((page((FIRST,), next_cursor="p2"), page(cursor="p2", snapshot="s2")), "UNKNOWN"),
        ((page((FIRST,), snapshot=""),), "UNKNOWN"),
        ((page((FIRST,), snapshot=" "),), "UNKNOWN"),
        ((page((FIRST,), cursor="p2"),), "UNKNOWN"),
        ((page((FIRST,), next_cursor="p2"), page(cursor="p3")), "UNKNOWN"),
        ((page((FIRST,), next_cursor="p2"), page(cursor="p2", next_cursor="p2")), "UNKNOWN"),
        (
            (
                page((FIRST,), next_cursor="p2"),
                page(cursor="p2", next_cursor="p3"),
                page(cursor="p3", next_cursor="p2"),
            ),
            "UNKNOWN",
        ),
        ((page((FIRST,)), page()), "UNKNOWN"),
        ((page((FIRST,), next_cursor=""),), "UNKNOWN"),
        ((page((FIRST,), next_cursor="p2"), page(cursor="p2", authoritative=False)), "UNKNOWN"),
        ((page((FIRST,), next_cursor="p2"), page(cursor="p2", operation="wrong")), "UNKNOWN"),
        ((page((FIRST,), next_cursor="p2"), page(cursor="p2", subject="wrong")), "UNKNOWN"),
        ((page((FIRST,), next_cursor="p2"), page((FIRST,), "p2")), "UNKNOWN"),
        ((page((FIRST,), next_cursor="p2"), page((SECOND,), "p2")), "VERIFIED_DUPLICATE"),
        ((page((FIRST,), next_cursor="p2"), page((SECOND,), "p2", "p3")), "VERIFIED_DUPLICATE"),
        ((page((FIRST,), next_cursor="p2"), page((SECOND,), "p2", snapshot="s2")), "UNKNOWN"),
        ((page((ReceiverRow(1, "wrong", SUBJECT),)),), "UNKNOWN"),
        ((page((ReceiverRow(1, OPERATION, "wrong"),)),), "UNKNOWN"),
        ((page((FIRST,), settled=1),), "UNKNOWN"),
        ((page((FIRST,), authoritative=1),), "UNKNOWN"),
        ((None,), "UNKNOWN"),
        (123, "UNKNOWN"),
    ],
)
def test_paginated_evidence_matrix(pages, expected):
    assert classify_paginated_evidence(pages, operation_id=OPERATION, subject=SUBJECT) == expected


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
        "pagination_matrix": {
            "guarded_complete": "VERIFIED_SINGLE",
            "guarded_missing_continuation": "UNKNOWN",
            "guarded_unsettled": "UNKNOWN",
            "guarded_mixed_snapshots": "UNKNOWN",
            "guarded_cursor_gap": "UNKNOWN",
            "guarded_cycle": "UNKNOWN",
            "guarded_untrusted_page": "UNKNOWN",
            "guarded_repeated_receipt": "UNKNOWN",
            "blind_complete_duplicate": "VERIFIED_DUPLICATE",
            "blind_partial_duplicate": "VERIFIED_DUPLICATE",
            "empty_complete": "UNKNOWN",
        },
    }
    assert not list(working.iterdir())
