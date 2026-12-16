# BrapAI documentation

BrapAI provides SQLite-backed run checkpoints and a dependency-free guard for
agent actions.

## User and release guides

- [CLI reference, JSON schemas, and exit codes](CLI.md)
- [FAQ](FAQ.md)
- [Troubleshooting](TROUBLESHOOTING.md)
- [Known issues](KNOWN_ISSUES.md)
- [Known evasion techniques](KNOWN_EVASIONS.md)
- [Release preparation](RELEASING.md)

## Durable steps and resume

Use `RunManager.add_step()` to define work and `begin_step()` before calling an
external provider. `complete_step()` records its result. On resume, BrapAI
verifies the event chain and classifies interrupted work. An interrupted step
is retry-safe only when it was marked idempotent and given an idempotency key;
otherwise it requires review. BrapAI does not know whether a provider's
deduplication window is still open, so the application must verify that before
retrying an external action.

## Guard policies and provenance

`session.untrusted(text, source)` records fingerprints of untrusted text.
Guarded actions compare their arguments against those fingerprints and apply
the configured policy and deterministic rules. This matching is heuristic; it
does not provide semantic taint propagation or an operating-system sandbox.

The policy schema includes recipient domains, protected paths, approval
requirements, amount limits, and a goal-to-tool `capability_map`. An empty
`capability_map` disables goal-to-tool relevance checks; omitting the field
loads the schema's built-in default map. The schema does not include separate
destination or parameter allowlists.

## Compatibility and storage

Version 0.1.1 does not change the public API, event hash-chain format, or
database schema. The compatibility tests open a database produced by BrapAI
0.1.0, verify its event chain, resume it, and check that existing events were
not rewritten. The runtime uses only the Python standard library; SQLite is
provided by Python.
