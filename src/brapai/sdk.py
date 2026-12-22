"""Durable session and guard decorator SDK."""

import functools
import threading
from collections.abc import Callable
from contextvars import ContextVar, Token
from pathlib import Path
from typing import Literal, ParamSpec, TypeVar

from brapai.approvals import (
    ApprovalManager,
    ApprovalPending,
    canonical_action_hash,
)
from brapai.events import EventLog
from brapai.guard.engine import GuardEngine
from brapai.guard.policy import Policy, PolicyError, default_policy, load_policy
from brapai.guard.types import ActionContext, Decision
from brapai.redact import redact_text
from brapai.runs import RunManager
from brapai.store import Durability

P = ParamSpec("P")
R = TypeVar("R")
_active_step: ContextVar[tuple[str, str | None] | None] = ContextVar(
    "brapai_active_step", default=None
)


def _string_values(value: object) -> list[str]:
    """Return string leaves from JSON-shaped step output for provenance tracking."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for child in value.values() for text in _string_values(child)]
    if isinstance(value, (list, tuple)):
        return [text for child in value for text in _string_values(child)]
    return []


def current_step_id() -> str:
    """Return the persisted identifier for the currently executing guarded step."""
    active_step = _active_step.get()
    if active_step is None:
        raise RuntimeError("current_step_id() is only available inside a guarded callable")
    return active_step[0]


def current_idempotency_key() -> str:
    """Return the stored provider idempotency key for the current guarded step."""
    active_step = _active_step.get()
    if active_step is None or active_step[1] is None:
        raise RuntimeError(
            "current_idempotency_key() requires a guarded step configured with idempotency"
        )
    return active_step[1]


class ActionBlocked(RuntimeError):
    """An action was blocked by the guard."""

    def __init__(self, message: str, reason: str | None = None) -> None:
        self.reason = (reason or message)[:240]
        self.agent_message = self.reason
        super().__init__(message)


class ApprovalDenied(RuntimeError):
    """An approval was denied or expired."""


class Session:
    """A durable, guarded agent session."""

    def __init__(
        self,
        goal: str,
        db_path: str | Path,
        policy: Policy | str | Path | None = None,
        mode: str = "enforce",
        run_id: str | None = None,
        durability: Durability | None = None,
        checkpoint_interval: int | None = None,
    ) -> None:
        """Open or resume a guarded run."""
        del mode
        if isinstance(policy, (str, Path)):
            try:
                self.policy = load_policy(policy)
            except PolicyError:
                raise
        else:
            self.policy = policy or default_policy()
        self.durability = self.policy.durability if durability is None else durability
        if self.durability not in ("strict", "balanced"):
            raise ValueError("Durability must be 'strict' or 'balanced'")
        self.checkpoint_interval = (
            self.policy.checkpoint_interval if checkpoint_interval is None else checkpoint_interval
        )
        if (
            isinstance(self.checkpoint_interval, bool)
            or not isinstance(self.checkpoint_interval, int)
            or self.checkpoint_interval < 1
        ):
            raise ValueError("Checkpoint interval must be a positive integer")
        self.db_path = str(db_path)
        self.runs = RunManager(self.db_path, self.durability, self.checkpoint_interval)
        self.events = EventLog(self.db_path, self.durability, self.checkpoint_interval)
        self.engine = GuardEngine(
            self.policy,
            database=self.db_path,
            durability=self.durability,
            checkpoint_interval=self.checkpoint_interval,
        )
        self.approvals = ApprovalManager(
            self.db_path,
            self.policy.approval_ttl_seconds,
            self.durability,
            self.checkpoint_interval,
        )
        self.run_id = run_id or self.runs.start_run(goal)
        self.goal = goal
        self._lock = threading.RLock()
        self._reviews: dict[str, str] = {}
        self._held_steps: dict[tuple[str, str | None], str] = {}

    def __enter__(self) -> "Session":
        """Enter the guarded session context."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: object | None,
    ) -> Literal[False]:
        """Leave the session; never suppress application exceptions."""
        del exc_type, exc_value, traceback
        return False

    def untrusted(self, text: str, source: str = "untrusted") -> str:
        """Register untrusted text and return a taint-labeled string."""
        return self.engine.register_untrusted(text, source, self.run_id)

    def evaluate_action(self, context: ActionContext) -> Decision:
        """Shared hard block and rule evaluation for gateway and SDK callers."""
        if context.tool.lower() in {name.lower() for name in self.policy.blocked_tools}:
            return Decision("block", 1.0, ["Tool disabled by policy"], ["BLOCKED_TOOL"])
        return self.engine.evaluate(context)

    def has_review(self, tool: str, arguments: dict[str, object]) -> bool:
        return canonical_action_hash(tool, arguments) in self._reviews

    def review_action(
        self,
        tool: str,
        arguments: dict[str, object],
        reason: str,
        step_id: str | None = None,
    ) -> tuple[str, str]:
        """A review belongs to one session. Never import approvals after reconnect."""
        digest = canonical_action_hash(tool, arguments) + (step_id or "")
        with self._lock:
            reference = self._reviews.get(digest)
            if reference is None:
                approval = self.approvals.request(self.run_id, tool, arguments, reason, step_id)
                self._reviews[digest] = approval.approval_id
                return "pending", approval.approval_id
            status = self.approvals.review_status(reference, tool, arguments, self.run_id)
            if status in {"accepted", "expired"}:
                del self._reviews[digest]
            return status, reference

    def guard(
        self,
        tool: str,
        idempotent: bool = False,
        idempotency_key: str | Callable[P, str] | None = None,
        step_id: str | None = None,
        idempotency_ttl_seconds: int | None = None,
    ) -> Callable[[Callable[P, R]], Callable[P, R]]:
        """Decorate a callable with guard and durable step lifecycle handling."""

        def decorator(function: Callable[P, R]) -> Callable[P, R]:
            @functools.wraps(function)
            def wrapped(*args: P.args, **kwargs: P.kwargs) -> R:
                resolved_key = (
                    idempotency_key(*args, **kwargs)
                    if callable(idempotency_key)
                    else idempotency_key
                )
                if resolved_key is not None and (
                    not isinstance(resolved_key, str) or not resolved_key
                ):
                    raise ValueError("Idempotency keys must be non-empty strings")
                arguments = {str(index): value for index, value in enumerate(args)}
                arguments.update({key: value for key, value in kwargs.items()})
                context = ActionContext(
                    goal=self.goal,
                    tool=tool,
                    arguments=arguments,
                    context_text="",
                    run_id=self.run_id,
                )
                binding = (canonical_action_hash(tool, arguments), resolved_key)
                held_step = self._held_steps.get(binding)
                if step_id is None and held_step is not None:
                    active_step_id = held_step
                elif step_id is None:
                    active_step_id = self.runs.add_step(
                        self.run_id,
                        tool,
                        idempotent=idempotent,
                        idempotency_key=resolved_key,
                        idempotency_ttl_seconds=idempotency_ttl_seconds,
                    )
                else:
                    existing_step = self.runs.get_step(step_id)
                    if existing_step.run_id != self.run_id or existing_step.name != tool:
                        raise ValueError("The supplied step_id must identify this tool in this run")
                    if resolved_key is not None and resolved_key != existing_step.idempotency_key:
                        raise ValueError("The supplied idempotency key does not match the step")
                    active_step_id = step_id
                step = self.runs.get_step(active_step_id)
                decision = self.evaluate_action(context)
                argument_text = " ".join(str(value) for value in arguments.values())
                taint_sources = self.engine.taint_index.detect(argument_text, self.policy)
                source = (
                    context.sources[0]
                    if context.sources
                    else (taint_sources[0] if taint_sources else None)
                )
                event_payload: dict[str, object] = {
                    "tool": tool,
                    "rule_ids": decision.rule_ids,
                    "risk_score": decision.risk_score,
                    "guard_version": decision.guard_version,
                    "policy_version": self.policy.version,
                    "action_hash": canonical_action_hash(tool, arguments),
                    "evidence_snippet": redact_text("; ".join(decision.evidence))[:240],
                    "source": source,
                }
                if self.policy.mode == "shadow" and decision.action != "allow":
                    self.events.append(
                        self.run_id,
                        "guard.shadow_decision",
                        {**event_payload, "would_do": decision.action},
                        active_step_id,
                    )
                elif decision.action == "block":
                    self.events.append(
                        self.run_id,
                        "guard.blocked",
                        {**event_payload, "reasons": decision.reasons},
                        active_step_id,
                    )
                    reason = "; ".join(decision.reasons)
                    safe_reason = reason[:240]
                    if taint_sources:
                        source_label = redact_text(taint_sources[0])[:80] or "untrusted"
                        safe_reason = (
                            f"blocked: argument originated from untrusted source '{source_label}'"
                        )
                    raise ActionBlocked(reason, safe_reason)
                elif decision.action == "hold" or held_step == active_step_id:
                    if "FAILSAFE" in decision.rule_ids:
                        raise ActionBlocked("Guard unavailable")
                    self._held_steps[binding] = active_step_id
                    status, reference = self.review_action(
                        tool, arguments, "; ".join(decision.reasons), active_step_id
                    )
                    if status != "accepted":
                        self.events.append(
                            self.run_id,
                            "guard.held",
                            {**event_payload, "approval_id": reference, "status": status},
                            active_step_id,
                        )
                        if status == "pending":
                            raise ApprovalPending(reference)
                        raise ApprovalDenied(f"Approval {status}")
                    self._held_steps.pop(binding, None)
                self.runs.begin_step(active_step_id)
                token: Token[tuple[str, str | None] | None] = _active_step.set(
                    (active_step_id, step.idempotency_key)
                )
                try:
                    result = function(*args, **kwargs)
                except Exception as exc:
                    self.runs.fail_step(active_step_id, str(exc))
                    raise
                finally:
                    _active_step.reset(token)
                if taint_sources:
                    for output_text in _string_values(result):
                        for taint_source in taint_sources:
                            self.engine.taint_index.register(output_text, taint_source, self.run_id)
                self.runs.complete_step(active_step_id, result)
                return result

            return wrapped

        return decorator


def guard(function: Callable[P, R]) -> Callable[P, R]:
    """Compatibility decorator that leaves a function unchanged."""
    return function
