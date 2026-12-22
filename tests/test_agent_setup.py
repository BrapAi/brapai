import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from brapai import __version__, onboarding
from brapai.cli import main
from brapai.gateway import catalog_tools

ROOT = Path(__file__).resolve().parents[1]
pytest.importorskip("mcp")


def test_real_project(tmp_path, capsys, monkeypatch):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    folder = tmp_path / "local project route"
    root = tmp_path / "project"
    root.mkdir()
    (root / "pyproject.toml").write_text(
        '[project]\nname="actual-package"\nrequires-python=">=3.11"\n'
    )
    monkeypatch.chdir(root)
    server = ["--", sys.executable, "-I", str(ROOT / "examples/project_mcp.py"), "pyproject.toml"]
    args = ["onboard", "--output", str(folder), "--allow-read", "project_summary", *server]
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["discovered"] == ["dependency_groups", "project_summary"]
    assert result["enabled"] == ["project_summary"]
    assert main(args) == 1
    assert "new output" in capsys.readouterr().err
    monkeypatch.chdir(tmp_path)

    async def call():
        spec = StdioServerParameters(
            command=sys.executable, args=["-I", "-m", "brapai.cli", "mcp", result["gateway"]]
        )
        async with stdio_client(spec) as streams, ClientSession(*streams) as session:
            await session.initialize()
            assert [t.name for t in (await session.list_tools()).tools] == ["project_summary"]
            reply = await session.call_tool("project_summary", {})
            assert not reply.isError and "actual-package" in reply.content[0].text
            assert (await session.call_tool("dependency_groups", {})).isError

    asyncio.run(asyncio.wait_for(call(), 60))


def test_inspect_without_grants(tmp_path, monkeypatch, capsys):
    from brapai import setup_mcp

    monkeypatch.chdir(tmp_path)
    inspect = AsyncMock(return_value={"example": {"type": "object"}})
    monkeypatch.setattr(setup_mcp, "inspect_server", inspect)
    cmd = ["--", sys.executable, "hidden-argument"]
    assert main(["onboard", *cmd]) == 0
    assert json.loads(capsys.readouterr().out) == {"discovered": ["example"], "enabled": []}
    assert main(["onboard", "--output", "route", "--allow-read", "unknown", *cmd]) == 1
    assert "hidden-argument" not in capsys.readouterr().err
    assert main(["onboard", "--output", "route", *cmd]) == 1
    assert main(["onboard"]) == 1
    assert not (tmp_path / "route").exists()


@pytest.mark.parametrize("repeat", ["name", "cursor"])
def test_catalog_rejects_ambiguity(repeat):
    a = SimpleNamespace(name="first")
    b = a if repeat == "name" else SimpleNamespace(name="second")
    pages = [SimpleNamespace(tools=[tool], nextCursor="again") for tool in (a, b)]
    client = SimpleNamespace(list_tools=AsyncMock(side_effect=pages))
    with pytest.raises(ValueError):
        asyncio.run(catalog_tools(client))


def test_all_templates_keep_earlier_conflicts(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(onboarding, "profile", lambda host: tmp_path / host)
    monkeypatch.setattr(onboarding, "binaries", lambda host: [])
    (tmp_path / "codex").write_text('[mcp_servers.brapai]\ncommand="old"')
    args = [
        "connect",
        "all",
        "--gateway",
        str(ROOT / "examples/invoice-gateway.json"),
        "--dry-run",
        "--json",
    ]
    assert main(args) == 1
    rows = {row["host"]: row for row in json.loads(capsys.readouterr().out)["hosts"]}
    assert rows["codex"]["change"] == "conflict"
    assert len(rows) == len(onboarding.HOSTS) + len(onboarding.FORMATS)
    spec = json.loads(rows["stdio"]["fragment"])
    assert spec["args"][0] == "-I"
    for key, section in [
        ("vscode", "servers"),
        ("zed", "context_servers"),
        ("mcp-json", "mcpServers"),
    ]:
        assert json.loads(rows[key]["fragment"])[section]["brapai"]["args"] == spec["args"]
    assert not any(r["live_verified"] for r in rows.values())


def test_distinct_routes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(onboarding, "profile", lambda host: tmp_path / host)
    target = tmp_path / "codex"
    target.write_text('[mcp_servers.brapai]\ncommand="invoice"')
    args = [
        "connect",
        "codex",
        "--gateway",
        str(ROOT / "examples/invoice-gateway.json"),
        "--dry-run",
        "--json",
        "--name",
    ]
    assert main([*args, "brapai-project"]) == 0
    row = json.loads(capsys.readouterr().out)["hosts"][0]
    assert row["change"] == "add" and "[mcp_servers.brapai-project]" in row["fragment"]
    assert main([*args, "unsafe.name"]) == 1
    assert onboarding.entry("codex", target) == {"command": "invoice"}


def test_manifest_matches_package():
    server = json.loads((ROOT / "server.json").read_bytes())
    package = server["packages"][0]
    assert package["version"] == server["version"] == __version__
    assert package["runtimeArguments"][0]["value"] == f"brapai[mcp]=={__version__}"
    assert f"mcp-name: {server['name']} " in (ROOT / "README.md").read_text(encoding="utf8")
