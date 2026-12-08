"""Thread-safe guard evaluation pipeline."""

import hashlib
import json
import re
import threading
import time
from typing import Literal, Protocol, cast

from brapai.guard.model import RiskModel
from brapai.guard.normalize import normalize
from brapai.guard.policy import Policy, default_policy
from brapai.guard.rules import RuleHit, rule_registry
from brapai.guard.taint import SENSITIVE_TOOLS, TaintedStr, TaintIndex
from brapai.guard.types import ActionContext, Decision
from brapai.store import Durability


class EngineModel(Protocol):
    """Minimal optional model used by the engine."""

    def score(self, context: ActionContext) -> float:
        """Return a risk score."""
        ...


class GuardEngine:
    """Evaluate actions with rules, taint checks, and a bounded time budget."""

    def __init__(
        self,
        policy: Policy | None = None,
        model: RiskModel | None = None,
        time_budget_seconds: float = 0.5,
        taint_index: TaintIndex | None = None,
        database: object | None = None,
        durability: Durability = "strict",
        checkpoint_interval: int = 500,
    ) -> None:
        """Create a thread-safe engine."""
        self.policy = policy or default_policy()
        self.model = model
        self.time_budget_seconds = max(0.001, time_budget_seconds)
        self._lock = threading.RLock()
        self.taint_index = taint_index or TaintIndex(database, durability, checkpoint_interval)
        self._repeat_counts: dict[str, int] = {}
        self._step_count = 0
        self._cumulative_amount = 0.0
        self._evaluation_cache: dict[str, Decision] = {}

    def register_untrusted(
        self,
        text: str,
        source: str = "untrusted",
        run_id: str | None = None,
    ) -> TaintedStr:
        """Register tainted content and return a labeled string."""
        self.taint_index.register(text, source, run_id)
        return TaintedStr(text, source)

    def evaluate(self, context: ActionContext) -> Decision:
        """Run normalization, rules, taint, aggregation, and optional model."""
        started = time.perf_counter()
        try:
            with self._lock:
                if context.run_id is None:
                    self._repeat_counts = {}
                    self._step_count = 0
                    self._cumulative_amount = 0.0
                cache_payload = json.dumps(
                    {
                        "tool": context.tool,
                        "arguments": context.arguments,
                        "context_text": context.context_text,
                        "taint": sorted(getattr(self.taint_index, "_items", {}).keys()),
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                    default=str,
                )
                cache_key = hashlib.sha256(cache_payload.encode()).hexdigest()
                cached = self._evaluation_cache.get(cache_key)
                if cached is not None:
                    return cached
                normalized = normalize(context)
                hits = []
                for _, _, _, function in rule_registry().values():
                    hit = function(context, normalized, self.policy)
                    if hit is not None:
                        hits.append(hit)
                taint_hit = None
                argument_text = " ".join(str(value) for value in context.arguments.values())
                taint_sources = self.taint_index.detect(argument_text, self.policy)
                sensitive = context.tool.lower() in SENSITIVE_TOOLS or context.tool.lower() in set(
                    self.policy.approval_required_tools
                )
                if taint_sources and sensitive:
                    has_injection = any(hit.rule_id == "R005" for hit in hits)
                    has_external = any(hit.rule_id == "R001" for hit in hits)
                    severity = "block" if has_injection or has_external else "hold"
                    reason = f"content from {', '.join(taint_sources)} flowed into {context.tool}"
                    taint_hit = RuleHit(
                        "R009",
                        severity,
                        reason,
                        [taint_sources[0]],
                    )
                if taint_hit is not None:
                    hits.append(taint_hit)
                self._step_count += 1
                action_payload = json.dumps(
                    {"tool": context.tool, "arguments": context.arguments},
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                    default=str,
                )
                action_key = hashlib.sha256(action_payload.encode("utf-8")).hexdigest()
                self._repeat_counts[action_key] = self._repeat_counts.get(action_key, 0) + 1
                if self._repeat_counts[action_key] > self.policy.max_repeat_action:
                    hits.append(
                        RuleHit(
                            "R010", "hold", "action repeated beyond policy limit", [context.tool]
                        )
                    )
                if self._step_count > self.policy.max_steps_per_run:
                    hits.append(
                        RuleHit(
                            "R011",
                            "hold",
                            "run exceeded maximum step count",
                            ["step-limit"],
                        )
                    )
                amount_values = re.findall(
                    r"(?:[$€£]\s*)?(\d+(?:\.\d+)?)",
                    " ".join(str(value) for value in context.arguments.values()),
                )
                for amount in amount_values:
                    self._cumulative_amount += float(amount)
                if self._cumulative_amount > self.policy.budget_limit:
                    hits.append(
                        RuleHit(
                            "R012",
                            "hold",
                            "cumulative amount exceeded budget limit",
                            ["budget-limit"],
                        )
                    )
                elapsed = time.perf_counter() - started
                if elapsed > self.time_budget_seconds:
                    raise TimeoutError("guard evaluation timed out")
                if not hits:
                    decision: Literal["allow", "hold", "block"]
                    decision = "allow"
                    risk = 0.0
                else:
                    levels = {"hold": 1, "block": 2}
                    decision = cast(
                        Literal["allow", "hold", "block"],
                        max(
                            (hit.severity for hit in hits),
                            key=lambda item: levels[item],
                        ),
                    )
                    risk = max(0.45 if hit.severity == "hold" else 0.85 for hit in hits)
                reasons = list(dict.fromkeys(hit.reason for hit in hits))
                rule_ids = list(dict.fromkeys(hit.rule_id for hit in hits))
                evidence = list(dict.fromkeys(item for hit in hits for item in hit.evidence))[:20]
                if self.model is not None:
                    try:
                        model_score = float(self.model.score(context))
                        model_score = min(1.0, max(0.0, model_score))
                        if model_score >= 0.85:
                            if decision == "allow":
                                decision = "hold"
                            risk = max(risk, model_score)
                        elif model_score >= 0.55:
                            if decision == "allow":
                                decision = "hold"
                            risk = max(risk, model_score)
                    except Exception:
                        model_failure = Decision(
                            "hold",
                            1.0,
                            ["guard model raised; decision failed safe to hold"],
                            ["FAILSAFE"],
                            [],
                            "phase2-rules-v1",
                        )
                        self._evaluation_cache[cache_key] = model_failure
                        return model_failure
                decision_object = Decision(
                    decision,
                    min(1.0, risk),
                    reasons,
                    rule_ids,
                    [str(item)[:120] for item in evidence],
                    "phase2-rules-v1",
                )
                self._evaluation_cache[cache_key] = decision_object
                return decision_object
        except Exception as exc:
            if isinstance(exc, TimeoutError):
                reason = "guard evaluation timed out; decision failed safe to hold"
            else:
                reason = "guard evaluation raised; decision failed safe to hold"
            return Decision("hold", 1.0, [reason], ["FAILSAFE"], [])
