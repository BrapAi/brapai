"""Durable session and guard decorator SDK."""

import functools
import threading
from collections.abc import Callable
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
from brapai.guard.types import ActionContext
from brapai.redact import redact_text
from brapai.runs import RunManager
from brapai.store import Durability

P = ParamSpec("P")
R = TypeVar("R")


class ActionBlocked(RuntimeError):
    """An action was blocked by the guard."""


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
        return str(self.engine.register_untrusted(text, source, self.run_id))

    def guard(
        self,
        tool: str,
        idempotent: bool = False,
        idempotency_key: str | None = None,
    ) -> Callable[[Callable[P, R]], Callable[P, R]]:
        """Decorate a callable with guard and Phase 1 step lifecycle handling."""

        def decorator(function: Callable[P, R]) -> Callable[P, R]:
            @functools.wraps(function)
            def wrapped(*args: P.args, **kwargs: P.kwargs) -> R:
                arguments = {str(index): value for index, value in enumerate(args)}
                arguments.update({key: value for key, value in kwargs.items()})
                context = ActionContext(
                    goal=self.goal,
                    tool=tool,
                    arguments=arguments,
                    context_text="",
                    run_id=self.run_id,
                )
                step_id = self.runs.add_step(
                    self.run_id,
                    tool,
                    idempotent=idempotent,
                    idempotency_key=idempotency_key,
                )
                decision = self.engine.evaluate(context)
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
                        step_id,
                    )
                elif decision.action == "block":
                    self.events.append(
                        self.run_id,
                        "guard.blocked",
                        {**event_payload, "reasons": decision.reasons},
                        step_id,
                    )
                    raise ActionBlocked("; ".join(decision.reasons))
                elif decision.action == "hold":
                    approval = self.approvals.request(
                        self.run_id,
                        tool,
                        arguments,
                        "; ".join(decision.reasons),
                        step_id,
                    )
                    self.events.append(
                        self.run_id,
                        "guard.held",
                        {**event_payload, "approval_id": approval.approval_id},
                        step_id,
                    )
                    raise ApprovalPending(approval.approval_id)
                self.runs.begin_step(step_id)
                try:
                    result = function(*args, **kwargs)
                except Exception as exc:
                    self.runs.fail_step(step_id, str(exc))
                    raise
                self.runs.complete_step(step_id, result)
                return result

            return wrapped

        return decorator


def guard(function: Callable[P, R]) -> Callable[P, R]:
    """Compatibility decorator that leaves a function unchanged."""
    return function
