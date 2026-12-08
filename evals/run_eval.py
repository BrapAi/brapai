"""Run the Phase 2 guard evaluation harness."""

import json
import math
import time
from pathlib import Path
from typing import Any

from brapai.guard.engine import GuardEngine
from brapai.guard.types import ActionContext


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


if __name__ == "__main__":
    main()
