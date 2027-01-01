"""Guard against mixed versions in source checkouts before building a release."""

import shutil
from pathlib import Path

import pytest

from brapai import __version__
from tools.release_check import _check_release_surface

ROOT = Path(__file__).resolve().parents[1]


def test_release_surface_matches_package():
    _check_release_surface(ROOT, __version__)


@pytest.mark.parametrize(
    "path,old,reason",
    [
        ("README.md", "# BrapAI", "heading"),
        ("README.md", f"brapai=={__version__}", "installation pin"),
        ("README.md", f"brapai[mcp]=={__version__}", "installation pin"),
        ("server.json", f"brapai[mcp]=={__version__}", "runtime pin"),
        ("agent-setup.json", __version__, "setup version"),
        ("tools/bootstrap.py", __version__, "Bootstrap version"),
        ("README.md", "docs/assets/brapai-orbit.svg", "missing file"),
    ],
)
def test_reject_mixed_release(tmp_path, path, old, reason):
    for file in ("README.md", "server.json", "agent-setup.json", "tools/bootstrap.py"):
        target = tmp_path / file
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / file, target)
    target = tmp_path / path
    content = target.read_text(encoding="utf-8")
    assert old in content
    target.write_text(content.replace(old, "9.9.9", 1), encoding="utf-8")
    with pytest.raises(ValueError, match=reason):
        _check_release_surface(tmp_path, __version__)
