# BrapAI overview

## Problem

Agent runs can be interrupted while an external action is already in progress. A missing result can make a retry unsafe, and risky tool proposals need a review path.

## Who it is for

Developers evaluating local-first state recovery and deterministic action checks for AI-agent integrations. The current alpha is a Python package and CLI, not an operating-system sandbox or a hosted service.

## What exists today and what is planned

Available: a SQLite event log, checkpoints, conservative resume planning, a baseline rule-based guard, approval records, redaction, CLI diagnostics, and report exports.

Planned: a local model, free launch, Pro, MCP proxy, notifications, dashboard, and encrypted vault. The roadmap names local model and Pro work; exact scope and delivery versions for the other items are not specified.

## How it works

1. A run, step intent, and step outcome are stored in local SQLite.
2. The guard evaluates normalized action details with deterministic rules and taint checks.
3. A block stops the action; a hold creates an approval request.
4. Checkpoints capture state, while the event chain links records with hashes.
5. Resume verifies the chain and routes uncertain non-idempotent work to review.

## Open-core model

Free core: local event history, recovery, and baseline guard capabilities.
Pro: planned team features; exact capabilities are not yet specified.
Enterprise: a possible later offering; no details are present in the roadmap.

## Roadmap

Core event log, checkpoints, resume, guard baseline, demo, and reliability tests are implemented. The next roadmap work is a local model, then free launch, then Pro. See the [roadmap](https://github.com/BrapAi/brapai/blob/main/ROADMAP.md).

## Honest risks

This is alpha software. The rule-based guard reduces risk and does not guarantee safety; heuristics can be evaded and taint tracking does not follow arbitrary transformations. Local database access can defeat tamper evidence by rewriting the chain. External side effects cannot be rolled back, and uncertain work may need human review. See the [threat model](https://github.com/BrapAi/brapai/blob/main/docs/threat-model.md) and [reliability notes](https://github.com/BrapAi/brapai/blob/main/docs/RELIABILITY.md).

## Traction

Users: [FILL]
Downloads: [FILL]
Teams evaluating the project: [FILL]
