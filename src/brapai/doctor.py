"""Local environment diagnostics for BrapAI."""

import importlib.util
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from brapai.guard.policy import PolicyError, load_policy


@dataclass(frozen=True, slots=True)
class Check:
    """The result of one doctor diagnostic."""

    name: str
    status: str
    message: str


def diagnose(target: str | Path, policy: str | Path | None = None) -> list[Check]:
    """Check runtime and write readiness for the selected local directory."""
    directory = Path(target).expanduser().resolve()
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
    if sqlite_ok and directory.is_dir():
        probe_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                prefix=".brapai-doctor-", suffix=".sqlite", dir=directory, delete=False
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
    if directory.is_dir():
        try:
            with tempfile.NamedTemporaryFile(
                prefix=".brapai-doctor-write-", dir=directory, delete=True
            ):
                pass
            writable = True
            write_message = f"{directory} is writable"
        except OSError as exc:
            write_message = f"{directory} is not writable: {exc}"
    checks.append(Check("Target folder", "pass" if writable else "fail", write_message))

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

    if policy is None:
        checks.append(Check("Policy", "info", "not specified; using the built-in policy"))
    else:
        try:
            validated = load_policy(policy)
            checks.append(Check("Policy", "pass", f"valid policy version {validated.version}"))
        except PolicyError as exc:
            checks.append(Check("Policy", "fail", str(exc)))
    return checks


def print_report(checks: list[Check]) -> bool:
    """Print check results and return whether all required checks passed."""
    labels = {"pass": "PASS", "fail": "FAIL", "warn": "WARN", "info": "INFO"}
    for check in checks:
        print(f"[{labels[check.status]}] {check.name}: {check.message}")
    return all(check.status != "fail" for check in checks)
