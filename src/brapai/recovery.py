"""Read-only inspection of local recovery evidence."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import cast
from uuid import UUID

from brapai.events import _verify_connection
from brapai.store import SCHEMA_VERSION

_NOTICE = (
    "Local ledger evidence only: a result event is not an independent receiver receipt. "
    "A valid hash chain does not prove external effects or authorize retry."
)
_GUIDANCE = {
    "pending": "No automatic action. Consult the workflow before dispatch.",
    "running": "Outcome may be unknown. Check the worker and independent receiver evidence.",
    "uncertain": "Independent receiver evidence and operator review are needed.",
    "done": "Local completion recorded. Independently verify the receiver if needed.",
    "failed": "Local failure recorded. Verify receiver effects before any retry.",
}
_COUNTS = {
    "step.intent": "intent_events",
    "step.result": "local_result_events",
    "step.failed": "failure_events",
    "step.uncertain": "uncertainty_events",
    "step.reviewed": "review_events",
}


class RecoveryInspectionError(ValueError):
    """A fixed-message failure to inspect recovery evidence."""


def _identifier(value: object) -> str:
    if not isinstance(value, str):
        raise RecoveryInspectionError("Invalid local run or step identifier")
    try:
        if str(UUID(value)) == value:
            return value
    except ValueError:
        pass
    raise RecoveryInspectionError("Invalid local run or step identifier")


def inspect_recovery(
    database: str | Path, *, run_id: str | None = None, step_id: str | None = None
) -> dict[str, object]:
    """Return allowlisted local ledger evidence from one read-only SQLite snapshot."""
    if run_id is not None and step_id is not None:
        raise RecoveryInspectionError("Select either a run or a step")
    if run_id is not None:
        _identifier(run_id)
    if step_id is not None:
        _identifier(step_id)
    try:
        uri = Path(database).expanduser().resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            connection.execute("BEGIN")
            return _inspect(connection, run_id, step_id)
    except RecoveryInspectionError:
        raise
    except (sqlite3.Error, OSError, OverflowError, TypeError, ValueError):
        raise RecoveryInspectionError(
            "Cannot read recovery evidence from the local database"
        ) from None


def _check_schema(connection: sqlite3.Connection) -> bool:
    """Validate the tables and columns this inspector needs, even for an empty selection."""
    required = {
        "schema_version": {"version"},
        "runs": {"run_id"},
        "steps": {"step_id", "run_id", "status", "attempt", "idempotent", "idempotency_key"},
        "events": {"run_id", "seq", "ts", "type", "step_id", "payload_json", "prev_hash", "hash"},
    }
    objects = dict(connection.execute("SELECT name,type FROM sqlite_master"))
    has_gateway = "gateway_operations" in objects
    if has_gateway:
        required["gateway_operations"] = {"step_id"}
    for name, columns in required.items():
        # Fixed internal table names, never supplied by a caller.
        if objects.get(name) != "table":
            raise RecoveryInspectionError("Invalid recovery database schema")
        available = {
            row["name"]
            for row in connection.execute("SELECT name FROM pragma_table_info(?)", (name,))
        }
        if not columns <= available:
            raise RecoveryInspectionError("Invalid recovery database schema")
    return has_gateway


def _inspect(
    connection: sqlite3.Connection, run_id: str | None, step_id: str | None
) -> dict[str, object]:
    has_gateway = _check_schema(connection)
    versions = connection.execute("SELECT version FROM schema_version").fetchall()
    if len(versions) != 1 or versions[0][0] != SCHEMA_VERSION:
        raise RecoveryInspectionError(
            "Unsupported recovery database schema; no migration attempted"
        )

    columns = (
        "SELECT step_id,run_id,status,attempt,idempotent,"
        "idempotency_key IS NOT NULL AS key_present FROM steps"
    )
    if run_id is not None:
        if connection.execute("SELECT 1 FROM runs WHERE run_id=?", (run_id,)).fetchone() is None:
            raise RecoveryInspectionError("Local run not found")
        rows = connection.execute(columns + " WHERE run_id=?", (run_id,)).fetchall()
    elif step_id is not None:
        rows = connection.execute(columns + " WHERE step_id=?", (step_id,)).fetchall()
        if not rows:
            raise RecoveryInspectionError("Local step not found")
    else:
        rows = connection.execute(columns + " WHERE status IN ('running','uncertain')").fetchall()

    selected: dict[str, dict[str, object]] = {}
    counts: dict[str, dict[str, int]] = {}
    run_ids = {run_id} if run_id is not None else set()
    for row in rows:
        sid, rid = _identifier(row["step_id"]), _identifier(row["run_id"])
        status, attempt, declared = row["status"], row["attempt"], row["idempotent"]
        if (
            not isinstance(status, str)
            or status not in _GUIDANCE
            or not isinstance(attempt, int)
            or attempt < 0
            or declared not in (0, 1)
        ):
            raise RecoveryInspectionError("Invalid local recovery record")
        run_ids.add(rid)
        counts[sid] = dict.fromkeys([*_COUNTS.values(), "verified_completion_events"], 0)
        selected[sid] = {
            "run_id": rid,
            "step_id": sid,
            "status": status,
            "attempt": attempt,
            "declared_idempotent": bool(declared),
            "operation_key_present": bool(row["key_present"]),
            "gateway_reserved": False,
            "guidance": _GUIDANCE[status],
        }

    if has_gateway:
        for row in connection.execute("SELECT step_id FROM gateway_operations"):
            if row[0] in selected:
                selected[row[0]]["gateway_reserved"] = True

    for rid in sorted(run_ids):
        if (
            connection.execute("SELECT 1 FROM events WHERE run_id=? LIMIT 1", (rid,)).fetchone()
            is None
            or connection.execute(
                "SELECT 1 FROM events WHERE run_id=? "
                "AND (typeof(seq) != 'integer' OR seq < 1) LIMIT 1",
                (rid,),
            ).fetchone()
            is not None
            or not _verify_connection(connection, rid).ok
        ):
            raise RecoveryInspectionError(
                "Local event chain missing or invalid; recovery evidence withheld"
            )
        for row in connection.execute(
            "SELECT step_id,type,payload_json FROM events WHERE run_id=? ORDER BY seq", (rid,)
        ):
            sid = row["step_id"]
            if sid not in selected or selected[sid]["run_id"] != rid:
                continue
            event_type = row["type"]
            if event_type in _COUNTS:
                counts[sid][_COUNTS[event_type]] += 1
            if event_type == "step.result":
                payload = json.loads(row["payload_json"])
                if isinstance(payload, dict) and payload.get("resolution") == "verified_completed":
                    counts[sid]["verified_completion_events"] += 1

    return {
        "schema_version": 1,
        "read_only": True,
        "verified_run_ids": sorted(run_ids),
        "steps": [{**selected[sid], **counts[sid]} for sid in sorted(selected)],
        "notice": _NOTICE,
    }


def print_recovery(database: str, run_id: str | None, step_id: str | None, as_json: bool) -> int:
    """Print the same allowlisted evidence as JSON or readable local records."""
    evidence = inspect_recovery(database, run_id=run_id, step_id=step_id)
    if as_json:
        print(json.dumps(evidence, indent=2, sort_keys=True))
    else:
        print(evidence["notice"])
        entries = cast(list[dict[str, object]], evidence["steps"])
        if not entries:
            print("No matching recovery records.")
        for entry in entries:
            print(f"{entry['run_id']} / {entry['step_id']}: {entry['status']}")
            print(
                f"  Attempt {entry['attempt']}; intents {entry['intent_events']}; "
                f"local results {entry['local_result_events']}; "
                f"uncertainty events {entry['uncertainty_events']}; "
                f"verified completion records {entry['verified_completion_events']}"
            )
            print(f"  {entry['guidance']}")
    return 0
