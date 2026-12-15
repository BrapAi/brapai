# AGENTS.md

Instructions for AI coding agents working ON the BrapAI repository. If you are wiring BrapAI into some other project, use `docs/agents/AGENTS.snippet.md` instead.

## What this project is

BrapAI is a zero-dependency, local Python layer for AI agents: crash-safe resume, a rule-based guard with taint tracking, approvals tied to the exact action, and a tamper-evident audit log. It is alpha software that reduces risk and does not guarantee safety.

## Setup and checks

```
python -m venv .venv
pip install -e ".[dev]"
ruff check . ; ruff format --check . ; mypy src ; pytest -q
```

Run all four before you finish. Fix failures instead of skipping tests.

## Hard rules

- Do not commit, push, tag or publish unless the person asks.
- The core package uses the standard library only. Optional extras (for example `models`, `mcp`) may carry dependencies; the core must not.
- No network calls at import time, no telemetry, no calls to any AI service.
- Do not change the event hash-chain format or the database schema without a migration, tests and the person's approval.
- Guard fail-safe: if a guard component errors, times out or cannot decide, the result is hold. Models may escalate a decision and never lower a rule's decision.
- Never edit expected labels in the evaluation files to improve a score. Never use the held-out or red-team sets to tune rules or train models.
- Fake secrets must contain `FAKE` or `EXAMPLE` and be invalid. Never commit real or realistic secrets.
- Do not disable tests, lint rules or type checks to get green.

## Conventions

- `src/` layout, strict type hints, docstrings on public functions.
- Windows, Linux and macOS must all work: no `shell=True`, use argument lists and `sys.executable`, handle paths with spaces and non-ASCII characters, close database connections in tests, use `tmp_path`.
- User-visible changes need a `CHANGELOG.md` entry. Behavior changes need docs.
- `training/`, `tools/` and `productaimages/` must not ship in the wheel.

## Where things are

- `src/brapai/`: runtime (events, runs, checkpoints, guard, approvals, SDK, CLI)
- `tests/`: unit, chaos and end-to-end tests
- `evals/`: evaluation sets and results (see `evals/README.md`)
- `docs/`: design notes, reliability, threat model, known evasions
- `.github/workflows/`: CI, nightly reliability, release

Releases are described in `docs/RELEASING.md`. Do not tag without the person.
