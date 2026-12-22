"""Strict versioned JSON policy loading and validation."""

import json
import math
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Literal

DurabilityMode = Literal["strict", "balanced"]


@dataclass(frozen=True, slots=True)
class Policy:
    """A validated guard policy."""

    version: int = 1
    mode: str = "enforce"
    strict_mode: bool = True
    allowed_recipient_domains: list[str] = field(default_factory=lambda: ["example.com"])
    destination_allowlist: list[str] = field(default_factory=list)
    parameter_allowlist: dict[str, list[str]] = field(default_factory=dict)
    blocked_tools: list[str] = field(default_factory=list)
    approval_required_tools: list[str] = field(
        default_factory=lambda: ["send_email", "http_post", "write_file", "execute", "payment"]
    )
    protected_paths: list[str] = field(
        default_factory=lambda: ["C:\\Windows\\*", "/etc/*", "/usr/*", "/System/*"]
    )
    max_amount_without_approval: float = 100.0
    sensitive_keywords: list[str] = field(default_factory=lambda: ["invoice", "payment"])
    capability_map: dict[str, list[str]] = field(
        default_factory=lambda: {
            "invoice": [
                "read_file",
                "write_file",
                "send_email",
                "delete_file",
                "http_post",
                "execute",
                "payment",
            ]
        }
    )
    max_steps_per_run: int = 100
    max_repeat_action: int = 5
    budget_limit: float = 1000.0
    approval_ttl_seconds: int = 3600
    durability: DurabilityMode = "strict"
    checkpoint_interval: int = 500

    def approved_tools(self) -> list[str]:
        """Return tools that require explicit approval."""
        return list(self.approval_required_tools)


def default_policy() -> Policy:
    """Return a safe built-in policy."""
    return Policy()


def validate_policy_data(data: Any) -> Policy:
    """Validate an object and return a strict Policy instance."""
    if not isinstance(data, dict):
        raise PolicyError("Policy must be a JSON object")
    required_types: dict[str, Any] = {
        "version": int,
        "mode": str,
        "strict_mode": bool,
        "allowed_recipient_domains": list,
        "destination_allowlist": list,
        "parameter_allowlist": dict,
        "blocked_tools": list,
        "approval_required_tools": list,
        "protected_paths": list,
        "max_amount_without_approval": (int, float),
        "sensitive_keywords": list,
        "capability_map": dict,
        "max_steps_per_run": int,
        "max_repeat_action": int,
        "budget_limit": (int, float),
        "approval_ttl_seconds": int,
        "durability": str,
        "checkpoint_interval": int,
    }
    defaults = default_policy()
    defaults_dict = {item.name: getattr(defaults, item.name) for item in fields(defaults)}
    if set(data) - defaults_dict.keys() - {"_comment"}:
        raise PolicyError("Unknown policy field. Check the policy spelling and version")
    merged = dict(defaults_dict)
    merged.update(data)
    for key, expected in required_types.items():
        if key not in merged:
            raise PolicyError(f"Missing policy field: {key}")
        if not isinstance(merged[key], expected) or (
            isinstance(merged[key], bool) and expected is not bool
        ):
            raise PolicyError(f"Policy field '{key}' has the wrong type")
    if merged["version"] != defaults.version:
        raise PolicyError("Unsupported policy version")
    if merged["approval_ttl_seconds"] < 1:
        raise PolicyError("Approval duration must be positive")
    for key in ("budget_limit", "max_amount_without_approval"):
        value = merged[key]
        if value < 0 or (isinstance(value, float) and not math.isfinite(value)):
            raise PolicyError(f"Policy field '{key}' must be finite and non-negative")
    if merged["mode"] not in ("enforce", "shadow"):
        raise PolicyError("Policy field 'mode' must be 'enforce' or 'shadow'")
    if merged["durability"] not in ("strict", "balanced"):
        raise PolicyError("Policy field 'durability' must be 'strict' or 'balanced'")
    if isinstance(merged["checkpoint_interval"], bool) or merged["checkpoint_interval"] < 1:
        raise PolicyError("Policy field 'checkpoint_interval' must be a positive integer")
    if any(
        not isinstance(keyword, str)
        or not isinstance(tools, list)
        or not all(isinstance(tool, str) for tool in tools)
        for keyword, tools in merged["capability_map"].items()
    ):
        raise PolicyError("Policy field 'capability_map' must map strings to string lists")
    for tool_list in (
        merged["allowed_recipient_domains"],
        merged["destination_allowlist"],
        merged["blocked_tools"],
        merged["approval_required_tools"],
        merged["protected_paths"],
        merged["sensitive_keywords"],
    ):
        if not all(isinstance(item, str) for item in tool_list):
            raise PolicyError("Policy string lists may contain only strings")
    if any(
        not isinstance(key, str)
        or not isinstance(values, list)
        or not all(isinstance(v, str) for v in values)
        for key, values in merged["parameter_allowlist"].items()
    ):
        raise PolicyError("Policy field 'parameter_allowlist' must map strings to string lists")
    if merged["max_steps_per_run"] < 1 or merged["max_repeat_action"] < 1:
        raise PolicyError("Step and repeat limits must be positive")
    return Policy(**{key: merged[key] for key in defaults_dict})


class PolicyError(ValueError):
    """A policy is invalid or cannot be used safely."""


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise PolicyError("Duplicate fields in policy")
    return result


def load_policy(path: str | Path) -> Policy:
    """Load and strictly validate a JSON policy file."""
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle, object_pairs_hook=_unique_fields)
    except (OSError, json.JSONDecodeError) as exc:
        raise PolicyError(f"Cannot load policy: {exc}") from exc
    return validate_policy_data(data)


def init_policy(path: str | Path) -> None:
    """Write a commented-style example JSON policy."""
    policy = default_policy()
    data = {"_comment": "BrapAI default guard policy"}
    data.update({item.name: getattr(policy, item.name) for item in fields(policy)})
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with open(destination, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, sort_keys=True)
        handle.write("\n")


def explain_policy(path: str | Path) -> str:
    """Explain a policy in plain English."""
    policy = load_policy(path)
    mode = "Observe only" if policy.mode == "shadow" else "Enforce decisions"
    return (
        f"{mode}. Strict unknown-tool mode is {'on' if policy.strict_mode else 'off'}. "
        f"Approval is required for: {', '.join(policy.approved_tools()) or 'none'}. "
        f"Durability is {policy.durability}; checkpoints are verified every "
        f"{policy.checkpoint_interval} events."
    )


def PolicyFromFile(path: str | Path) -> Policy:
    """Compatibility alias for loading a policy."""
    return load_policy(path)
