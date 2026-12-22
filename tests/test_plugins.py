"""Local plugin generation must preserve existing profiles and restrict its tool set."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def assert_branding(plugin):
    logo = (ROOT / "src/brapai/assets/brapailogo.png").read_bytes()
    interface = json.loads((plugin / ".codex-plugin/plugin.json").read_bytes())["interface"]
    claude = json.loads((plugin / ".claude-plugin/plugin.json").read_bytes())
    for path in (interface["logo"], interface["composerIcon"], claude["icon"]):
        assert (plugin / path).read_bytes() == logo


def test_local_plugin_marketplaces(tmp_path):
    pytest.importorskip("mcp")
    gateway = tmp_path / "project gateway.json"
    output = tmp_path / "private marketplace"
    cmd = [
        sys.executable,
        "-I",
        str(ROOT / "tools/prepare_plugins.py"),
        "--gateway",
        str(gateway),
        "--output",
        str(output),
    ]
    config = {
        "goal": "inspect",
        "command": "never-start",
        "database": "no.sqlite",
        "args": ["private"],
        "tools": {"project_summary": None},
    }
    gateway.write_text(json.dumps(config))
    assert subprocess.run(cmd, capture_output=True).returncode
    assert not output.exists()
    config["tools"]["dependency_groups"] = None
    gateway.write_text(json.dumps(config))
    subprocess.run(cmd, check=True)
    assert subprocess.run(cmd, capture_output=True).returncode
    plugin = output / "plugins/brapai"
    assert_branding(plugin)
    assert (plugin / "skills/brapai/SKILL.md").is_file()
    for file in (".claude-plugin/marketplace.json", ".agents/plugins/marketplace.json"):
        market = json.loads((output / file).read_bytes())
        assert market["name"] == "brapai-local"
        assert market["plugins"][0]["name"] == "brapai"
    spec = json.loads((plugin / ".mcp.json").read_bytes())["mcpServers"]["brapai-project"]
    assert spec["args"] == ["-I", "-m", "brapai.gateway", str(gateway.resolve())]
    assert spec["command"] == sys.executable
    assert not (tmp_path / "no.sqlite").exists()


def test_setup_skill_works_without_installed_runtime(tmp_path):
    output = tmp_path / "standalone"
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            str(ROOT / "tools/prepare_plugins.py"),
            "--setup-only",
            "--output",
            str(output),
        ],
        check=True,
    )
    plugin = output / "plugins/brapai-setup"
    assert_branding(plugin)
    assert not (plugin / ".mcp.json").exists()
    manifest = json.loads((plugin / ".codex-plugin/plugin.json").read_bytes())
    assert "mcpServers" not in manifest
    skill = plugin / "skills/brapai-setup"
    assert (skill / "SKILL.md").is_file()
    config = json.loads((skill / "agent-setup.json").read_bytes())
    probe = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            str(skill / "scripts/bootstrap.py"),
            "--project",
            str(ROOT),
            "--host",
            "claude",
        ],
        capture_output=True,
        check=True,
    )
    plan = json.loads(probe.stdout)
    assert plan["version"] == manifest["version"] == config["version"]
    assert plan["status"] == "approval_required" and not plan["profile_changed"]
