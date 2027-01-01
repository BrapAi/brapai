"""Regenerate the benchmark proof table from checked-in result artifacts."""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BENCHMARKS_PATH = ROOT / "docs" / "BENCHMARKS.md"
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

    rows: list[dict[str, Any]] = []
    chaos_source = QUICK_CHAOS_TEST.relative_to(ROOT).as_posix()
    evaluation = next((item for item in evaluations if not item["independent"]), evaluations[0])
    evaluation_data = evaluation["data"]
    confusion = evaluation_data.get("confusion_matrix", {})
    false_positives = int(confusion.get("fp", 0))
    benign_cases = false_positives + int(confusion.get("tn", 0))
    rows.append(
        {
            "what": "Guard evaluation (project-generated development split)",
            "result": (
                f"{_percent(float(evaluation_data['recall']))} recall; "
                f"{len(evaluation_data.get('misses', []))} misses; "
                f"{false_positives} false positives among {benign_cases} benign cases"
            ),
            "source": evaluation["source"],
        }
    )

    rows.append(
        {
            "what": "Seeded crash-recovery trials",
            "result": (
                f"{chaos_trials} trials per durability mode; "
                f"{chaos_violations} violations on a passing run"
            ),
            "source": chaos_source,
        }
    )

    benchmarks_by_mode = {item["durability"]: item for item in benchmarks}
    strict = benchmarks_by_mode["strict"]
    balanced = benchmarks_by_mode["balanced"]
    strict_resume_ms = strict["data"]["resume_seconds_by_event_count"]["10000"] * 1000
    balanced_resume_ms = balanced["data"]["resume_seconds_by_event_count"]["10000"] * 1000
    rows.extend(
        [
            {
                "what": "Resume time (10,000-event logs)",
                "result": f"strict {strict_resume_ms:.3f} ms; balanced {balanced_resume_ms:.3f} ms",
                "source": [strict["source"], balanced["source"]],
            },
            {
                "what": "Guard decision latency (p50/p95/p99)",
                "result": "; ".join(
                    f"{mode} "
                    f"{item['data']['guard_latency']['p50_ms']:.4f}/"
                    f"{item['data']['guard_latency']['p95_ms']:.4f}/"
                    f"{item['data']['guard_latency']['p99_ms']:.4f} ms"
                    for mode, item in (("strict", strict), ("balanced", balanced))
                ),
                "source": [strict["source"], balanced["source"]],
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
        "| Headline result | Measurement | Source |",
        "|---|---|---|",
    ]
    for row in rows:
        sources = row["source"] if isinstance(row["source"], list) else [row["source"]]
        source_links = "; ".join(
            f"[{Path(source).name}]({_github_link(source)})" for source in sources
        )
        lines.append(
            "| "
            + " | ".join(
                (
                    row["what"],
                    row["result"],
                    source_links,
                )
            )
            + " |"
        )
    return "\n".join(lines)


def _replace_metrics(readme: str, table: str) -> str:
    if readme.count(BEGIN_MARKER) != 1 or readme.count(END_MARKER) != 1:
        raise ValueError("Benchmark guide must contain one pair of metrics markers")
    before, remainder = readme.split(BEGIN_MARKER, 1)
    _, after = remainder.split(END_MARKER, 1)
    return f"{before}{BEGIN_MARKER}\n{table}\n{END_MARKER}{after}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit nonzero when the benchmark proof table differs from result data",
    )
    args = parser.parse_args(argv)
    try:
        rows, metrics = _rows()
        table = _proof_table(rows)
        current_guide = BENCHMARKS_PATH.read_text(encoding="utf-8")
        expected_guide = _replace_metrics(current_guide, table)
        if args.check:
            if current_guide != expected_guide:
                print(
                    "benchmark proof table is out of date; run tools/update_readme_metrics.py",
                    file=sys.stderr,
                )
                return 1
            print("benchmark proof table matches result data")
            return 0
        BENCHMARKS_PATH.write_text(expected_guide, encoding="utf-8", newline="\n")
        METRICS_PATH.write_text(
            json.dumps(metrics, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        print(f"Updated {BENCHMARKS_PATH.relative_to(ROOT)} and {METRICS_PATH.relative_to(ROOT)}")
        return 0
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        print(f"Unable to update README metrics: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
