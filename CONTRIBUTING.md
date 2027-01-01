# Contributing

## Development setup

Use Python 3.12 for development (Python 3.10+ is supported):

From a trusted repository checkout:

```console
python -m venv .venv
```

Activate the environment with `source .venv/bin/activate` on macOS/Linux or
`.\.venv\Scripts\Activate.ps1` in Windows PowerShell.

```console
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

## Checks

```text
ruff check .
ruff format --check .
mypy src
pytest
python tools/update_readme_metrics.py --check
```

The `--check` command verifies the checked-in proof table without modifying files.
If your change intentionally updates the evaluation or benchmark JSON results, run
`python tools/update_readme_metrics.py` to regenerate `docs/metrics.json` and the
benchmark proof table in `docs/BENCHMARKS.md`, and review the resulting diff.

## Pull requests

Keep changes focused, add tests for behavior, run the checks above, and describe the motivation
and validation in the pull request.
