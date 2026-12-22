"""Async, transport-independent execution for a single local agent run."""

import asyncio
import hashlib
import json
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from brapai.guard.policy import Policy
from brapai.guard.taint import TaintIndex
from brapai.guard.types import ActionContext
from brapai.runs import OperationReserved
from brapai.sdk import Session


@dataclass(frozen=True)
class Reply:
    value: Any
    text: str = ""
    failed: bool = False


@dataclass(frozen=True)
class Stop:
    code: str
    reason: str
    reference: str | None = None


def _digest(tool: str, args: dict[str, object]) -> str:
    return hashlib.sha256(json.dumps([tool, args], sort_keys=True).encode()).hexdigest()


class Runtime:
    """One session per connection. Only the short decision phase is serialized."""

    def __init__(
        self,
        goal: str,
        database: Path,
        policy: Policy,
        tools: dict[str, str | None],
        destinations: dict[str, str] | None = None,
        operation_scope: str = "default",
    ):
        if policy.mode != "enforce":
            raise ValueError("Runtime requires an enforcing policy")
        # Authorize arguments explicitly. Never exempt approved values from content checks.
        self.destinations = destinations or {}
        self.allowed = policy.destination_allowlist
        if bool(self.allowed) != bool(self.destinations):
            raise ValueError("Configure both destination fields and destination_allowlist")
        self.policy = replace(policy, parameter_allowlist={}, destination_allowlist=[])
        self.session = Session(goal, database, self.policy, durability="strict")
        self.session.engine.taint_index = TaintIndex()
        self.limits = policy.parameter_allowlist
        self.tools = dict(tools)
        self.lock = threading.Lock()
        self.slots = asyncio.Semaphore(8)
        self.operation_scope = operation_scope
        if any(self.tools.values()):
            self.session.runs.enable_operations()

    def _existing(self, key: str, action: str) -> Stop | None:
        record = self.session.runs.operation(key)
        if record is None:
            return None
        digest, previous, status = record
        if digest != action:
            return Stop("BLOCK", "Operation key already bound to another action")
        code = {"done": "DUPLICATE", "running": "IN_PROGRESS"}.get(status, "UNCERTAIN")
        return Stop(code, "Operation already recorded", previous)

    def _prepare(self, tool: str, args: dict[str, object]) -> Stop | str:
        with self.lock:
            return self._authorize(tool, args)

    def _register(self, text: str, source: str) -> None:
        with self.lock:
            self.session.untrusted(text, source)

    def _authorize(self, tool: str, args: dict[str, object]) -> Stop | str:
        s = self.session
        started = time.perf_counter()
        if tool not in self.tools:
            return Stop("BLOCK", "Tool unavailable")
        for name, allowed in self.limits.items():
            if name in args and (not isinstance(args[name], str) or args[name] not in allowed):
                return Stop("BLOCK", "Parameter outside allowed values")
        field = self.tools[tool]
        if tool in self.destinations and args.get(self.destinations[tool]) not in self.allowed:
            return Stop("BLOCK", "Destination outside allowed values")
        key = None
        if field:
            value = args.get(field)
            if not isinstance(value, str) or not value.strip():
                return Stop("BLOCK", "Missing operation key")
            key = _digest(tool, {"scope": self.operation_scope, "operation": value})
        action = _digest(tool, args)
        if key and (existing := self._existing(key, action)):
            return existing
        decision = s.evaluate_action(ActionContext(s.goal, tool, args, run_id=s.run_id))
        rules = decision.rule_ids
        if decision.action == "block":
            return Stop("BLOCK", "Policy denied action " + ",".join(rules))
        if "FAILSAFE" in rules:
            return Stop("HOLD", "Policy evaluation unavailable")
        if (
            decision.action == "hold"
            or s.has_review(tool, args)
            or tool.lower() in {t.lower() for t in self.policy.approval_required_tools}
        ):
            status, approval = s.review_action(tool, args, "Review required " + ",".join(rules))
            if status == "pending":
                return Stop("HOLD", "Review required before execution", approval)
            if status != "accepted":
                return Stop("BLOCK", f"Approval {status}", approval)
        audit = {
            "tool": tool,
            "rules": rules,
            "prepare_ms": round((time.perf_counter() - started) * 1000, 3),
        }
        try:
            return s.runs.reserve_operation(s.run_id, tool, key, action, audit)
        except OperationReserved:
            return self._existing(key or "", action) or Stop("UNCERTAIN", "Check reservation")

    async def stopped(self, tool: str, stop: Stop) -> Stop:
        await asyncio.to_thread(
            self.session.events.append,
            self.session.run_id,
            "runtime.stopped",
            {
                "tool": tool if tool in self.tools else "unknown",
                "code": stop.code,
                "reason": stop.reason,
                "ref": stop.reference,
            },
        )
        return stop

    async def execute(
        self,
        tool: str,
        arguments: dict[str, object],
        dispatch: Callable[[dict[str, object]], Awaitable[Reply]],
    ) -> Reply | Stop:
        args = json.loads(json.dumps(arguments, allow_nan=False))
        s = self.session
        async with self.slots:
            result = await asyncio.to_thread(self._prepare, tool, args)
            if isinstance(result, Stop):
                return await self.stopped(tool, result)
            started = time.perf_counter()
            try:
                reply = await asyncio.wait_for(dispatch(args), timeout=30)
                elapsed = round((time.perf_counter() - started) * 1000, 3)
                if reply.text:
                    await asyncio.to_thread(self._register, reply.text, f"{tool}/{result}")
                if reply.failed:
                    await asyncio.to_thread(s.runs.fail_step, result, "Downstream tool error")
                else:
                    await asyncio.to_thread(s.runs.complete_step, result, {"dispatch_ms": elapsed})
                return reply
            except (Exception, asyncio.CancelledError) as exc:
                await asyncio.shield(asyncio.to_thread(s.runs.mark_uncertain, result))
                if isinstance(exc, asyncio.CancelledError):
                    raise
                return Stop("UNCERTAIN", "Review outcome before retrying", result)
