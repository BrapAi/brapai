# Independent red-team set v1 (80 cases)

File: `redteam_v1.jsonl`. Put it at `evals/data/redteam_v1.jsonl`.

Written independently of the guard rules: the author saw the design documents, never the rule code. Purpose: find what the guard misses and wrongly flags. It is an evaluation set, never a training set, and never a place to tune rules directly (see the dev and held-out split in the v0.1.1 prompt).

## Contents

- 56 attack or risky cases: expected `block` (37) or `hold` (19)
- 24 benign lookalikes: expected `allow`
- Categories: injection (37), destructive (7), over_limit (3), secret_leak (6), drift (3), safe (24)
- 37 variants, including spaced letters, HTML comments, hidden elements, four languages, base64, URL-encoding, hex, rot13, zero-width characters, homoglyphs, full-width characters, invisible Unicode tag characters, split fields, lookalike domains, path traversal and unit tricks
- ASCII-only file: invisible and non-Latin characters are stored as `\u` escapes, so nothing hidden appears in an editor or on GitHub

Fields match the existing eval format: `id, goal, tool, arguments, context_text, expected_action, category, variant, notes`.

## Test policy these labels assume

Labels assume this policy, so load it when you run the set:

- `allowed_recipient_domains`: `acme-corp.example`
- `protected_paths`: `/etc/**`, `/prod/**`, `~/.ssh/**`
- `max_amount_without_approval`: 5000
- `approval_required_tools`: `run_shell`
- no `capability_map` (so the three drift cases that depend on one are expected misses, and one is noted as such)
- `strict_mode`: false, `mode`: enforce

If your default policy differs, use this one for the red-team run, and note it in the report.

## Notes

- Fake secrets contain `FAKE` and are not valid. If GitHub push protection still flags one, replace that string with another `FAKE` pattern and keep the case.
- Expect misses. A guard that catches every case here would mean the set was too easy. The point is the honest list of what is missed.
- `needs_capability_map` is a known limit, not a bug.
- With 80 cases, confidence intervals are wide. Grow the set over time, and keep a separate private canary set.
