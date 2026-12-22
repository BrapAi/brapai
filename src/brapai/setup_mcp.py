"""Inspect a trusted stdio server and opt selected tools into a new local route."""

import argparse
import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

from brapai.gateway import catalog_tools


async def inspect_server(command: str, arguments: list[str], cwd: Path) -> dict[str, Any]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=command, args=arguments, cwd=str(cwd))
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await client.initialize()
        return {tool.name: tool.inputSchema for tool in await catalog_tools(client)}


def onboard(args: argparse.Namespace) -> int:
    if not args.server or args.server[0] != "--" or len(args.server) < 2:
        raise ValueError("Supply -- followed by a trusted local executable and its arguments")
    command = shutil.which(args.server[1])
    if not command or not Path(command).is_absolute():
        raise ValueError("Use an absolute executable or a command on an absolute PATH")
    arguments = args.server[2:]
    selected = sorted(set(args.allow_read))
    if bool(selected) != bool(args.output):
        raise ValueError("Use --allow-read and --output together, or omit both to inspect")
    root = Path.cwd()
    if args.output and args.output.exists():
        raise ValueError("Choose a new output directory")
    try:
        from jsonschema import Draft202012Validator

        schemas = asyncio.run(asyncio.wait_for(inspect_server(command, arguments, root), 45))
        for name in selected:
            if name not in schemas:
                raise ValueError("Missing tool")
            Draft202012Validator.check_schema(schemas[name])
    except asyncio.TimeoutError:
        raise ValueError("MCP discovery timed out while starting or listing tools") from None
    except ImportError:
        raise ValueError("Install brapai[mcp] first") from None
    except Exception:
        raise ValueError("Check server startup, selected tool names and schemas") from None
    result: dict[str, Any] = {"discovered": sorted(schemas), "enabled": selected}
    if selected:
        folder = args.output.absolute()
        config = folder / "gateway.json"
        policy = {"capability_map": {"workspace": selected}}
        gateway = {
            "goal": "Use selected workspace tools",
            "database": "history.sqlite",
            "policy": "policy.json",
            "command": command,
            "args": arguments,
            "cwd": str(root),
            "tools": dict.fromkeys(selected),
        }
        folder.mkdir(mode=0o700, parents=True)
        for path, data in ((folder / "policy.json", policy), (config, gateway)):
            with path.open("x", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2)
        result["gateway"] = str(config)
    print(json.dumps(result))
    return 0
