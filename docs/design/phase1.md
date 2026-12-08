# Phase 1: durable execution core

Phase 1 stores a run, its task graph, an append-only event history, and optional
checkpoint snapshots in one SQLite database. The database uses WAL mode,
`synchronous=FULL`, foreign keys, and a 5-second busy timeout. Schema version 1
is installed on first open. Each write uses `BEGIN IMMEDIATE`; a state change
and its corresponding event (and, for checkpoints, the snapshot) commit in the
same transaction.

## Data model

- **runs** hold the goal, lifecycle status, timestamps, and JSON metadata.
- **steps** hold an execution status, attempt count, and optional idempotency
  key. **step_deps** records prerequisite edges; a step is ready only when all
  its prerequisites are done.
- **events** are sequenced per run and protected from SQL updates and deletes.
  Each event stores canonical JSON and a SHA-256 hash linked to the preceding
  event; the first link is 64 zeroes. Chain verification checks both sequence
  continuity and event contents.
- **checkpoints** hold JSON state tied to the event sequence of the
  `checkpoint.saved` event that records their creation.

## Intent/result protocol and uncertain work

Starting a step atomically appends `step.intent`, increments its attempt, and
sets it to running. Completing or failing it atomically appends the outcome
event and updates the status. On resume, a running step with no recorded
outcome is uncertain: its external side effect may already have happened.

An uncertain step is listed under `retry_safe` only when it is both marked
idempotent and has an idempotency key. All other uncertain steps are listed
under `needs_review` and are never selected as ready or automatically run.
This policy prevents the core from blindly repeating a possibly completed
non-idempotent side effect.

## Guarantees and limits

SQLite transactions prevent this database from recording a step outcome
without its corresponding event, or vice versa. Event hashes detect accidental
or direct row tampering when the chain is checked; they are not signatures and
do not protect against an attacker who can rewrite the database and recompute
the entire chain. WAL and full synchronous mode improve crash durability within
SQLite's and the filesystem's guarantees.

Side effects outside this database cannot be rolled back. A crash after an
external action but before its result is committed remains uncertain. Exactly-
once effects require the external operation to honor a stable idempotency key;
otherwise a human or application-level review must decide what to do next.
