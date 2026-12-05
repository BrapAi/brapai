"""Durable checkpoint storage and conservative run resumption."""

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from brapai.events import _append_event, _canonical_json, _verify_connection
from brapai.runs import ResumePlan, _step_from_row
from brapai.store import DatabasePath, Store


@dataclass(frozen=True, slots=True)
class Checkpoint:
    """A persisted state snapshot and the event sequence it follows."""

    checkpoint_id: str
    run_id: str
    event_seq: int
    state: object
    created_at: str


def _checkpoint_from_row(row: sqlite3.Row) -> Checkpoint:
    """Decode a stored checkpoint row."""
    return Checkpoint(
        checkpoint_id=str(row["checkpoint_id"]),
        run_id=str(row["run_id"]),
        event_seq=int(row["event_seq"]),
        state=json.loads(str(row["state_json"])),
        created_at=str(row["created_at"]),
    )


class CheckpointManager:
    """Save checkpoints and produce safe resume plans for a database."""

    def __init__(self, database: DatabasePath) -> None:
        """Create a checkpoint manager for the specified SQLite database file."""
        self._store = Store(database)

    def save_checkpoint(self, run_id: str, state: object) -> Checkpoint:
        """Persist state and its checkpoint event in one transaction."""
        checkpoint_id = str(uuid.uuid4())
        created_at = (
            datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
        )
        state_json = _canonical_json(state)
        with self._store.transaction() as connection:
            event = _append_event(
                connection, run_id, "checkpoint.saved", {"checkpoint_id": checkpoint_id}
            )
            connection.execute(
                """
                INSERT INTO checkpoints
                    (checkpoint_id, run_id, event_seq, state_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (checkpoint_id, run_id, event.seq, state_json, created_at),
            )
        return Checkpoint(
            checkpoint_id=checkpoint_id,
            run_id=run_id,
            event_seq=event.seq,
            state=state,
            created_at=created_at,
        )

    def latest_checkpoint(self, run_id: str) -> Checkpoint | None:
        """Return the newest checkpoint for a run, or ``None`` if absent."""
        connection = self._store.connect()
        try:
            row = connection.execute(
                """
                SELECT * FROM checkpoints
                WHERE run_id = ?
                ORDER BY event_seq DESC
                LIMIT 1
                """,
                (run_id,),
            ).fetchone()
            return None if row is None else _checkpoint_from_row(row)
        finally:
            connection.close()

    def resume(self, run_id: str) -> ResumePlan:
        """Restore the latest state and classify resumable steps conservatively."""
        with self._store.transaction() as connection:
            run = connection.execute("SELECT 1 FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if run is None:
                raise ValueError(f"Unknown run {run_id!r}")
            verification = _verify_connection(connection, run_id)
            if not verification.ok:
                raise ValueError(
                    f"Run {run_id!r} has an invalid event chain at "
                    f"sequence {verification.first_bad_seq}"
                )
            uncertain_rows = connection.execute(
                "SELECT * FROM steps WHERE run_id = ? AND status = 'running'",
                (run_id,),
            ).fetchall()
            for row in uncertain_rows:
                step_id = str(row["step_id"])
                attempt = int(row["attempt"])
                _append_event(
                    connection,
                    run_id,
                    "step.uncertain",
                    {"attempt": attempt},
                    step_id,
                )
                connection.execute(
                    "UPDATE steps SET status = 'uncertain', updated_at = ? WHERE step_id = ?",
                    (
                        datetime.now(timezone.utc)
                        .isoformat(timespec="microseconds")
                        .replace("+00:00", "Z"),
                        step_id,
                    ),
                )

            checkpoint_row = connection.execute(
                """
                SELECT * FROM checkpoints
                WHERE run_id = ?
                ORDER BY event_seq DESC
                LIMIT 1
                """,
                (run_id,),
            ).fetchone()
            steps = connection.execute(
                "SELECT * FROM steps WHERE run_id = ? ORDER BY rowid", (run_id,)
            ).fetchall()
            done_steps = tuple(_step_from_row(row) for row in steps if str(row["status"]) == "done")
            uncertain_steps = tuple(
                _step_from_row(row) for row in steps if str(row["status"]) == "uncertain"
            )
            retry_safe_steps = tuple(
                step
                for step in uncertain_steps
                if step.idempotent and step.idempotency_key is not None
            )
            needs_review_steps = tuple(
                step
                for step in uncertain_steps
                if not step.idempotent or step.idempotency_key is None
            )
            ready_rows = connection.execute(
                """
                SELECT steps.*
                FROM steps
                WHERE steps.run_id = ? AND steps.status = 'pending'
                  AND NOT EXISTS (
                      SELECT 1
                      FROM step_deps
                      JOIN steps AS dependency
                        ON dependency.step_id = step_deps.depends_on_step_id
                      WHERE step_deps.step_id = steps.step_id
                        AND dependency.status <> 'done'
                  )
                ORDER BY steps.rowid
                """,
                (run_id,),
            ).fetchall()
            state = (
                None if checkpoint_row is None else json.loads(str(checkpoint_row["state_json"]))
            )
            return ResumePlan(
                state=state,
                done_steps=done_steps,
                ready_steps=tuple(_step_from_row(row) for row in ready_rows),
                retry_safe_steps=retry_safe_steps,
                needs_review_steps=needs_review_steps,
            )


def save_checkpoint(run_id: str, state: object, *, database: DatabasePath) -> Checkpoint:
    """Save a checkpoint using the supplied SQLite database file."""
    return CheckpointManager(database).save_checkpoint(run_id, state)


def latest_checkpoint(run_id: str, *, database: DatabasePath) -> Checkpoint | None:
    """Return a run's latest checkpoint from the supplied database file."""
    return CheckpointManager(database).latest_checkpoint(run_id)


def resume(run_id: str, *, database: DatabasePath) -> ResumePlan:
    """Create a conservative resume plan from the supplied database file."""
    return CheckpointManager(database).resume(run_id)
