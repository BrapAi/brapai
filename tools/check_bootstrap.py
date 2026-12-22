"""Verify first install and idempotent registration in a disposable home."""

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def check(wheel: Path, wheelhouse: Path | None) -> None:
    with tempfile.TemporaryDirectory(prefix="BrapAI agent ") as tmp:
        home = Path(tmp)
        env = dict(
            os.environ,
            HOME=tmp,
            USERPROFILE=tmp,
            CODEX_HOME=str(home / ".codex"),
            CLAUDE_CONFIG_DIR=tmp,
        )
        env.pop("PYTHONHOME", None)
        env.pop("PYTHONPATH", None)
        empty = home / "start"
        venv.create(empty, with_pip=False)
        python = empty / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        command = [
            str(python),
            "-I",
            str(ROOT / "tools/bootstrap.py"),
            "--project",
            str(ROOT),
            "--apply",
        ]
        source = [
            "--wheel",
            str(wheel.resolve()),
            "--sha256",
            hashlib.sha256(wheel.read_bytes()).hexdigest(),
        ]
        if wheelhouse is not None:
            source.extend(["--wheelhouse", str(wheelhouse.resolve())])

        for host, state, runtime in (
            ("codex", "registered", "installed"),
            ("codex", "reused", "reused"),
            ("claude", "registered", "reused"),
        ):
            result = subprocess.run(  # noqa: S603
                [*command, "--host", host, *source],
                cwd=tmp,
                env=env,
                stdout=subprocess.PIPE,
                timeout=450,
                check=False,
            )
            report = json.loads(result.stdout)
            if (
                result.returncode
                or report["status"] != state
                or report["runtime"] != runtime
                or not report["gateway_verified"]
                or report["profile_changed"] != (state == "registered")
                or not Path(report["profile"]).resolve().is_relative_to(home.resolve())
            ):
                raise RuntimeError(f"Unexpected bootstrap result for {host}: {report}")
            print(host, state, runtime)
            source = []


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--wheelhouse", type=Path)
    args = parser.parse_args()
    candidate = args.candidate
    if candidate.is_dir():
        (candidate,) = candidate.glob("brapai-*.whl")
    check(candidate, args.wheelhouse)
