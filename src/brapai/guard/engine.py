"""Thread-safe guard evaluation pipeline."""

import hashlib
import json
import math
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
        self._active_run_id: str | None = None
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
                if context.run_id is None or context.run_id != self._active_run_id:
                    self._repeat_counts = {}
                    self._step_count = 0
                    self._cumulative_amount = 0.0
                    self._active_run_id = context.run_id
                cache_payload = json.dumps(
                    {
                        "goal": context.goal,
                        "tool": context.tool,
                        "arguments": context.arguments,
                        "context_text": context.context_text,
                        "run_id": context.run_id,
                        "taint": sorted(getattr(self.taint_index, "_items", {}).keys()),
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                    default=str,
                )
                cache_key = hashlib.sha256(cache_payload.encode()).hexdigest()
                cacheable = context.run_id is None and self.model is None
                cached = self._evaluation_cache.get(cache_key) if cacheable else None
                if cached is not None:
                    return cached
                hits = []
                allowed_keys = {
                    str(key)
                    for key, value in context.arguments.items()
                    if str(value) in self.policy.destination_allowlist
                    or str(value) in self.policy.parameter_allowlist.get(str(key), [])
                }
                heuristic_arguments = {
                    key: value
                    for key, value in context.arguments.items()
                    if key not in allowed_keys
                }
                heuristic_context = ActionContext(
                    goal=context.goal,
                    tool=context.tool,
                    arguments=heuristic_arguments,
                    context_text=context.context_text,
                    sources=context.sources,
                    run_id=context.run_id,
                    step_id=context.step_id,
                )
                heuristic_normalized = normalize(heuristic_context)
                for _, (_, _, _, function) in rule_registry().items():
                    hit = function(heuristic_context, heuristic_normalized, self.policy)
                    if hit is not None:
                        hits.append(hit)
                taint_hit = None
                argument_text = " ".join(str(value) for value in heuristic_arguments.values())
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
                if sensitive and not taint_sources:
                    recipient_values = " ".join(
                        str(value) for value in heuristic_arguments.values()
                    )
                    emails = re.findall(
                        r"[a-z0-9._%+-]+@([a-z0-9.-]+\.[a-z]{2,})", recipient_values, re.I
                    )
                    if emails and any(
                        domain.lower() not in self.policy.allowed_recipient_domains
                        for domain in emails
                    ):
                        hits.append(
                            RuleHit(
                                "R013",
                                "hold",
                                "recipient has no configured trusted provenance",
                                ["recipient"],
                            )
                        )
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
                amount_arguments = [
                    value
                    for key, value in context.arguments.items()
                    if any(
                        marker in str(key).lower()
                        for marker in ("amount", "cost", "price", "total", "budget", "quantity")
                    )
                ]
                if context.run_id is not None:
                    amount_values = re.findall(
                        r"(?:[$€£]\s*)?(\d+(?:\.\d+)?)",
                        " ".join(str(value) for value in amount_arguments),
                    )
                    self._cumulative_amount += sum(float(amount) for amount in amount_values)
                if (
                    context.run_id is not None
                    and self._cumulative_amount > self.policy.budget_limit
                ):
                    hits.append(
                        RuleHit(
                            "R012",
                            "hold",
                            "cumulative amount exceeded budget limit",
                            ["budget-limit"],
                        )
                    )
                elapsed = time.perf_counter() - started
                if elapsed > self.time_budget_seconds and not any(
                    hit.severity == "block" for hit in hits
                ):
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
                # An optional model may escalate a decision, never relax a rule block.
                if self.model is not None and decision != "block":
                    try:
                        model_score = float(self.model.score(context))
                        if not math.isfinite(model_score):
                            raise ValueError("Invalid model score")
                        if time.perf_counter() - started > self.time_budget_seconds:
                            raise TimeoutError("Model exceeded the guard deadline")
                        if model_score >= 0.55:
                            decision = "hold"
                            risk = max(risk, min(1.0, model_score))
                    except Exception:
                        decision = "hold"
                        risk = 1.0
                        reasons.append("Model evaluation unavailable. Review required.")
                        rule_ids.append("FAILSAFE")
                decision_object = Decision(
                    decision,
                    min(1.0, risk),
                    reasons,
                    rule_ids,
                    [str(item)[:120] for item in evidence],
                    "phase2-rules-v1",
                )
                if cacheable:
                    if len(self._evaluation_cache) >= 1024:
                        self._evaluation_cache.clear()
                    self._evaluation_cache[cache_key] = decision_object
                return decision_object
        except Exception as exc:
            if isinstance(exc, TimeoutError):
                reason = "guard evaluation timed out; decision failed safe to hold"
            else:
                reason = "guard evaluation raised; decision failed safe to hold"
            return Decision("hold", 1.0, [reason], ["FAILSAFE"], [])
