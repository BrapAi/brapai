# Changelog

## Unreleased

- Streamline the README and move historical measurements to the benchmark guide; keep release-pin and captured-demo checks.

## 0.2.2

Developer preview.

- Add read-only recovery inspection with allowlisted local IDs and event counts; no automatic retry or resolution.

- Extend the source-hosted receiver-evidence lab with synthetic paginated readback coverage, distinguishing coherent complete evidence from mixed, incomplete or unsettled snapshots without changing runtime or retry decisions.

- Add a source-hosted receiver-evidence coverage lab with independent effect counts and conservative unknown/single/duplicate fixture classifications.

- Add opt-in `brapai check --mcp` dependency/API import preflight and redacted report support without changing the base check or contacting a host.

- Add a source-hosted synthetic receiver crash-boundary matrix with independent readback, repeat resume, and explicit review of a committed write with an interrupted receipt.

- Report actual persisted crash, resume classification and post-recovery step counts in the local demo.

- Refresh the README visual hierarchy and place the released core demo before optional client setup and evaluation evidence.

- Link the local recovery demo to optional developer feedback, without requesting logs or project data.

- Document the released core-wheel recovery demo separately from optional MCP and source setup.

- Added a manual Claude Code marketplace and a Cursor skill for the BrapAI 0.2.1 project inspector.

## 0.2.1

Developer preview.

- Preserve rule blocks on timeout, reject non-finite model scores and recheck optional models on every call.

- Added setup recovery suggestions and staged managed route creation to avoid leaving partial route files.

- Use `brapai check` for environment diagnostics. The flags and exit codes are unchanged.

- Added a setup preview for developers using Codex and Claude Code.

- Added a local installer with wheel checksum verification.
- Added one-host setup with a read-only preview, tool discovery, profile
  conflict checks and connection reuse across seven local client formats.
- Bundled the Python project inspector with the MCP extra.

## 0.2.0

- MCP initialization reports the installed BrapAI version. Added clean wheel
  checks for Windows, Linux and macOS before TestPyPI publication.
- Reject unsupported or duplicate policy fields and invalid limits at load time.

- Added the optional local STDIO MCP gateway and asynchronous runtime. Configured
  tools support input validation, explicit destination checks and human review.
- Added SQLite operation reservations shared by gateway processes and restarts.
  Each operation needs a stable key and a matching scope.
- Added read-only host discovery, registration status and connection previews.
- Recheck the gateway configuration before calls. Denials block the action.
  Expired reviews require a fresh decision. Reconnect after policy changes.
- Approval hashes now preserve JSON types, case and complete values. Re-request
  outstanding approvals after upgrading. Existing audit event hashes are unchanged.
- The gateway covers configured tools on one downstream server per process.
  Other host capabilities remain outside its control.

## 0.1.1

### Fixed

- Corrected destination detection for actual recipient and URL fields, including
  positional email recipients, attendees, message channels, IDN lookalikes, and
  URLs containing user information.
- Protected configured paths after traversal normalization, including reads,
  and narrowed destructive-word matching so prose about formatting is not
  treated as a destructive operation.
- Improved bounded Unicode and encoded-text normalization and recognized
  cloud access-key identifiers and documented checksum values more accurately.
- Kept per-run budget accounting scoped to identified runs; standalone guard
  evaluations no longer consume an implicit shared budget.
- Made diagnostic and CLI failures clearer for interrupted runs, unwritable
  locations, and database errors.

### Changed

- Made the package version in `src/brapai/__init__.py` the Hatch version source.
- Pinned GitHub Actions to immutable commit SHAs and added experimental Python
  3.14 CI coverage.
- Added fast-suite coverage enforcement and security lint rules.

### Added

- Added independent seed-1 red-team development and held-out splits, a fixed
  evaluation policy, and honest pre-hardening and post-hardening reports.
- Added legacy-database compatibility checks, release validation, diagnostics
  bundles, versioned JSON CLI output, and a cross-platform PyPI canary.
- Added tested release, CLI, platform, troubleshooting, and known-limit
  documentation.

### Security

- No event hash-chain or database schema changes.
- Added regression coverage for obfuscated inputs and protected-path
  traversal. PyPI Trusted Publishing attestations are enabled by the official
  PyPA publish action when the publisher is configured.

### Known limits

- The independent held-out set remains evaluation-only; its report exposes
  misses involving SQL-comment splitting, formatted amount strings, and
  semantic tool relevance. These cases were not used to tune this release.
- The rule-based guard remains heuristic and does not provide semantic
  understanding or an operating-system sandbox.

## 0.0.1

- Initial project scaffold.
- Added Phase 1 durable SQLite event logs, run and step graphs, checkpoints, and conservative resume planning.
- Added Phase 2 rule-based guard, normalization, taint tracking, approvals, redaction, shadow mode, CLI/reporting, eval harness, and demo foundations.
- Added Phase 3A reliability benchmarks, crash-chaos tests, install checks, environment diagnostics, and reliability documentation.
- Added Phase 3B strict and balanced durability modes, batched event writes, checkpoint-anchored resume verification, SQLite connection reuse, and both-mode crash/tail-loss tests.
