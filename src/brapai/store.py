"""SQLite storage and schema management for durable BrapAI state."""

import os
import sqlite3
import threading
import time
import weakref
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

SCHEMA_VERSION = 5
DatabasePath = str | Path
Durability = Literal["strict", "balanced"]


class _CachedConnection(sqlite3.Connection):
    """A process/thread-local SQLite connection with transaction-scoped caches."""

    cache_key: tuple[int, int, str] | None = None
    event_heads: dict[str, tuple[int, str]]
    checkpoint_interval: int
    owner_counts: dict[object, int]

    def close(self) -> None:
        """Close the connection and remove it from this thread's cache."""
        key = self.cache_key
        if key is not None:
            Store._drop_connection(key, self)
        self.owner_counts.clear()
        super().close()


class Store:
    """Manage schema initialization and short-lived SQLite transactions."""

    _connection_lock = threading.RLock()
    _connections: dict[tuple[int, int, str], _CachedConnection] = {}
    _database_refs: dict[tuple[int, str], int] = {}

    def __init__(
        self,
        database: DatabasePath,
        durability: Durability = "strict",
        checkpoint_interval: int = 500,
    ) -> None:
        """Initialize the database file and apply the current schema."""
        self.database = str(database)
        if durability not in ("strict", "balanced"):
            raise ValueError("Durability must be 'strict' or 'balanced'")
        if (
            isinstance(checkpoint_interval, bool)
            or not isinstance(checkpoint_interval, int)
            or checkpoint_interval < 1
        ):
            raise ValueError("Checkpoint interval must be a positive integer")
        self.durability = durability
        self.checkpoint_interval = checkpoint_interval
        self._cache_path = (
            f":memory:{id(self)}"
            if self.database == ":memory:"
            else str(Path(self.database).expanduser().resolve())
        )
        self._ref_key = (os.getpid(), self._cache_path)
        with self._connection_lock:
            self._database_refs[self._ref_key] = self._database_refs.get(self._ref_key, 0) + 1
        self._finalizer = weakref.finalize(self, Store._release_database, self._ref_key)
        try:
            self._initialize()
        except BaseException:
            self._finalizer()
            raise

    def connect(self) -> sqlite3.Connection:
        """Open a configured SQLite connection owned by the caller."""
        key = (os.getpid(), threading.get_ident(), self._cache_path)
        with self._connection_lock:
            connection = self._connections.get(key)
            if connection is not None:
                try:
                    connection.execute("SELECT 1")
                    if isinstance(connection, _CachedConnection):
                        connection.owner_counts[self] = connection.owner_counts.get(self, 0) + 1
                    return connection
                except sqlite3.ProgrammingError:
                    del self._connections[key]
            connection = sqlite3.connect(
                self.database,
                # Concurrent writers can queue behind WAL checkpoints, especially
                # on Windows where FULL synchronous commits are comparatively slow.
                timeout=30.0,
                isolation_level=None,
                cached_statements=512,
                check_same_thread=False,
                factory=_CachedConnection,
            )
            cached_connection = connection
            cached_connection.cache_key = key
            cached_connection.event_heads = {}
            cached_connection.checkpoint_interval = self.checkpoint_interval
            cached_connection.owner_counts = {self: 1}
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 30000")
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("PRAGMA cache_size = -16000")
            connection.execute("PRAGMA wal_autocheckpoint = 1000")
            self._connections[key] = cached_connection
            return connection

    @contextmanager
    def transaction(self, durable: bool = False) -> Generator[sqlite3.Connection, None, None]:
        """Run a write transaction with an immediate lock and guaranteed cleanup."""
        connection = self.connect()
        sync_mode = "FULL" if self.durability == "strict" or durable else "NORMAL"
        connection.execute(f"PRAGMA synchronous = {sync_mode}")
        if isinstance(connection, _CachedConnection):
            connection.event_heads = {}
            connection.checkpoint_interval = self.checkpoint_interval
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            if isinstance(connection, _CachedConnection):
                connection.event_heads = {}
            self.release(connection)

    def release(self, connection: sqlite3.Connection) -> None:
        """Release a connection lease while retaining the process-local handle."""
        if not isinstance(connection, _CachedConnection):
            return
        with self._connection_lock:
            count = connection.owner_counts.get(self, 0)
            if count <= 1:
                connection.owner_counts.pop(self, None)
            else:
                connection.owner_counts[self] = count - 1

    def close(self) -> None:
        """Close this thread's cached database connection, if it is open."""
        key = (os.getpid(), threading.get_ident(), self._cache_path)
        with self._connection_lock:
            connection = self._connections.get(key)
        if connection is not None:
            connection.close()

    @classmethod
    def _drop_connection(cls, key: tuple[int, int, str], connection: _CachedConnection) -> None:
        """Remove a closed connection from the shared process pool."""
        with cls._connection_lock:
            if cls._connections.get(key) is connection:
                del cls._connections[key]

    @classmethod
    def _release_database(cls, ref_key: tuple[int, str]) -> None:
        """Close idle cached handles after the last Store for a database is gone."""
        with cls._connection_lock:
            remaining = cls._database_refs.get(ref_key, 1) - 1
            if remaining > 0:
                cls._database_refs[ref_key] = remaining
                return
            cls._database_refs.pop(ref_key, None)
            cached = [
                (key, connection)
                for key, connection in cls._connections.items()
                if (key[0], key[2]) == ref_key
            ]
        for key, connection in cached:
            cls._drop_connection(key, connection)
            connection.close()

    def _initialize(self) -> None:
        """Create or migrate the database schema without changing existing data."""
        connection = self.connect()
        try:
            # Concurrent first opens can fail the WAL upgrade immediately even
            # with a busy timeout. Retry just this pragma before any transaction.
            deadline = time.monotonic() + 3
            delay = 0.01
            while True:
                try:
                    connection.execute("PRAGMA journal_mode = WAL")
                    break
                except sqlite3.OperationalError as exc:
                    if str(exc) != "database is locked" or time.monotonic() >= deadline:
                        raise
                    time.sleep(delay)
                    delay = min(delay * 2, 0.2)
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
            self.release(connection)

    def _migrate(self, connection: sqlite3.Connection, version: int) -> None:
        """Apply schema changes for versions older than the current version."""
        if version not in (0, 1, 2, 3, 4):
            raise RuntimeError(f"No migration is available from schema version {version}")
        if version == 0:
            self._create_schema(connection)
            connection.execute("DELETE FROM schema_version")
        if version <= 1:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS taint_fingerprints (
                    fingerprint_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES runs(run_id),
                    source_label TEXT NOT NULL,
                    hash_kind TEXT NOT NULL,
                    hash_value TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(run_id, hash_kind, hash_value)
                )
                """
            )
        if version <= 2:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS approvals (
                    approval_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES runs(run_id),
                    step_id TEXT,
                    action_hash TEXT NOT NULL,
                    status TEXT NOT NULL
                        CHECK(status IN ('pending','approved','denied','expired','consumed')),
                    reason TEXT NOT NULL,
                    request_json TEXT NOT NULL,
                    requested_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    decided_at TEXT,
                    decided_by TEXT,
                    signature TEXT
                )
                """
            )
        if version <= 3:
            checkpoint_columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(checkpoints)").fetchall()
            }
            if "event_hash" not in checkpoint_columns:
                connection.execute("ALTER TABLE checkpoints ADD COLUMN event_hash TEXT")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS checkpoint_anchors (
                    run_id TEXT NOT NULL REFERENCES runs(run_id),
                    event_seq INTEGER NOT NULL,
                    event_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (run_id, event_seq)
                )
                """
            )
        if version <= 4:
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(steps)").fetchall()
            }
            if "dedup_expires_at" not in columns:
                connection.execute("ALTER TABLE steps ADD COLUMN dedup_expires_at TEXT")
        connection.execute("DELETE FROM schema_version")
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
                dedup_expires_at TEXT,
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
                created_at TEXT NOT NULL,
                event_hash TEXT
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
