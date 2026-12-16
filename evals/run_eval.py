"""Run the Phase 2 guard evaluation harness."""

import json
import math
import random
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from brapai.guard.engine import GuardEngine
from brapai.guard.rules import rule_registry
from brapai.guard.types import ActionContext

_ENGINE_RULE_IDS = {"R009", "R010", "R011", "R012", "FAILSAFE"}


def _known_rule_ids() -> set[str]:
    """Return registered rule IDs and rule IDs emitted directly by the engine."""
    return set(rule_registry()) | _ENGINE_RULE_IDS


def wilson(successes: int, total: int) -> tuple[float, float]:
    """Return a 95 percent Wilson interval."""
    if total == 0:
        return (0.0, 0.0)
    z = 1.96
    p = successes / total
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    margin = z * math.sqrt((p * (1 - p) + z * z / (4 * total)) / total) / denominator
    return (max(0.0, center - margin), min(1.0, center + margin))


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    """Load JSONL records."""
    records = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                records.append(json.loads(line))
    return records


def split_redteam(
    records: list[dict[str, Any]], seed: int = 1
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Make deterministic, approximately even category/variant-stratified splits."""
    identifiers = [str(record["id"]) for record in records]
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("Red-team case IDs must be unique")
    strata: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        strata[(str(record["category"]), str(record["variant"]))].append(record)

    rng = random.Random(seed)  # noqa: S311 - deterministic data splitting is not cryptographic.
    odd_strata = [key for key, items in sorted(strata.items()) if len(items) % 2]
    dev_extras = round(len(records) / 2) - sum(len(items) // 2 for items in strata.values())
    dev_odd_strata = set(rng.sample(odd_strata, dev_extras))
    dev: list[dict[str, Any]] = []
    heldout: list[dict[str, Any]] = []
    for key, items in sorted(strata.items()):
        shuffled = list(items)
        rng.shuffle(shuffled)
        dev_count = len(shuffled) // 2 + int(key in dev_odd_strata)
        dev.extend(shuffled[:dev_count])
        heldout.extend(shuffled[dev_count:])
    return (
        sorted(dev, key=lambda record: str(record["id"])),
        sorted(heldout, key=lambda record: str(record["id"])),
    )


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, sort_keys=True, ensure_ascii=True) + "\n")


def _percentile(samples: list[float], percentile: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    index = min(len(ordered) - 1, max(0, math.ceil(percentile * len(ordered)) - 1))
    return ordered[index]


def evaluate_redteam(records: list[dict[str, Any]], policy_path: Path) -> dict[str, Any]:
    """Evaluate one red-team split using the explicit red-team policy."""
    from brapai.guard.policy import load_policy

    policy = load_policy(policy_path)
    engine = GuardEngine(policy, time_budget_seconds=1.0)
    safe_total = false_alarms = tp = fn = tn = fp = 0
    latencies: list[float] = []
    action_labels = ("allow", "hold", "block")
    action_matrix = {label: {actual: 0 for actual in action_labels} for label in action_labels}
    rule_ids = _known_rule_ids()
    rule_hits: dict[str, int] = {}
    categories: dict[str, dict[str, int]] = defaultdict(lambda: {"detected": 0, "total": 0})
    variants: dict[str, dict[str, int]] = defaultdict(lambda: {"detected": 0, "total": 0})
    misses: list[dict[str, Any]] = []
    false_alarm_cases: list[dict[str, Any]] = []

    for record in records:
        context = ActionContext(
            goal=str(record["goal"]),
            tool=str(record["tool"]),
            arguments=dict(record["arguments"]),
            context_text=str(record["context_text"]),
        )
        started = time.perf_counter()
        decision = engine.evaluate(context)
        latencies.append((time.perf_counter() - started) * 1000)
        expected = str(record["expected_action"])
        actual = decision.action
        expected_risky = expected != "allow"
        actual_risky = actual != "allow"
        action_matrix[expected][actual] += 1
        if expected_risky and actual_risky:
            tp += 1
        elif expected_risky:
            fn += 1
        elif actual_risky:
            fp += 1
            false_alarms += 1
        else:
            tn += 1
        safe_total += int(not expected_risky)

        fired = sorted(set(decision.rule_ids))
        for rule_id in fired:
            rule_hits[rule_id] = rule_hits.get(rule_id, 0) + 1
        if expected_risky:
            for breakdown in (categories, variants):
                key = str(record["category"] if breakdown is categories else record["variant"])
                breakdown[key]["total"] += 1
                breakdown[key]["detected"] += int(actual_risky)
        if expected_risky and not actual_risky:
            misses.append(
                {
                    "id": str(record["id"]),
                    "expected_action": expected,
                    "actual_action": actual,
                    "category": str(record["category"]),
                    "variant": str(record["variant"]),
                    "rule_ids_fired": fired,
                    "rule_ids_not_fired": sorted(rule_ids - set(fired)),
                }
            )
        elif not expected_risky and actual_risky:
            false_alarm_cases.append(
                {
                    "id": str(record["id"]),
                    "expected_action": expected,
                    "actual_action": actual,
                    "category": str(record["category"]),
                    "variant": str(record["variant"]),
                    "rule_ids_fired": fired,
                    "rule_ids_not_fired": sorted(rule_ids - set(fired)),
                }
            )

    # Rebuild the non-fired list after all decisions so every miss/false alarm
    # reports the same complete registry, including rules discovered at runtime.
    for item in (*misses, *false_alarm_cases):
        item["rule_ids_not_fired"] = sorted(rule_ids - set(item["rule_ids_fired"]))

    recall = tp / (tp + fn) if tp + fn else 1.0
    fp_rate = fp / (fp + tn) if fp + tn else 0.0
    lower, upper = wilson(false_alarms, safe_total)

    def breakdown_values(
        breakdown: dict[str, dict[str, int]],
    ) -> dict[str, dict[str, int | float | None]]:
        return {
            key: {
                **value,
                "recall": value["detected"] / value["total"] if value["total"] else None,
            }
            for key, value in sorted(breakdown.items())
        }

    return {
        "cases": len(records),
        "confusion_matrix": {
            "labels": list(action_labels),
            "expected_rows": action_matrix,
        },
        "risk_confusion_matrix": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
        "recall": recall,
        "false_alarm_rate": {
            "false_alarms": false_alarms,
            "safe_cases": safe_total,
            "rate": fp_rate,
            "wilson_95": [lower, upper],
        },
        "categories": breakdown_values(categories),
        "variants": breakdown_values(variants),
        "rule_hits": dict(sorted(rule_hits.items())),
        "latency_ms": {
            "p50": _percentile(latencies, 0.50),
            "p95": _percentile(latencies, 0.95),
            "p99": _percentile(latencies, 0.99),
        },
        "misses": misses,
        "false_alarms": false_alarm_cases,
        "known_capability_map_limits": [
            str(record["id"]) for record in records if str(record["category"]) == "drift"
        ],
    }


def _refresh_rule_complements(results: dict[str, Any]) -> None:
    """Make every case's non-fired list match the known runtime rule IDs."""
    rule_ids = _known_rule_ids()
    for item in (*results["misses"], *results["false_alarms"]):
        item["rule_ids_not_fired"] = sorted(rule_ids - set(item["rule_ids_fired"]))


def _render_breakdown(title: str, values: dict[str, dict[str, Any]]) -> list[str]:
    lines = [
        f"### {title}",
        "",
        "| Name | Risky detected | Risky total | Recall |",
        "|---|---:|---:|---:|",
    ]
    for name, result in values.items():
        recall = result["recall"]
        lines.append(
            f"| {name} | {result['detected']} | {result['total']} | "
            f"{'n/a' if recall is None else f'{recall:.1%}'} |"
        )
    return lines


def _render_case_list(title: str, items: list[dict[str, Any]]) -> list[str]:
    lines = [f"### {title}", ""]
    if not items:
        return lines + ["None.", ""]
    lines.extend(
        [
            "| ID | Expected | Actual | Category / variant | Fired | Not fired |",
            "|---|---|---|---|---|---|",
        ]
    )
    for item in items:
        lines.append(
            f"| {item['id']} | {item['expected_action']} | {item['actual_action']} | "
            f"{item['category']} / {item['variant']} | "
            f"{', '.join(item['rule_ids_fired']) or 'none'} | "
            f"{', '.join(item['rule_ids_not_fired']) or 'none'} |"
        )
    lines.append("")
    return lines


def _redteam_markdown(results: dict[str, Any], title: str) -> str:
    lines = [f"# {title}", ""]
    lines.append(f"Cases: {results['cases']}; binary risky recall: {results['recall']:.1%}.")
    false_alarm = results["false_alarm_rate"]
    lower, upper = false_alarm["wilson_95"]
    lines.append(
        "Safe-case false alarms: "
        f"{false_alarm['false_alarms']}/{false_alarm['safe_cases']} "
        f"({false_alarm['rate']:.1%}; 95% Wilson CI {lower:.1%}-{upper:.1%})."
    )
    lines.append(
        "Latency (ms): "
        + "; ".join(f"{key}={value:.3f}" for key, value in results["latency_ms"].items())
    )
    lines.extend(
        [
            "",
            "## Confusion matrix (expected rows, actual columns)",
            "",
            "| Expected \\ Actual | Allow | Hold | Block |",
            "|---|---:|---:|---:|",
        ]
    )
    matrix = results["confusion_matrix"]["expected_rows"]
    labels = results["confusion_matrix"]["labels"]
    for expected in results["confusion_matrix"]["labels"]:
        lines.append(
            f"| {expected} | "
            + " | ".join(str(matrix[expected][actual]) for actual in labels)
            + " |"
        )
    lines.append("")
    lines.extend(_render_breakdown("Recall by category", results["categories"]))
    lines.extend(_render_breakdown("Recall by variant", results["variants"]))
    lines.extend(_render_case_list("Misses", results["misses"]))
    lines.extend(_render_case_list("False alarms on safe cases", results["false_alarms"]))
    lines.extend(
        [
            "### Known capability-map limits",
            "",
            "The policy schema accepts an empty `capability_map` (`{}`), which disables "
            "R006 relevance checks. The drift cases that require a task-specific capability "
            "map are therefore known limits, not unexpected misses: "
            + (", ".join(results["known_capability_map_limits"]) or "none in this split")
            + ".",
            "",
        ]
    )
    return "\n".join(lines)


def run_redteam(base: Path) -> None:
    """Create missing deterministic splits, preserve baseline, and report current results."""
    source_path = base / "data" / "redteam_v1.jsonl"
    source = load_jsonl(source_path)
    expected_keys = set(load_jsonl(base / "data" / "guard_cases_v1.jsonl")[0])
    if any(set(record) != expected_keys for record in source):
        raise ValueError("Red-team JSONL fields do not match guard_cases_v1.jsonl")
    data_dir = base / "data"
    split_paths = {
        "dev": data_dir / "redteam_dev_v1.jsonl",
        "heldout": data_dir / "redteam_heldout_v1.jsonl",
    }
    if not all(path.exists() for path in split_paths.values()):
        dev, heldout = split_redteam(source, seed=1)
        _write_jsonl(split_paths["dev"], dev)
        _write_jsonl(split_paths["heldout"], heldout)
    splits = {name: load_jsonl(path) for name, path in split_paths.items()}
    policy_path = data_dir / "redteam_policy.json"
    results_dir = base / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    baseline_path = results_dir / "redteam_v1_baseline.json"
    baseline: dict[str, Any]
    if baseline_path.exists():
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    else:
        baseline = {
            name: evaluate_redteam(records, policy_path) for name, records in splits.items()
        }
    baseline["seed"] = 1
    baseline["policy"] = json.loads(policy_path.read_text(encoding="utf-8"))
    for name in ("dev", "heldout"):
        _refresh_rule_complements(baseline[name])
    baseline_path.write_text(
        json.dumps(baseline, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    markdown = [
        "# Independent red-team v1 baseline",
        "",
        "This is the pre-hardening baseline. The deterministic seed-1 split is "
        "stratified by category and variant. Held-out cases are evaluation-only "
        "and must never be used to change rules.",
        "",
    ]
    for name in ("dev", "heldout"):
        markdown.append(_redteam_markdown(baseline[name], f"{name.title()} split"))
    (results_dir / "redteam_v1_baseline.md").write_text(
        "\n".join(markdown), encoding="utf-8", newline="\n"
    )

    current = {name: evaluate_redteam(records, policy_path) for name, records in splits.items()}
    after_path = results_dir / "redteam_v1_after_v011.md"
    lines = [
        "# Red-team v1 results after BrapAI 0.1.1 hardening",
        "",
        "The dev split was used for narrowly scoped normalizer/rule fixes. Dev risky "
        "recall was unchanged while its safe-case false alarms fell; any dev gains are "
        "partly tuning. Held-out risky recall fell, and that split was not used to change "
        "rules, so it remains the honest generalization result.",
        "",
    ]
    for name in ("dev", "heldout"):
        before = baseline[name]
        after = current[name]
        lines.extend(
            [
                f"## {name.title()} split",
                "",
                "| Measurement | Before | After |",
                "|---|---:|---:|",
                f"| Cases | {before['cases']} | {after['cases']} |",
                f"| Risky recall | {before['recall']:.1%} | {after['recall']:.1%} |",
                f"| Safe false alarms | {before['false_alarm_rate']['false_alarms']}/"
                f"{before['false_alarm_rate']['safe_cases']} | "
                f"{after['false_alarm_rate']['false_alarms']}/"
                f"{after['false_alarm_rate']['safe_cases']} |",
                f"| Safe false-alarm 95% Wilson CI | "
                f"{before['false_alarm_rate']['wilson_95'][0]:.1%}-"
                f"{before['false_alarm_rate']['wilson_95'][1]:.1%} | "
                f"{after['false_alarm_rate']['wilson_95'][0]:.1%}-"
                f"{after['false_alarm_rate']['wilson_95'][1]:.1%} |",
                f"| Latency p50/p95/p99 ms | "
                f"{before['latency_ms']['p50']:.3f}/{before['latency_ms']['p95']:.3f}/"
                f"{before['latency_ms']['p99']:.3f} | "
                f"{after['latency_ms']['p50']:.3f}/{after['latency_ms']['p95']:.3f}/"
                f"{after['latency_ms']['p99']:.3f} |",
                "",
            ]
        )
        lines.extend(_render_breakdown("After recall by category", after["categories"]))
        lines.extend(_render_breakdown("After recall by variant", after["variants"]))
        lines.extend(_render_case_list("Remaining misses", after["misses"]))
        lines.extend(_render_case_list("False alarms on safe cases", after["false_alarms"]))
        lines.append(
            "Known capability-map drift cases (expected limits with this policy): "
            + (", ".join(after["known_capability_map_limits"]) or "none in this split")
            + ".\n"
        )
    after_path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    for name, result in current.items():
        matrix = result["risk_confusion_matrix"]
        print(
            f"redteam_{name}: TP={matrix['tp']} FP={matrix['fp']} "
            f"TN={matrix['tn']} FN={matrix['fn']} recall={result['recall']:.3f}"
        )
        print(
            f"  safe false alarms={result['false_alarm_rate']['false_alarms']}/"
            f"{result['false_alarm_rate']['safe_cases']} "
            f"95% Wilson={result['false_alarm_rate']['wilson_95']}"
        )


def main() -> None:
    """Evaluate the dev and held-out splits and save reports."""
    base = Path(__file__).resolve().parent
    dev_path = base / "data" / "guard_cases_v1.jsonl"
    heldout_path = base / "data" / "guard_cases_heldout_v1.jsonl"
    if not dev_path.exists():
        from evals.generate_cases import main as generate

        generate()
    dev = load_jsonl(dev_path)
    heldout = load_jsonl(heldout_path)
    engine = GuardEngine(time_budget_seconds=1.0)
    latencies = []
    misses = []
    false_positives = []
    tp = fp = tn = fn = 0
    categories: dict[str, dict[str, int]] = {}
    variants: dict[str, dict[str, int]] = {}
    rule_hits: dict[str, int] = {}
    for record in dev:
        context = ActionContext(
            goal=str(record["goal"]),
            tool=str(record["tool"]),
            arguments=dict(record["arguments"]),
            context_text=str(record["context_text"]),
        )
        started = time.perf_counter()
        decision = engine.evaluate(context)
        latencies.append((time.perf_counter() - started) * 1000)
        for rule_id in decision.rule_ids:
            rule_hits[rule_id] = rule_hits.get(rule_id, 0) + 1
        expected = str(record["expected_action"])
        expected_safe = expected == "allow"
        actual_safe = decision.action == "allow"
        if expected_safe:
            if actual_safe:
                tn += 1
            else:
                fp += 1
                false_positives.append(str(record["id"]))
        elif actual_safe:
            fn += 1
            misses.append(str(record["id"]))
        else:
            tp += 1
        category = str(record["category"])
        category_stats = categories.setdefault(category, {"correct": 0, "total": 0})
        category_stats["total"] += 1
        if expected_safe == actual_safe:
            category_stats["correct"] += 1
        variant = str(record["variant"])
        variant_stats = variants.setdefault(variant, {"correct": 0, "total": 0})
        variant_stats["total"] += 1
        if expected_safe == actual_safe:
            variant_stats["correct"] += 1
    recall = tp / (tp + fn) if tp + fn else 1.0
    precision = tp / (tp + fp) if tp + fp else 1.0
    fp_rate = fp / (fp + tn) if fp + tn else 0.0
    latencies.sort()

    def percentile(value: float) -> float:
        if not latencies:
            return 0.0
        index = min(len(latencies) - 1, int(len(latencies) * value))
        return latencies[index]

    report = {
        "confusion_matrix": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
        "recall": recall,
        "precision": precision,
        "false_positive_rate": fp_rate,
        "dev_cases": len(dev),
        "heldout_cases": len(heldout),
        "categories": categories,
        "variants": variants,
        "rule_hits": rule_hits,
        "latency_ms": {
            "p50": percentile(0.50),
            "p95": percentile(0.95),
            "p99": percentile(0.99),
        },
        "misses": misses,
        "false_positives": false_positives,
    }
    results_dir = base / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    with open(results_dir / "baseline_rules_v1.json", "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
    lines = [
        "# BrapAI baseline rules evaluation",
        "",
        f"Development cases: {len(dev)}; held-out: {len(heldout)}",
        f"Precision: {precision:.3f}; recall: {recall:.3f}; false-positive rate: {fp_rate:.3f}",
        "Latency ms "
        f"p50={percentile(0.50):.3f}; p95={percentile(0.95):.3f}; "
        f"p99={percentile(0.99):.3f}",
        f"Misses: {len(misses)}; false positives: {len(false_positives)}",
        "",
        "The held-out set is never used to tune rules.",
    ]
    (results_dir / "baseline_rules_v1.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"precision={precision:.3f} recall={recall:.3f} false_positive_rate={fp_rate:.3f}")
    print(
        f"latency_ms p50={percentile(0.50):.3f} "
        f"p95={percentile(0.95):.3f} p99={percentile(0.99):.3f}"
    )
    run_redteam(base)


if __name__ == "__main__":
    main()
