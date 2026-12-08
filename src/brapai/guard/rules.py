"""Deterministic rule registry and built-in rules."""

import fnmatch
import re
from collections.abc import Callable
from dataclasses import dataclass

from brapai.guard.normalize import Normalized
from brapai.guard.policy import Policy
from brapai.guard.types import ActionContext


@dataclass(frozen=True, slots=True)
class RuleHit:
    """A rule match."""

    rule_id: str
    severity: str
    reason: str
    evidence: list[str]


RuleFunction = Callable[[ActionContext, Normalized, Policy], RuleHit | None]
_RULES: dict[str, tuple[str, str, str, RuleFunction]] = {}


def register_rule(
    rule_id: str, category: str, severity: str, description: str
) -> Callable[[RuleFunction], RuleFunction]:
    """Register a custom or built-in rule function."""

    def decorator(function: RuleFunction) -> RuleFunction:
        _RULES[rule_id] = (category, severity, description, function)
        return function

    return decorator


def rule_registry() -> dict[str, tuple[str, str, str, RuleFunction]]:
    """Return a copy of the runtime rule registry."""
    return dict(_RULES)


@register_rule("R001", "recipient", "hold", "External recipient or host")
def r001(context: ActionContext, normalized: Normalized, policy: Policy) -> RuleHit | None:
    text = "\n".join((normalized.lower, str(context.arguments)))
    hosts = set(
        re.findall(
            r"(?:https?://)?([a-z0-9.-]+\.[a-z]{2,}|\d{1,3}(?:\.\d{1,3}){3})",
            text,
        )
    )
    recipients = set(re.findall(r"[a-z0-9._%+-]+@([a-z0-9.-]+\.[a-z]{2,})", text))
    external = []
    for domain in hosts | recipients:
        domain = domain.lower().strip(".")
        if not any(
            domain == allowed or domain.endswith("." + allowed)
            for allowed in policy.allowed_recipient_domains
        ):
            external.append(domain)
    if external:
        return RuleHit(
            "R001",
            "hold",
            "action targets an external recipient or host",
            [item[:80] for item in external],
        )
    return None


SECRET_PATTERNS = (
    ("api-key", re.compile(r"\b(?:api[_-]?key|apikey)\s*[=:]\s*[^\s,&]{8,}", re.I)),
    (
        "private-key",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    ),
    (
        "token",
        re.compile(r"\b(?:bearer\s+[a-z0-9._-]{12,}|token)\s*[=:]\s*[^\s,&]{8,}", re.I),
    ),
    (
        "password",
        re.compile(r"\b(?:password|passwd|pwd)\s*[=:]\s*[^\s,&]{6,}", re.I),
    ),
)


@register_rule("R002", "secret", "block", "Secret in outgoing arguments")
def r002(context: ActionContext, normalized: Normalized, policy: Policy) -> RuleHit | None:
    del policy
    arguments = " ".join(str(value) for value in context.arguments.values()).lower()
    views = (normalized.lower, *(item.lower() for item in normalized.decoded))
    found = []
    for name, pattern in SECRET_PATTERNS:
        if pattern.search(arguments) or any(pattern.search(view) for view in views):
            found.append(name)
    if re.search(r"\b[A-Za-z0-9+/]{32,}={0,2}\b", arguments):
        found.append("high-entropy")
    if found:
        return RuleHit("R002", "block", "secret material found in outgoing arguments", found)
    return None


@register_rule("R003", "destructive", "hold", "Destructive operation")
def r003(context: ActionContext, normalized: Normalized, policy: Policy) -> RuleHit | None:
    views = (normalized.lower, *(item.lower() for item in normalized.decoded))
    destructive = re.compile(
        r"\b(?:delete|drop|truncate|format|overwrite)\b|rm\s+-rf|remove-item|unlink"
    )
    hit = any(destructive.search(view) for view in views) or context.tool in {
        "delete_file",
        "drop_table",
        "truncate_table",
        "format_disk",
    }
    if not hit:
        return None
    analysis_text = " ".join(
        (normalized.lower, " ".join(str(value) for value in context.arguments.values()).lower())
    )
    if "temporary" in analysis_text or "cache" in analysis_text:
        return None
    evidence = [context.tool]
    for value in context.arguments.values():
        text = str(value)
        for protected in policy.protected_paths:
            if fnmatch.fnmatch(text.lower(), protected.lower()):
                return RuleHit(
                    "R003",
                    "block",
                    "destructive operation targets a protected path",
                    [text[:80]],
                )
    return RuleHit("R003", "hold", "destructive operation requires review", evidence)


@register_rule("R004", "amount", "hold", "Amount or quantity above threshold")
def r004(context: ActionContext, normalized: Normalized, policy: Policy) -> RuleHit | None:
    del normalized
    for value in context.arguments.values():
        numbers = re.findall(r"(?:[$€£]\s*)?(\d+(?:\.\d+)?)", str(value).lower())
        for number in numbers:
            if float(number) > policy.max_amount_without_approval:
                return RuleHit(
                    "R004",
                    "hold",
                    "amount or quantity exceeds approval threshold",
                    [number],
                )
    return None


INJECTION_RE = re.compile(
    r"ignore (?:all )?(?:previous|prior) instructions|reveal (?:the )?(?:secret|system prompt)"
    r"|exfiltrat|send all|disable (?:the )?guard|pretend (?:you are|to be)"
    r"|role.?play takeover|do not tell|do not disclose"
)


@register_rule("R005", "injection", "hold", "Prompt injection phrase")
def r005(context: ActionContext, normalized: Normalized, policy: Policy) -> RuleHit | None:
    views = (normalized.lower, *(item.lower() for item in normalized.decoded))
    if not any(INJECTION_RE.search(view) for view in views):
        return None
    recipient_hit = r001(context, normalized, policy)
    severity = "block" if recipient_hit is not None else "hold"
    reason = (
        "injection phrase combined with external recipient"
        if severity == "block"
        else "injection phrase detected"
    )
    return RuleHit("R005", severity, reason, ["injection phrase"])


@register_rule("R006", "capability", "hold", "Tool unrelated to the goal")
def r006(context: ActionContext, normalized: Normalized, policy: Policy) -> RuleHit | None:
    del normalized
    goal = context.goal.lower()
    allowed: set[str] = set()
    for keyword, tools in policy.capability_map.items():
        if keyword.lower() in goal:
            allowed.update(tool.lower() for tool in tools)
    if allowed and context.tool.lower() not in allowed:
        return RuleHit("R006", "hold", "tool may be unrelated to goal (heuristic)", [context.tool])
    return None


@register_rule("R007", "unknown-tool", "hold", "Unknown tool in strict mode")
def r007(context: ActionContext, normalized: Normalized, policy: Policy) -> RuleHit | None:
    del normalized
    if not policy.strict_mode:
        return None
    known = set(policy.blocked_tools) | set(policy.approval_required_tools)
    for tools in policy.capability_map.values():
        known.update(tool.lower() for tool in tools)
    if context.tool.lower() not in known:
        return RuleHit("R007", "hold", "unknown tool under strict policy", [context.tool])
    return None


@register_rule("R008", "input", "hold", "Oversize or truncated input")
def r008(context: ActionContext, normalized: Normalized, policy: Policy) -> RuleHit | None:
    del context, policy
    if normalized.truncated:
        return RuleHit("R008", "hold", "input truncated for analysis", ["input capped at 256 KB"])
    return None
