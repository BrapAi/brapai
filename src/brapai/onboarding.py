"""Read-only user-profile discovery and MCP configuration previews."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from brapai.gateway import read_settings

HOSTS = {
    "codex": (("codex",), ".codex/config.toml"),
    "claude": (("claude",), ".claude.json"),
    "cursor": (("cursor-agent", "cursor"), ".cursor/mcp.json"),
    "antigravity": (("agy", "antigravity"), ".gemini/config/mcp_config.json"),
    "copilot": (("copilot",), ".copilot/mcp-config.json"),
    "gemini": (("gemini",), ".gemini/settings.json"),
    "kiro": (("kiro", "kiro-cli"), ".kiro/settings/mcp.json"),
}

FORMATS = ("vscode", "zed", "stdio", "mcp-json")


def profile(host: str) -> Path:
    if host == "codex" and os.getenv("CODEX_HOME"):
        return Path(os.environ["CODEX_HOME"]) / "config.toml"
    if host == "claude" and os.getenv("CLAUDE_CONFIG_DIR"):
        return Path(os.environ["CLAUDE_CONFIG_DIR"]) / ".claude.json"
    return Path.home() / HOSTS[host][1]


def binaries(host: str) -> list[str]:
    found: dict[str, str] = {}
    for name in HOSTS[host][0]:
        for folder in os.get_exec_path():
            if not os.path.isabs(folder):
                continue
            match = shutil.which(os.path.join(folder, name))
            if match and os.path.isabs(match):
                found.setdefault(os.path.normcase(match), match)
    return list(found.values())


def version(binary: str) -> str | None:
    try:
        probe = subprocess.run(  # noqa: S603
            [binary, "--version"], timeout=5, capture_output=True, stdin=subprocess.DEVNULL
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if probe.returncode:
        return None
    match = re.search(rb"\b\d+\.\d+(?:\.\d+)*(?:-[\w.-]+)?", probe.stdout[:512])
    return match[0].decode("ascii") if match else None


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate host configuration fields")
    return data


def parse_profile(host: str, raw: str) -> tuple[dict[str, Any], str]:
    if host == "codex":
        if sys.version_info >= (3, 11):
            import tomllib
        else:
            import tomli as tomllib
        data = tomllib.loads(raw or "")
        group = "mcp_servers"
    else:
        data = json.loads(raw, object_pairs_hook=_unique_fields) if raw.strip() else {}
        group = "mcpServers"
    if not isinstance(data, dict) or not isinstance(data.get(group, {}), dict):
        raise ValueError("Invalid server map")
    return data, group


def entry(host: str, target: Path, name: str = "brapai") -> dict[str, Any] | None:
    """Never return unrelated host settings to the CLI."""
    try:
        raw = target.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return None
    data, group = parse_profile(host, raw)
    servers = data.get(group, {})
    if name not in servers:
        return None
    if not isinstance(servers[name], dict):
        raise ValueError("Invalid BrapAI entry")
    return dict(servers[name])


def preview(
    host: str, gateway: Path, current: dict[str, Any] | None, name: str = "brapai"
) -> dict[str, Any]:
    validate_name(name)
    if find_spec("mcp") is None:
        raise ValueError("Install brapai[mcp] before preparing a connection")
    config = gateway.resolve(strict=True)
    try:
        settings, _ = read_settings(config)
    except (ValueError, OSError, TypeError, ImportError):
        raise ValueError("Cannot validate gateway configuration or policy") from None
    spec: dict[str, Any] = {
        "command": sys.executable,
        "args": ["-I", "-m", "brapai.gateway", str(config)],
    }
    if host == "copilot":
        spec.update(type="local", tools=sorted(settings.tools))
    if host == "vscode":
        spec.update(type="stdio")
    if host == "codex":
        fragment = f"[mcp_servers.{name}]\n" + "\n".join(
            f"{key} = {json.dumps(value, ensure_ascii=False)}" for key, value in spec.items()
        )
    elif host == "stdio":
        fragment = json.dumps(spec, indent=2)
    else:
        group = {"vscode": "servers", "zed": "context_servers"}.get(host, "mcpServers")
        fragment = json.dumps({group: {name: spec}}, indent=2)
    change = "add" if current is None else "unchanged" if current == spec else "conflict"
    return {
        "change": "template" if host in FORMATS else change,
        "fragment": fragment,
        "routes": sorted(settings.tools),
        "permissions": "Start gateway and configured downstream process, write local SQLite.",
        "unmanaged": "Native host tools and any routes outside this gateway.",
    }


def validate_name(name: str) -> None:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", name):
        raise ValueError("Use 1-64 letters, digits, underscores or hyphens for the server name")


def report(args: argparse.Namespace) -> int:
    name = getattr(args, "name", "brapai")
    validate_name(name)
    hosts = list(HOSTS)
    if args.command == "connect":
        hosts = [*HOSTS, *FORMATS] if args.host == "all" else [args.host]
    rows = []
    failed = False
    for host in hosts:
        paths = binaries(host) if host in HOSTS else []
        target = profile(host) if host in HOSTS else None
        row: dict[str, Any] = {
            "host": host,
            "name": name,
            "executables": paths,
            "detected": bool(paths),
            "profile": str(target) if target else None,
            "live_verified": False,
        }
        if args.command == "discover":
            if args.versions:
                row["version"] = version(paths[0]) if paths else None
        else:
            try:
                current = entry(host, target, name) if target else None
                row["registration"] = "present" if current is not None else "absent"
                if target is None:
                    row["registration"] = "unchecked"
                if args.command == "connect":
                    row.update(preview(host, args.gateway, current, name))
                    failed |= row["change"] == "conflict"
            except (OSError, ValueError, ImportError):
                row["error"] = "Check host profile, gateway, policy and brapai[mcp] installation"
                failed = True
        rows.append(row)
    if args.json:
        print(json.dumps({"version": 1, "read_only": True, "hosts": rows}))
    else:
        print("Read-only inspection. Live connections have not been tested.")
        for row in rows:
            print(row["host"], row["executables"] or "missing from PATH", row["profile"])
            for field in (
                "version",
                "registration",
                "error",
                "change",
                "routes",
                "permissions",
                "unmanaged",
                "fragment",
            ):
                if field in row:
                    print("  ", field, row[field])
    return int(failed)
