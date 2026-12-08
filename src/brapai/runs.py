"""Run lifecycle and dependency-aware task graph operations."""

import json
import sqlite3
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal, cast

from brapai.events import _append_event
from brapai.redact import redact
from brapai.store import DatabasePath, Durability, Store

RunStatus = Literal["pending", "running", "succeeded", "failed", "cancelled"]
StepStatus = Literal["pending", "running", "done", "failed", "uncertain"]


def _now() -> str:
    """Return a UTC ISO-8601 timestamp."""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _json(value: object) -> str:
    """Serialize JSON-compatible values deterministically."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class Step:
    """A task graph node and its latest persisted lifecycle state."""

    step_id: str
    run_id: str
    name: str
    status: StepStatus
    idempotent: bool
    idempotency_key: str | None
    attempt: int


@dataclass(frozen=True, slots=True)
class ResumePlan:
    """Checkpoint state and safe step classifications for a resumed run."""

    state: object | None
    done_steps: tuple[Step, ...]
    ready_steps: tuple[Step, ...]
    retry_safe_steps: tuple[Step, ...]
    needs_review_steps: tuple[Step, ...]


@dataclass(frozen=True, slots=True)
class StepSpec:
    """Definition used to create a step in a batch."""

    name: str
    depends_on: tuple[str, ...] = ()
    idempotent: bool = False
    idempotency_key: str | None = None


def _step_from_row(row: sqlite3.Row) -> Step:
    """Convert a SQLite step row into a typed record."""
    return Step(
        step_id=str(row["step_id"]),
        run_id=str(row["run_id"]),
        name=str(row["name"]),
        status=cast(StepStatus, str(row["status"])),
        idempotent=bool(row["idempotent"]),
        idempotency_key=(None if row["idempotency_key"] is None else str(row["idempotency_key"])),
        attempt=int(row["attempt"]),
    )


def _assert_acyclic(
    connection: sqlite3.Connection,
    run_id: str,
    new_step_id: str,
    dependencies: tuple[str, ...],
) -> None:
    """Reject cycles in existing run edges or the proposed new step edges."""
    graph: dict[str, list[str]] = {}
    rows = connection.execute(
        """
        SELECT dependency.step_id, dependency.depends_on_step_id
        FROM step_deps AS dependency
        JOIN steps ON steps.step_id = dependency.step_id
        WHERE steps.run_id = ?
        """,
        (run_id,),
    )
    for row in rows:
        graph.setdefault(str(row["step_id"]), []).append(str(row["depends_on_step_id"]))
    graph[new_step_id] = list(dependencies)

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(step_id: str) -> None:
        if step_id in visiting:
            raise ValueError("Step dependencies cannot contain a cycle")
        if step_id in visited:
            return
        visiting.add(step_id)
        for dependency in graph.get(step_id, []):
            visit(dependency)
        visiting.remove(step_id)
        visited.add(step_id)

    for node in graph:
        visit(node)


class RunManager:
    """Create runs, manage step transitions, and query task readiness."""

    def __init__(
        self,
        database: DatabasePath,
        durability: Durability = "strict",
        checkpoint_interval: int = 500,
    ) -> None:
        """Create a run manager for the specified SQLite database file."""
        self._store = Store(database, durability, checkpoint_interval)

    def start_run(self, goal: str, meta: Mapping[str, object] | None = None) -> str:
        """Create a running task execution and return its unique run identifier."""
        run_id = str(uuid.uuid4())
        timestamp = _now()
        goal = str(redact(goal))
        meta_json = _json(redact({} if meta is None else dict(meta)))
        with self._store.transaction() as connection:
            connection.execute(
                """
                INSERT INTO runs (run_id, goal, status, created_at, updated_at, meta_json)
                VALUES (?, ?, 'running', ?, ?, ?)
                """,
                (run_id, goal, timestamp, timestamp, meta_json),
            )
            _append_event(connection, run_id, "run.started", {"goal": goal})
        return run_id

    def add_step(
        self,
        run_id: str,
        name: str,
        depends_on: Iterable[str] = (),
        idempotent: bool = False,
        idempotency_key: str | None = None,
    ) -> str:
        """Add a step and its dependency edges to a run atomically."""
        step_ids = self.add_steps(
            run_id,
            [
                StepSpec(
                    name=name,
                    depends_on=tuple(depends_on),
                    idempotent=idempotent,
                    idempotency_key=idempotency_key,
                )
            ],
        )
        return step_ids[0]

    def add_steps(self, run_id: str, steps: Iterable[StepSpec]) -> list[str]:
        """Create multiple steps and their events in one database transaction."""
        definitions = tuple(steps)
        if not definitions:
            return []
        step_ids = [str(uuid.uuid4()) for _ in definitions]
        timestamp = _now()
        with self._store.transaction() as connection:
            for step_id, definition in zip(step_ids, definitions, strict=True):
                name = str(redact(definition.name))
                dependency_ids = tuple(dict.fromkeys(definition.depends_on))
                for dependency_id in dependency_ids:
                    dependency = connection.execute(
                        "SELECT run_id FROM steps WHERE step_id = ?", (dependency_id,)
                    ).fetchone()
                    if dependency is None or str(dependency["run_id"]) != run_id:
                        raise ValueError(
                            f"Dependency {dependency_id!r} does not belong to run {run_id!r}"
                        )
                _assert_acyclic(connection, run_id, step_id, dependency_ids)
                connection.execute(
                    """
                    INSERT INTO steps
                        (step_id, run_id, name, status, idempotent, idempotency_key,
                         attempt, created_at, updated_at)
                    VALUES (?, ?, ?, 'pending', ?, ?, 0, ?, ?)
                    """,
                    (
                        step_id,
                        run_id,
                        name,
                        int(definition.idempotent),
                        definition.idempotency_key,
                        timestamp,
                        timestamp,
                    ),
                )
                for dependency_id in dependency_ids:
                    connection.execute(
                        "INSERT INTO step_deps (step_id, depends_on_step_id) VALUES (?, ?)",
                        (step_id, dependency_id),
                    )
                _append_event(
                    connection,
                    run_id,
                    "step.added",
                    {
                        "name": name,
                        "idempotent": definition.idempotent,
                        "idempotency_key": definition.idempotency_key,
                        "depends_on": list(dependency_ids),
                    },
                    step_id,
                )
        return step_ids

    def ready_steps(self, run_id: str) -> list[Step]:
        """Return pending steps whose dependencies have all completed."""
        connection = self._store.connect()
        try:
            rows = connection.execute(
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
            )
            return [_step_from_row(row) for row in rows]
        finally:
            self._store.release(connection)

    def begin_step(self, step_id: str) -> None:
        """Record a step intent, increment its attempt, and set it running."""
        with self._store.transaction(durable=True) as connection:
            row = connection.execute("SELECT * FROM steps WHERE step_id = ?", (step_id,)).fetchone()
            if row is None:
                raise ValueError(f"Unknown step {step_id!r}")
            status = str(row["status"])
            if status == "uncertain":
                if not bool(row["idempotent"]) or row["idempotency_key"] is None:
                    raise ValueError("An uncertain step requires review before it can run")
            elif status != "pending":
                raise ValueError(f"Cannot begin a step with status {status!r}")
            blocked = connection.execute(
                """
                SELECT 1
                FROM step_deps
                JOIN steps AS dependency
                  ON dependency.step_id = step_deps.depends_on_step_id
                WHERE step_deps.step_id = ? AND dependency.status <> 'done'
                LIMIT 1
                """,
                (step_id,),
            ).fetchone()
            if blocked is not None:
                raise ValueError("Cannot begin a step before its dependencies are done")
            attempt = int(row["attempt"]) + 1
            timestamp = _now()
            _append_event(
                connection,
                str(row["run_id"]),
                "step.intent",
                {"attempt": attempt},
                step_id,
            )
            connection.execute(
                "UPDATE steps SET status = 'running', attempt = ?, updated_at = ? "
                "WHERE step_id = ?",
                (attempt, timestamp, step_id),
            )

    def complete_step(self, step_id: str, result: object) -> None:
        """Record a successful step result and mark the step done atomically."""
        self._finish_step(step_id, "done", "step.result", {"result": result})

    def fail_step(self, step_id: str, error: object) -> None:
        """Record a known step failure and mark the step failed atomically."""
        self._finish_step(step_id, "failed", "step.failed", {"error": error})

    def _finish_step(
        self,
        step_id: str,
        status: Literal["done", "failed"],
        event_type: str,
        detail: Mapping[str, object],
    ) -> None:
        """Persist a step outcome and status change in one transaction."""
        with self._store.transaction() as connection:
            row = connection.execute("SELECT * FROM steps WHERE step_id = ?", (step_id,)).fetchone()
            if row is None:
                raise ValueError(f"Unknown step {step_id!r}")
            if str(row["status"]) != "running":
                raise ValueError(f"Cannot finish a step with status {row['status']!r}")
            payload = {"attempt": int(row["attempt"]), **detail}
            _append_event(connection, str(row["run_id"]), event_type, payload, step_id)
            connection.execute(
                "UPDATE steps SET status = ?, updated_at = ? WHERE step_id = ?",
                (status, _now(), step_id),
            )

    def finish_run(self, run_id: str, status: RunStatus) -> None:
        """Set a run's status and append the corresponding event atomically."""
        allowed_statuses = {"pending", "running", "succeeded", "failed", "cancelled"}
        if status not in allowed_statuses:
            raise ValueError(f"Invalid run status {status!r}")
        with self._store.transaction() as connection:
            updated = connection.execute(
                "UPDATE runs SET status = ?, updated_at = ? WHERE run_id = ?",
                (status, _now(), run_id),
            )
            if updated.rowcount == 0:
                raise ValueError(f"Unknown run {run_id!r}")
            _append_event(connection, run_id, f"run.{status}", {"status": status})
