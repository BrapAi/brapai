"""Local MCP tools proxy. The configuration and downstream executable are trusted."""

import argparse
import asyncio
import json
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path
from typing import Any

from brapai import __version__
from brapai.branding import logo_uri
from brapai.guard.policy import Policy, load_policy
from brapai.runtime import Reply, Runtime, Stop


@lru_cache(maxsize=1)
def _settings_model() -> Any:
    from pydantic import BaseModel, ConfigDict, Field

    class Settings(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)
        goal: str = Field(min_length=1)
        database: str = Field(min_length=1)
        command: str = Field(min_length=1)
        cwd: str | None = Field(default=None, min_length=1)
        args: list[str]
        tools: dict[str, str | None] = Field(min_length=1)
        destinations: dict[str, str] = Field(default_factory=dict)
        operation_scope: str = Field(default="default", min_length=1)
        policy: str | None = None

    return Settings


def read_settings(config: Path) -> tuple[Any, Policy]:
    """Validate the local gateway files without starting a process or opening SQLite."""
    settings = _settings_model().model_validate_json(config.read_bytes())
    root = config.resolve().parent
    policy = load_policy(root / settings.policy) if settings.policy else Policy()
    if not settings.destinations.keys() <= settings.tools.keys():
        raise ValueError("Destination mapping refers to an unregistered tool")
    if policy.mode != "enforce" or bool(policy.destination_allowlist) != bool(
        settings.destinations
    ):
        raise ValueError("Gateway requires enforcement and matching destination settings")
    if any(not name or key == "" for name, key in settings.tools.items()):
        raise ValueError("Tool names and operation fields cannot be empty")
    return settings, policy


async def serve(config: Path) -> None:
    from jsonschema import Draft202012Validator
    from mcp import ClientSession, StdioServerParameters, types
    from mcp.client.stdio import stdio_client
    from mcp.server import Server
    from mcp.server.stdio import stdio_server

    settings, policy = read_settings(config)
    root = config.resolve().parent
    runtime = Runtime(
        settings.goal,
        root / settings.database,
        policy,
        settings.tools,
        settings.destinations,
        settings.operation_scope,
    )
    params = StdioServerParameters(
        command=settings.command, args=settings.args, cwd=str(root / (settings.cwd or "."))
    )
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await asyncio.wait_for(client.initialize(), 30)
        tools: dict[str, types.Tool] = {}
        validators: dict[str, Draft202012Validator] = {}
        for tool in await catalog_tools(client):
            if tool.name not in settings.tools:
                continue
            schema = tool.inputSchema
            Draft202012Validator.check_schema(schema)
            for field in (settings.tools[tool.name], settings.destinations.get(tool.name)):
                if field is not None and (not field or field not in schema.get("properties", {})):
                    raise ValueError("Configured tool field missing from schema")
            validators[tool.name] = Draft202012Validator(schema)
            tools[tool.name] = tool
        if tools.keys() != settings.tools.keys():
            raise ValueError("Configured tools missing from downstream server")

        server: Server[Any, Any] = Server(
            "brapai",
            version=__version__,
            icons=[types.Icon(src=logo_uri(), mimeType="image/png", sizes=["256x256"])],
        )

        @server.list_tools()  # type: ignore[no-untyped-call,untyped-decorator]
        async def catalog() -> list[types.Tool]:
            return list(tools.values())

        @server.call_tool(validate_input=False)  # type: ignore[untyped-decorator]
        async def call(name: str, arguments: dict[str, Any]) -> types.CallToolResult:
            async def dispatch(args: dict[str, object]) -> Reply:
                output = await client.call_tool(name, args)
                texts = [
                    part.text for part in output.content if isinstance(part, types.TextContent)
                ]
                if output.structuredContent:
                    texts.append(json.dumps(output.structuredContent, ensure_ascii=False))
                return Reply(output, "\n".join(texts), output.isError)

            try:
                try:
                    current = await asyncio.to_thread(read_settings, config)
                except (ValueError, OSError, TypeError):
                    current = None
                if current != (settings, policy):
                    result: Stop | Reply = await runtime.stopped(
                        name, Stop("BLOCK", "Configuration changed or unreadable. Reconnect.")
                    )
                elif name not in validators or not validators[name].is_valid(arguments):
                    result = await runtime.stopped(
                        name, Stop("BLOCK", "Unknown tool or invalid input")
                    )
                else:
                    result = await runtime.execute(name, arguments, dispatch)
            except Exception:
                result = Stop("UNCERTAIN", "Gateway error. Check run history before retrying")
            if isinstance(result, Reply):
                if isinstance(result.value, types.CallToolResult):
                    return result.value
                raise TypeError("Invalid tool response")
            return types.CallToolResult(
                isError=True,
                content=[types.TextContent(type="text", text=json.dumps(asdict(result)))],
            )

        async with stdio_server() as (reader, writer):
            await server.run(reader, writer, server.create_initialization_options())


async def catalog_tools(client: Any) -> list[Any]:
    """Read a bounded catalog for setup and each new connection."""
    seen: set[str] = set()
    tools: dict[str, Any] = {}
    cursor = None
    for _ in range(100):
        page = await asyncio.wait_for(client.list_tools(cursor=cursor), 30)
        for tool in page.tools:
            if not tool.name.strip() or tool.name in tools:
                raise ValueError("Empty or ambiguous downstream tool name")
            tools[tool.name] = tool
        cursor = page.nextCursor
        if not cursor:
            return list(tools.values())
        if cursor in seen:
            raise ValueError("Repeated tool catalog cursor")
        seen.add(cursor)
    raise ValueError("Downstream catalog exceeds 100 pages")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    args = parser.parse_args()
    try:
        asyncio.run(serve(args.config))
    except ModuleNotFoundError as exc:
        raise SystemExit("Install brapai[mcp] to run the gateway") from exc


if __name__ == "__main__":
    main()
