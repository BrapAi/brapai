"""Tamper-resistant, single-use approvals."""

import hashlib
import hmac
import json
import os
import secrets
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from brapai.events import _append_event
from brapai.redact import redact
from brapai.store import DatabasePath, Durability, Store


def _now() -> datetime:
    """Return timezone-aware UTC time."""
    return datetime.now(timezone.utc)


def _timestamp(value: datetime) -> str:
    """Serialize a timestamp as UTC ISO-8601."""
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def canonical_action_hash(tool: str, arguments: dict[str, object]) -> str:
    """Preserve case, JSON types and complete argument values for approval binding."""
    canonical = json.dumps(
        {"tool": tool, "arguments": arguments},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class Approval:
    """A persisted approval request or decision."""

    approval_id: str
    run_id: str
    step_id: str | None
    action_hash: str
    status: str
    reason: str
    expires_at: str


class ApprovalPending(Exception):
    """A guarded action is waiting for an approval decision."""

    def __init__(self, approval_id: str) -> None:
        """Create an approval-pending exception."""
        super().__init__(f"Approval pending: {approval_id}")
        self.approval_id = approval_id


class ApprovalDenied(ValueError):
    """A guarded action was denied."""


class ApprovalManager:
    """Request, verify, expire, approve, deny, and consume approvals."""

    def __init__(
        self,
        database: DatabasePath,
        ttl_seconds: int = 3600,
        durability: Durability = "strict",
        checkpoint_interval: int = 500,
    ) -> None:
        """Create an approval manager for a database."""
        self._store = Store(database, durability, checkpoint_interval)
        self.ttl_seconds = ttl_seconds
        self.database = str(database)

    def _key(self) -> bytes:
        """Load or create a local HMAC key with restricted permissions."""
        base = Path(self.database).resolve().parent / ".brapai"
        base.mkdir(parents=True, exist_ok=True)
        key_file = base / "approval.key"
        if not key_file.exists():
            # Publish a complete key once, including during concurrent cold starts.
            with tempfile.NamedTemporaryFile(dir=base, delete=False) as stage:
                stage.write(secrets.token_bytes(32))
            try:
                os.link(stage.name, key_file)
            except FileExistsError:
                pass
            finally:
                os.unlink(stage.name)
        key = key_file.read_bytes()
        if len(key) != 32:
            raise ValueError("Invalid approval signing key")
        return key

    def request(
        self,
        run_id: str,
        tool: str,
        arguments: dict[str, object],
        reason: str = "approval required",
        step_id: str | None = None,
    ) -> Approval:
        """Create a pending approval for an exact action binding."""
        approval_id = str(uuid.uuid4())
        action_hash = canonical_action_hash(tool, arguments)
        requested = _now()
        expires = requested + timedelta(seconds=self.ttl_seconds)
        request_json = json.dumps(
            redact({"tool": tool, "arguments": arguments}),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            default=str,
        )
        signature = hmac.new(
            self._key(), f"{approval_id}:{action_hash}".encode(), hashlib.sha256
        ).hexdigest()
        with self._store.transaction(durable=True) as connection:
            connection.execute(
                """
                INSERT INTO approvals
                    (approval_id, run_id, step_id, action_hash, status, reason,
                     request_json, requested_at, expires_at, decided_at,
                     decided_by, signature)
                VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?, NULL, NULL, ?)
                """,
                (
                    approval_id,
                    run_id,
                    step_id,
                    action_hash,
                    reason,
                    request_json,
                    _timestamp(requested),
                    _timestamp(expires),
                    signature,
                ),
            )
            _append_event(
                connection,
                run_id,
                "approval.requested",
                {"approval_id": approval_id, "action_hash": action_hash},
                step_id,
            )
        return Approval(
            approval_id,
            run_id,
            step_id,
            action_hash,
            "pending",
            reason,
            _timestamp(expires),
        )

    def approve(self, approval_id: str, decided_by: str = "local") -> Approval:
        """Approve a pending, unexpired approval."""
        return self._decide(approval_id, "approved", decided_by)

    def deny(self, approval_id: str, reason: str = "denied", decided_by: str = "local") -> Approval:
        """Deny a pending approval."""
        return self._decide(approval_id, "denied", decided_by, reason)

    def _decide(
        self,
        approval_id: str,
        status: str,
        decided_by: str,
        reason: str | None = None,
    ) -> Approval:
        result = self._record_decision(approval_id, status, decided_by, reason)
        if result is None:
            # Raise after committing the expiry event.
            raise ApprovalDenied("Approval expired")
        return result

    def _record_decision(
        self, approval_id: str, status: str, decided_by: str, reason: str | None
    ) -> Approval | None:
        """Apply an approval decision atomically."""
        with self._store.transaction(durable=True) as connection:
            row = connection.execute(
                "SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)
            ).fetchone()
            if row is None:
                raise ValueError(f"Unknown approval {approval_id}")
            if str(row["status"]) != "pending":
                raise ValueError(f"Approval is already {row['status']}")
            expires = datetime.fromisoformat(str(row["expires_at"]).replace("Z", "+00:00"))
            if expires <= _now():
                connection.execute(
                    "UPDATE approvals SET status = 'expired', decided_at = ? WHERE approval_id = ?",
                    (_timestamp(_now()), approval_id),
                )
                _append_event(
                    connection,
                    str(row["run_id"]),
                    "approval.expired",
                    {"approval_id": approval_id},
                    None if row["step_id"] is None else str(row["step_id"]),
                )
                return None
            signature = str(row["signature"])
            expected = hmac.new(
                self._key(),
                f"{approval_id}:{row['action_hash']}".encode(),
                hashlib.sha256,
            ).hexdigest()
            if not hmac.compare_digest(signature, expected):
                raise ValueError("Approval signature verification failed")
            decided = _now()
            row_reason = str(row["reason"]) if reason is None else reason
            connection.execute(
                "UPDATE approvals SET status = ?, reason = ?, decided_at = ?, decided_by = ? "
                "WHERE approval_id = ?",
                (status, row_reason, _timestamp(decided), decided_by, approval_id),
            )
            event_type = "approval.approved" if status == "approved" else "approval.denied"
            _append_event(
                connection,
                str(row["run_id"]),
                event_type,
                {"approval_id": approval_id, "decided_by": decided_by},
                None if row["step_id"] is None else str(row["step_id"]),
            )
            return Approval(
                approval_id,
                str(row["run_id"]),
                None if row["step_id"] is None else str(row["step_id"]),
                str(row["action_hash"]),
                status,
                row_reason,
                str(row["expires_at"]),
            )

    def consume(
        self,
        approval_id: str,
        tool: str,
        arguments: dict[str, object],
    ) -> bool:
        """Consume an approval only for its exact, unexpired action hash."""
        return self.review_status(approval_id, tool, arguments) == "accepted"

    def review_status(
        self,
        approval_id: str,
        tool: str,
        arguments: dict[str, object],
        run_id: str | None = None,
    ) -> str:
        """Atomically check the binding, expire or consume one live request."""
        action_hash = canonical_action_hash(tool, arguments)
        with self._store.transaction(durable=True) as connection:
            row = connection.execute(
                "SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)
            ).fetchone()
            if row is None or (run_id is not None and row["run_id"] != run_id):
                return "invalid"
            if row["action_hash"] != action_hash:
                return "invalid"
            expected = hmac.new(
                self._key(), f"{approval_id}:{action_hash}".encode(), hashlib.sha256
            ).hexdigest()
            if not hmac.compare_digest(str(row["signature"]), expected):
                return "invalid"
            if row["status"] not in ("pending", "approved"):
                return str(row["status"])
            expires = datetime.fromisoformat(str(row["expires_at"]).replace("Z", "+00:00"))
            if expires <= _now():
                connection.execute(
                    "UPDATE approvals SET status = 'expired', decided_at = ? WHERE approval_id = ?",
                    (_timestamp(_now()), approval_id),
                )
                _append_event(
                    connection,
                    str(row["run_id"]),
                    "approval.expired",
                    {"approval_id": approval_id},
                    None if row["step_id"] is None else str(row["step_id"]),
                )
                return "expired"
            if row["status"] == "pending":
                return "pending"
            connection.execute(
                "UPDATE approvals SET status = 'consumed', decided_at = ? WHERE approval_id = ?",
                (_timestamp(_now()), approval_id),
            )
            _append_event(
                connection,
                str(row["run_id"]),
                "approval.consumed",
                {"approval_id": approval_id},
                None if row["step_id"] is None else str(row["step_id"]),
            )
            return "accepted"

    def inspect(self, approval_id: str) -> dict[str, object]:
        """Read a specific stored redacted request for local operator review."""
        connection = self._store.connect()
        try:
            row = connection.execute(
                "SELECT request_json, run_id, reason, status, expires_at FROM approvals "
                "WHERE approval_id = ?",
                (approval_id,),
            ).fetchone()
            if row is None:
                raise ValueError("Unknown approval")
            return {
                "approval_id": approval_id,
                "run_id": row["run_id"],
                "request": json.loads(row["request_json"]),
                "reason": row["reason"],
                "status": _display_status(row["status"], row["expires_at"]),
                "expires_at": row["expires_at"],
            }
        finally:
            self._store.release(connection)

    def list(self, run_id: str | None = None) -> list[Approval]:
        """List approvals, optionally filtered to one run."""
        connection = self._store.connect()
        try:
            if run_id is None:
                rows = connection.execute(
                    "SELECT * FROM approvals ORDER BY requested_at"
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM approvals WHERE run_id = ? ORDER BY requested_at",
                    (run_id,),
                ).fetchall()
            return [
                Approval(
                    str(row["approval_id"]),
                    str(row["run_id"]),
                    None if row["step_id"] is None else str(row["step_id"]),
                    str(row["action_hash"]),
                    _display_status(row["status"], row["expires_at"]),
                    str(row["reason"]),
                    str(row["expires_at"]),
                )
                for row in rows
            ]
        finally:
            self._store.release(connection)


def _display_status(status: str, expires_at: str) -> str:
    if (
        status in ("pending", "approved")
        and datetime.fromisoformat(expires_at.replace("Z", "+00:00")) <= _now()
    ):
        return "expired"
    return status


def hold(action_id: str, reason: str) -> None:
    """Hold an approval by identifier where no database is available."""
    del action_id, reason


def approve(action_id: str, reviewer: str) -> None:
    """Compatibility approval function."""
    del action_id, reviewer


def deny(action_id: str, reason: str) -> None:
    """Compatibility denial function."""
    del action_id, reason
