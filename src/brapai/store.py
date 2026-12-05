"""SQLite storage and schema management for durable BrapAI state."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA_VERSION = 1
DatabasePath = str | Path


class Store:
    """Manage schema initialization and short-lived SQLite transactions."""

    def __init__(self, database: DatabasePath) -> None:
        """Initialize the database file and apply the current schema."""
        self.database = str(database)
        self._initialize()

    def connect(self) -> sqlite3.Connection:
        """Open a configured SQLite connection owned by the caller."""
        connection = sqlite3.connect(self.database, timeout=5.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA synchronous = FULL")
        return connection

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Run a write transaction with an immediate lock and guaranteed cleanup."""
        connection = self.connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        """Create or migrate the database schema without changing existing data."""
        connection = self.connect()
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)"
            )
            version_row = connection.execute(
                "SELECT version FROM schema_version ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
            version = 0 if version_row is None else int(version_row["version"])
            if version > SCHEMA_VERSION:
                raise RuntimeError(
                    f"Database schema version {version} is newer than supported "
                    f"version {SCHEMA_VERSION}"
                )
            if version < SCHEMA_VERSION:
                self._migrate(connection, version)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _migrate(self, connection: sqlite3.Connection, version: int) -> None:
        """Apply schema changes for versions older than the current version."""
        if version != 0:
            raise RuntimeError(f"No migration is available from schema version {version}")
        self._create_schema(connection)
        connection.execute("INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,))

    @staticmethod
    def _create_schema(connection: sqlite3.Connection) -> None:
        """Create the version-one tables, constraints, and append-only triggers."""
        statements = (
            """
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                goal TEXT NOT NULL,
                status TEXT NOT NULL
                    CHECK (status IN ('pending', 'running', 'succeeded', 'failed', 'cancelled')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                meta_json TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS steps (
                step_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL REFERENCES runs(run_id),
                name TEXT NOT NULL,
                status TEXT NOT NULL
                    CHECK (status IN ('pending', 'running', 'done', 'failed', 'uncertain')),
                idempotent INTEGER NOT NULL CHECK (idempotent IN (0, 1)),
                idempotency_key TEXT,
                attempt INTEGER NOT NULL DEFAULT 0 CHECK (attempt >= 0),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (run_id, idempotency_key)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS step_deps (
                step_id TEXT NOT NULL REFERENCES steps(step_id),
                depends_on_step_id TEXT NOT NULL REFERENCES steps(step_id),
                PRIMARY KEY (step_id, depends_on_step_id),
                CHECK (step_id <> depends_on_step_id)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL REFERENCES runs(run_id),
                seq INTEGER NOT NULL,
                ts TEXT NOT NULL,
                type TEXT NOT NULL,
                step_id TEXT REFERENCES steps(step_id),
                payload_json TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                hash TEXT NOT NULL,
                UNIQUE (run_id, seq)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS checkpoints (
                checkpoint_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL REFERENCES runs(run_id),
                event_seq INTEGER NOT NULL,
                state_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """,
            """
            CREATE TRIGGER IF NOT EXISTS events_no_update
            BEFORE UPDATE ON events
            BEGIN
                SELECT RAISE(ABORT, 'events are append-only');
            END
            """,
            """
            CREATE TRIGGER IF NOT EXISTS events_no_delete
            BEFORE DELETE ON events
            BEGIN
                SELECT RAISE(ABORT, 'events are append-only');
            END
            """,
        )
        for statement in statements:
            connection.execute(statement)
