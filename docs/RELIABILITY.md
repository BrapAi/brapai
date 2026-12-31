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

## Independent receiver walkthrough

The normal CLI demo retries an idempotent simulated step. To inspect a different
failure boundary, save [receiver_recovery.py](../examples/receiver_recovery.py)
from this repository in a new directory and run the script using the released
base package. The example is source-hosted; it is not a new CLI command or
bundled script in the v0.2.1 wheel (the compatibility baseline). No MCP extra, account or model is required.

In an activated Python 3.10+ virtual environment:

```sh
python -m pip install "brapai==0.2.1"
python receiver_recovery.py
```

The script creates temporary local SQLite databases, starts its own synthetic
worker, waits for a receiver commit, then stops that worker before the receipt
is recorded. It reads the receiver independently from the agent database. It
does not stop another process or touch a real ticketing service.

Expected output:

```text
Before recovery: step=running, receiver effects=1, result recorded=no
After recovery: step=uncertain, review required, receiver effects=1
Bound retry refused: receiver effects still 1
Unresolved outcome remains held; no automatic reconciliation
Historical uncertainty events=1; audit chain verified
```

For a separate new synthetic run, deliberately opt into recording verified
completion after checking the authoritative local receiver row:

```sh
python receiver_recovery.py --record-verified-completion
```

The fourth line becomes `Verified synthetic completion recorded: step=done,
receiver effects=1`; the historical uncertainty event remains. This is an
explicit review decision using known fixture evidence, not automatic provider
reconciliation. The fixture is intentionally non-deduplicating and the bound
retry uses the same persisted step. It makes no claim about unrelated steps,
provider idempotency, power failure, real external state or exactly-once
delivery. If a barrier times out, report Python/BrapAI version and OS; don't
relax the guard or repeat a real write. Each run cleans up its disposable files.

For the controlled boundary matrix, run:

```sh
python receiver_recovery.py --boundary-matrix
```

Each row starts a fresh temporary fixture with its operation ID recorded in a
custom application event before dispatch. A committed receiver row contains
that operation ID and a distinct synthetic receipt; the agent has not yet
recorded that receipt in a result event. The receiver deliberately does not
honor idempotency keys: an operation ID identifies an action but does not
make replay safe. The controller kills its own worker at a different barrier,
then independently checks receiver rows and the agent ledger:

| Stopped worker at | Step before → after resume | Independent receiver effects before and after | Intent / result / uncertainty events |
| --- | --- | ---: | --- |
| Before intent (no dispatch) | pending → pending, ready | 0 → 0 | 0 / 0 / 0 |
| After intent, before dispatch | running → uncertain, review | 0 → 0 | 1 / 0 / 1 |
| Entered synthetic receiver, before commit | running → uncertain, review | 0 → 0 | 1 / 0 / 1 |
| Committed receiver row, before receipt | running → uncertain, review | 1 → 1 | 1 / 0 / 1 |

The example invokes the public resume API again after recovery has completed;
it verifies unchanged prior ledger records, unchanged counts and a valid
hash chain. It does not dispatch the pending step. In the three uncertain
cases, a bound retry is refused and the receiver count stays unchanged. The
known zero effects in the two pre-commit fixtures are independently observed
synthetic facts, not an inference from a missing receipt. The
dispatch-before-commit barrier is inside a local simulated callable, not a
real network timeout. A process death **during** the resume transaction is a
different test-only fault injection covered by the
[repository chaos suite](../tests/chaos/test_chaos.py); the public matrix
repeats completed resume calls, not internal transaction injection.

For real provider calls, persist an operation identity and use a provider
idempotency key where supported. If a dispatch may have reached a provider,
a missing response or a missing search result alone does not establish zero
effects; reconcile using authoritative readback or pause for review.


## Receiver evidence coverage lab

A caller trace can report only what the caller observed. A passing duplicate
check on that trace does not establish that an external action happened only
once. Run the separate [receiver_evidence.py](../examples/receiver_evidence.py)
lab with the tested v0.2.1 compatibility baseline in a disposable Python environment:

```sh
python -m pip install "brapai==0.2.1"
python receiver_evidence.py
```

The first path repeats the same synthetic non-idempotent SQLite write after the
first commit loses its receipt; independent readback observes two distinct
receipts. The second uses BrapAI's async Runtime with an explicit fixture
approval and persisted operation key. The first dispatch commits and loses its
receipt; the identical-key retry is refused with UNCERTAIN. Independent readback
observes one effect, and the ledger remains uncertain with one intent, one
uncertainty event, no result and a valid hash chain. No real provider, model,
network call, or automatic resolution is involved.

The lab's conservative example-only evidence contract is:

| Independent evidence for the exact operation and subject | Fixture verdict |
| --- | --- |
| Missing, untrusted, conflicting, repeated observation of the same receipt, or malformed | UNKNOWN |
| Incomplete coverage with just one authoritative matching row | UNKNOWN |
| At least two authoritative distinct matching committed rows, even if further coverage is unknown | VERIFIED_DUPLICATE |
| Complete authoritative coverage of exactly one matching committed row | VERIFIED_SINGLE |
| Empty readback in this lost-receipt fixture | UNKNOWN |

Authenticity and coverage are separate explicit assertions by the controlled
fixture: readback comes from its own receiver, and complete coverage means
all receiver rows after simulated operations have settled. Two distinct
authentic matching effects establish a duplicate even without exhaustive
coverage; a single match needs complete coverage to establish a single effect.
Neither assertion is inferred from a successful query, a caller PASS, a missing
receipt, or the BrapAI event log. Real providers require their own authoritative readback
contract. This local helper is not a core API or a provider classifier; no
verdict authorizes a retry or resolves an uncertain step. A repeated receipt
is not an independent second effect. Empty readback is not a terminal
non-completion proof.

The same fixture now includes a synthetic paginated readback matrix, prompted
by [developer feedback](https://github.com/orgs/BrapAi/discussions/3#discussioncomment-20879462).
The source helper preserves the original evidence verdicts and adds explicit
coverage checks for paginated observations. One genuine receipt is not proof
of a single effect when coverage is incomplete.

| Synthetic page evidence for the exact operation and subject | Fixture verdict |
| --- | --- |
| Coherent, authoritative, settled chain ending at a terminal cursor, with one distinct receipt | VERIFIED_SINGLE |
| Missing continuation, unsettled readback, or missing terminal coverage for one receipt | UNKNOWN |
| Mixed or absent snapshot identities, missing/wrong/repeated continuation token, wrong scope, untrusted page, or repeated receipt | UNKNOWN |
| Coherent authoritative chain with two distinct matching receipts, even with a missing terminal page | VERIFIED_DUPLICATE |
| Coherent complete but empty readback | UNKNOWN |

Every page in a coherent chain must describe the same exact operation and
subject and have a nonempty snapshot identifier. Traversal must start at the
initial cursor, follow each continuation in order without reuse, and end at a
terminal cursor to establish complete coverage. A stable snapshot identifier
alone does not establish coverage: the fixture also requires an explicit
assertion that the readback covers the settled operation. An eventually
consistent service without such an authoritative coverage contract cannot
establish a single effect merely by returning one real receipt.

Snapshot identifiers, cursors and settled assertions here are fabricated
offline controls, not a real provider protocol or a generic watermark
implementation. No provider integration, query, automatic retry, approval
or ledger resolution is added. Pagination results are exported separately
as `pagination_matrix` in the lab's JSON; the original
`evidence_matrix` is unchanged.

A separate fresh offline Agentest 3.10.2 experiment with released BrapAI
0.2.1 confirmed the same limitation for T1-006 and T2-003: both caller-only
traces passed, while independent receiver observations (one executed
`agentest.state_change` event per committed row, normalized to the same
logical operation) caused the two-effect case to fail and the one-effect
case to pass. This is recorded evidence from a synthetic test, not a native
Agentest integration. The optional evidence-coverage declaration is an
upstream proposal, not an implemented Agentest rule. This example adds
no Agentest dependency and does not change the existing check semantics.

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
