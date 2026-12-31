# CLI reference

The CLI stores local run state in SQLite. The global `--db PATH` option must
appear before the subcommand. `--json` is available on `runs`, `digest`,
`verify`, and `approvals list`; each JSON document has `schema_version: 1`.

## JSON output schemas

For MCP setup use [host discovery and dry-run configuration](MCP.md).
The read-only commands `discover`, `status` and `connect --dry-run` accept
`--json` and return an envelope with `version`, `read_only` and `hosts`.

### Review a specific approval

Run `brapai --db PATH approvals show APPROVAL_ID` to inspect the stored
redacted request, status, reason and expiry as JSON. Treat the output as
sensitive. Inspect the original trusted task before approving. Showing a
request does not authorize it.

### `brapai runs --json`

```json
{
  "schema_version": 1,
  "runs": [
    {
      "run_id": "string",
      "status": "string",
      "goal": "string"
    }
  ]
}
```

Runs are ordered by creation time. The schema does not expose event payloads.

### `brapai digest RUN_ID --json`

```json
{
  "schema_version": 1,
  "run_id": "string",
  "digest": "three-line human-readable digest"
}
```

### `brapai verify RUN_ID --json`

```json
{
  "schema_version": 1,
  "run_id": "string",
  "ok": true,
  "first_bad_seq": null
}
```

`first_bad_seq` is an integer when verification fails and `null` when it passes.

### `brapai approvals list --json`

```json
{
  "schema_version": 1,
  "approvals": [
    {
      "approval_id": "string",
      "run_id": "string",
      "step_id": "string or null",
      "action_hash": "sha256 hex digest",
      "status": "pending, approved, denied, expired, or consumed",
      "reason": "string",
      "expires_at": "UTC timestamp"
    }
  ]
}
```

The schema intentionally does not include approval request arguments.

## Check the environment

Run `brapai check` to test the local runtime, SQLite WAL support, disk space and write access. Use `--target PATH` to check a specific directory and `--policy FILE` to validate a policy.

In v0.2.2, `brapai check --mcp` also requires the optional
MCP gateway imports and reports their installed versions. It returns nonzero
if a required import or package is unavailable; install the optional extra
with `python -m pip install "brapai[mcp]"`. This is a dependency/API import
preflight only: it does not start a server, connect to a host, edit host
configuration, or prove tool-call compatibility. Use `python -m pip check`
for dependency version constraints, and the MCP setup flow for connection tests.
The original core-only check is unchanged without `--mcp`.

`brapai check --report PATH` writes a redacted JSON bundle with
`schema_version: 1`. It contains runtime versions, an allowlisted configuration
summary, and diagnostic checks; it does not read or include runs, events, or
approval payloads. In v0.2.2, combine `--mcp` with `--report` to include
MCP prerequisite results. Paths are replaced with placeholders. Review the report
before sharing it.

`--redact-paths` continues to redact paths in printed output and also
prevents the report destination from being echoed.

## Exit codes

| Code | Meaning |
|---:|---|
| 0 | Command completed successfully; `verify` passed; required environment checks passed |
| 1 | Operational or policy error, failed verification, or failed required environment check |
| 2 | Invalid command-line syntax (argparse) |
| 130 | Interrupted with Ctrl+C; committed events remain verifiable and interrupted work requires resume review |

An approval decision that is pending is represented by its normal command
behavior, not a distinct process exit code.


## Demo recovery counts (v0.2.2)

The enhanced source-build demo reports the actual persisted crash snapshot,
resume classification and recovery snapshot. After the interrupted worker exits,
the idempotent sample has 23 completed, 1 running, 16 pending, and 0 marked
uncertain steps. The planner records 1 historical uncertainty event and
classifies the step as retry-safe with its matching key. After recovery the
sample has 40 completed and 0 unresolved uncertain steps; the earlier event
remains in the audit log.

The optional `brapai demo --json` output adds a `recovery` object with
`at_crash` and `after_recovery` status counts, plus `classification` counts
(`uncertain`, `retry_safe`, `needs_review`). Existing summary fields remain.
The earlier 0.2.1 CLI does not print these new lines or JSON fields.

This local demonstration does not send a real email or reconcile an external
write. A non-idempotent call with an unknown result must stay unresolved until
its outcome has been reviewed against independent destination evidence.

## Read-only recovery inspection (v0.2.2)

Use this command on an existing local database to inspect unresolved running and
uncertain steps without resuming or modifying the workflow:

```
brapai --db brapai.sqlite recovery --json
brapai --db brapai.sqlite recovery --run-id RUN_ID --json
brapai --db brapai.sqlite recovery --step-id STEP_ID
```

An explicit run or step includes completed, pending and failed records too.
The JSON schema version is 1. Stable local run and step IDs identify the record;
they are not provider operation IDs or receipts. Key presence and reservation
flags report local records only, never key validity or provider deduplication.
Intent, result, failure, uncertainty, review and verified-completion event counts
report persisted history, not an independent receiver effect count. A verified
completion event records an operator's declaration, not independent proof.

Output excludes goals, tool names, arguments, receipt values, evidence text,
idempotency keys and hashes. Review output before sharing. The selected runs'
event chains are checked in the same read-only snapshot; an invalid chain,
missing database or unsupported schema is an error, without migration. An
empty default selection checks required table/column shape but no run chains.
Read-only means no workflow or ledger changes; SQLite may use or create WAL/SHM
sidecar files when opening a WAL-mode database. Chain verification does not authenticate
external receipts, detect every form of tampering, or establish step-table
consistency. The inspector never retries or resolves a step. Collect independent
receiver evidence before deciding on an uncertain dispatch.
