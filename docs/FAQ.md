# Frequently asked questions

## Does BrapAI send data to a service?

The local core does not make telemetry or network calls. It stores run data in
SQLite on the selected machine. A tool function guarded by your application
can, of course, make its own network requests.

## Does the guard guarantee that an action is safe?

No. The guard applies deterministic rules and taint checks. It is not a
semantic policy engine, an operating-system sandbox, or a substitute for
reviewing external side effects. See [known limits](KNOWN_ISSUES.md) and
[known evasion techniques](KNOWN_EVASIONS.md).

## Can an interrupted action be retried automatically?

Only when the step is marked idempotent and has a provider-supported
idempotency key whose deduplication window is still valid. Other uncertain
steps require an operator to check the external system and resolve the step
with evidence.

## Can I use BrapAI with LangGraph or CrewAI?

There are no framework adapters in this release. Guard the Python callable
that your own integration invokes. Framework-specific examples are intentionally
omitted until they can be run in an isolated CI job against pinned, installed
framework versions.

## Where is run state stored?

In the SQLite file selected by `--db` or the SDK constructor. Keep it on a
local filesystem with sufficient free space and permissions. Hashes detect
accidental edits but are not signatures against a local attacker who can
rewrite the database.

## What should I attach to a bug report?

Include Python and BrapAI versions, the OS, a minimal reproduction, and the
output of `brapai doctor --report PATH` after reviewing it for sensitive
configuration. Do not attach a database or raw event payloads unless you have
reviewed and redacted them.
