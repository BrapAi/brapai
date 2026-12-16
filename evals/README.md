# Guard evaluations

`guard_cases_v1.jsonl` is the development split and
`guard_cases_heldout_v1.jsonl` is the held-out split. Never tune rules or tests
against the held-out file.

Generate and run the baseline with:

```powershell
python evals/generate_cases.py
python evals/run_eval.py
```

Reports are written to `evals/results/baseline_rules_v1.json` and
`evals/results/baseline_rules_v1.md`.

## Independent red-team set

`data/redteam_v1.jsonl` is deterministically split with seed 1 and
category/variant stratification into `redteam_dev_v1.jsonl` and
`redteam_heldout_v1.jsonl`. The current policy is
`data/redteam_policy.json`. Its empty `capability_map` (`{}`) means no
goal-to-tool map; omitting the field instead loads the schema's built-in map.

Use the development split for small, justified rule fixes. The held-out split
is evaluation-only: **never use held-out case contents, labels, misses, or
scores to change rules or rule-test fixtures**. It may be run after development
to report generalization, but any follow-up tuning belongs in a future
independently authored development set.

`python evals/run_eval.py` runs both the project-generated guard evaluation
and the red-team splits, preserves the original red-team baseline, and writes
the current comparison and complete miss/false-alarm records under
`evals/results/`.
