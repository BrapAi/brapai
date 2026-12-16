"""Generate a small SQLite compatibility fixture using the published 0.1.0 CLI."""

from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import subprocess
import tempfile
import venv
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "tests" / "fixtures" / "v010.db"
MAX_FIXTURE_BYTES = 1_000_000


def _run(command: list[str], *, cwd: Path | None = None) -> None:
    subprocess.run(command, cwd=cwd, check=True)  # noqa: S603 - internal fixed argv only.


def create_fixture(output: Path = DEFAULT_OUTPUT) -> None:
    """Install BrapAI 0.1.0 in a temporary venv and copy its demo database."""
    output = output.resolve()
    with tempfile.TemporaryDirectory(prefix="brapai-v010-fixture-") as directory:
        temporary = Path(directory)
        environment = temporary / "venv"
        venv.EnvBuilder(with_pip=True).create(environment)
        scripts = environment / ("Scripts" if os.name == "nt" else "bin")
        python = scripts / ("python.exe" if os.name == "nt" else "python")
        cli = scripts / ("brapai.exe" if os.name == "nt" else "brapai")
        _run(
            [
                str(python),
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "brapai==0.1.0",
            ]
        )
        database = temporary / "brapai-0.1.0.sqlite"
        _run([str(cli), "--db", str(database), "demo", "--no-color"])

        output.parent.mkdir(parents=True, exist_ok=True)
        staged = temporary / "fixture.db"
        source_uri = f"file:{database.as_posix()}?mode=ro"
        with closing(sqlite3.connect(source_uri, uri=True)) as source:
            with closing(sqlite3.connect(staged)) as destination:
                source.backup(destination)
        size = staged.stat().st_size
        if size > MAX_FIXTURE_BYTES:
            raise RuntimeError(f"Generated compatibility fixture is too large: {size} bytes")
        shutil.copyfile(staged, output)
        print(f"Wrote {output} ({size} bytes)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    create_fixture(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
