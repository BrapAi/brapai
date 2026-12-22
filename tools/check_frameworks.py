"""Exercise the project inspector through independent client libraries, without model calls."""

import asyncio
import json
from importlib.metadata import version
from pathlib import Path


def verify(label, value):
    if "brapai" not in str(value).lower() or "3.10" not in str(value):
        raise RuntimeError(f"Unexpected project metadata from {label}")
    print(label, version(label), "returned project name and Python requirement", flush=True)


async def check(spec):
    from agents.mcp import MCPServerStdio
    from langchain_mcp_adapters.client import MultiServerMCPClient
    from langgraph.graph import END, START, StateGraph
    from pydantic_ai.mcp import MCPToolset, StdioTransport

    async with MCPServerStdio(params=spec, client_session_timeout_seconds=30) as server:
        if "project_summary" not in {tool.name for tool in await server.list_tools()}:
            raise RuntimeError("OpenAI Agents SDK could not discover project_summary")
        result = await server.call_tool("project_summary", {})
        if result.isError:
            raise RuntimeError("Project inspection failed")
        verify("openai-agents", result.content[0].text)

    client = MultiServerMCPClient({"brapai": {"transport": "stdio", **spec}})
    async with client.session("brapai") as session:
        from langchain_mcp_adapters.tools import load_mcp_tools

        tools = await load_mcp_tools(session)
        summary = next(tool for tool in tools if tool.name == "project_summary")
        verify("langchain-mcp-adapters", await summary.ainvoke({}))

        async def inspect_project(state):
            return {"metadata": await summary.ainvoke({})}

        graph = StateGraph(dict)
        graph.add_node("inspect", inspect_project)
        graph.add_edge(START, "inspect")
        graph.add_edge("inspect", END)
        verify("langgraph", await graph.compile().ainvoke({}))

    async with MCPToolset(StdioTransport(**spec)) as server:
        verify("pydantic-ai-slim", await server.direct_call_tool("project_summary", {}))


async def check_extra(spec):
    from autogen_ext.tools.mcp import McpWorkbench, StdioServerParams
    from llama_index.tools.mcp import BasicMCPClient

    async with McpWorkbench(StdioServerParams(**spec, read_timeout_seconds=45)) as workbench:
        result = await workbench.call_tool("project_summary", {})
        if result.is_error:
            raise RuntimeError("AutoGen call failed")
        verify("autogen-ext", result.result)

    client = BasicMCPClient(spec["command"], args=spec["args"])
    result = await client.call_tool("project_summary", {})
    if result.isError:
        raise RuntimeError("LlamaIndex call failed")
    verify("llama-index-tools-mcp", result.content[0].text)


async def check_kernel(spec):
    from semantic_kernel.connectors.mcp import MCPStdioPlugin

    async with MCPStdioPlugin(
        name="brapai", load_prompts=False, request_timeout=45, **spec
    ) as server:
        result = await server.call_tool("project_summary")
        verify("semantic-kernel", result[0].text)


async def check_adk(spec):
    from google.adk.tools.mcp_tool.mcp_session_manager import StdioConnectionParams
    from google.adk.tools.mcp_tool.mcp_toolset import McpToolset
    from mcp import StdioServerParameters

    toolset = McpToolset(
        connection_params=StdioConnectionParams(
            server_params=StdioServerParameters(**spec), timeout=45
        )
    )
    try:
        summary = next(tool for tool in await toolset.get_tools() if tool.name == "project_summary")
        verify("google-adk", await summary.run_async(args={}, tool_context=None))
    finally:
        await toolset.close()


async def check_crew(spec):
    from crewai_tools.adapters.mcp_adapter import MCPServerAdapter
    from mcp import StdioServerParameters

    def run():
        with MCPServerAdapter(StdioServerParameters(**spec), connect_timeout=45) as tools:
            summary = next(tool for tool in tools if tool.name == "project_summary")
            verify("crewai-tools", summary.run())

    await asyncio.to_thread(run)


async def check_microsoft(spec):
    from agent_framework import MCPStdioTool
    from mcp import Client, StdioServerParameters

    async with Client(server=StdioServerParameters(**spec), mode="legacy") as client:
        async with MCPStdioTool(name="brapai", mcp_client=client) as server:
            result = await server.call_tool("project_summary")
            text = (
                result if isinstance(result, str) else " ".join(part.text or "" for part in result)
            )
            verify("agent-framework-core", text)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    actions = {
        "core": check,
        "extra": check_extra,
        "kernel": check_kernel,
        "google": check_adk,
        "crew": check_crew,
        "microsoft": check_microsoft,
    }
    parser.add_argument("--client", choices=actions, default="core")
    args = parser.parse_args()
    data = json.loads(args.spec.read_text(encoding="utf-8-sig"))
    stdio = next(host for host in data["hosts"] if host["host"] == "stdio")
    asyncio.run(asyncio.wait_for(actions[args.client](json.loads(stdio["fragment"])), 150))
