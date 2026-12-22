# Reliability

## Guarantees

- Run state, step intent/result events, and checkpoints are updated atomically
  in SQLite transactions. WAL mode and `synchronous=FULL` are enabled.
- After a process crash, resume verifies the event chain and classifies an
  interrupted step. A keyed idempotent step can be retried; an uncertain step
  without both idempotency and a key is left in `needs_review` and is not
  automatically run again.
- Idempotent guarded steps use their persisted step ID as the default provider
  idempotency key. Guarded callables can read it with
  `current_idempotency_key()` and can be bound to a persisted step ID during
  recovery after that step is pending.
- A reviewer can record a verified completion or non-completion for an
  uncertain step. A verified completion becomes `done`; a verified
  non-completion returns the step to `pending` for an explicit retry.
- The append-only event log links each event to the previous SHA-256 hash.
  Verification detects accidental edits, missing sequence numbers, and
  reordering.

Exactly-once effects outside the database are possible only when the external
system honors the stable idempotency key. BrapAI records a step result once in
its own database, but cannot infer whether an external action completed if the
process died before that result committed.

For provider calls, pass `current_idempotency_key()` to the provider's
idempotency-key field or request header. The callable key option on
`Session.guard` can derive a distinct key from each invocation's arguments.
Providers without idempotency support still require a provider-specific lookup
or human review; BrapAI cannot inspect a generic Sent folder or external system.
After verifying the outcome, call `RunManager.resolve_uncertain_step` with
non-empty evidence. Model responses are not currently captured or replayed by
the SDK because it wraps tool callables, not model requests.

## Durability modes

`strict` is the default. Every write transaction uses SQLite WAL mode with
`synchronous=FULL`; a caller proceeds only after SQLite reports the commit
successful. A process kill rolls back an uncommitted transaction, while a
committed transaction is expected to survive a power loss when SQLite, the OS,
and storage correctly honor synchronization requests.

`balanced` uses `synchronous=NORMAL` for ordinary writes such as `step.result`,
`step.added`, and `run.*` progress events. Step intents, approval requests and
decisions, guard blocks and holds, and saved checkpoints always use
`synchronous=FULL` and commit before the caller proceeds. In particular,
`step.intent` is durable before guarded code can perform its external side
effect. A process kill does not normally discard already committed NORMAL-mode
WAL writes; a power loss may discard a suffix of ordinary writes since the last
full synchronization. A lost result leaves its earlier durable intent, so an
uncertain non-idempotent step is sent to review rather than automatically run
again. The last full-synced critical transaction also syncs preceding WAL
content.

Neither mode can compensate for storage or an operating system that lies about
`fsync`, and balanced mode does not promise power-loss survival for the latest
ordinary transactions. `checkpoint_interval` (default 500 events) controls
additional event-hash verification anchors; explicit state checkpoints remain
fully synchronized in either mode.

## Limits

- Side effects outside BrapAI's database cannot be rolled back.
- Durability depends on SQLite, the operating system, and storage honoring
  their transaction and `fsync` contracts. BrapAI cannot protect against a
  disk or OS that lies about durable writes.
- Hashes are tamper-evident, not signatures. A malicious local user who can
  rewrite the database can also recompute its event hashes.
- The guard is a risk-reduction layer, not a proof that an action is safe.

## Measured benchmark

The latest full strict and balanced runs, including their machine-readable
results, are [strict](../benchmarks/results/windows-python-3.12.7-strict.md)
and [balanced](../benchmarks/results/windows-python-3.12.7-balanced.md)
([strict JSON](../benchmarks/results/windows-python-3.12.7-strict.json),
[balanced JSON](../benchmarks/results/windows-python-3.12.7-balanced.json)).
They ran on Windows 11, Python 3.12.7, 8 logical CPUs, and SQLite 3.45.3, with
seed `20260314`, five timed repeats, and warm-ups.

| Metric | Strict, full | Balanced, full |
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

The [before/after comparison](../benchmarks/results/windows-python-3.12.7-phase3b-comparison.md)
includes the recorded Phase 3A quick baseline, a same-workload Phase 3B quick
run, and both Phase 3B full modes. Only the quick runs are a like-for-like
comparison; the full workloads are not compared as before/after percentages.
These are local measurements, not performance guarantees; hardware,
filesystem, Python, and SQLite versions affect the results.
The Phase 3B strict quick run completed in 10.97 seconds on this machine.

Reproduce the CI-sized run with:

```text
brapai bench --quick
```

Reproduce both full workloads with:

```text
brapai bench --durability strict
brapai bench --durability balanced
```

Commands accept `--seed INTEGER`, `--out DIR`, and `--checkpoint-interval N`.
Results are named for OS, Python version, and durability mode. Append
throughput uses `EventLog.append`; resume fixtures contain valid hash-chained
logs at 1,000, 10,000, and 100,000 events. Checkpoint overhead measures
synchronized state-checkpoint saves per step; guard percentiles measure warmed
decision calls; database growth measures the persisted database file after
1,000 events.

## Chaos testing

`tests/chaos/` runs seeded worker subprocesses using `sys.executable` and
argument lists. Each worker injects a fault locally by monkeypatching a
test-only function, then terminates with `os._exit`; the parent recovers the
database in a fresh process. The suite exercises a crash after a step intent,
in a checkpoint transaction, with an approval pending, and in a multi-event
resume transaction in both durability modes. Separate tail-loss tests truncate
ordinary events from a database copy and verify that durable intents remain.
The chaos tests simulate process kills and tail loss, not real power failure.
No production environment variable or CLI switch enables fault injection.

Every trial checks keyed-step completion, conservative handling of an uncertain
non-idempotent step, event sequence and hash-chain integrity, SQLite integrity,
and absence of a test secret in database bytes. Additional tests cover four
concurrent writers and SQLite's busy timeout.

The default pytest run includes 30 seeded crash trials per durability mode.
The extended suite runs 500 trials per mode and is marked `slow`; it runs in
the nightly workflow and before tagged releases:

```text
pytest -q
pytest -m slow -q
```
