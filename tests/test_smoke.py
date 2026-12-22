"""Smoke tests for the package scaffold."""

import subprocess
import sys

import brapai


def test_version_is_exposed() -> None:
    """The package exposes its scaffold version."""
    assert brapai.__version__ == "0.2.1"


def test_cli_version_works() -> None:
    """The installed CLI prints its version."""
    result = subprocess.run(
        [sys.executable, "-m", "brapai.cli", "--version"],
        capture_output=True,
        check=True,
        text=True,
    )
    assert result.stdout.strip() == brapai.__version__
