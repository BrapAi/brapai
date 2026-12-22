"""Reproducible local reliability benchmarks for BrapAI."""

import argparse
import json
import multiprocessing
import os
import platform
import random
import shutil
import sqlite3
import statistics
import tempfile
import time
from pathlib import Path
from typing import Any

from brapai.checkpoint import CheckpointManager
from brapai.events import EventLog, _append_event
from brapai.guard.engine import GuardEngine
from brapai.guard.types import ActionContext
from brapai.runs import RunManager
from brapai.store import Durability, Store


def _append_worker(
    database: str,
    run_id: str,
    writer: int,
    count: int,
    seed: int,
    durability: Durability,
    checkpoint_interval: int,
) -> None:
    """Append a fixed batch from one independent process."""
    rng = random.Random(seed + writer)  # noqa: S311 - repeatable benchmark samples are intentional.
    log = EventLog(database, durability, checkpoint_interval)
    for index in range(count):
        log.append(
            run_id,
            "bench.append",
            {"writer": writer, "index": index, "sample": rng.randrange(1_000_000)},
        )


def _append_throughput(
    event_count: int,
    repeats: int,
    seed: int,
    durability: Durability,
    checkpoint_interval: int,
) -> tuple[float, float]:
    with tempfile.TemporaryDirectory(prefix="brapai-bench-append-") as directory:
        database = str(Path(directory) / "append.sqlite")
        run_id = RunManager(database, durability, checkpoint_interval).start_run("benchmark append")

        def single_process() -> float:
            started = time.perf_counter()
            _append_worker(database, run_id, 0, event_count, seed, durability, checkpoint_interval)
            return event_count / (time.perf_counter() - started)

        single_process()
        single_samples = [single_process() for _ in range(repeats)]

        def multi_process() -> float:
            processes = [
                multiprocessing.Process(
                    target=_append_worker,
                    args=(
                        database,
                        run_id,
                        writer,
                        event_count,
                        seed,
                        durability,
                        checkpoint_interval,
                    ),
                )
                for writer in range(4)
            ]
            started = time.perf_counter()
            for process in processes:
                process.start()
            for process in processes:
                process.join()
                if process.exitcode != 0:
                    raise RuntimeError(f"Benchmark writer exited with code {process.exitcode}")
            elapsed = time.perf_counter() - started
            return 4 * event_count / elapsed

        multi_process()
        multi_samples = [multi_process() for _ in range(repeats)]
        return statistics.median(single_samples), statistics.median(multi_samples)


def _resume_samples(
    size: int,
    repeats: int,
    durability: Durability,
    checkpoint_interval: int,
) -> float:
    with tempfile.TemporaryDirectory(prefix="brapai-bench-resume-") as directory:
        fixture = Path(directory) / "fixture.sqlite"
        run_id = RunManager(fixture, durability, checkpoint_interval).start_run("benchmark resume")
        store = Store(fixture, durability, checkpoint_interval)
        with store.transaction() as connection:
            for index in range(size):
                _append_event(connection, run_id, "bench.event", {"index": index})
        connection = store.connect()
        try:
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            store.release(connection)
        store.close()

        def measure(index: str) -> float:
            database = Path(directory) / f"resume-{index}.sqlite"
            shutil.copyfile(fixture, database)
            manager = CheckpointManager(database, durability, checkpoint_interval)
            try:
                started = time.perf_counter()
                manager.resume(run_id)
                return time.perf_counter() - started
            finally:
                manager._store.close()

        measure("warmup")
        return statistics.median(measure(str(index)) for index in range(repeats))


def _checkpoint_overhead(
    steps: int,
    repeats: int,
    durability: Durability,
    checkpoint_interval: int,
) -> float:
    def measure() -> float:
        with tempfile.TemporaryDirectory(prefix="brapai-bench-checkpoint-") as directory:
            database = str(Path(directory) / "checkpoint.sqlite")
            run_id = RunManager(database, durability, checkpoint_interval).start_run(
                "benchmark checkpoints"
            )
            manager = CheckpointManager(database, durability, checkpoint_interval)
            try:
                manager.save_checkpoint(run_id, {"step": -1})
                started = time.perf_counter()
                for index in range(steps):
                    manager.save_checkpoint(run_id, {"step": index})
                return (time.perf_counter() - started) / steps
            finally:
                manager._store.close()

    measure()
    return statistics.median(measure() for _ in range(repeats))


def _guard_percentiles(samples: int) -> dict[str, float]:
    engine = GuardEngine()
    context = ActionContext("reconcile invoices", "read_file", {"path": "invoice.txt"})
    for _ in range(50):
        engine.evaluate(context)
    timings: list[float] = []
    for _ in range(samples):
        started = time.perf_counter_ns()
        engine.evaluate(context)
        timings.append((time.perf_counter_ns() - started) / 1_000_000)
    timings.sort()

    def percentile(value: float) -> float:
        index = max(0, min(len(timings) - 1, int((len(timings) - 1) * value)))
        return timings[index]

    return {"p50_ms": percentile(0.50), "p95_ms": percentile(0.95), "p99_ms": percentile(0.99)}


def _database_growth(
    events: int,
    repeats: int,
    durability: Durability,
    checkpoint_interval: int,
) -> float:
    def measure() -> float:
        with tempfile.TemporaryDirectory(prefix="brapai-bench-size-") as directory:
            database = Path(directory) / "growth.sqlite"
            run_id = RunManager(database, durability, checkpoint_interval).start_run(
                "benchmark database size"
            )
            store = Store(database, durability, checkpoint_interval)
            connection = store.connect()
            try:
                connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                store.release(connection)
            initial_size = database.stat().st_size
            with store.transaction() as connection:
                for index in range(events):
                    _append_event(connection, run_id, "bench.event", {"index": index})
            connection = store.connect()
            try:
                connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                store.release(connection)
            growth = database.stat().st_size - initial_size
            store.close()
            return growth * 1000 / events

    measure()
    return statistics.median(measure() for _ in range(repeats))


def _format_table(rows: list[tuple[str, str]]) -> str:
    width = max(len(label) for label, _ in rows)
    return "\n".join(f"{label:<{width}}  {value}" for label, value in rows)


def run_benchmarks(
    seed: int,
    output: Path,
    quick: bool,
    durability: Durability = "strict",
    checkpoint_interval: int = 500,
) -> tuple[dict[str, Any], str]:
    """Run all benchmark scenarios and persist machine-readable and Markdown results."""
    if (
        isinstance(checkpoint_interval, bool)
        or not isinstance(checkpoint_interval, int)
        or checkpoint_interval < 1
    ):
        raise ValueError("Checkpoint interval must be a positive integer")
    repeats = 3 if quick else 5
    event_count = 25 if quick else 1000
    result: dict[str, Any] = {
        "seed": seed,
        "machine": {
            "os": platform.platform(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
            "sqlite": sqlite3.sqlite_version,
        },
        "configuration": {
            "quick": quick,
            "repeats": repeats,
            "append_events_per_writer": event_count,
            "durability": durability,
            "checkpoint_interval": checkpoint_interval,
        },
    }

    single_rate, multi_rate = _append_throughput(
        event_count, repeats, seed, durability, checkpoint_interval
    )
    result["append_events_per_second"] = {
        "single_process": single_rate,
        "four_processes": multi_rate,
    }
    result["checkpoint_seconds_per_step"] = _checkpoint_overhead(
        20 if quick else 100, repeats, durability, checkpoint_interval
    )
    result["resume_seconds_by_event_count"] = {
        str(size): _resume_samples(size, repeats, durability, checkpoint_interval)
        for size in (1_000, 10_000, 100_000)
    }
    result["guard_latency"] = _guard_percentiles(200 if quick else 2_000)
    result["database_bytes_per_1000_events"] = _database_growth(
        1_000, repeats, durability, checkpoint_interval
    )

    table_rows = [
        ("Single-process append", f"{single_rate:,.0f} events/s"),
        ("Four-process append", f"{multi_rate:,.0f} events/s"),
        ("Checkpoint overhead", f"{result['checkpoint_seconds_per_step'] * 1000:.3f} ms/step"),
        *[
            (f"Resume ({size} events)", f"{elapsed * 1000:.3f} ms")
            for size, elapsed in result["resume_seconds_by_event_count"].items()
        ],
        *[
            (f"Guard latency {percentile}", f"{elapsed:.4f} ms")
            for percentile, elapsed in result["guard_latency"].items()
        ],
        ("Database growth", f"{result['database_bytes_per_1000_events']:,.0f} bytes/1,000 events"),
    ]
    table = _format_table(table_rows)
    machine = result["machine"]
    markdown = (
        "# BrapAI reliability benchmark\n\n"
        f"- OS: {machine['os']}\n- Python: {machine['python']}\n"
        f"- CPUs: {machine['cpu_count']}\n- SQLite: {machine['sqlite']}\n"
        f"- Seed: {seed}\n- Mode: {'quick' if quick else 'full'}\n"
        f"- Durability: {durability}\n- Checkpoint interval: {checkpoint_interval}\n\n"
        "| Metric | Result |\n|---|---:|\n"
        + "\n".join(f"| {label} | {value} |" for label, value in table_rows)
        + "\n"
    )
    output.mkdir(parents=True, exist_ok=True)
    base = f"{platform.system().lower()}-python-{platform.python_version()}-{durability}"
    (output / f"{base}.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    (output / f"{base}.md").write_text(markdown, encoding="utf-8")
    return result, table


def main(argv: list[str] | None = None) -> int:
    """Run the benchmark CLI."""
    parser = argparse.ArgumentParser(prog="brapai bench")
    parser.add_argument("--quick", action="store_true", help="Use a smaller CI-friendly workload")
    parser.add_argument("--seed", type=int, default=20260314)
    parser.add_argument("--out", type=Path, default=Path("benchmarks") / "results")
    parser.add_argument("--durability", choices=("strict", "balanced"), default="strict")
    parser.add_argument("--checkpoint-interval", type=int, default=500)
    args = parser.parse_args(argv)
    _, table = run_benchmarks(
        args.seed,
        args.out,
        args.quick,
        args.durability,
        args.checkpoint_interval,
    )
    print(table)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
