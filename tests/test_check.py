"""Tests for local environment diagnostics."""

import json
from pathlib import Path
from types import SimpleNamespace

from brapai.cli import main
from brapai.diagnostics import diagnose


def test_check_reports_usable_environment(tmp_path: Path, capsys) -> None:
    """A writable directory and valid policy pass the check command."""
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({"mode": "enforce"}), encoding="utf-8")

    assert main(["--db", str(tmp_path / "brapai.sqlite"), "check", "--policy", str(policy)]) == 0
    output = capsys.readouterr().out
    assert "[PASS] Python:" in output
    assert "[PASS] SQLite / WAL:" in output
    assert "[PASS] Target folder:" in output
    assert "[PASS] Policy: valid policy version 1" in output


def test_check_fails_for_invalid_policy(tmp_path: Path, capsys) -> None:
    """An invalid supplied policy makes the command return failure."""
    policy = tmp_path / "invalid.json"
    policy.write_text("{", encoding="utf-8")

    assert main(["check", "--target", str(tmp_path), "--policy", str(policy)]) == 1
    assert "[FAIL] Policy:" in capsys.readouterr().out


def test_check_missing_policy_is_optional(tmp_path: Path) -> None:
    """The built-in policy is used when no file path is supplied."""
    checks = diagnose(tmp_path)
    policy_check = next(check for check in checks if check.name == "Policy")
    assert policy_check.status == "info"


def test_check_warns_when_disk_space_is_low(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "brapai.diagnostics.shutil.disk_usage",
        lambda _path: SimpleNamespace(free=50 * 1024 * 1024),
    )
    checks = diagnose(tmp_path)
    disk_check = next(check for check in checks if check.name == "Disk space")
    assert disk_check.status == "warn"
    assert "less than 100 MiB" in disk_check.message


def test_check_redacts_paths_only_when_requested(tmp_path: Path, capsys) -> None:
    """The opt-in path redaction hides the working directory in diagnostic output."""
    assert main(["--db", str(tmp_path / "brapai.sqlite"), "check", "--redact-paths"]) == 0
    output = capsys.readouterr().out
    assert "[PASS] Target folder: <workdir> is writable" in output
    assert str(tmp_path.resolve()) not in output


def test_mcp_preflight_is_opt_in(tmp_path: Path, capsys, monkeypatch) -> None:
    def unexpected() -> list:
        raise AssertionError("Legacy check must not import optional MCP packages")

    monkeypatch.setattr("brapai.diagnostics._mcp_checks", unexpected)
    assert main(["check", "--target", str(tmp_path)]) == 0
    assert "MCP prerequisite" not in capsys.readouterr().out


def test_mcp_preflight_reports_missing_dependency(tmp_path: Path, capsys, monkeypatch) -> None:
    from brapai import diagnostics

    def version(name: str) -> str:
        if name == "mcp":
            raise diagnostics.metadata.PackageNotFoundError(name)
        return "1.2.3"

    class Module:
        def __getattr__(self, _: str) -> object:
            return object()

    monkeypatch.setattr(diagnostics.metadata, "version", version)
    monkeypatch.setattr(diagnostics, "import_module", lambda _: Module())
    report = tmp_path / "report.json"
    assert main(["check", "--target", str(tmp_path), "--mcp", "--report", str(report)]) == 1
    output = capsys.readouterr().out
    assert "[FAIL] MCP prerequisite: mcp" in output
    assert 'python -m pip install "brapai[mcp]"' in output
    bundle = json.loads(report.read_text())
    assert bundle["schema_version"] == 1
    checks = {check["name"]: check["status"] for check in bundle["checks"]}
    assert checks["MCP prerequisite: mcp"] == "fail"
    assert checks["MCP prerequisite: jsonschema"] == "pass"
    assert str(tmp_path.resolve()) not in report.read_text()


def test_mcp_preflight_rejects_missing_api_symbols(monkeypatch) -> None:
    from brapai import diagnostics

    monkeypatch.setattr(diagnostics.metadata, "version", lambda _: "1.2.3")
    monkeypatch.setattr(diagnostics, "import_module", lambda _: SimpleNamespace())
    checks = diagnostics._mcp_checks()
    assert all(check.status == "fail" for check in checks)


def test_mcp_preflight_all_required_imports_pass(tmp_path: Path, capsys, monkeypatch) -> None:
    from brapai import diagnostics

    class Module:
        def __getattr__(self, _: str) -> object:
            return object()

    monkeypatch.setattr(diagnostics.metadata, "version", lambda _: "1.2.3")
    monkeypatch.setattr(diagnostics, "import_module", lambda _: Module())
    report = tmp_path / "report.json"
    assert main(["check", "--target", str(tmp_path), "--mcp", "--report", str(report)]) == 0
    output = capsys.readouterr().out
    assert "[PASS] MCP prerequisite: mcp: 1.2.3; required imports available" in output
    checks = json.loads(report.read_text())["checks"]
    assert all(check["status"] == "pass" for check in checks if check["name"].startswith("MCP "))
    assert not (tmp_path / "brapai.sqlite").exists()


def test_mcp_preflight_python310_requires_tomli(monkeypatch) -> None:
    from brapai import diagnostics

    monkeypatch.setattr(diagnostics, "sys", SimpleNamespace(version_info=(3, 10)))
    monkeypatch.setattr(diagnostics.metadata, "version", lambda _: "1.2.3")
    monkeypatch.setattr(diagnostics, "import_module", lambda _: SimpleNamespace())
    checks = diagnostics._mcp_checks()
    assert any(check.name == "MCP prerequisite: tomli" for check in checks)
