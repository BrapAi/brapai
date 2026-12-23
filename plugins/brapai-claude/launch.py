"""Start only the two project readers shipped with this plugin."""

import asyncio
import hashlib
import json
from pathlib import Path

from brapai import __version__
from brapai.adoption import _ensure_files, _project
from brapai.gateway import serve


def main():
    if __version__ != "0.2.1":
        raise SystemExit("Install brapai[mcp]==0.2.1 for this plugin.")
    home = Path.home() / ".brapai"
    selection = home / "project-path.txt"
    if not selection.is_file():
        raise SystemExit("Set ~/.brapai/project-path.txt to the absolute path of pyproject.toml.")
    path = Path(selection.read_text(encoding="utf-8-sig").strip())
    if not path.is_absolute() or path.name != "pyproject.toml" or not path.is_file():
        raise SystemExit("Expected an absolute path to pyproject.toml.")
    _, files = _project(path)
    cfg = json.loads(files["gateway.json"])
    reader = Path(__file__).resolve().with_name("inspect_project.py")
    cfg["args"] = ["-I", str(reader), str(path.resolve(strict=True))]
    files["gateway.json"] = json.dumps(cfg, indent=2)
    route = home / "routes" / hashlib.sha256(json.dumps(files).encode()).hexdigest()
    _ensure_files(route, files, True)
    asyncio.run(serve(route / "gateway.json"))


if __name__ == "__main__":
    main()
