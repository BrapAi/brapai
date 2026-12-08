# Phase 2: layered guard

The guard pipeline normalizes the goal, tool, arguments, and context text, runs
a deterministic rule registry, checks taint-flow fingerprints, aggregates the
highest severity, and optionally applies an escalate-only model hook. A
component exception or timeout fails closed to `hold`.

Rules R001-R008 cover external recipients, secrets, destructive operations,
amounts, injections, tool relevance, strict unknown tools, and truncation.
R009 detects taint flow into sensitive tools. R010-R012 hold repeated actions,
oversized runs, and cumulative budgets.

Taint fingerprints use word 5-grams and character 12-grams as SHA-256 hashes.
Only hashes and source labels persist. Rewording and partial copies may be
detected, but arbitrary transformations are not followed.

Approvals bind a canonical normalized action hash, expire according to policy,
and are consumed once. Optional HMAC signatures prevent local database-only
tampering. Shadow mode records would-have decisions and allows execution.
Secret redaction replaces values with correlated markers before durable logs,
checkpoints, and digests.

The future ML model can only escalate `allow` toward `hold` and cannot reduce
a rule-based `hold` or `block`. Heuristics can be evaded. The database protects
its own state and audit chain, not external side effects.
