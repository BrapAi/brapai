"""Public data types for the rule-based guard."""

from dataclasses import dataclass, field
from typing import Literal

DecisionAction = Literal["allow", "hold", "block"]


@dataclass(frozen=True, slots=True)
class Decision:
    """A deterministic guard decision."""

    action: DecisionAction
    risk_score: float
    reasons: list[str] = field(default_factory=list)
    rule_ids: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    guard_version: str = "phase2-rules-v1"


@dataclass(frozen=True, slots=True)
class ActionContext:
    """An action proposed by an agent."""

    goal: str
    tool: str
    arguments: dict[str, object]
    context_text: str = ""
    sources: list[str] = field(default_factory=list)
    run_id: str | None = None
    step_id: str | None = None
