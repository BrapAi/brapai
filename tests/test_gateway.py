import asyncio
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from brapai import __version__
from brapai.approvals import ApprovalManager

pytest.importorskip("mcp")


@pytest.mark.parametrize("in_process", [True, False])
def test_real_stdio_gateway(tmp_path, monkeypatch, in_process):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.shared.memory import create_client_server_memory_streams

    from brapai.gateway import serve

    demo = Path(__file__).resolve().parents[1] / "examples" / "invoice_mcp.py"
    config = tmp_path / "gateway.json"
    db = tmp_path / "session.sqlite"
    config.write_text(
        json.dumps(
            {
                "command": sys.executable,
                "args": [str(demo)],
                "database": str(db),
                "goal": "review invoice",
                "tools": {"read_file": None, "write_file": "path"},
                "policy": "rules.json",
            }
        )
    )
    (tmp_path / "rules.json").write_text(
        json.dumps({"parameter_allowlist": {"path": ["invoice", "draft"]}})
    )

    @asynccontextmanager
    async def transport():
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "brapai.gateway", str(config)]
        )
        if not in_process:
            async with stdio_client(params) as streams:
                yield streams
            return
        async with create_client_server_memory_streams() as (client_side, server_side):

            @asynccontextmanager
            async def server_streams():
                yield server_side

            monkeypatch.setattr("mcp.server.stdio.stdio_server", server_streams)
            task = asyncio.create_task(serve(config))
            try:
                yield client_side
            finally:
                await client_side[1].aclose()
                await task

    async def scenario():
        async with transport() as streams, ClientSession(*streams) as client:
            handshake = await client.initialize()
            assert handshake.serverInfo.name == "brapai"
            assert handshake.serverInfo.version == __version__
            assert handshake.serverInfo.icons
            assert handshake.serverInfo.icons[0].src.startswith("data:image/png;base64,iVBOR")
            assert {t.name for t in (await client.list_tools()).tools} == {
                "read_file",
                "write_file",
            }
            read = await client.call_tool("read_file", {"path": "invoice"})
            assert not read.isError and "35 dollars" in read.content[0].text
            for args in ({"path": "other"}, {"path": 42}):
                refused = await client.call_tool("read_file", args)
                assert refused.isError and json.loads(refused.content[0].text)["code"] == "BLOCK"
            held = await client.call_tool("write_file", {"path": "draft"})
            review = json.loads(held.content[0].text)
            assert held.isError and review["code"] == "HOLD"
            ApprovalManager(str(db)).approve(review["reference"])
            saved = await client.call_tool("write_file", {"path": "draft"})
            assert not saved.isError
            retry = await client.call_tool("write_file", {"path": "draft"})
            assert retry.isError and json.loads(retry.content[0].text)["code"] == "DUPLICATE"
            (tmp_path / "rules.json").write_text("{}")
            changed = await client.call_tool("read_file", {"path": "invoice"})
            assert changed.isError and json.loads(changed.content[0].text)["code"] == "BLOCK"
            (tmp_path / "rules.json").write_text('{"blocked_tool":["read_file"]}')
            invalid = await client.call_tool("read_file", {"path": "invoice"})
            assert invalid.isError and json.loads(invalid.content[0].text)["code"] == "BLOCK"

    asyncio.run(asyncio.wait_for(scenario(), timeout=90))
