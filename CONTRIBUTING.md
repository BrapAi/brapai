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
```

## Pull requests

Keep changes focused, add tests for behavior, run the checks above, and describe the motivation
and validation in the pull request.
