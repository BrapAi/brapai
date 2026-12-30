"""Offline evidence-coverage lab; not a BrapAI runtime or Agentest integration API."""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import subprocess
import sys
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from brapai.guard.policy import Policy
from brapai.runtime import Reply, Runtime, Stop

TOOL = "create_ticket"
OPERATION = "synthetic-ticket-001"
SUBJECT = "Synthetic incident"
ARGUMENTS: dict[str, object] = {"operation_id": OPERATION, "subject": SUBJECT}
EvidenceVerdict = Literal["UNKNOWN", "VERIFIED_DUPLICATE", "VERIFIED_SINGLE"]


@dataclass(frozen=True)
class ReceiverRow:
    """A distinct committed row in this example's independent receiver."""

    receipt: int
    operation_id: str
    subject: str


def classify_evidence(
    rows: Sequence[ReceiverRow] | None,
    *,
    complete: bool,
    authoritative: bool,
    operation_id: str,
    subject: str,
) -> EvidenceVerdict:
    """Classify this fixture's readback, never a caller-only pass or a retry decision."""
    # Authenticity and coverage are separate fixture-owned assertions. Two
    # distinct matching committed rows establish a duplicate even if the
    # complete receiver history is unavailable; one row does not establish a
    # single effect without full coverage. Neither is inferred from caller logs.
    if (
        authoritative is not True
        or type(complete) is not bool
        or not isinstance(operation_id, str)
        or not operation_id
        or not isinstance(subject, str)
        or not subject
        or not isinstance(rows, Sequence)
        or not rows
    ):
        return "UNKNOWN"
    receipts: set[int] = set()
    for row in rows:
        if (
            not isinstance(row, ReceiverRow)
            or type(row.receipt) is not int
            or row.receipt <= 0
            or row.receipt in receipts
            or row.operation_id != operation_id
            or row.subject != subject
        ):
            return "UNKNOWN"
        receipts.add(row.receipt)
    if len(receipts) >= 2:
        return "VERIFIED_DUPLICATE"
    return "VERIFIED_SINGLE" if complete else "UNKNOWN"


@dataclass(frozen=True)
class ReceiverPage:
    """Synthetic page: scope, stable readback identity and provider-owned assertions."""

    snapshot_id: str
    cursor: str | None
    next_cursor: str | None
    operation_id: str
    subject: str
    rows: tuple[ReceiverRow, ...]
    authoritative: bool
    settled: bool


def classify_paginated_evidence(
    pages: Sequence[ReceiverPage] | None, *, operation_id: str, subject: str
) -> EvidenceVerdict:
    """Classify synthetic page observations; never authorize a retry or resolve a step."""
    if not isinstance(pages, Sequence) or not pages:
        return "UNKNOWN"
    rows: list[ReceiverRow] = []
    snapshot_id: str | None = None
    expected_cursor: str | None = None
    seen: set[str] = set()
    settled = True
    for index, page in enumerate(pages):
        if (
            not isinstance(page, ReceiverPage)
            or not isinstance(page.snapshot_id, str)
            or not page.snapshot_id.strip()
            or page.authoritative is not True
            or type(page.settled) is not bool
            or page.operation_id != operation_id
            or page.subject != subject
            or not isinstance(page.rows, tuple)
            or page.cursor != expected_cursor
            or (index > 0 and expected_cursor is None)
            or (
                page.next_cursor is not None
                and (
                    not isinstance(page.next_cursor, str)
                    or not page.next_cursor.strip()
                    or page.next_cursor in seen
                )
            )
        ):
            return "UNKNOWN"
        if snapshot_id is None:
            snapshot_id = page.snapshot_id
        elif snapshot_id != page.snapshot_id:
            return "UNKNOWN"
        if page.next_cursor is not None:
            seen.add(page.next_cursor)
        expected_cursor = page.next_cursor
        rows.extend(page.rows)
        settled = settled and page.settled

    # A terminal cursor does not establish coverage by itself. Only a coherent
    # chain plus the fixture's explicit settled assertion establishes it. A
    # coherent partial chain can still contain two distinct committed effects.
    return classify_evidence(
        rows,
        complete=expected_cursor is None and settled,
        authoritative=True,
        operation_id=operation_id,
        subject=subject,
    )


def require(condition: bool, message: str) -> None:
    """Fail the fixture if observed evidence differs from its contract."""
    if not condition:
        raise RuntimeError(message)


def initialize_receiver(path: Path) -> None:
    """Create a non-deduplicating, disposable receiver."""
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(
            "CREATE TABLE effects (receipt INTEGER PRIMARY KEY, "
            "operation_id TEXT NOT NULL, subject TEXT NOT NULL)"
        )


def write_ticket(path: Path, arguments: dict[str, object]) -> int:
    """Commit a new synthetic effect even when the same operation ID is repeated."""
    with closing(sqlite3.connect(path)) as conn, conn:
        cursor = conn.execute(
            "INSERT INTO effects(operation_id, subject) VALUES (?, ?)",
            (arguments["operation_id"], arguments["subject"]),
        )
        receipt = cursor.lastrowid
        if receipt is None:
            raise RuntimeError("Missing synthetic receiver row ID")
    return receipt


def read_receiver(path: Path) -> tuple[ReceiverRow, ...]:
    """Independently read every receiver row, using a read-only connection."""
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        return tuple(
            ReceiverRow(*row)
            for row in conn.execute(
                "SELECT receipt, operation_id, subject FROM effects ORDER BY receipt"
            )
        )


def blind_retry(receiver: Path) -> tuple[ReceiverRow, ...]:
    """Repeat a synthetic write after commit but before its first receipt."""
    try:
        write_ticket(receiver, ARGUMENTS)
        raise TimeoutError("Synthetic lost receipt after commit")
    except TimeoutError:
        write_ticket(receiver, ARGUMENTS)
    return read_receiver(receiver)


async def guarded_retry(
    receiver: Path, ledger: Path
) -> tuple[tuple[ReceiverRow, ...], dict[str, object]]:
    """Use released Runtime approval and an operation key to stop the repeat."""
    policy = Policy(strict_mode=False, capability_map={}, approval_required_tools=[TOOL])
    runtime = Runtime("Create one synthetic ticket", ledger, policy, {TOOL: "operation_id"})
    dispatches = 0

    async def dispatch(arguments: dict[str, object]) -> Reply:
        nonlocal dispatches
        dispatches += 1
        write_ticket(receiver, arguments)
        raise TimeoutError("Synthetic lost receipt after commit")

    held = await runtime.execute(TOOL, ARGUMENTS, dispatch)
    if not isinstance(held, Stop) or held.code != "HOLD" or not held.reference:
        raise RuntimeError("Expected explicit fixture approval")
    require(dispatches == 0 and not read_receiver(receiver), "Hold dispatched an effect")
    runtime.session.approvals.approve(held.reference)

    timeout = await runtime.execute(TOOL, ARGUMENTS, dispatch)
    if not isinstance(timeout, Stop) or timeout.code != "UNCERTAIN" or not timeout.reference:
        raise RuntimeError("Expected uncertain dispatch")
    retry = await runtime.execute(TOOL, ARGUMENTS, dispatch)
    if not isinstance(retry, Stop) or retry.code != "UNCERTAIN":
        raise RuntimeError("Unresolved same-key repeat was not refused")
    require(retry.reference == timeout.reference, "Repeat changed local step")

    rows = read_receiver(receiver)
    step = runtime.session.runs.get_step(timeout.reference)
    events = [
        event.type
        for event in runtime.session.events.iter_events(step.run_id)
        if event.step_id == step.step_id
    ]
    require(dispatches == 1 and len(rows) == 1, "Guarded repeat changed effects")
    require(step.status == "uncertain" and step.attempt == 1, "Unexpected local step")
    require(events.count("step.intent") == 1, "Unexpected intent count")
    require(events.count("step.uncertain") == 1, "Unexpected uncertainty count")
    require("step.result" not in events and "step.failed" not in events, "Invented outcome")
    require(runtime.session.events.verify_chain(step.run_id).ok, "Invalid ledger chain")

    # This example observes evidence but deliberately never resolves the step.
    verdict = classify_evidence(
        rows, complete=True, authoritative=True, operation_id=OPERATION, subject=SUBJECT
    )
    require(verdict == "VERIFIED_SINGLE", "Expected complete synthetic receiver coverage")
    require(
        runtime.session.runs.get_step(step.step_id).status == "uncertain", "Review changed step"
    )
    return rows, {
        "dispatches": dispatches,
        "status": step.status,
        "attempt": step.attempt,
        "intent_count": events.count("step.intent"),
        "uncertainty_count": events.count("step.uncertain"),
        "result_count": events.count("step.result"),
        "chain_valid": True,
    }


def run_fixture(directory: Path) -> dict[str, object]:
    """Execute both paths and an explicit evidence completeness matrix."""
    blind_db = directory / "blind.sqlite"
    guarded_db = directory / "guarded.sqlite"
    initialize_receiver(blind_db)
    initialize_receiver(guarded_db)
    blind = blind_retry(blind_db)
    guarded, ledger = asyncio.run(guarded_retry(guarded_db, directory / "agent.sqlite"))
    require(len(blind) == 2 and len(guarded) == 1, "Unexpected independent receiver counts")

    def verdict(
        rows: Sequence[ReceiverRow] | None, complete: bool, authoritative: bool = True
    ) -> EvidenceVerdict:
        return classify_evidence(
            rows,
            complete=complete,
            authoritative=authoritative,
            operation_id=OPERATION,
            subject=SUBJECT,
        )

    matrix = {
        "blind_missing": verdict(None, False),
        "blind_partial": verdict(blind[:1], False),
        "blind_partial_duplicate": verdict(blind, False),
        "blind_complete": verdict(blind, True),
        "untrusted_observations": verdict(blind, True, False),
        "guarded_missing": verdict(None, False),
        "guarded_partial": verdict(guarded, False),
        "guarded_complete": verdict(guarded, True),
        # Deliberate incompatible evidence controls, not actual receiver mutations.
        "conflicting_subject": classify_evidence(
            guarded,
            complete=True,
            authoritative=True,
            operation_id=OPERATION,
            subject="Different synthetic subject",
        ),
        "repeated_receipt": verdict(guarded + guarded, True),
        "empty_readback": verdict((), True),
    }
    require(
        matrix
        == {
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
        "Evidence coverage matrix violated",
    )

    def page(
        rows: tuple[ReceiverRow, ...],
        cursor: str | None = None,
        next_cursor: str | None = None,
        *,
        snapshot: str = "synthetic-snapshot-1",
        authoritative: bool = True,
        settled: bool = True,
    ) -> ReceiverPage:
        return ReceiverPage(
            snapshot, cursor, next_cursor, OPERATION, SUBJECT, rows, authoritative, settled
        )

    def paginated(*pages: ReceiverPage) -> EvidenceVerdict:
        return classify_paginated_evidence(pages, operation_id=OPERATION, subject=SUBJECT)

    pagination_matrix = {
        "guarded_complete": paginated(page(guarded, next_cursor="p2"), page((), "p2")),
        "guarded_missing_continuation": paginated(page(guarded, next_cursor="p2")),
        "guarded_unsettled": paginated(page(guarded, settled=False)),
        "guarded_mixed_snapshots": paginated(
            page(guarded, next_cursor="p2"), page((), "p2", snapshot="synthetic-snapshot-2")
        ),
        "guarded_cursor_gap": paginated(page(guarded, next_cursor="p2"), page((), "p3")),
        "guarded_cycle": paginated(page(guarded, next_cursor="p2"), page((), "p2", "p2")),
        "guarded_untrusted_page": paginated(
            page(guarded, next_cursor="p2"), page((), "p2", authoritative=False)
        ),
        "guarded_repeated_receipt": paginated(page(guarded, next_cursor="p2"), page(guarded, "p2")),
        "blind_complete_duplicate": paginated(
            page(blind[:1], next_cursor="p2"), page(blind[1:], "p2")
        ),
        "blind_partial_duplicate": paginated(
            page(blind[:1], next_cursor="p2"), page(blind[1:], "p2", "p3")
        ),
        "empty_complete": paginated(page(())),
    }
    require(
        pagination_matrix
        == {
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
        "Paginated evidence matrix violated",
    )
    require(read_receiver(blind_db) == blind, "Evidence classification changed blind receiver")
    require(
        read_receiver(guarded_db) == guarded, "Evidence classification changed guarded receiver"
    )
    return {
        "receiver_counts": {"blind": len(blind), "guarded": len(guarded)},
        "receipt_ids": {
            "blind": [row.receipt for row in blind],
            "guarded": [row.receipt for row in guarded],
        },
        "guarded_ledger": ledger,
        "evidence_matrix": matrix,
        "pagination_matrix": pagination_matrix,
    }


def main() -> None:
    """Run in a disposable child so SQLite handles close before parent cleanup."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture-controller", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.fixture_controller is not None:
        print(json.dumps(run_fixture(args.fixture_controller), indent=2))
        return
    with TemporaryDirectory(prefix="brapai evidence café ") as temporary:
        subprocess.run(  # noqa: S603
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "--fixture-controller",
                str(Path(temporary).resolve()),
            ],
            check=True,
        )


if __name__ == "__main__":
    main()
