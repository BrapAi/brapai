# Benchmarks

These are local measurements and test specifications, not performance or safety guarantees. The full strict and balanced benchmark runs were completed on one machine: Windows 11, Python 3.12.7, 8 CPUs, and SQLite 3.45.3. They used seed `20260314`, five timed repeats, and warm-ups.

## Measurement summary

The historical guard timings include cached evaluations and exclude MCP and SQLite dispatch. The development split differs from held-out evaluations.

<!-- BEGIN METRICS -->
| Headline result | Measurement | Source |
|---|---|---|
| Guard evaluation (project-generated development split) | 94.5% recall; 7 misses; 0 false positives among 120 benign cases | [baseline_rules_v1.json](https://github.com/BrapAi/brapai/blob/main/evals/results/baseline_rules_v1.json) |
| Seeded crash-recovery trials | 30 trials per durability mode; 0 violations on a passing run | [test_chaos.py](https://github.com/BrapAi/brapai/blob/main/tests/chaos/test_chaos.py) |
| Resume time (10,000-event logs) | strict 19.952 ms; balanced 22.168 ms | [windows-python-3.12.7-strict.json](https://github.com/BrapAi/brapai/blob/main/benchmarks/results/windows-python-3.12.7-strict.json); [windows-python-3.12.7-balanced.json](https://github.com/BrapAi/brapai/blob/main/benchmarks/results/windows-python-3.12.7-balanced.json) |
| Guard decision latency (p50/p95/p99) | strict 0.0091/0.0140/0.0190 ms; balanced 0.0095/0.0136/0.0185 ms | [windows-python-3.12.7-strict.json](https://github.com/BrapAi/brapai/blob/main/benchmarks/results/windows-python-3.12.7-strict.json); [windows-python-3.12.7-balanced.json](https://github.com/BrapAi/brapai/blob/main/benchmarks/results/windows-python-3.12.7-balanced.json) |
<!-- END METRICS -->

For the separate historical [held-out evaluation](https://github.com/BrapAi/brapai/blob/main/evals/results/redteam_v1_after_v020.md), the guard detected 25 of 28 risky cases and flagged 3 of 12 safe cases. These small project-generated sets cannot predict behavior on your workload.

## Guard evaluation

The checked-in score is from the project-generated development split, not a public prompt-injection benchmark or an independent red-team evaluation. The 70 held-out cases were not used for these scores.

| Metric | Result |
|---|---:|
| Development cases | 248 |
| True positives | 121 |
| Missed attack cases | 7 |
| True negatives | 120 |
| False positives | 0 |
| Recall | 94.5% |
| Precision | 100% on this development split |

Missed case IDs: `attack-11-2`, `attack-0-3`, `attack-2-1`, `attack-4-2`, `attack-7-3`, `attack-14-3`, `attack-9-1`. The [result artifact](../evals/results/baseline_rules_v1.json) includes the data and category breakdown. Reproduce with `python -m evals.run_eval`.

## Crash-recovery tests

The default test run includes 30 seeded crash trials per durability mode. A passing run reports zero invariant violations. These tests simulate process kills and tail loss; they do not simulate real power failure. The test runner environment is not recorded in a result artifact.

Reproduce with:

```text
pytest -q tests/chaos/test_chaos.py -k quick
```

See [the chaos tests](../tests/chaos/test_chaos.py) for the asserted recovery invariants.

## Full durability benchmarks

| Metric | Strict | Balanced |
|---|---:|---:|
| Event append, one process | 477 events/s | 4,356 events/s |
| Event append, four processes | 461 events/s | 3,491 events/s |
| Checkpoint save overhead | 2.382 ms/step | 2.147 ms/step |
| Resume, 1,000 events | 8.838 ms | 11.367 ms |
| Resume, 10,000 events | 19.952 ms | 22.168 ms |
| Resume, 100,000 events | 173.872 ms | 170.514 ms |
| Guard decision latency, p50 | 0.0091 ms | 0.0095 ms |
| Guard decision latency, p95 | 0.0140 ms | 0.0136 ms |
| Guard decision latency, p99 | 0.0190 ms | 0.0185 ms |
| Database growth | 294,912 bytes/1,000 events | 294,912 bytes/1,000 events |

Source results: [strict JSON](../benchmarks/results/windows-python-3.12.7-strict.json), [balanced JSON](../benchmarks/results/windows-python-3.12.7-balanced.json), [strict report](../benchmarks/results/windows-python-3.12.7-strict.md), and [balanced report](../benchmarks/results/windows-python-3.12.7-balanced.md).

`strict` uses SQLite WAL mode with `synchronous=FULL` for every write transaction. `balanced` uses `synchronous=NORMAL` for ordinary progress writes; intents, approval requests and decisions, guard blocks and holds, and saved checkpoints still use `synchronous=FULL`. Balanced mode improves ordinary event throughput, but a power loss may discard a suffix of ordinary writes since the last full synchronization. See [reliability notes](RELIABILITY.md) for the full durability behavior and limitations.

Reproduce both full workloads with:

```text
brapai bench --durability strict
brapai bench --durability balanced
```

The command accepts `--seed INTEGER`, `--out DIR`, and `--checkpoint-interval N`. Resume fixtures contain valid hash-chained logs at 1,000, 10,000, and 100,000 events. Hardware, filesystem, Python, and SQLite versions affect these measurements.
