"""Interfaces for holding, approving, and denying proposed actions.

TODO:
- Track pending action approvals.
- Record approval and denial decisions.
"""


def hold(action_id: str, reason: str) -> None:
    """Place an action on hold for review.

    TODO:
    - Persist the pending approval request.
    """
    raise NotImplementedError


def approve(action_id: str, reviewer: str) -> None:
    """Approve a held action.

    TODO:
    - Record the review decision.
    """
    raise NotImplementedError


def deny(action_id: str, reviewer: str, reason: str) -> None:
    """Deny a held action.

    TODO:
    - Record the review decision and reason.
    """
    raise NotImplementedError
