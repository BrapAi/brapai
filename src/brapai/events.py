"""Crash-safe, hash-chained append-only event log."""

import hashlib
import json
import sqlite3
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone

from brapai.redact import redact
from brapai.store import DatabasePath, Durability, Store, _CachedConnection

_ZERO_HASH = "0" * 64
_DURABILITY_CRITICAL = {
    "step.intent",
    "step.reviewed",
    "approval.requested",
    "approval.approved",
    "approval.denied",
    "approval.consumed",
    "guard.blocked",
    "guard.held",
    "checkpoint.saved",
}
EventInput = tuple[str, object] | tuple[str, object, str | None]


@dataclass(frozen=True, slots=True)
class Event:
    """A persisted event in a run's ordered log."""

    event_id: int
    run_id: str
    seq: int
    ts: str
    type: str
    step_id: str | None
    payload: object
    prev_hash: str
    hash: str


@dataclass(frozen=True, slots=True)
class VerifyResult:
    """The result of checking a run's event sequence and hash chain."""

    ok: bool
    first_bad_seq: int | None


def _canonical_json(value: object) -> str:
    """Serialize JSON data in the stable representation used for hashes."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _event_hash(
    prev_hash: str,
    run_id: str,
    seq: int,
    ts: str,
    event_type: str,
    step_id: str | None,
    payload: object,
) -> str:
    """Calculate an event hash from its prior hash and canonical contents."""
    content = _canonical_json(
        {
            "run_id": run_id,
            "seq": seq,
            "ts": ts,
            "type": event_type,
            "step_id": step_id,
            "payload": payload,
        }
    )
    return hashlib.sha256((prev_hash + content).encode("utf-8")).hexdigest()


def _append_event(
    connection: sqlite3.Connection,
    run_id: str,
    event_type: str,
    payload: object,
    step_id: str | None = None,
) -> Event:
    """Append one event inside the caller's active transaction."""
    payload = redact(payload)
    head = connection.event_heads.get(run_id) if isinstance(connection, _CachedConnection) else None
    if head is None:
        row = connection.execute(
            "SELECT seq, hash FROM events WHERE run_id = ? ORDER BY seq DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        seq = 1 if row is None else int(row["seq"]) + 1
        prev_hash = _ZERO_HASH if row is None else str(row["hash"])
    else:
        seq, previous_digest = head
        seq += 1
        prev_hash = previous_digest
    ts = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    payload_json = _canonical_json(payload)
    event_digest = _event_hash(prev_hash, run_id, seq, ts, event_type, step_id, payload)
    cursor = connection.execute(
        """
        INSERT INTO events
            (run_id, seq, ts, type, step_id, payload_json, prev_hash, hash)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (run_id, seq, ts, event_type, step_id, payload_json, prev_hash, event_digest),
    )
    event_id = cursor.lastrowid
    if event_id is None:
        raise RuntimeError("SQLite did not return an event identifier")
    if isinstance(connection, _CachedConnection):
        connection.event_heads[run_id] = (seq, event_digest)
        checkpoint_interval = connection.checkpoint_interval
        if seq % checkpoint_interval == 0:
            connection.execute(
                """
                INSERT OR REPLACE INTO checkpoint_anchors
                    (run_id, event_seq, event_hash, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (run_id, seq, event_digest, ts),
            )
    return Event(
        event_id=event_id,
        run_id=run_id,
        seq=seq,
        ts=ts,
        type=event_type,
        step_id=step_id,
        payload=payload,
        prev_hash=prev_hash,
        hash=event_digest,
    )


def _event_from_row(row: sqlite3.Row) -> Event:
    """Decode a stored event row."""
    return Event(
        event_id=int(row["event_id"]),
        run_id=str(row["run_id"]),
        seq=int(row["seq"]),
        ts=str(row["ts"]),
        type=str(row["type"]),
        step_id=None if row["step_id"] is None else str(row["step_id"]),
        payload=json.loads(str(row["payload_json"])),
        prev_hash=str(row["prev_hash"]),
        hash=str(row["hash"]),
    )


def _verify_connection(
    connection: sqlite3.Connection,
    run_id: str,
    start_seq: int = 1,
    previous_hash: str = _ZERO_HASH,
) -> VerifyResult:
    """Validate event ordering and hashes from a trusted sequence/hash anchor."""
    rows = connection.execute(
        "SELECT * FROM events WHERE run_id = ? AND seq >= ? ORDER BY seq",
        (run_id, start_seq),
    )
    expected_seq = start_seq
    for row in rows:
        seq = int(row["seq"])
        if seq != expected_seq:
            return VerifyResult(ok=False, first_bad_seq=expected_seq)
        try:
            payload = json.loads(str(row["payload_json"]))
            expected_hash = _event_hash(
                previous_hash,
                str(row["run_id"]),
                seq,
                str(row["ts"]),
                str(row["type"]),
                None if row["step_id"] is None else str(row["step_id"]),
                payload,
            )
        except (TypeError, ValueError, json.JSONDecodeError):
            return VerifyResult(ok=False, first_bad_seq=seq)
        if str(row["prev_hash"]) != previous_hash or str(row["hash"]) != expected_hash:
            return VerifyResult(ok=False, first_bad_seq=seq)
        previous_hash = expected_hash
        expected_seq += 1
    return VerifyResult(ok=True, first_bad_seq=None)


class EventLog:
    """Read and append hash-chained events for runs in a SQLite database."""

    def __init__(
        self,
        database: DatabasePath,
        durability: Durability = "strict",
        checkpoint_interval: int = 500,
    ) -> None:
        """Create an event log for the specified SQLite database file."""
        self._store = Store(database, durability, checkpoint_interval)

    def append(
        self,
        run_id: str,
        type: str,
        payload: object,
        step_id: str | None = None,
    ) -> Event:
        """Append an event atomically and return its persisted representation."""
        with self._store.transaction(durable=type in _DURABILITY_CRITICAL) as connection:
            return _append_event(connection, run_id, type, payload, step_id)

    def append_many(self, run_id: str, events: Iterable[EventInput]) -> list[Event]:
        """Append non-critical events atomically, hashing each against its predecessor."""
        normalized: list[tuple[str, object, str | None]] = []
        for item in events:
            if not isinstance(item, tuple) or len(item) not in (2, 3):
                raise ValueError("Each event must be a (type, payload[, step_id]) tuple")
            event_type = item[0]
            if not isinstance(event_type, str):
                raise ValueError("Event type must be a string")
            if event_type in _DURABILITY_CRITICAL:
                raise ValueError(f"{event_type!r} is durability-critical and cannot be batched")
            step_id = None if len(item) == 2 else item[2]
            if step_id is not None and not isinstance(step_id, str):
                raise ValueError("Event step_id must be a string or None")
            normalized.append((event_type, item[1], step_id))
        if not normalized:
            return []
        with self._store.transaction() as connection:
            return [
                _append_event(connection, run_id, event_type, payload, step_id)
                for event_type, payload, step_id in normalized
            ]

    def iter_events(self, run_id: str, after_seq: int = 0) -> Iterator[Event]:
        """Yield run events after the supplied sequence number, in order."""
        connection = self._store.connect()
        try:
            rows = connection.execute(
                "SELECT * FROM events WHERE run_id = ? AND seq > ? ORDER BY seq",
                (run_id, after_seq),
            )
            for row in rows:
                yield _event_from_row(row)
        finally:
            self._store.release(connection)

    def verify_chain(self, run_id: str) -> VerifyResult:
        """Verify sequence continuity and the complete event hash chain."""
        connection = self._store.connect()
        try:
            return _verify_connection(connection, run_id)
        finally:
            self._store.release(connection)
