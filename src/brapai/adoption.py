"""Opt-in per-host setup with a non-executing plan and a verified stdio connection."""

import argparse
import asyncio
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from brapai import __version__
from brapai.gateway import catalog_tools, read_settings
from brapai.onboarding import entry, parse_profile, profile, validate_name

PROJECT_TOOLS = ["dependency_groups", "project_summary"]


def _project(project: Path) -> tuple[Path, dict[str, str]]:
    path = project / "pyproject.toml" if project.is_dir() else project
    path = path.resolve(strict=True)
    if path.name != "pyproject.toml" or not path.is_file():
        raise ValueError("Expected pyproject.toml")
    config = {
        "goal": "Inspect Python project",
        "tools": dict.fromkeys(PROJECT_TOOLS),
        "command": sys.executable,
        "args": ["-I", "-m", "brapai.project_mcp", str(path)],
        "database": "history.sqlite",
        "policy": "policy.json",
    }
    files = {
        "gateway.json": json.dumps(config, indent=2),
        "policy.json": json.dumps({"capability_map": {"project": PROJECT_TOOLS}}, indent=2),
    }
    digest = hashlib.sha256(json.dumps(files).encode()).hexdigest()
    folder = Path.home() / ".brapai" / "routes" / digest
    return folder / "gateway.json", files


def _ensure_files(folder: Path, files: dict[str, str], apply: bool) -> None:
    if not files:
        return
    if folder.is_symlink():
        raise ValueError("Unexpected route link")
    if not folder.exists():
        if not apply:
            return
        folder.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        # A failed write must not leave a partial route that blocks every retry.
        with tempfile.TemporaryDirectory(dir=folder.parent) as staging:
            for name, content in files.items():
                (Path(staging) / name).write_text(content, encoding="utf-8")
            try:
                Path(staging).rename(folder)
            except OSError:
                if not folder.is_dir() or folder.is_symlink():
                    raise
            else:
                return
    for name, content in files.items():
        path = folder / name
        if path.is_symlink() or path.read_text(encoding="utf-8") != content:
            raise ValueError("Managed gateway changed")


async def _probe(spec: dict[str, Any], names: list[str]) -> None:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=spec["command"], args=spec["args"])
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        info = (await client.initialize()).serverInfo
        if info.name != "brapai" or info.version != __version__:
            raise ValueError("Unexpected MCP server")
        if sorted(tool.name for tool in await catalog_tools(client)) != names:
            raise ValueError("Tool list mismatch")


def _read(path: Path) -> bytes | None:
    if path.is_symlink():
        raise ValueError("Refusing linked profile")
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _merge(host: str, raw: bytes | None, name: str, spec: dict[str, Any]) -> bytes:
    text = (raw or b"").decode("utf-8-sig")
    data, group = parse_profile(host, text)
    if name in data.get(group, {}):
        raise ValueError("Existing entry")
    if host == "codex":
        body = "\n".join(f"{k} = {json.dumps(v, ensure_ascii=False)}" for k, v in spec.items())
        result = (raw or b"") + f"\n[{group}.{name}]\n{body}\n".encode()
    else:
        data.setdefault(group, {})[name] = spec
        result = (json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()
    parsed, _ = parse_profile(host, result.decode("utf-8-sig"))
    if parsed[group][name] != spec:
        raise ValueError("Profile validation failed")
    return result


def _commit(target: Path, before: bytes | None, content: bytes) -> None:
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = target.with_name(target.name + ".brapai.lock")
    lock.touch(exist_ok=False)
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
            tmp = Path(f.name)
            try:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            except OSError:
                f.close()
                tmp.unlink(missing_ok=True)
                raise
        try:
            if _read(target) != before:
                raise ValueError("Profile changed during verification")
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
    finally:
        lock.unlink(missing_ok=True)


def setup(args: argparse.Namespace) -> int:
    """The caller must authorize both process launch and registration before --apply."""
    row: dict[str, Any] = {
        "host": args.host,
        "name": args.name,
        "version": __version__,
        "gateway_verified": False,
        "profile_changed": False,
    }

    def finish(state: str, code: int = 0) -> int:
        hints = {
            "invalid_configuration": "Check pyproject.toml or the reviewed gateway files.",
            "profile_error": "Check the selected profile format and file permissions.",
            "verification_failed": "Check the MCP extra, server version and configured tool list.",
            "profile_changed_during_setup": "Check profile access and preview again.",
            "conflict": "Use a different --name or inspect the existing entry in the profile.",
        }
        if state in hints:
            row["hint"] = hints[state]
        print(json.dumps({**row, "status": state}))
        return code

    stage = "invalid_configuration"
    try:
        validate_name(args.name)
        if args.project:
            config, files = _project(args.project)
            _ensure_files(config.parent, files, False)
            names = PROJECT_TOOLS
        else:
            config = args.gateway.resolve(strict=True)
            files = {}
            names = sorted(read_settings(config)[0].tools)
        spec: dict[str, Any] = {
            "command": sys.executable,
            "args": ["-I", "-m", "brapai.gateway", str(config)],
        }
        if args.host == "copilot":
            spec.update(type="local", tools=names)
        target = profile(args.host)
        row.update(routes=names, profile=str(target), gateway=str(config))
        stage = "profile_error"
        before = _read(target)
        current = entry(args.host, target, args.name)
        if current is not None and current != spec:
            return finish("conflict", 1)
        row["action"] = "register" if current is None else "reuse"
        if not args.apply:
            return finish("approval_required" if current is None else "configured")
        content = _merge(args.host, before, args.name, spec) if current is None else None
        stage = "verification_failed"
        _ensure_files(config.parent, files, True)
        asyncio.run(asyncio.wait_for(_probe(spec, names), 60))
        row["gateway_verified"] = True
        stage = "profile_changed_during_setup"
        if content is None:
            if _read(target) != before:
                return finish(stage, 1)
            return finish("reused")
        _commit(target, before, content)
        row["profile_changed"] = True
        return finish("registered")
    except Exception:
        return finish(stage, 1)
