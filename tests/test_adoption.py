import json
import os
import subprocess
import venv
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from brapai import __version__, adoption, onboarding
from brapai.cli import main

ROOT = Path(__file__).resolve().parents[1]
pytest.importorskip("mcp")


@pytest.fixture
def home(tmp_path, monkeypatch):
    path = tmp_path / "profile with spaces"
    path.mkdir()
    monkeypatch.setattr(Path, "home", lambda: path)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    return path


def invoke(capsys, host, *flags, source=None, code=0):
    assert main(["setup", "--host", host, *(source or ["--project", str(ROOT)]), *flags]) == code
    return json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("host", onboarding.HOSTS)
def test_register_and_reuse(host, home, monkeypatch, capsys):
    target = onboarding.profile(host)
    target.parent.mkdir(exist_ok=True, parents=True)
    original = (
        b'# keep\nsetting="private"\n'
        if host == "codex"
        else b'{"setting":"private","mcpServers":{"other":{}}}'
    )
    target.write_bytes(original)
    probe = AsyncMock()
    monkeypatch.setattr(adoption, "_probe", probe)
    plan = invoke(capsys, host)
    assert plan["status"] == "approval_required" and not plan["profile_changed"]
    assert not (home / ".brapai").exists()
    assert target.read_bytes() == original
    probe.assert_not_called()
    result = invoke(capsys, host, "--apply")
    assert result["gateway_verified"] and result["status"] == "registered"
    saved = target.read_bytes()
    parsed, group = onboarding.parse_profile(host, saved.decode())
    assert parsed["setting"] == "private"
    if host == "codex":
        assert saved.startswith(original)
    else:
        assert "other" in parsed[group]
    spec = parsed[group]["brapai-workspace"]
    assert spec["args"][-1] == result["gateway"]
    if host == "copilot":
        assert spec["tools"] == adoption.PROJECT_TOOLS
    assert invoke(capsys, host)["status"] == "configured"
    assert invoke(capsys, host, "--apply")["status"] == "reused"
    assert saved == target.read_bytes() and probe.await_count == 2
    assert (
        invoke(
            capsys,
            host,
            "--apply",
            source=["--gateway", str(ROOT / "examples/invoice-gateway.json")],
            code=1,
        )["status"]
        == "conflict"
    )
    assert saved == target.read_bytes() and probe.await_count == 2


def test_real_gateway_setup(home, capsys):
    result = invoke(capsys, "codex", "--apply")
    assert result["gateway_verified"] and result["profile_changed"]
    policy = Path(result["gateway"]).with_name("policy.json")
    policy.write_text("{}")
    assert invoke(capsys, "codex", "--apply", code=1)["status"] == "invalid_configuration"


def test_failed_probe_and_concurrent_change(home, capsys, monkeypatch):
    target = onboarding.profile("claude")
    monkeypatch.setattr(adoption, "_probe", AsyncMock(side_effect=TimeoutError))
    assert invoke(capsys, "claude", "--apply", code=1)["status"] == "verification_failed"
    assert not target.exists()

    async def edit(*args):
        target.write_text('{"other":1}')

    monkeypatch.setattr(adoption, "_probe", edit)
    row = invoke(capsys, "claude", "--apply", code=1)
    assert row["status"] == "profile_changed_during_setup"
    assert target.read_text() == '{"other":1}'
    assert not list(home.glob("*.lock"))
    target.write_text('{"other":1,"other":2}')
    assert invoke(capsys, "claude", "--apply", code=1)["status"] == "profile_error"


def test_bootstrap_plan_and_hash(home):
    manifest = json.loads((ROOT / "agent-setup.json").read_bytes())
    assert manifest["version"] == __version__
    assert set(manifest["hosts"]) == set(onboarding.HOSTS)
    folder = home.parent / "empty"
    venv.create(folder, with_pip=False)
    python = folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    args = [
        str(python),
        "-I",
        str(ROOT / "tools/bootstrap.py"),
        "--host",
        "codex",
        "--project",
        str(ROOT),
    ]
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), CODEX_HOME=str(home))

    def run(*flags):
        result = subprocess.run(
            [*args, *flags], env=env, capture_output=True, text=True, timeout=30
        )
        return json.loads(result.stdout)["status"]

    assert run() == "approval_required"
    assert run("--apply") == "trusted_hash_required"
    assert (
        run("--apply", "--wheel", str(ROOT / "README.md"), "--sha256", "0" * 64)
        == "wheel_hash_mismatch"
    )
    assert not list(home.iterdir())


def test_interrupted_route_can_retry(tmp_path, monkeypatch):
    target = tmp_path / "routes" / "private"
    files = {"gateway.json": "{}", "policy.json": "{}"}
    original = Path.write_text

    def interrupted(self, *args, **kwargs):
        if self.name == "policy.json":
            raise OSError("out of space")
        return original(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_text", interrupted)
        with pytest.raises(OSError, match="out of space"):
            adoption._ensure_files(target, files, True)
    assert not target.exists()
    adoption._ensure_files(target, files, True)
    adoption._ensure_files(target, files, False)
    assert (target / "policy.json").read_text() == "{}"


def test_invalid_project_has_actionable_hint(home, capsys):
    result = invoke(capsys, "codex", source=["--project", str(home)], code=1)
    assert "pyproject.toml" in result["hint"]
    assert not result["profile_changed"]
