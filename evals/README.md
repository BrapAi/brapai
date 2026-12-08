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
