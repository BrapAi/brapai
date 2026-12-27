"""Local environment diagnostics for BrapAI."""

import importlib.util
import os
import platform
import re
import shutil
import sqlite3
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib import import_module, metadata
from pathlib import Path

from brapai import __version__
from brapai.guard.policy import PolicyError, default_policy, load_policy


@dataclass(frozen=True, slots=True)
class Check:
    """The result of one environment diagnostic."""

    name: str
    status: str
    message: str


def _is_network_path(target: str | Path) -> bool:
    """Detect UNC and mapped network paths without opening the target."""
    raw_path = os.fspath(target)
    if raw_path.startswith(("\\\\", "//")):
        return True
    if sys.platform != "win32":
        return False
    drive = Path(raw_path).drive
    if not drive:
        return False
    try:
        import ctypes

        return int(ctypes.windll.kernel32.GetDriveTypeW(f"{drive}\\")) == 4
    except (AttributeError, OSError):
        return False


def _mcp_checks() -> list[Check]:
    """Import the optional local gateway APIs without starting a server."""
    prerequisites = {
        "mcp": (
            ("mcp", ("ClientSession", "StdioServerParameters", "types")),
            ("mcp.client.stdio", ("stdio_client",)),
            ("mcp.server", ("Server",)),
            ("mcp.server.stdio", ("stdio_server",)),
            ("mcp.server.fastmcp", ("FastMCP",)),
        ),
        "jsonschema": (("jsonschema", ("Draft202012Validator",)),),
        "pydantic": (("pydantic", ("BaseModel", "ConfigDict", "Field")),),
    }
    if sys.version_info < (3, 11):
        prerequisites["tomli"] = (("tomli", ("load",)),)
    checks = []
    for distribution, imports in prerequisites.items():
        name = f"MCP prerequisite: {distribution}"
        try:
            version = metadata.version(distribution)
            for module, symbols in imports:
                imported = import_module(module)
                for symbol in symbols:
                    getattr(imported, symbol)
        except Exception:
            # Do not include third-party exception text: it may contain local paths.
            checks.append(
                Check(
                    name,
                    "fail",
                    'missing or unusable; install with python -m pip install "brapai[mcp]"',
                )
            )
        else:
            checks.append(Check(name, "pass", f"{version}; required imports available"))
    return checks


def diagnose(
    target: str | Path, policy: str | Path | None = None, *, require_mcp: bool = False
) -> list[Check]:
    """Check local runtime/write readiness, optionally requiring MCP support."""
    try:
        directory = Path(target).expanduser().resolve()
    except (OSError, RuntimeError):
        directory = Path(target).resolve()
    checks: list[Check] = []
    python_ok = sys.version_info >= (3, 10)
    checks.append(
        Check(
            "Python",
            "pass" if python_ok else "fail",
            f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
            + ("" if python_ok else " (requires 3.10 or newer)"),
        )
    )

    sqlite_version = sqlite3.sqlite_version
    sqlite_ok = sqlite3.sqlite_version_info >= (3, 7, 0)
    wal_ok = False
    wal_message = "SQLite WAL is unavailable"
    network_path = _is_network_path(target)
    try:
        local_directory = not network_path and directory.is_dir()
    except OSError:
        local_directory = False
    if sqlite_ok and local_directory:
        probe_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                prefix=".brapai-check-", suffix=".sqlite", dir=directory, delete=False
            ) as probe:
                probe_path = probe.name
            connection = sqlite3.connect(probe_path, timeout=1.0)
            try:
                mode = str(connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]).lower()
                wal_ok = mode == "wal"
                availability = "available" if wal_ok else "unavailable"
                wal_message = f"SQLite {sqlite_version}; WAL {availability}"
            finally:
                connection.close()
        except (OSError, sqlite3.Error) as exc:
            wal_message = f"SQLite {sqlite_version}; WAL probe failed: {exc}"
        finally:
            if probe_path is not None:
                for suffix in ("", "-wal", "-shm"):
                    try:
                        os.unlink(probe_path + suffix)
                    except FileNotFoundError:
                        pass
        if not sqlite_ok:
            wal_message = f"SQLite {sqlite_version} is too old for WAL"
    checks.append(Check("SQLite / WAL", "pass" if wal_ok else "fail", wal_message))

    writable = False
    write_message = f"Cannot write to {directory}"
    if local_directory:
        try:
            with tempfile.NamedTemporaryFile(
                prefix=".brapai-check-write-", dir=directory, delete=True
            ):
                pass
            writable = True
            write_message = f"{directory} is writable"
        except OSError as exc:
            write_message = f"{directory} is not writable: {exc}"
    checks.append(Check("Target folder", "pass" if writable else "fail", write_message))

    checks.append(
        Check(
            "Network filesystem",
            "warn" if network_path else "pass",
            "network drive detected; SQLite WAL durability and locking may be unreliable"
            if network_path
            else "local path",
        )
    )

    try:
        free_bytes = shutil.disk_usage(directory).free
        disk_status = "warn" if free_bytes < 100 * 1024 * 1024 else "pass"
        disk_message = f"{free_bytes / (1024 * 1024):.0f} MiB free"
        if disk_status == "warn":
            disk_message += " (less than 100 MiB)"
    except OSError as exc:
        disk_status = "warn"
        disk_message = f"Could not determine free space: {exc}"
    checks.append(Check("Disk space", disk_status, disk_message))

    utc_now = datetime.now(timezone.utc)
    clock_delta = abs(utc_now.timestamp() - time.time())
    clock_ok = clock_delta < 1.0 and 2020 <= utc_now.year <= 2100
    checks.append(
        Check(
            "Clock",
            "pass" if clock_ok else "fail",
            f"UTC/system readings differ by {clock_delta:.3f}s; year {utc_now.year}",
        )
    )

    extra_installed = importlib.util.find_spec("onnxruntime") is not None
    checks.append(
        Check(
            "Optional extra: onnxruntime",
            "pass" if extra_installed else "info",
            "installed" if extra_installed else "not installed (optional)",
        )
    )

    if require_mcp:
        checks.extend(_mcp_checks())

    if policy is None:
        checks.append(Check("Policy", "info", "not specified; using the built-in policy"))
    else:
        try:
            validated = load_policy(policy)
            checks.append(Check("Policy", "pass", f"valid policy version {validated.version}"))
        except PolicyError as exc:
            checks.append(Check("Policy", "fail", str(exc)))
    return checks


def _redact_paths(message: str, workdir: str | Path | None) -> str:
    """Replace known absolute paths with stable placeholders."""
    replacements = {}
    for path in (sys.executable, sys.prefix, sys.base_prefix):
        replacements[str(Path(path).resolve())] = "<python>"
    try:
        replacements[str(Path.home().resolve())] = "<workdir>"
    except (OSError, RuntimeError):
        pass
    if workdir is not None:
        replacements[str(Path(workdir).expanduser().resolve())] = "<workdir>"
    ordered_replacements = sorted(
        replacements.items(),
        key=lambda item: len(item[0]),
        reverse=True,
    )
    for path, placeholder in ordered_replacements:
        message = re.sub(re.escape(path), placeholder, message, flags=re.IGNORECASE)
    return re.sub(
        r"(?i)(?<![\w])(?:[A-Z]:[\\/]|\\\\\?\\[A-Z]:[\\/])[^\s,;]*",
        "<path>",
        re.sub(r"(?<![:\w])/(?:[^\s,;]*)", "<path>", message),
    )


def diagnostics_bundle(
    target: str | Path,
    policy: str | Path | None = None,
    *,
    require_mcp: bool = False,
) -> dict[str, object]:
    """Build a path-redacted report containing no run or event data."""
    checks = diagnose(target, policy, require_mcp=require_mcp)
    try:
        selected_policy = default_policy() if policy is None else load_policy(policy)
        configuration: object = {
            "status": "loaded",
            "version": selected_policy.version,
            "mode": selected_policy.mode,
            "strict_mode": selected_policy.strict_mode,
            "max_amount_without_approval": selected_policy.max_amount_without_approval,
            "approval_required_tool_count": len(selected_policy.approval_required_tools),
            "protected_path_count": len(selected_policy.protected_paths),
            "allowed_recipient_domain_count": len(selected_policy.allowed_recipient_domains),
            "destination_allowlist_count": len(selected_policy.destination_allowlist),
            "parameter_allowlist_key_count": len(selected_policy.parameter_allowlist),
            "blocked_tool_count": len(selected_policy.blocked_tools),
            "sensitive_keyword_count": len(selected_policy.sensitive_keywords),
            "capability_map_enabled": bool(selected_policy.capability_map),
            "capability_map_entry_count": len(selected_policy.capability_map),
        }
    except PolicyError:
        configuration = {"status": "unavailable"}
    return {
        "schema_version": 1,
        "brapai_version": __version__,
        "runtime": {
            "python": platform.python_version(),
            "implementation": platform.python_implementation(),
            "os": platform.platform(),
            "sqlite": sqlite3.sqlite_version,
        },
        "configuration": configuration,
        "policy_source": "<policy-file>" if policy is not None else "built-in defaults",
        "checks": [
            {
                "name": check.name,
                "status": check.status,
                "message": _redact_paths(check.message, target),
            }
            for check in checks
        ],
    }


def print_report(
    checks: list[Check],
    redact_paths: bool = False,
    workdir: str | Path | None = None,
) -> bool:
    """Print check results and return whether all required checks passed."""
    labels = {"pass": "PASS", "fail": "FAIL", "warn": "WARN", "info": "INFO"}
    for check in checks:
        message = _redact_paths(check.message, workdir) if redact_paths else check.message
        print(f"[{labels[check.status]}] {check.name}: {message}")
    return all(check.status != "fail" for check in checks)
