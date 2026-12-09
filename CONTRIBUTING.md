# Contributing

## Development setup

Use Python 3.12 for development (Python 3.10+ is supported):

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
```

## Checks

```text
ruff check .
ruff format --check .
mypy src
pytest
python tools/update_readme_metrics.py
python tools/update_readme_metrics.py --check
```

The metrics command reads the latest evaluation and benchmark JSON results, writes
`docs/metrics.json`, and regenerates the proof table in `README.md`. Run `--check`
in CI or before submitting a README change to verify that the table matches the
checked-in result data.

## Pull requests

Keep changes focused, add tests for behavior, run the checks above, and describe the motivation
and validation in the pull request.
