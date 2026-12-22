"""Offline MCP latency, concurrency and replay benchmark. Requires mcp and psutil."""

import asyncio
import json
import math
import os
import platform
import sqlite3
import sys
import tempfile
import time
from collections import Counter
from contextlib import asynccontextmanager, closing
from pathlib import Path

import psutil
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from brapai import __version__
from brapai.approvals import ApprovalManager

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@asynccontextmanager
async def opened(args):
    params = StdioServerParameters(command=sys.executable, args=args)
    with open(os.devnull, "w") as log:
        async with stdio_client(params, errlog=log) as io, ClientSession(*io) as client:
            await client.initialize()
            await client.list_tools()
            yield client


async def read(client, index):
    result = await client.call_tool("read_file", {"path": f"invoice-{index}"})
    if result.isError or "35 dollars" not in result.content[0].text:
        raise ValueError(f"Invoice read {index} failed: {result.content[0].text[:120]}")


def quantiles(samples):
    values = sorted(samples)
    return {f"p{q}": round(values[math.ceil(len(values) * q / 100) - 1], 3) for q in (50, 95, 99)}


def setup(root, label):
    config = json.loads((EXAMPLES / "invoice-gateway.json").read_bytes())
    db = root / f"{label}.sqlite"
    policy = root / "bench-policy.json"
    policy.write_text(
        json.dumps(
            {
                "max_steps_per_run": 500,
                "parameter_allowlist": {"path": ["draft", *[f"invoice-{i}" for i in range(250)]]},
            }
        )
    )
    config.update(
        command=sys.executable,
        args=[str(EXAMPLES / "invoice_mcp.py")],
        policy=str(policy),
        database=str(db),
    )
    path = root / f"{label}.json"
    path.write_text(json.dumps(config))
    return ["-m", "brapai.gateway", str(path)], db


async def measure(root):
    output = {
        "brapai": __version__,
        "os": platform.system(),
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "samples": 100,
        "durability": "strict",
    }
    args, _ = setup(root, "timing")
    async with opened([str(EXAMPLES / "invoice_mcp.py")]) as direct:
        start = time.perf_counter()
        async with opened(args) as gateway:
            output["startup_ms"] = round((time.perf_counter() - start) * 1000, 3)
            rss = [
                p.memory_info().rss
                for p in psutil.Process().children(recursive=True)
                if "brapai.gateway" in p.cmdline() and args[-1] in p.cmdline()
            ]
            output["gateway_idle_rss_mib"] = round(max(rss) / 2**20, 2) if rss else None
            series = [[], []]
            for n in range(105):
                for index in (0, 1) if n % 2 else (1, 0):
                    start = time.perf_counter()
                    await read((direct, gateway)[index], n)
                    if n >= 5:
                        series[index].append((time.perf_counter() - start) * 1000)
            output["direct_ms"], output["proxied_ms"] = map(quantiles, series)
            output["paired_delta_ms"] = quantiles([b - a for a, b in zip(*series, strict=True)])

    args, db = setup(root, "race")
    counts = Counter()

    async def run_client(i, ready, approved, done):
        async with opened(args) as client:
            ready[i].set()
            await asyncio.gather(*(event.wait() for event in ready))
            for start in range(0, 40, 5):
                await asyncio.gather(*(read(client, i * 40 + j) for j in range(start, start + 5)))
                counts["READ"] += 5

            async def call(tool, path):
                result = await client.call_tool(tool, {"path": path})
                status = json.loads(result.content[0].text) if result.isError else {"code": "WRITE"}
                counts[status["code"]] += 1
                return status

            for _ in range(7):
                if (await call("read_file", "other"))["code"] != "BLOCK":
                    raise ValueError("Invalid path was accepted")
            review = await call("write_file", "draft")
            if review["code"] != "HOLD":
                raise ValueError("Expected review")
            ApprovalManager(db).approve(review["reference"])
            approved[i].set()
            await asyncio.gather(*(event.wait() for event in approved))
            if (await call("write_file", "draft"))["code"] == "WRITE":
                done.set()
            await asyncio.wait_for(done.wait(), 30)
            if (await call("write_file", "draft"))["code"] != "DUPLICATE":
                raise ValueError("Replay after commit")

    ready = [asyncio.Event() for _ in range(4)]
    approved = [asyncio.Event() for _ in range(4)]
    done = asyncio.Event()
    start = time.perf_counter()
    await asyncio.gather(*(run_client(i, ready, approved, done) for i in range(4)))
    output["cold_batch_calls_per_second"] = round(200 / (time.perf_counter() - start), 2)
    with closing(sqlite3.connect(db)) as conn:
        if (
            counts["WRITE"] != 1
            or counts.total() != 200
            or conn.execute("SELECT count(*) FROM steps WHERE status='done'").fetchone()[0] != 161
            or conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
        ):
            raise ValueError("Unexpected execution count or database integrity failure")
    output["four_clients"] = dict(counts)
    async with opened(args) as client:
        result = await client.call_tool("write_file", {"path": "draft"})
        if not result.isError or json.loads(result.content[0].text)["code"] != "DUPLICATE":
            raise ValueError("Duplicate after restart")
    output["restart_replay"] = "DUPLICATE"
    return output


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="BrapAI benchmark ") as directory:
        print(json.dumps(asyncio.run(asyncio.wait_for(measure(Path(directory)), 180)), indent=2))
