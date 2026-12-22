"""Verify a generated Codex preview against the local app-server without a model turn."""

import asyncio
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from brapai.approvals import ApprovalManager
from brapai.onboarding import preview


async def check(work: Path) -> None:
    binary = shutil.which("codex")
    if not binary:
        raise RuntimeError("Codex CLI is missing from PATH")
    examples = Path(__file__).resolve().parents[1] / "examples"
    config = json.loads((examples / "invoice-gateway.json").read_bytes())
    config.update(
        command=sys.executable,
        args=[str(examples / "invoice_mcp.py")],
        policy=str(examples / "invoice-policy.json"),
    )
    gateway = work / "gateway.json"
    gateway.write_text(json.dumps(config), encoding="utf-8")
    project = work / "project.json"
    project.write_text(
        json.dumps(
            {
                "command": sys.executable,
                "args": [
                    "-I",
                    str(examples / "project_mcp.py"),
                    str(examples.parent / "pyproject.toml"),
                ],
                "database": "project.sqlite",
                "goal": "Inspect project",
                "tools": {"project_summary": None},
                "policy": "project-policy.json",
            }
        ),
        encoding="utf-8",
    )
    (work / "project-policy.json").write_text(
        json.dumps({"capability_map": {"project": ["project_summary"]}}), encoding="utf-8"
    )
    (work / "config.toml").write_text(
        preview("codex", gateway, None)["fragment"]
        + "\n"
        + preview("codex", project, None, "brapai-project")["fragment"],
        encoding="utf-8",
    )
    env = dict(
        os.environ,
        CODEX_HOME=str(work),
        HOME=str(work),
        USERPROFILE=str(work),
        GIT_ALLOW_PROTOCOL="",
    )
    proc = await asyncio.create_subprocess_exec(
        binary,
        "--disable",
        "plugins",
        "app-server",
        cwd=work,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=2**22,
    )

    async def rpc(method: str, params: dict[str, Any], number: int = 0) -> Any:
        msg = {"method": method, "params": params}
        if number:
            msg["id"] = number
        if proc.stdin is None or proc.stdout is None:
            raise RuntimeError("Missing app-server streams")
        proc.stdin.write(json.dumps(msg).encode() + b"\n")
        await proc.stdin.drain()
        if not number:
            return None
        while line := await proc.stdout.readline():
            reply = json.loads(line)
            if reply.get("id") == number:
                if "error" in reply:
                    raise RuntimeError(f"Codex rejected {method}")
                return reply["result"]
        raise RuntimeError(f"Codex disconnected during {method}")

    try:
        await rpc(
            "initialize",
            {
                "clientInfo": {"name": "brapai-test", "version": "1"},
                "capabilities": {"experimentalApi": True},
            },
            1,
        )
        await rpc("initialized", {})
        thread = await rpc("thread/start", {"ephemeral": True, "cwd": str(work)}, 2)
        servers = await rpc("mcpServerStatus/list", {}, 3)
        if not {"brapai", "brapai-project"} <= {s["name"] for s in servers["data"]}:
            raise RuntimeError("Server missing from Codex")
        summary = await rpc(
            "mcpServer/tool/call",
            {
                "server": "brapai-project",
                "threadId": thread["thread"]["id"],
                "tool": "project_summary",
                "arguments": {},
            },
            20,
        )
        if summary.get("isError") or "brapai" not in summary["content"][0]["text"]:
            raise RuntimeError("Project route failed")
        print("Codex verified project metadata alongside the invoice demo")
        for number, path in enumerate(("invoice", "denied"), 4):
            reply = await rpc(
                "mcpServer/tool/call",
                {
                    "server": "brapai",
                    "threadId": thread["thread"]["id"],
                    "tool": "read_file",
                    "arguments": {"path": path},
                },
                number,
            )
            text = reply["content"][0]["text"]
            if path == "invoice":
                if reply.get("isError") or "35 dollars" not in text:
                    raise RuntimeError("Unexpected invoice")
            elif not reply.get("isError") or json.loads(text)["code"] != "BLOCK":
                raise RuntimeError("Expected a blocked path")

        async def draft(number: int) -> Any:
            return await rpc(
                "mcpServer/tool/call",
                {
                    "server": "brapai",
                    "threadId": thread["thread"]["id"],
                    "tool": "write_file",
                    "arguments": {"path": "draft"},
                },
                number,
            )

        held = await draft(6)
        review = json.loads(held["content"][0]["text"])
        if not held.get("isError") or review["code"] != "HOLD":
            raise RuntimeError("Expected approval before the simulated write")
        ApprovalManager(work / config["database"]).approve(review["reference"])
        saved = await draft(7)
        if saved.get("isError") or "Simulated draft" not in saved["content"][0]["text"]:
            raise RuntimeError("Approved simulation failed")
        retry = await draft(8)
        if (
            not retry.get("isError")
            or json.loads(retry["content"][0]["text"])["code"] != "DUPLICATE"
        ):
            raise RuntimeError("Expected duplicate prevention")
        print("Codex verified read, block, hold, approved simulation and duplicate prevention")
    finally:
        if proc.stdin:
            proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), 10)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="BrapAI Codex ") as folder:
        asyncio.run(asyncio.wait_for(check(Path(folder)), 90))
