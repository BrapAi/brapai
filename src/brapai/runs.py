"""Run, step, and task graph interfaces.

TODO:
- Define run and step records.
- Persist task dependencies and execution state.
"""

import sqlite3
from pathlib import Path


class RunStore:
    """Represent persisted runs, steps, and task relationships.

    TODO:
    - Implement run and step lifecycle operations.
    - Implement task graph storage and traversal.
    """

    def __init__(self, database: str | Path | sqlite3.Connection) -> None:
        """Create a run store interface for a database.

        TODO:
        - Initialize the database connection and schema.
        """
        raise NotImplementedError

    def create_run(self, name: str) -> str:
        """Create a run and return its identifier.

        TODO:
        - Persist the run.
        """
        raise NotImplementedError
