import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from brapai import onboarding
from brapai.cli import main


@pytest.fixture
def home(tmp_path, monkeypatch):
    root = tmp_path / "user with spaces"
    root.mkdir()
    monkeypatch.setattr(Path, "home", lambda: root)
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PATH", "")
    return root


def test_discover_is_passive(home, monkeypatch, capsys):
    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected subprocess")

    monkeypatch.setattr(subprocess, "run", unexpected)
    assert main(["discover", "--json"]) == 0
    hosts = json.loads(capsys.readouterr().out)["hosts"]
    assert {row["host"] for row in hosts} == set(onboarding.HOSTS)
    assert not any(h["detected"] or h["live_verified"] for h in hosts)
    assert not list(home.iterdir())


def test_path_and_versions(home, monkeypatch, capsys):
    for folder in ("A", "B"):
        binary = home / folder / ("codex.exe" if os.name == "nt" else "codex")
        binary.parent.mkdir()
        binary.touch()
        binary.chmod(0o700)
    monkeypatch.setenv("PATH", os.pathsep.join(str(home / f) for f in ("A", "B", "A")))
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, b"test 1.2.3 private data"),
    )
    assert main(["discover", "--versions", "--json"]) == 0
    host = json.loads(capsys.readouterr().out)["hosts"][0]
    assert len(host["executables"]) == 2
    assert host["version"] == "1.2.3"


@pytest.mark.parametrize("host", onboarding.HOSTS)
def test_preview_and_conflict(home, capsys, host):
    pytest.importorskip("mcp")
    config = home / "my gateway.json"
    config.write_text(
        json.dumps(
            {
                "goal": "invoice",
                "database": "run.sqlite",
                "command": "never-run",
                "args": ["private argument"],
                "tools": {"read_file": None},
            }
        )
    )
    cmd = ["connect", host, "--gateway", str(config), "--dry-run", "--json"]
    target = onboarding.profile(host)
    assert main(cmd) == 0
    out = capsys.readouterr().out
    assert "private argument" not in out
    result = json.loads(out)["hosts"][0]
    assert result["change"] == "add"
    assert result["routes"] == ["read_file"]
    assert not target.exists()
    assert not (home / "run.sqlite").exists()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(result["fragment"], encoding="utf-8")
    assert onboarding.entry(host, target)["command"] == sys.executable
    assert main(cmd) == 0
    assert json.loads(capsys.readouterr().out)["hosts"][0]["change"] == "unchanged"
    conflicting = result["fragment"].replace("brapai.gateway", "private-secret")
    target.write_text(conflicting, encoding="utf-8")
    assert main(cmd) == 1
    out = capsys.readouterr().out
    assert "private-secret" not in out and "conflict" in out
    assert target.read_text(encoding="utf-8") == conflicting


def test_status_bad_config(home, capsys):
    empty = onboarding.profile("antigravity")
    empty.parent.mkdir(parents=True)
    empty.touch()
    assert onboarding.entry("antigravity", empty) is None
    profile = onboarding.profile("claude")
    profile.write_text('{"private-secret":')
    assert main(["status", "--json"]) == 1
    result = capsys.readouterr().out
    assert "private-secret" not in result
    assert "error" in json.loads(result)["hosts"][1]
    assert main(["status"]) == 1
    assert "private-secret" not in capsys.readouterr().out
