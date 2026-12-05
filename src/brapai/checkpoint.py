"""Checkpoint save and resume interfaces.

TODO:
- Save durable execution checkpoints.
- Restore execution state after interruption.
"""


def save_checkpoint(run_id: str, state: bytes) -> None:
    """Save a checkpoint for a run.

    TODO:
    - Persist checkpoint state safely.
    """
    raise NotImplementedError


def resume(run_id: str) -> bytes:
    """Load the latest resumable checkpoint for a run.

    TODO:
    - Find and validate the latest checkpoint.
    """
    raise NotImplementedError
