"""Exercise a release wheel with no editable install or inherited source paths."""

import os
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main(candidate: Path) -> None:
    wheels = list(candidate.glob("brapai-*.whl")) if candidate.is_dir() else [candidate]
    if len(wheels) != 1 or not wheels[0].is_file() or wheels[0].suffix != ".whl":
        raise ValueError("Supply one release wheel or a directory with exactly one wheel")
    wheel = wheels[0].resolve()
    version = wheel.name.split("-")[1]
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    with tempfile.TemporaryDirectory(prefix="BrapAI validation ") as folder:
        venv.create(folder, with_pip=True)
        python = Path(folder) / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

        def run(*args: str) -> None:
            subprocess.run([str(python), *args], cwd=folder, env=env, check=True)  # noqa: S603

        run("-m", "pip", "install", f"{wheel}[mcp]", "pytest")
        run("-m", "pip", "check")
        run(
            "-c",
            "import brapai,mcp,sys; from importlib.metadata import version; "
            "print('BrapAI', brapai.__version__, 'MCP SDK', version('mcp')); "
            "sys.exit(int(brapai.__version__ != sys.argv[1] or version('brapai') != sys.argv[1]))",
            version,
        )
        run(
            "-m",
            "pytest",
            "-o",
            "addopts=",
            "-p",
            "no:cacheprovider",
            "-q",
            str(ROOT / "tests/test_gateway.py"),
        )
        if "--codex" in sys.argv[2:]:
            run(str(ROOT / "tools/check_codex_gateway.py"))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
