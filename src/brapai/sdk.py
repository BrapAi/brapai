"""Agent SDK integration interface.

TODO:
- Implement the guard decorator and action lifecycle integration.
"""

from collections.abc import Callable
from typing import ParamSpec, TypeVar

P = ParamSpec("P")
R = TypeVar("R")


def guard(function: Callable[P, R]) -> Callable[P, R]:
    """Mark an agent function for guard evaluation.

    TODO:
    - Evaluate guarded actions before execution.
    - Preserve wrapped function metadata and behavior.
    """
    raise NotImplementedError
