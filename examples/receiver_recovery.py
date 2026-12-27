"""A local synthetic write committed before its receipt was recorded.

No network, keys, or MCP dependencies. Run this example as a script; it
creates and removes its own temporary databases, and kills just its own worker.
"""

from __future__ import annotations

import argparse
import signal
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from brapai.events import EventLog
from brapai.guard.policy import Policy
from brapai.runs import RunManager
from brapai.sdk import Session

OPERATION = "synthetic-ticket-1"
RECEIPT = "synthetic-receipt-1"
Boundary = Literal[
    "before-intent", "intent-before-dispatch", "dispatch-before-commit", "commit-before-receipt"
]
BOUNDARIES: tuple[Boundary, ...] = (
    "before-intent",
    "intent-before-dispatch",
    "dispatch-before-commit",
    "commit-before-receipt",
)


def receiver_rows(receiver: Path) -> list[tuple[str, str]]:
    """Read effects independently from the agent database."""
    with closing(sqlite3.connect(receiver.as_uri() + "?mode=ro", uri=True)) as conn:
        return list(conn.execute("SELECT operation_id, receipt FROM tickets ORDER BY rowid"))


def write_ticket(receiver: Path) -> str:
    """Commit one synthetic effect; this receiver does not deduplicate."""
    with closing(sqlite3.connect(receiver)) as conn:
        conn.execute(
            "INSERT INTO tickets(operation_id, receipt) VALUES (?, ?)", (OPERATION, RECEIPT)
        )
        conn.commit()
    return RECEIPT


def session_for(directory: Path, run_id: str) -> Session:
    """Create an example-only policy for the local synthetic tool."""
    return Session(
        "Synthetic ticket",
        directory / "agent.sqlite",
        Policy(strict_mode=False, capability_map={}, approval_required_tools=[]),
        run_id=run_id,
    )


def bind_ticket(session: Session, step_id: str) -> Callable[[Callable[[], str]], Callable[[], str]]:
    """Bind the zero-argument synthetic receiver call to its persisted step."""
    return session.guard("create_issue", step_id=step_id)


def pause_at_boundary(directory: Path) -> None:
    """Signal a controlled fixture pause; the controller stops this child."""
    (directory / "barrier").touch()
    # Bounded wait limits damage if the example controller exits unexpectedly.
    time.sleep(30)
    raise RuntimeError("Controller did not stop its synthetic worker")


def worker(directory: Path, run_id: str, step_id: str, boundary: Boundary) -> None:
    """Stop before intent, before dispatch, before commit, or before receipt."""
    if boundary == "before-intent":
        pause_at_boundary(directory)
    if boundary == "intent-before-dispatch":
        RunManager(directory / "agent.sqlite").begin_step(step_id)
        pause_at_boundary(directory)

    session = session_for(directory, run_id)

    @bind_ticket(session, step_id)
    def create_issue() -> str:
        if boundary == "dispatch-before-commit":
            pause_at_boundary(directory)
        write_ticket(directory / "receiver.sqlite")
        pause_at_boundary(directory)
        raise RuntimeError("Unreachable fixture receipt")

    create_issue()


def require(condition: bool, message: str) -> None:
    """Stop if fixture evidence does not match the expected boundary."""
    if not condition:
        raise RuntimeError(message)


def run_fixture(
    directory: Path, *, record_verified_completion: bool, boundary: Boundary, matrix_row: bool
) -> None:
    """Run in a disposable process so SQLite handles close before cleanup."""
    require(directory.is_dir() and not any(directory.iterdir()), "Expected empty fixture directory")
    receiver = directory / "receiver.sqlite"
    with closing(sqlite3.connect(receiver)) as conn:
        conn.execute("CREATE TABLE tickets(operation_id TEXT NOT NULL, receipt TEXT NOT NULL)")
        conn.commit()

    database = directory / "agent.sqlite"
    manager = RunManager(database)
    run_id = manager.start_run("Synthetic ticket", meta={"operation_id": OPERATION})
    step_id = manager.add_step(run_id, "create_issue", idempotent=False)
    events = EventLog(database)
    # The application records its operation identity before dispatch. This
    # is a custom fixture event, not a claim of provider idempotency support.
    events.append(run_id, "fixture.operation", {"operation_id": OPERATION}, step_id)
    require(
        any(
            event.type == "fixture.operation" and event.payload == {"operation_id": OPERATION}
            for event in events.iter_events(run_id)
        ),
        "Operation ID not persisted",
    )
    has_intent = boundary != "before-intent"
    expected_effects = [(OPERATION, RECEIPT)] if boundary == "commit-before-receipt" else []
    initial_status = "running" if has_intent else "pending"
    argv = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--fixture-worker",
        str(directory),
        run_id,
        step_id,
        boundary,
    ]
    # Fixed executable/argument list, no shell; only this example's child is stopped.
    with subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:  # noqa: S603
        try:
            deadline = time.monotonic() + 20
            while not (directory / "barrier").exists():
                if child.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("Synthetic worker did not reach its boundary barrier")
                time.sleep(0.01)
            require(child.poll() is None, "Synthetic worker exited before controller kill")
            require(receiver_rows(receiver) == expected_effects, "Unexpected receiver effects")
            require(manager.get_step(step_id).status == initial_status, "Unexpected initial status")
            before = list(events.iter_events(run_id))
            require(
                sum(e.type == "step.intent" for e in before) == int(has_intent),
                "Unexpected durable intent count",
            )
            require(not any(e.type == "step.result" for e in before), "Unexpected result")
            if not matrix_row:
                print("Before recovery: step=running, receiver effects=1, result recorded=no")
            require(child.poll() is None, "Synthetic worker exited before controller kill")
            child.kill()
            child.communicate(timeout=10)
            if sys.platform == "win32":
                require(child.returncode not in (None, 0), "Expected killed synthetic worker")
            else:
                require(child.returncode == -signal.SIGKILL, "Expected actual SIGKILL")
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate(timeout=10)

    # Only classify an interrupted attempt after the old worker has stopped.
    plan = manager.resume(run_id)
    if matrix_row:
        # A completed repeat of recovery is the public API check. The repository
        # chaos suite separately injects an interruption inside the transaction.
        expected_status = "uncertain" if has_intent else "pending"
        expected_steps = plan.needs_review_steps if has_intent else plan.ready_steps
        require(step_id in [step.step_id for step in expected_steps], "Unexpected resume plan")
        require(manager.get_step(step_id).status == expected_status, "Unexpected resumed status")
        require(receiver_rows(receiver) == expected_effects, "Resume changed receiver effects")
        resumed = list(events.iter_events(run_id))
        require(resumed[: len(before)] == before, "Resume changed prior ledger records")
        repeated = manager.resume(run_id)
        repeated_steps = repeated.needs_review_steps if has_intent else repeated.ready_steps
        require(step_id in [step.step_id for step in repeated_steps], "Repeat changed resume plan")
        require(manager.get_step(step_id).status == expected_status, "Repeat changed status")
        require(receiver_rows(receiver) == expected_effects, "Repeat changed receiver effects")
        final = list(events.iter_events(run_id))
        require(final[: len(resumed)] == resumed, "Repeat changed prior ledger records")
        retry_note = "pending, not dispatched"
        if has_intent:
            bound = bind_ticket(session_for(directory, run_id), step_id)

            @bound
            def matrix_retry() -> str:
                return write_ticket(receiver)

            try:
                matrix_retry()
            except ValueError as exc:
                require("uncertain" in str(exc).lower(), f"Unexpected retry rejection: {exc}")
            else:
                raise RuntimeError("An unresolved matrix retry unexpectedly ran")
            require(receiver_rows(receiver) == expected_effects, "Retry changed receiver effects")
            require(manager.get_step(step_id).status == "uncertain", "Retry changed status")
            after_retry = list(events.iter_events(run_id))
            require(after_retry[: len(final)] == final, "Retry changed prior ledger records")
            final = after_retry
            retry_note = "bound retry refused"

        intent = sum(e.type == "step.intent" for e in final)
        result = sum(e.type == "step.result" for e in final)
        uncertain = sum(e.type == "step.uncertain" for e in final)
        require(intent == int(has_intent), "Resume changed intent count")
        require(result == 0, "Resume invented a result")
        require(uncertain == int(has_intent), "Unexpected uncertainty count")
        require(events.verify_chain(run_id).ok, "Agent event chain verification failed")
        print(
            f"{boundary}: {initial_status}->{expected_status}; "
            f"receiver effects={len(expected_effects)}; "
            f"intent/result/uncertain={intent}/{result}/{uncertain}; "
            f"repeat resume preserved evidence; {retry_note}"
        )
        return

    require(
        step_id in [step.step_id for step in plan.needs_review_steps],
        "Expected a review-required step",
    )
    require(manager.get_step(step_id).status == "uncertain", "Expected uncertain step")
    session = session_for(directory, run_id)

    @bind_ticket(session, step_id)
    def retry() -> str:
        return write_ticket(receiver)

    try:
        retry()
    except ValueError as exc:
        require("uncertain" in str(exc).lower(), f"Unexpected retry rejection: {exc}")
    else:
        raise RuntimeError("An unresolved bound retry unexpectedly ran")
    require(receiver_rows(receiver) == [(OPERATION, RECEIPT)], "Retry changed the receiver")
    require(manager.get_step(step_id).status == "uncertain", "Retry changed step status")
    print("After recovery: step=uncertain, review required, receiver effects=1")
    print("Bound retry refused: receiver effects still 1")

    # This fixture owns the authoritative local receiver. A real operator
    # must obtain destination-specific evidence, not infer it from agent logs.
    if record_verified_completion:
        require(receiver_rows(receiver) == [(OPERATION, RECEIPT)], "Cannot verify this effect")
        manager.resolve_uncertain_step(
            step_id,
            completed=True,
            evidence=f"Independent synthetic receiver row: {OPERATION}, receipt {RECEIPT}",
            result=RECEIPT,
        )
        require(manager.get_step(step_id).status == "done", "Review did not record completion")
        require(receiver_rows(receiver) == [(OPERATION, RECEIPT)], "Review changed the receiver")
        print("Verified synthetic completion recorded: step=done, receiver effects=1")
    else:
        print("Unresolved outcome remains held; no automatic reconciliation")

    history = list(events.iter_events(run_id))
    uncertainty_count = sum(event.type == "step.uncertain" for event in history)
    require(uncertainty_count == 1, "Expected one historical uncertainty event")
    require(events.verify_chain(run_id).ok, "Agent event chain verification failed")
    print(f"Historical uncertainty events={uncertainty_count}; audit chain verified")


def run_example(
    *,
    record_verified_completion: bool = False,
    boundary: Boundary = "commit-before-receipt",
    matrix_row: bool = False,
) -> None:
    """Create and clean a disposable receiver demonstration directory."""
    # The controller and worker exit before this directory is removed. This
    # avoids keeping process-local SQLite handles open during Windows cleanup.
    with TemporaryDirectory(prefix="brapai receiver café ") as temporary:
        argv = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--fixture-controller",
            str(Path(temporary).resolve()),
            boundary,
        ]
        if matrix_row:
            argv.append("--matrix-row")
        if record_verified_completion:
            argv.append("--record-verified-completion")
        subprocess.run(argv, check=True)  # noqa: S603


def main() -> None:
    """Run the example or its private child process."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--record-verified-completion",
        action="store_true",
        help="explicitly record completion using the example's independent receiver row",
    )
    parser.add_argument(
        "--boundary-matrix",
        action="store_true",
        help="exercise four controlled failure windows and repeat completed recovery",
    )
    parser.add_argument("--fixture-worker", nargs=4, help=argparse.SUPPRESS)
    parser.add_argument("--fixture-controller", nargs=2, help=argparse.SUPPRESS)
    parser.add_argument("--matrix-row", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.fixture_worker is not None:
        directory, run_id, step_id, boundary = args.fixture_worker
        worker(Path(directory), run_id, step_id, boundary)
    elif args.fixture_controller is not None:
        directory, boundary = args.fixture_controller
        run_fixture(
            Path(directory),
            record_verified_completion=args.record_verified_completion,
            boundary=boundary,
            matrix_row=args.matrix_row,
        )
    elif args.boundary_matrix:
        if args.record_verified_completion:
            parser.error("Run the boundary matrix separately from explicit completion review")
        for boundary in BOUNDARIES:
            run_example(boundary=boundary, matrix_row=True)
        print("Matrix audit chains verified; no resolution inferred from missing receipts")
    else:
        run_example(record_verified_completion=args.record_verified_completion)


if __name__ == "__main__":
    main()
