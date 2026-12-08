"""Future model hook protocol and fail-safe stub."""

from typing import Protocol

from brapai.guard.types import ActionContext


class RiskModel(Protocol):
    """An optional model that may only increase a rule-based decision."""

    version: str

    def score(self, context: ActionContext) -> float:
        """Return a risk score between zero and one."""
        ...


class StubRiskModel:
    """Fail-safe placeholder model."""

    version = "stub-v1"

    def score(self, context: ActionContext) -> float:
        """Raise rather than silently allowing when no model is configured."""
        del context
        raise NotImplementedError("No risk model is configured")
