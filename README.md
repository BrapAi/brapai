# BrapAI

BrapAI is the reliability and safety layer for AI agents. Long jobs never lose their place, risky actions get stopped, and it runs on your machine with no third-party AI API.

[![CI](https://github.com/BrapAI/brapai/actions/workflows/ci.yml/badge.svg)](https://github.com/BrapAI/brapai/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)

## Demo

GIF coming soon.

## The problem

Long-running agent jobs can lose progress, and risky actions need oversight.

## What BrapAI does

Durable execution records and a safety layer for agent actions. Details are under development.

## Quickstart
Install with `pip install brapai`.

```python
with Session("Reconcile vendor invoices", "brapai.sqlite") as session:

    @session.guard(tool="send_email", idempotent=True, idempotency_key="invoice-email")
    def send_email(address: str, body: str) -> str:
        return "sent"
```

Run the cinematic local demo with `brapai demo`, use `brapai demo --no-color`
for plain output, or `brapai demo --json` for machine-readable summary output.
Set policy mode to `shadow` to log would-have decisions without blocking:

```json
{"_comment":"BrapAI policy","version":1,"mode":"shadow","strict_mode":true}
```

## How it works

The package is designed to run locally and use Python's standard library for core functionality.

## Free vs Pro

The free and Pro offerings are not yet defined.

## Honest limits

BrapAI is alpha software. It aims to reduce risk but does not guarantee safety.

## Security and privacy

No telemetry. The core package has no runtime dependencies and makes no third-party AI API calls.

## Reliability

See [docs/RELIABILITY.md](docs/RELIABILITY.md) for BrapAI's crash-recovery
guarantees and limits, reproducible benchmark results, and chaos-test method.

## Roadmap

See [ROADMAP.md](ROADMAP.md).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

Apache-2.0. See [LICENSE](LICENSE).
