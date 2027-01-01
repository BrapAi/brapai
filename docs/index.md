<p align="center"><img src="../src/brapai/assets/brapailogo.png" width="80" height="80" alt="BrapAI"></p>

# BrapAI documentation

BrapAI 0.2.2 provides a Python SDK, local SQLite recovery and a stdio MCP gateway. Preview a host connection before authorizing registration.

## User and release guides

- [MCP setup, supported routes, host verification and benchmarks](MCP.md)

- [CLI reference, JSON schemas, and exit codes](CLI.md)
- [Benchmark results and evaluation evidence](BENCHMARKS.md)
- [FAQ](FAQ.md)
- [Troubleshooting](TROUBLESHOOTING.md)
- [Known issues](KNOWN_ISSUES.md)
- [Known evasion techniques](KNOWN_EVASIONS.md)
- [Release preparation](RELEASING.md)

## Durable steps and resume

Use `RunManager.add_step()` to define work and `begin_step()` before calling an external provider. `complete_step()` records its result. If a process exits while a step is running, `resume()` classifies it as uncertain. A keyed idempotent operation whose provider deduplication window is still open is placed in `retry_safe_steps` and returned to `running`; a standard worker may call `begin_step()` again, which is idempotent for this resumed state. Completed and review-required steps cannot be started.

Set `idempotency_ttl_seconds` when adding a step or using `@session.guard`. BrapAI persists the corresponding `dedup_expires_at` timestamp. An expired key is sent to `needs_review_steps`, because the provider may accept a duplicate after its deduplication window closes. Steps without an idempotency key also require review after an interrupted attempt.

## Guard policies and provenance

`session.untrusted(text, source)` marks content and records only fingerprints. If a guarded step consumes content identified as untrusted, its string output inherits those source labels, so derived summaries are checked at later tool boundaries too. The guard holds or blocks sensitive actions involving tainted content according to policy and heuristic rules.

Policy JSON can define `destination_allowlist` and `parameter_allowlist`. These explicit entries are checked before heuristic recipient, injection, and taint rules, allowing configured workflows to proceed without heuristic false positives. Use exact destination values in `destination_allowlist`; `parameter_allowlist` maps argument names to exact allowed string values. Other policy fields retain their existing defaults.

Sensitive tool arguments containing an unconfigured external email address also receive the distinct `R013` risk finding when no untrusted source is identified. Configure the destination or parameter allowlist to establish trusted provenance for an approved destination.

An `ActionBlocked` exception keeps its original exception behavior and adds bounded `reason` and `agent_message` fields. Guidance identifies the source label when known and does not include the matched payload, allowing an agent to correct an action safely.

## Compatibility and storage

Existing policy files inherit the new allowlist defaults, and existing databases migrate automatically to the current SQLite schema. BrapAI uses only the Python standard library at runtime; SQLite is provided by Python.
