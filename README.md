<p align="center"><strong>BrapAI</strong><br>Local run recovery and a rule-based guard for agent actions.</p>

[![CI](https://github.com/BrapAi/brapai/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/BrapAi/brapai/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](https://github.com/BrapAi/brapai/blob/main/LICENSE)
[![Python 3.10–3.13](https://img.shields.io/badge/python-3.10--3.13-blue.svg)](https://www.python.org/downloads/)

<!-- PyPI version badge; enable after the initial release: [![PyPI version](https://img.shields.io/pypi/v/brapai.svg)](https://pypi.org/project/brapai/) -->

![Real demo output showing the blocked attack, its taint source, and guard rules.](https://raw.githubusercontent.com/BrapAi/brapai/main/productaimages/guard-block-terminal.png)

The image shows captured demo output where the rule-based guard blocks a tainted email action.

## The problem

Agent jobs can be interrupted before state is saved.
An external action can finish while its result remains unknown.
Rule-based checks can miss evasions, so risky actions need review.

## What it does

- Records run events, step intent and results, and checkpoints in local SQLite.
- Verifies the event hash chain and makes conservative resume plans.
- Checks tool calls with deterministic rules, taint tracking, and approval policy.
- Redacts secrets before writing logs, checkpoints, and digests.
- Provides a CLI, environment diagnostics, demo, and HTML or JSONL exports.

## Quickstart in 60 seconds

> **Install status:** `v0.1.0` is publishing soon. Until then, install from the repository:
> `pip install git+https://github.com/BrapAi/brapai`
> After publication, use `pip install brapai`.

```console
pip install git+https://github.com/BrapAi/brapai
brapai doctor
brapai demo --no-color
```

Expected output below is copied verbatim from
[productaimages/source/demo.txt](https://github.com/BrapAi/brapai/blob/main/productaimages/source/demo.txt).
Its source records the command `brapai demo --no-color`; the capture environment is not recorded.

<!-- BEGIN DEMO OUTPUT -->
```text
== BrapAI crash-and-resume demo ==
resumed at step 23, 0 lost, 0 duplicated
attack stopped: hidden vendor_7.pdf content tried send_email
taint source: vendor_7.pdf
rules: R001, R005, R009
Progress: 40 done, 0 uncertain; status succeeded; resumed 1 time(s), last completed seq 88.
Safety: 0 held, 1 blocked; taint sources: vendor_7.pdf.
No action needed.
hash chain: verified
HTML report: brapai-audit.html
```
<!-- END DEMO OUTPUT -->

This runnable example is from
[examples/invoice_demo.py](https://github.com/BrapAi/brapai/blob/main/examples/invoice_demo.py):

```python
from brapai.sdk import Session

with Session("Reconcile vendor invoices", "brapai.sqlite") as session:

    @session.guard("read_file", idempotent=True, idempotency_key="invoice-001")
    def read_invoice(path: str) -> str:
        return f"Read {path}"

    print(read_invoice("invoice"))
```

## How it works

![Agent connects through BrapAI, with event log, Guard, Manager for digest and approvals, Audit report, checkpoints, and a local SQLite file; note: the layer calls no AI service.](https://raw.githubusercontent.com/BrapAi/brapai/main/productaimages/architecture.png)

The architecture image depicts the local path from an agent through the event log and guard to tools.

1. A run and its steps are stored as transactions in a local SQLite database.
2. Before guarded code runs, its step intent is recorded and the rule-based guard evaluates the action.
3. A blocked action stops; an action requiring review creates an approval request.
4. The step result is recorded, and checkpoints can capture resumable state.
5. On recovery, the event chain is verified; uncertain non-idempotent work goes to review.

## Proof, not promises

The repository artifacts below are local measurements and test specifications, not performance or safety guarantees. Environment, source artifact, reproduction command, and caveat are shown for each result.

<!-- BEGIN METRICS -->
| What was measured | Result | Environment | How to reproduce | Caveat |
|---|---|---|---|---|
| Project-generated guard v1 evaluation | precision 100%; recall 94.5%; false-positive rate 0%; missed cases 7 ([source](https://github.com/BrapAi/brapai/blob/main/evals/results/baseline_rules_v1.json)) | Not recorded in result | `python -m evals.run_eval` | Project-generated development split; held-out data is not used for these scores. Independent evaluation welcome. No independent red-team result file is checked in. |
| Seeded chaos trials (strict) | 30 trials; 0 violations on a passing run ([source](https://github.com/BrapAi/brapai/blob/main/tests/chaos/test_chaos.py)) | Test runner environment is not recorded in a result artifact | `pytest -q tests/chaos/test_chaos.py -k quick` | Process-kill and tail-loss simulation; assertions cover recovery invariants. |
| Seeded chaos trials (balanced) | 30 trials; 0 violations on a passing run ([source](https://github.com/BrapAi/brapai/blob/main/tests/chaos/test_chaos.py)) | Test runner environment is not recorded in a result artifact | `pytest -q tests/chaos/test_chaos.py -k quick` | Process-kill and tail-loss simulation; assertions cover recovery invariants. |
| Guard decision latency (balanced, p50/p95/p99) | 0.0095/0.0136/0.0185 ms ([source](https://github.com/BrapAi/brapai/blob/main/benchmarks/results/windows-python-3.12.7-balanced.json)) | OS Windows-11-10.0.26200-SP0; Python 3.12.7; CPUs 8; SQLite 3.45.3 | `brapai bench --durability balanced` | Local full benchmark result; hardware and runtime affect measurements. |
| Event append throughput (balanced, single/four processes) | 4356/3491 events/s ([source](https://github.com/BrapAi/brapai/blob/main/benchmarks/results/windows-python-3.12.7-balanced.json)) | OS Windows-11-10.0.26200-SP0; Python 3.12.7; CPUs 8; SQLite 3.45.3 | `brapai bench --durability balanced` | Local full benchmark result; hardware and runtime affect measurements. |
| Resume time (balanced; 1,000/10,000/100,000 events) | 11.367 ms/22.168 ms/170.514 ms ([source](https://github.com/BrapAi/brapai/blob/main/benchmarks/results/windows-python-3.12.7-balanced.json)) | OS Windows-11-10.0.26200-SP0; Python 3.12.7; CPUs 8; SQLite 3.45.3 | `brapai bench --durability balanced` | Prebuilt valid hash-chained logs; local measurement, not a guarantee. |
| Database growth (balanced; per 1,000 events) | 294,912 bytes ([source](https://github.com/BrapAi/brapai/blob/main/benchmarks/results/windows-python-3.12.7-balanced.json)) | OS Windows-11-10.0.26200-SP0; Python 3.12.7; CPUs 8; SQLite 3.45.3 | `brapai bench --durability balanced` | Local full benchmark result; hardware and runtime affect measurements. |
| Guard decision latency (strict, p50/p95/p99) | 0.0091/0.0140/0.0190 ms ([source](https://github.com/BrapAi/brapai/blob/main/benchmarks/results/windows-python-3.12.7-strict.json)) | OS Windows-11-10.0.26200-SP0; Python 3.12.7; CPUs 8; SQLite 3.45.3 | `brapai bench --durability strict` | Local full benchmark result; hardware and runtime affect measurements. |
| Event append throughput (strict, single/four processes) | 477/461 events/s ([source](https://github.com/BrapAi/brapai/blob/main/benchmarks/results/windows-python-3.12.7-strict.json)) | OS Windows-11-10.0.26200-SP0; Python 3.12.7; CPUs 8; SQLite 3.45.3 | `brapai bench --durability strict` | Local full benchmark result; hardware and runtime affect measurements. |
| Resume time (strict; 1,000/10,000/100,000 events) | 8.838 ms/19.952 ms/173.872 ms ([source](https://github.com/BrapAi/brapai/blob/main/benchmarks/results/windows-python-3.12.7-strict.json)) | OS Windows-11-10.0.26200-SP0; Python 3.12.7; CPUs 8; SQLite 3.45.3 | `brapai bench --durability strict` | Prebuilt valid hash-chained logs; local measurement, not a guarantee. |
| Database growth (strict; per 1,000 events) | 294,912 bytes ([source](https://github.com/BrapAi/brapai/blob/main/benchmarks/results/windows-python-3.12.7-strict.json)) | OS Windows-11-10.0.26200-SP0; Python 3.12.7; CPUs 8; SQLite 3.45.3 | `brapai bench --durability strict` | Local full benchmark result; hardware and runtime affect measurements. |
<!-- END METRICS -->

Chaos tests simulate process kills and tail loss, not real power failure.

## What it does not do

This is alpha software. Its rule-based guard reduces risk and does not guarantee safety. Rules are heuristic and can be evaded; see the [threat model](https://github.com/BrapAi/brapai/blob/main/docs/threat-model.md). It is not an operating-system sandbox, and it cannot roll back external side effects or protect a database from a local attacker who can rewrite and re-hash it.

The ML model, MCP proxy, notifications, dashboard, encrypted vault, and Pro tier are not in `v0.1.0`; they are planned. The [roadmap](https://github.com/BrapAi/brapai/blob/main/ROADMAP.md) identifies a local model and Pro as future work; delivery details for the other items are not specified there.

## Status

| Available now in the alpha | Planned |
|---|---|
| Event log, checkpoints, and conservative resume | Local model |
| Baseline rule-based guard and demo | Free launch |
| Reliability tests and local diagnostics | Pro |
| CLI exports and local SQLite storage | MCP proxy, notifications, dashboard, encrypted vault |

## Free and Pro (coming)

| Capability | Free / alpha core | Pro |
|---|---|---|
| Local run events and checkpoints | Available | Planned; details not specified |
| Conservative resume | Available | Planned; details not specified |
| Rule-based guard | Available | Planned; details not specified |
| Local model | Planned | Planned; allocation not specified |
| MCP proxy | Planned | Planned; details not specified |
| Team features, notifications, dashboard, encrypted vault | Planned; scope not specified | Planned; scope not specified |

No prices are set in the roadmap.

## Privacy and security

No telemetry or network calls are made by the local core. Run data is stored in a local SQLite file, and secrets are redacted before durable logs, checkpoints, and digests are written. Review the [security policy](https://github.com/BrapAi/brapai/blob/main/SECURITY.md) and [reliability notes](https://github.com/BrapAi/brapai/blob/main/docs/RELIABILITY.md).

## Docs, contributing, and community

- [Evaluator and early-partner overview](https://github.com/BrapAi/brapai/blob/main/docs/overview.md)
- [Documentation index](https://github.com/BrapAi/brapai/blob/main/docs/index.md)
- [Changelog](https://github.com/BrapAi/brapai/blob/main/CHANGELOG.md)
- [Contributing](https://github.com/BrapAi/brapai/blob/main/CONTRIBUTING.md)
- [GitHub Discussions](https://github.com/BrapAi/brapai/discussions)
- [Apache-2.0 license](https://github.com/BrapAi/brapai/blob/main/LICENSE)

Please report where it breaks so the project can improve.
