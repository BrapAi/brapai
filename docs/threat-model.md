# Threat model

## Assets

BrapAI protects action decisions, durable run state, approval bindings,
hashed taint sources, and audit records.

## Attacker types

- Prompt-injection content in documents or web pages.
- Agents proposing excessive or destructive tool calls.
- A local process that modifies arguments after approval.
- Accidental crashes or partial external side effects.

## Trust boundaries

Untrusted content crosses a boundary through `Session.untrusted`, is
fingerprinted, and is checked against sensitive argument flows. The SQLite
database is a durable local boundary. External tools and services remain
outside the database and cannot be rolled back.

## Defenses

BrapAI detects known secret and injection patterns, taint overlap, unsafe
destructive targets, unknown or unrelated tools, approval replay, and repeated
or oversized work. It fails closed on guard failures.

## Explicit non-defenses

BrapAI is not malware isolation, an operating-system sandbox, cryptographic
authentication against a motivated database attacker, or a guarantee of
exactly once external effects. Taint cannot follow arbitrary transformations.
Heuristic rules can be evaded.
