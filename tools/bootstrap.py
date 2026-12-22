"""Agent entry point for an approved BrapAI runtime. Run with python -I."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

VERSION = "0.2.1"
WHEEL = f"brapai-{VERSION}-py3-none-any.whl"
HOSTS = ("codex", "claude", "cursor", "antigravity", "copilot", "gemini", "kiro")


def run(*command, timeout=300):
    return subprocess.run(  # noqa: S603
        command, capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout, check=False
    )


def ready(python):
    return (
        python.is_file()
        and run(
            str(python),
            "-I",
            "-c",
            "from importlib.metadata import version; import brapai,mcp,jsonschema,sys; "
            "sys.exit(0 if brapai.__version__ == version('brapai') == sys.argv[1] else 1)",
            VERSION,
            timeout=30,
        ).returncode
        == 0
    )


def install(args, folder):
    if not args.sha256 or not re.fullmatch("[a-fA-F0-9]{64}", args.sha256):
        raise ValueError("trusted_hash_required")
    with tempfile.TemporaryDirectory(prefix="brapai-install-") as tmp:
        wheel = Path(tmp) / WHEEL
        pip = ["-I", "-m", "pip", "--isolated", "--disable-pip-version-check", "--no-input"]
        source = (
            ["--no-index", "--find-links", str(args.wheelhouse.resolve(strict=True))]
            if args.wheelhouse
            else ["--index-url", "https://pypi.org/simple"]
        )
        if args.wheel:
            wheel.write_bytes(args.wheel.read_bytes())
        else:
            run(
                sys.executable,
                *pip,
                "download",
                "--no-deps",
                "--only-binary=:all:",
                *source,
                "--dest",
                tmp,
                f"brapai=={VERSION}",
            ).check_returncode()
        if hashlib.sha256(wheel.read_bytes()).hexdigest() != args.sha256.lower():
            raise ValueError("wheel_hash_mismatch")
        folder.mkdir(mode=0o700, parents=True)
        venv.create(folder, with_pip=True)
        python = interpreter(folder)
        run(
            str(python), *pip, "install", "--only-binary=:all:", *source, f"{wheel}[mcp]"
        ).check_returncode()
        run(str(python), *pip, "check").check_returncode()
        if not ready(python):
            raise ValueError("runtime_verification_failed")
        return python


def interpreter(folder):
    return folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=HOSTS, required=True)
    parser.add_argument("--name", default="brapai-workspace")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--project", type=Path)
    group.add_argument("--gateway", type=Path)
    parser.add_argument("--sha256", help="Expected wheel hash from a trusted release channel")
    parser.add_argument("--wheel", type=Path)
    parser.add_argument(
        "--wheelhouse", type=Path, help="Offline directory of trusted dependency wheels"
    )
    parser.add_argument("--apply", action="store_true", help="Use only with prior host permission")
    args = parser.parse_args()
    folder = Path.home() / ".brapai" / "runtimes" / VERSION
    result = {"host": args.host, "name": args.name, "version": VERSION}
    if not args.apply:
        print(
            json.dumps(
                {
                    **result,
                    "status": "approval_required",
                    "action": "reuse_or_install_and_connect",
                    "runtime": str(folder),
                    "profile_changed": False,
                }
            )
        )
        return 0
    try:
        if not sys.flags.isolated:
            raise ValueError("use_python_isolated_mode")
        if not re.fullmatch("[A-Za-z0-9_-]{1,64}", args.name):
            raise ValueError("invalid_name")
        source = args.project or args.gateway
        if args.project and source.is_dir():
            source = source / "pyproject.toml"
        if not source.is_file() or (args.project and source.name != "pyproject.toml"):
            raise ValueError("invalid_source")
        python = interpreter(folder)
        if folder.exists():
            if folder.is_symlink() or not ready(python):
                raise ValueError("managed_runtime_needs_repair")
            result["runtime"] = "reused"
        elif ready(Path(sys.executable)):
            python = Path(sys.executable)
            result["runtime"] = "existing"
        else:
            python = install(args, folder)
            result["runtime"] = "installed"
        setup = run(
            str(python),
            "-I",
            "-m",
            "brapai.cli",
            "setup",
            "--host",
            args.host,
            "--name",
            args.name,
            "--project" if args.project else "--gateway",
            str(source.resolve()),
            "--apply",
            timeout=100,
        )
        result.update(json.loads(setup.stdout))
        print(json.dumps(result))
        return setup.returncode
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        result["status"] = "bootstrap_failed"
    except ValueError as error:
        result["status"] = str(error)
    print(json.dumps(result))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
