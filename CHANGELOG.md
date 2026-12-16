# Changelog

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
- Made doctor and CLI failures clearer for interrupted runs, unwritable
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
