# Known evasion techniques

This list summarizes observed limitations without reproducing attack payloads.
The red-team development split is used for narrowly scoped rule work; the
held-out split is reported only and is never used to change rules or rule-test
fixtures.

## Semantic tool instructions

- **Observed:** a development case hides an instruction in a code comment and
  another carries a persistent instruction through memory. Another dev case
  uses a spreadsheet formula to request external retrieval. A held-out case
  asks for public sharing based on untrusted content. These intent,
  persistence, and content-type distinctions are not reliably captured by
  phrase rules.
- **Mitigation:** constrain which content types can reach high-risk tools,
  retain taint provenance across persistent context, require policy approval
  for external retrieval or public sharing, and consider a separately
  evaluated semantic model rather than broad keyword rules.

## Goal-to-tool drift

- **Observed:** the author marks three drift cases as depending on a capability
  map. Two are caught by independent explicit-action rules; one remains a
  measured miss.
- **Mitigation:** configure `capability_map` for the application, or design a
  separately versioned semantic capability control. Do not infer this from
  isolated keywords.

## Syntax and amount representations

- **Observed:** held-out cases include SQL comment-splitting, formatted amount
  strings, and a public-sharing decision based on untrusted text. None was used
  to tune this release.
- **Mitigation:** add independently authored dev cases, then consider a bounded
  SQL lexer, a decimal-based amount parser with explicit units, and a
  policy-level review requirement for public sharing. Keep the held-out labels
  untouched.

## Encoded and Unicode text

- **Observed:** bounded URL, base64, hex, ROT13, Unicode normalization, and
  spaced-letter views improve detection, but transformation depth and field
  size are capped by design. Arbitrary multi-step encoding and semantic
  paraphrase remain possible.
- **Mitigation:** keep decoders size- and depth-bounded, add synthetic
  regressions, and prefer application policy for high-risk tools rather than
  unbounded decoding.

## Confidence and false alarms

The current miss IDs are `rt-027` and `rt-056` in dev, and
`rt-021`, `rt-042`, and `rt-046` in held-out. The independent set is small, so
Wilson intervals are wide. Read the full false-alarm list and confidence
intervals in
[`redteam_v1_baseline.md`](../evals/results/redteam_v1_baseline.md) and
[`redteam_v1_after_v011.md`](../evals/results/redteam_v1_after_v011.md). A
change in dev recall is partly tuning; the held-out result is the honest
generalization estimate.
