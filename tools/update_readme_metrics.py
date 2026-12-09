"""Regenerate the README proof table from checked-in result artifacts."""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
README_PATH = ROOT / "README.md"
METRICS_PATH = ROOT / "docs" / "metrics.json"
BEGIN_MARKER = "<!-- BEGIN METRICS -->"
END_MARKER = "<!-- END METRICS -->"
REPOSITORY_URL = "https://github.com/BrapAi/brapai/blob/main/"
QUICK_CHAOS_TEST = ROOT / "tests" / "chaos" / "test_chaos.py"


def _read_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return value


def _latest(paths: list[Path]) -> Path:
    if not paths:
        raise FileNotFoundError("No JSON result files found")
    return max(paths, key=lambda path: (path.stat().st_mtime_ns, path.as_posix()))


def _github_link(relative_path: str) -> str:
    return f"{REPOSITORY_URL}{relative_path}"


def _percent(value: float) -> str:
    return f"{value * 100:.3g}%"


def _environment(machine: dict[str, Any]) -> str:
    fields = (
        ("os", "OS"),
        ("python", "Python"),
        ("cpu_count", "CPUs"),
        ("sqlite", "SQLite"),
    )
    return "; ".join(f"{label} {machine[key]}" for key, label in fields if key in machine)


def _benchmark_results() -> list[dict[str, Any]]:
    files = sorted((ROOT / "benchmarks" / "results").rglob("*.json"))
    candidates: dict[tuple[str, str], list[Path]] = {}
    for path in files:
        result = _read_json(path)
        machine = result.get("machine")
        configuration = result.get("configuration")
        if not isinstance(machine, dict) or not isinstance(configuration, dict):
            continue
        durability = configuration.get("durability")
        if durability not in {"strict", "balanced"} or configuration.get("quick") is not False:
            continue
        identity = (
            json.dumps(machine, sort_keys=True),
            str(durability),
        )
        candidates.setdefault(identity, []).append(path)

    selected: list[dict[str, Any]] = []
    for _identity, paths in sorted(candidates.items()):
        path = _latest(paths)
        result = _read_json(path)
        selected.append(
            {
                "source": path.relative_to(ROOT).as_posix(),
                "environment": _environment(result["machine"]),
                "durability": result["configuration"]["durability"],
                "data": result,
            }
        )
    if not selected:
        raise FileNotFoundError("No full strict or balanced benchmark JSON results found")
    return selected


def _evaluation_results() -> list[dict[str, Any]]:
    paths = sorted((ROOT / "evals" / "results").glob("*.json"))
    if not paths:
        raise FileNotFoundError("No evaluation JSON result files found")
    selected: list[dict[str, Any]] = []
    for path in paths:
        is_independent = bool(
            re.search(r"independent|red[-_]?team", path.stem, flags=re.IGNORECASE)
        )
        if path.stem != "baseline_rules_v1" and not is_independent:
            continue
        result = _read_json(path)
        source_environment = result.get("environment")
        if not isinstance(source_environment, str):
            machine = result.get("machine")
            source_environment = (
                _environment(machine) if isinstance(machine, dict) else "Not recorded in result"
            )
        selected.append(
            {
                "source": path.relative_to(ROOT).as_posix(),
                "environment": source_environment,
                "independent": is_independent,
                "data": result,
            }
        )
    if not selected:
        raise FileNotFoundError("No baseline or explicitly named independent evaluation found")
    own = [item for item in selected if not item["independent"]]
    independent = [item for item in selected if item["independent"]]
    ordered = []
    if own:
        ordered.append(max(own, key=lambda item: ROOT.joinpath(item["source"]).stat().st_mtime_ns))
    ordered.extend(
        sorted(
            independent,
            key=lambda item: (
                item["environment"],
                item["source"],
            ),
        )
    )
    return ordered


def _quick_chaos_trial_count() -> int:
    tree = ast.parse(QUICK_CHAOS_TEST.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef) or node.name != "test_seeded_quick_crash_trials":
            continue
        for child in ast.walk(node):
            if (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Name)
                and child.func.id == "_run_chaos_trials"
                and child.args
                and isinstance(child.args[0], ast.Constant)
                and isinstance(child.args[0].value, int)
            ):
                return child.args[0].value
    raise ValueError(f"Unable to read quick chaos trial count from {QUICK_CHAOS_TEST}")


def _chaos_violation_count() -> int:
    text = QUICK_CHAOS_TEST.read_text(encoding="utf-8")
    match = re.search(r"violations=(\d+)", text)
    if match is None:
        raise ValueError(f"Unable to read violation summary from {QUICK_CHAOS_TEST}")
    return int(match.group(1))


def _rows() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    evaluations = _evaluation_results()
    benchmarks = _benchmark_results()
    chaos_trials = _quick_chaos_trial_count()
    chaos_violations = _chaos_violation_count()
    has_independent_evaluation = any(item["independent"] for item in evaluations)

    rows: list[dict[str, Any]] = []
    for evaluation in evaluations:
        data = evaluation["data"]
        metrics = (
            f"precision {_percent(float(data['precision']))}; "
            f"recall {_percent(float(data['recall']))}; "
            f"false-positive rate {_percent(float(data['false_positive_rate']))}"
        )
        misses = data.get("misses")
        if isinstance(misses, list):
            metrics += f"; missed cases {len(misses)}"
        independent = evaluation["independent"]
        label = (
            "Independent red-team evaluation"
            if independent
            else "Project-generated guard v1 evaluation"
        )
        caveat = (
            "Independent result; misses are included in the result artifact."
            if independent
            else "Project-generated development split; held-out data is not used for these scores. "
            "Independent evaluation welcome. "
            + (
                "Independent red-team results are listed separately."
                if has_independent_evaluation
                else "No independent red-team result file is checked in."
            )
        )
        command = data.get("reproduction_command", "python -m evals.run_eval")
        rows.append(
            {
                "what": label,
                "result": metrics,
                "environment": evaluation["environment"],
                "command": command,
                "caveat": caveat,
                "source": evaluation["source"],
            }
        )

    chaos_source = QUICK_CHAOS_TEST.relative_to(ROOT).as_posix()
    for mode in ("strict", "balanced"):
        rows.append(
            {
                "what": f"Seeded chaos trials ({mode})",
                "result": f"{chaos_trials} trials; {chaos_violations} violations on a passing run",
                "environment": "Test runner environment is not recorded in a result artifact",
                "command": "pytest -q tests/chaos/test_chaos.py -k quick",
                "caveat": (
                    "Process-kill and tail-loss simulation; assertions cover recovery invariants."
                ),
                "source": chaos_source,
            }
        )

    for benchmark in benchmarks:
        data = benchmark["data"]
        mode = benchmark["durability"]
        source = benchmark["source"]
        environment = benchmark["environment"]
        command = f"brapai bench --durability {mode}"
        common_caveat = "Local full benchmark result; hardware and runtime affect measurements."
        latency = data["guard_latency"]
        rows.extend(
            [
                {
                    "what": f"Guard decision latency ({mode}, p50/p95/p99)",
                    "result": (
                        f"{latency['p50_ms']:.4f}/{latency['p95_ms']:.4f}/"
                        f"{latency['p99_ms']:.4f} ms"
                    ),
                    "environment": environment,
                    "command": command,
                    "caveat": common_caveat,
                    "source": source,
                },
                {
                    "what": f"Event append throughput ({mode}, single/four processes)",
                    "result": (
                        f"{data['append_events_per_second']['single_process']:.0f}/"
                        f"{data['append_events_per_second']['four_processes']:.0f} events/s"
                    ),
                    "environment": environment,
                    "command": command,
                    "caveat": common_caveat,
                    "source": source,
                },
                {
                    "what": f"Resume time ({mode}; 1,000/10,000/100,000 events)",
                    "result": "/".join(
                        f"{seconds * 1000:.3f} ms"
                        for seconds in data["resume_seconds_by_event_count"].values()
                    ),
                    "environment": environment,
                    "command": command,
                    "caveat": (
                        "Prebuilt valid hash-chained logs; local measurement, not a guarantee."
                    ),
                    "source": source,
                },
                {
                    "what": f"Database growth ({mode}; per 1,000 events)",
                    "result": f"{data['database_bytes_per_1000_events']:,.0f} bytes",
                    "environment": environment,
                    "command": command,
                    "caveat": common_caveat,
                    "source": source,
                },
            ]
        )

    metrics = {
        "evaluations": [
            {
                "source": item["source"],
                "environment": item["environment"],
                "independent": item["independent"],
                "data": item["data"],
            }
            for item in evaluations
        ],
        "benchmarks": [
            {
                "source": item["source"],
                "environment": item["environment"],
                "durability": item["durability"],
                "data": item["data"],
            }
            for item in benchmarks
        ],
        "chaos": {
            "source": chaos_source,
            "trials_per_durability_mode": chaos_trials,
            "violations_on_passing_run": chaos_violations,
            "environment": "Not recorded in a result artifact",
            "reproduction_command": "pytest -q tests/chaos/test_chaos.py -k quick",
        },
    }
    return rows, metrics


def _proof_table(rows: list[dict[str, Any]]) -> str:
    lines = [
        "| What was measured | Result | Environment | How to reproduce | Caveat |",
        "|---|---|---|---|---|",
    ]
    for row in rows:
        source = row["source"]
        result = f"{row['result']} ([source]({_github_link(source)}))"
        command = f"`{row['command']}`"
        lines.append(
            "| "
            + " | ".join(
                (
                    row["what"],
                    result,
                    row["environment"],
                    command,
                    row["caveat"],
                )
            )
            + " |"
        )
    return "\n".join(lines)


def _replace_metrics(readme: str, table: str) -> str:
    if readme.count(BEGIN_MARKER) != 1 or readme.count(END_MARKER) != 1:
        raise ValueError("README must contain one pair of metrics markers")
    before, remainder = readme.split(BEGIN_MARKER, 1)
    _, after = remainder.split(END_MARKER, 1)
    return f"{before}{BEGIN_MARKER}\n{table}\n{END_MARKER}{after}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit nonzero when the README proof table differs from result data",
    )
    args = parser.parse_args(argv)
    try:
        rows, metrics = _rows()
        table = _proof_table(rows)
        current_readme = README_PATH.read_text(encoding="utf-8")
        expected_readme = _replace_metrics(current_readme, table)
        if args.check:
            if current_readme != expected_readme:
                print(
                    "README proof table is out of date; run tools/update_readme_metrics.py",
                    file=sys.stderr,
                )
                return 1
            print("README proof table matches result data")
            return 0
        README_PATH.write_text(expected_readme, encoding="utf-8", newline="\n")
        METRICS_PATH.write_text(
            json.dumps(metrics, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        print(f"Updated {README_PATH.relative_to(ROOT)} and {METRICS_PATH.relative_to(ROOT)}")
        return 0
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        print(f"Unable to update README metrics: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
