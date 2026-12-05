"""SQLite-backed append-only event log interface.

TODO:
- Define and persist event records.
- Enforce append-only log behavior.
"""

import sqlite3
from pathlib import Path


class EventLog:
    """Represent an event log stored in SQLite.

    TODO:
    - Create and validate the event log schema.
    - Add append and read operations.
    """

    def __init__(self, database: str | Path | sqlite3.Connection) -> None:
        """Create an event log interface for a database.

        TODO:
        - Initialize the database connection and schema.
        """
        raise NotImplementedError

    def append(self, event_type: str, payload: str) -> int:
        """Append an event and return its log sequence number.

        TODO:
        - Persist an immutable event record.
        """
        raise NotImplementedError
