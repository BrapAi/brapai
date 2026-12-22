"""Durable checkpoint storage and conservative run resumption."""

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from brapai.events import _append_event, _canonical_json, _verify_connection
from brapai.redact import redact
from brapai.runs import ResumePlan, _step_from_row
from brapai.store import DatabasePath, Durability, Store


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

    def __init__(
        self,
        database: DatabasePath,
        durability: Durability = "strict",
        checkpoint_interval: int = 500,
    ) -> None:
        """Create a checkpoint manager for the specified SQLite database file."""
        self._store = Store(database, durability, checkpoint_interval)

    @classmethod
    def _from_store(cls, store: Store) -> "CheckpointManager":
        """Create a checkpoint manager sharing an existing store."""
        manager = cls.__new__(cls)
        manager._store = store
        return manager

    def save_checkpoint(self, run_id: str, state: object) -> Checkpoint:
        """Persist state and its checkpoint event in one transaction."""
        checkpoint_id = str(uuid.uuid4())
        created_at = (
            datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
        )
        state_json = _canonical_json(redact(state))
        with self._store.transaction(durable=True) as connection:
            event = _append_event(
                connection, run_id, "checkpoint.saved", {"checkpoint_id": checkpoint_id}
            )
            connection.execute(
                """
                INSERT INTO checkpoints
                    (checkpoint_id, run_id, event_seq, state_json, created_at, event_hash)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (checkpoint_id, run_id, event.seq, state_json, created_at, event.hash),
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
            self._store.release(connection)

    def resume(self, run_id: str) -> ResumePlan:
        """Restore the latest state and classify resumable steps conservatively."""
        return self._resume(run_id, full_replay=False)

    def _resume(self, run_id: str, *, full_replay: bool) -> ResumePlan:
        """Build a resume plan, optionally verifying the full event history."""
        with self._store.transaction(durable=True) as connection:
            run = connection.execute("SELECT 1 FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if run is None:
                raise ValueError(f"Unknown run {run_id!r}")
            manual_rows = connection.execute(
                "SELECT * FROM checkpoints WHERE run_id = ? ORDER BY event_seq DESC",
                (run_id,),
            ).fetchall()
            manual_checkpoint: sqlite3.Row | None = None
            anchors: list[tuple[int, str]] = []
            checkpoint_requires_full_replay = full_replay
            for row in manual_rows:
                event_row = connection.execute(
                    "SELECT type, payload_json, hash FROM events WHERE run_id = ? AND seq = ?",
                    (run_id, int(row["event_seq"])),
                ).fetchone()
                if event_row is None or str(event_row["type"]) != "checkpoint.saved":
                    continue
                try:
                    event_payload = json.loads(str(event_row["payload_json"]))
                except json.JSONDecodeError:
                    continue
                if not isinstance(event_payload, dict) or event_payload.get("checkpoint_id") != str(
                    row["checkpoint_id"]
                ):
                    continue
                stored_hash = row["event_hash"]
                actual_hash = str(event_row["hash"])
                if manual_checkpoint is None:
                    manual_checkpoint = row
                if stored_hash is None or str(stored_hash) == actual_hash:
                    anchors.append((int(row["event_seq"]), actual_hash))
                else:
                    checkpoint_requires_full_replay = True

            if not checkpoint_requires_full_replay:
                if manual_checkpoint is not None:
                    manual_seq = int(manual_checkpoint["event_seq"])
                    anchors = [anchor for anchor in anchors if anchor[0] == manual_seq]
                else:
                    automatic_rows = connection.execute(
                        """
                        SELECT event_seq, event_hash FROM checkpoint_anchors
                        WHERE run_id = ? ORDER BY event_seq DESC
                        """,
                        (run_id,),
                    ).fetchall()
                    anchors = [
                        (int(row["event_seq"]), str(row["event_hash"])) for row in automatic_rows
                    ]

            verification = None
            if not checkpoint_requires_full_replay:
                for anchor_seq, anchor_hash in anchors:
                    anchor_event = connection.execute(
                        "SELECT hash FROM events WHERE run_id = ? AND seq = ?",
                        (run_id, anchor_seq),
                    ).fetchone()
                    if anchor_event is None or str(anchor_event["hash"]) != anchor_hash:
                        continue
                    tail_verification = _verify_connection(
                        connection,
                        run_id,
                        start_seq=anchor_seq + 1,
                        previous_hash=anchor_hash,
                    )
                    if tail_verification.ok:
                        verification = tail_verification
                        break
            if verification is None:
                verification = _verify_connection(connection, run_id)
            if not verification.ok:
                raise ValueError(
                    f"Run {run_id!r} has an invalid event chain at "
                    f"sequence {verification.first_bad_seq}"
                )
            completed_row = connection.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM events "
                "WHERE run_id = ? AND type = 'step.result'",
                (run_id,),
            ).fetchone()
            last_completed_seq = int(completed_row[0])
            previous_resume_rows = connection.execute(
                "SELECT payload_json FROM events "
                "WHERE run_id = ? AND type = 'run.resumed' ORDER BY seq",
                (run_id,),
            ).fetchall()
            resume_count = len(previous_resume_rows) + 1
            previous_crash_count = (
                0
                if not previous_resume_rows
                else int(
                    json.loads(str(previous_resume_rows[-1]["payload_json"])).get("crash_count", 0)
                )
            )
            uncertain_rows = connection.execute(
                "SELECT * FROM steps WHERE run_id = ? "
                "AND status IN ('running', 'uncertain') ORDER BY rowid",
                (run_id,),
            ).fetchall()
            now = (
                datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
            )
            uncertain_details: list[dict[str, object]] = []
            retry_ids: set[str] = set()
            review_ids: set[str] = set()
            for row in uncertain_rows:
                step_id = str(row["step_id"])
                attempt = int(row["attempt"])
                was_running = str(row["status"]) == "running"
                idempotent = bool(row["idempotent"])
                has_key = row["idempotency_key"] is not None
                expires_at = row["dedup_expires_at"]
                expired = expires_at is not None and str(expires_at) <= now
                retry_safe = idempotent and has_key and not expired
                if was_running:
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
                uncertain_details.append(
                    {
                        "step_id": step_id,
                        "name": str(row["name"]),
                        "disposition": "auto-retried" if retry_safe else "sent_to_review",
                        "idempotent": idempotent,
                        "has_idempotency_key": has_key,
                        "idempotency_key": (
                            None if row["idempotency_key"] is None else str(row["idempotency_key"])
                        ),
                    }
                )
                if retry_safe:
                    retry_ids.add(step_id)
                else:
                    review_ids.add(step_id)

            crash_count = previous_crash_count + int(
                any(str(row["status"]) == "running" for row in uncertain_rows)
            )
            _append_event(
                connection,
                run_id,
                "run.resumed",
                {
                    "resume_count": resume_count,
                    "last_completed_seq": last_completed_seq,
                    "crash_count": crash_count,
                    "uncertain_steps": uncertain_details,
                },
            )
            for row in uncertain_rows:
                step_id = str(row["step_id"])
                if step_id not in retry_ids:
                    continue
                next_attempt = int(row["attempt"]) + 1
                _append_event(
                    connection,
                    run_id,
                    "step.intent",
                    {"attempt": next_attempt, "resume_count": resume_count},
                    step_id,
                )
                connection.execute(
                    "UPDATE steps SET status = 'running', attempt = ?, updated_at = ? "
                    "WHERE step_id = ?",
                    (
                        next_attempt,
                        datetime.now(timezone.utc)
                        .isoformat(timespec="microseconds")
                        .replace("+00:00", "Z"),
                        step_id,
                    ),
                )

            steps = connection.execute(
                "SELECT * FROM steps WHERE run_id = ? ORDER BY rowid", (run_id,)
            ).fetchall()
            done_steps = tuple(_step_from_row(row) for row in steps if str(row["status"]) == "done")
            uncertain_steps = tuple(
                _step_from_row(row) for row in steps if str(row["status"]) == "uncertain"
            )
            retry_safe_steps = tuple(
                _step_from_row(row) for row in steps if str(row["step_id"]) in retry_ids
            )
            needs_review_steps = tuple(
                step for step in uncertain_steps if step.step_id in review_ids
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
                None
                if manual_checkpoint is None
                else json.loads(str(manual_checkpoint["state_json"]))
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
