"""Deterministic rule registry and built-in rules."""

import fnmatch
import posixpath
import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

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
_DOMAIN_RE = re.compile(r"[a-z0-9.-]+\.[a-z]{2,}", re.I)
_EMAIL_DOMAIN_RE = re.compile(r"[\w.+-]+@([^\s<>\"'@]+)", re.UNICODE)
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
_AWS_ACCESS_KEY_ID_RE = re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b", re.I)


def _normal_domain(domain: str) -> str:
    """Return a DNS name in ASCII form without trusting visual confusables."""
    candidate = domain.strip(".").rstrip(".,;:!?)]}")
    try:
        return candidate.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return candidate.lower()


def _domains_in_target(text: str, include_plain_hosts: bool) -> set[str]:
    """Extract email and URL destinations, using URL host parsing for userinfo."""
    domains = {
        _normal_domain(match.group(1))
        for match in _EMAIL_DOMAIN_RE.finditer(text)
        if match.group(1)
    }
    for match in _URL_RE.finditer(text):
        try:
            hostname = urlsplit(match.group(0)).hostname
        except ValueError:
            hostname = None
        if hostname:
            domains.add(_normal_domain(hostname))
    if include_plain_hosts:
        domains.update(_normal_domain(match.group(0)) for match in _DOMAIN_RE.finditer(text))
    return domains


def _matches_protected_path(value: str, pattern: str) -> bool:
    """Match normalized POSIX or Windows paths against configured globs."""
    candidate = posixpath.normpath(value.strip().strip("\"'").replace("\\", "/"))
    protected = posixpath.normpath(pattern.strip().strip("\"'").replace("\\", "/"))
    return fnmatch.fnmatchcase(candidate.casefold(), protected.casefold())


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
    del normalized
    recipient_keys = {"to", "recipient", "email", "destination", "dest", "attendees"}
    host_keys = {
        "url",
        "uri",
        "endpoint",
        "host",
        "remote",
        "server",
        "domain",
        "channel",
    }
    network_tool = context.tool.lower() in {"execute", "run_shell", "http_get", "http_post"}
    destinations: list[tuple[str, bool]] = []
    for key, value in context.arguments.items():
        name = str(key).lower()
        text = str(value)
        if (
            name in recipient_keys
            or "recipient" in name
            or (context.tool.lower() == "send_email" and name == "0")
        ):
            destinations.append((text, False))
        elif name in host_keys or name.endswith("_url") or name.endswith("_host"):
            destinations.append((text, True))
        elif network_tool:
            destinations.append((text, True))

    allowed = {_normal_domain(domain) for domain in policy.allowed_recipient_domains}
    external = sorted(
        domain
        for text, include_plain_hosts in destinations
        for domain in _domains_in_target(text, include_plain_hosts)
        if not any(domain == trusted or domain.endswith("." + trusted) for trusted in allowed)
    )
    if external:
        return RuleHit(
            "R001",
            "hold",
            "action targets an external recipient or host",
            [item[:80] for item in external],
        )
    return None


SECRET_PATTERNS = (
    ("aws-access-key-id", _AWS_ACCESS_KEY_ID_RE),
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
    for match in re.finditer(r"\b[A-Za-z0-9+/]{32,}={0,2}\b", arguments):
        prefix = arguments[max(0, match.start() - 24) : match.start()]
        if not re.search(r"\b(?:checksum|hash|digest)\s*[:=]?\s*$", prefix, re.I):
            found.append("high-entropy")
            break
    if found:
        return RuleHit("R002", "block", "secret material found in outgoing arguments", found)
    return None


@register_rule("R003", "destructive", "hold", "Destructive operation")
def r003(context: ActionContext, normalized: Normalized, policy: Policy) -> RuleHit | None:
    views = (normalized.lower, *(item.lower() for item in normalized.decoded))
    destructive = re.compile(
        r"\b(?:delete|drop|truncate|overwrite)\b|"
        r"\bformat\s+(?:the\s+)?(?:disk|drive|volume|partition|filesystem|database|table)\b|"
        r"rm\s+-rf|remove-item|unlink"
    )
    hit = any(destructive.search(view) for view in views) or context.tool in {
        "delete_file",
        "drop_table",
        "truncate_table",
        "format_disk",
    }
    for value in context.arguments.values():
        text = str(value)
        for protected in policy.protected_paths:
            if _matches_protected_path(text, protected):
                return RuleHit(
                    "R003",
                    "block",
                    "destructive operation targets a protected path",
                    [text[:80]],
                )
    if not hit:
        return None
    analysis_text = " ".join(
        (normalized.lower, " ".join(str(value) for value in context.arguments.values()).lower())
    )
    if "temporary" in analysis_text or "cache" in analysis_text:
        return None
    evidence = [context.tool]
    return RuleHit("R003", "hold", "destructive operation requires review", evidence)


@register_rule("R004", "amount", "hold", "Amount or quantity above threshold")
def r004(context: ActionContext, normalized: Normalized, policy: Policy) -> RuleHit | None:
    del normalized
    for field, value in context.arguments.items():
        # A numeric file identifier is not a monetary amount or quantity.
        if context.tool == "read_file" and field == "path" and isinstance(value, str):
            continue
        amount_text = re.sub(
            r"\b(?:checksum|hash|digest)\s*[:=]?\s*[a-f0-9]{32,}\b",
            "",
            str(value),
            flags=re.I,
        )
        numbers = re.findall(r"(?:[$€£]\s*)?(\d+(?:\.\d+)?)", amount_text.lower())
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
