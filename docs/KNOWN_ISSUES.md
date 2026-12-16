# Known issues and limits

- The deterministic guard is heuristic. It can miss semantic, multilingual, or
  structurally transformed instructions and can hold ordinary prose that
  resembles a risky action.
- Capability drift checks depend on a caller-supplied `capability_map`; with an
  empty map, the guard cannot infer which tools are relevant to a goal.
- SQL syntax splitting and comma-formatted amount strings remain uncovered by
  this release's dev split. They are reported in the independent held-out
  evaluation and were not tuned against it.
- The guard does not consistently infer whether untrusted content warrants
  public sharing or whether an action is relevant to a goal without a
  capability map. Three author-labelled drift cases exercise that boundary;
  explicit rules catch two, while one remains a miss.
- SQLite WAL and locking guarantees may not hold on network filesystems. Use a
  local disk and back up the database safely.
- A database hash chain is tamper-evident, not a signature. A local attacker
  who can rewrite the database can recompute it.
- External side effects cannot be rolled back. An interrupted non-idempotent
  action may need operator review even when the event log is intact.
- Framework-specific LangGraph and CrewAI examples were skipped: this release
  does not install pinned versions in an isolated optional CI job and verify
  their actual APIs.

See [known evasion techniques](KNOWN_EVASIONS.md) for the remaining evaluation
misses and planned mitigations. The held-out cases are evaluation-only and
must not be used to change guard rules.
