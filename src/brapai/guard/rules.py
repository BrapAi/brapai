"""Rule-based Guard v0 interface.

TODO:
- Define deterministic action rules.
- Return allow, hold, or block decisions.
"""


def evaluate(action: str) -> str:
    """Evaluate an action using the initial rule set.

    TODO:
    - Apply configured rules and return a decision.
    """
    raise NotImplementedError
