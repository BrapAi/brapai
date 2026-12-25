"""README links, captured examples, and distribution metadata tests."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import zipfile
from email import policy
from email.parser import BytesParser
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"


def test_readme_uses_absolute_https_links_and_images() -> None:
    text = README.read_text(encoding="utf-8")
    targets = re.findall(r"!?\[[^\]]+\]\(([^)]+)\)", text)
    assert targets
    assert all(urlparse(target).scheme == "https" for target in targets)


def test_readme_has_compact_benchmark_summary_and_details_link() -> None:
    text = README.read_text(encoding="utf-8")
    start_marker = "<!-- BEGIN METRICS -->"
    end_marker = "<!-- END METRICS -->"
    summary = text.split(start_marker, 1)[1].split(end_marker, 1)[0]
    rows = [line for line in summary.splitlines() if line.startswith("| ")][1:]
    assert len(rows) == 4
    assert (
        "[full benchmark results and reproduction commands]"
        "(https://github.com/BrapAi/brapai/blob/main/docs/BENCHMARKS.md)"
    ) in text
    assert "94.5%" in summary
    assert "7 misses" in summary


def test_readme_images_are_repository_assets_or_badges() -> None:
    text = README.read_text(encoding="utf-8")
    urls = re.findall(r"!\[[^\]]*\]\((https://[^)]+)\)", text)
    assert urls
    prefix = "https://raw.githubusercontent.com/BrapAi/brapai/main/"
    for url in urls:
        if url.startswith(prefix):
            relative = unquote(url[len(prefix) :])
            image_path = ROOT.joinpath(*relative.split("/"))
            assert image_path.is_file(), url
        else:
            assert "img.shields.io" in url or "badge.svg" in url


def test_readme_has_limits_and_alpha_status() -> None:
    text = README.read_text(encoding="utf-8")
    assert "## What it does not do" in text
    assert re.search(r"\balpha\b", text, flags=re.IGNORECASE)


def test_readme_avoids_forbidden_claims() -> None:
    text = README.read_text(encoding="utf-8")
    forbidden = (
        r"\bbest\b",
        r"\bperfect\b",
        r"\bunbreakable\b",
        r"\bbulletproof\b",
        r"\bmilitary-grade\b",
        r"\b100%\s+safe\b",
        r"\bfirst\b",
        r"\bonly\b",
    )
    for expression in forbidden:
        assert re.search(expression, text, flags=re.IGNORECASE) is None, expression


def test_captured_demo_output_matches_source_verbatim() -> None:
    text = README.read_text(encoding="utf-8")
    start_marker = "<!-- BEGIN DEMO OUTPUT -->"
    end_marker = "<!-- END DEMO OUTPUT -->"
    captured = text.split(start_marker, 1)[1].split(end_marker, 1)[0].strip()
    match = re.fullmatch(r"```text\n(.*?)\n```", captured, flags=re.DOTALL)
    assert match is not None
    source = (ROOT / "productaimages" / "source" / "demo.txt").read_text(encoding="utf-8").rstrip()
    assert match.group(1) == source


def test_readme_example_runs_in_a_temporary_directory() -> None:
    text = README.read_text(encoding="utf-8")
    blocks = re.findall(r"```python\n(.*?)\n```", text, flags=re.DOTALL)
    example = next(block for block in blocks if "@session.guard" in block)
    source = (ROOT / "examples" / "invoice_demo.py").read_text(encoding="utf-8").rstrip()
    assert example == source
    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = os.pathsep.join(
        path for path in (source_path, environment.get("PYTHONPATH", "")) if path
    )
    with tempfile.TemporaryDirectory() as temporary_directory:
        result = subprocess.run(
            [sys.executable, "-c", example],
            cwd=temporary_directory,
            env=environment,
            capture_output=True,
            check=False,
            text=True,
            timeout=30,
        )
    assert result.returncode == 0, result.stdout + result.stderr


def test_released_core_demo_precedes_optional_mcp_setup() -> None:
    text = README.read_text(encoding="utf-8")
    install = text.split("## Install v0.2.1 from PyPI", 1)[1]
    install = install.split("## See recovery in action", 1)[0]
    connect = text.split("## Connect a client manually", 1)[1]
    connect = connect.split("### Choose an integration", 1)[0]
    core = 'python -m pip install "brapai==0.2.1"'
    mcp = 'python -m pip install "brapai[mcp]==0.2.1"'
    assert core in install
    assert mcp not in install
    assert "brapai check\nbrapai demo --no-color" in install
    assert "new, empty working directory" in install
    assert "brapai-audit.html" in install
    assert mcp in connect
    assert connect.index(mcp) < connect.index("brapai setup --host codex --project .")


def test_readme_quickstart_commands_run() -> None:
    text = README.read_text(encoding="utf-8")
    match = re.search(r"```console\n(.*?)\n```", text, flags=re.DOTALL)
    assert match is not None
    commands = [line.strip() for line in match.group(1).splitlines() if line.strip()]
    assert commands == [
        "python -m pip install .",
        "brapai check",
        "brapai demo --no-color",
    ]

    environment = os.environ.copy()
    environment["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    executable_name = "brapai.exe" if os.name == "nt" else "brapai"

    with tempfile.TemporaryDirectory() as temporary_directory:
        install = subprocess.run(
            [sys.executable, "-m", "pip", "install", "."],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            check=False,
            text=True,
            timeout=180,
        )
        assert install.returncode == 0, install.stdout + install.stderr
        cli_path = shutil.which("brapai")
        candidates = [
            Path(sys.executable).parent / executable_name,
            Path(sysconfig.get_path("scripts")) / executable_name,
        ]
        if os.name == "nt":
            candidates.append(
                Path(sysconfig.get_path("scripts", scheme="nt_user")) / executable_name
            )
        cli = (
            Path(cli_path)
            if cli_path
            else next((path for path in candidates if path.is_file()), None)
        )
        assert cli is not None, f"CLI entry point not found in {candidates}"
        for command in commands[1:]:
            result = subprocess.run(
                [str(cli), *command.split()[1:]],
                cwd=temporary_directory,
                env=environment,
                capture_output=True,
                check=False,
                text=True,
                timeout=60,
            )
            assert result.returncode == 0, result.stdout + result.stderr


def test_built_distributions_render_readme_as_markdown_long_description(
    distributions: list[Path],
) -> None:
    expected = README.read_text(encoding="utf-8").rstrip()
    metadata_files: list[bytes] = []
    for distribution in distributions:
        if distribution.suffix == ".whl":
            with zipfile.ZipFile(distribution) as archive:
                name = next(
                    item for item in archive.namelist() if item.endswith(".dist-info/METADATA")
                )
                metadata_files.append(archive.read(name))
        elif distribution.name.endswith(".tar.gz"):
            with tarfile.open(distribution, "r:gz") as archive:
                name = next(item for item in archive.getnames() if item.endswith("/PKG-INFO"))
                member = archive.extractfile(name)
                assert member is not None
                metadata_files.append(member.read())
    assert metadata_files
    for raw_metadata in metadata_files:
        message = BytesParser(policy=policy.default).parsebytes(raw_metadata)
        assert message["Description-Content-Type"].startswith("text/markdown")
        payload = message.get_payload(decode=True)
        assert payload is not None
        assert payload.decode(message.get_content_charset() or "utf-8").rstrip() == expected


def test_readme_metrics_check_matches_generated_proof_table() -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "update_readme_metrics.py"), "--check"],
        cwd=ROOT,
        capture_output=True,
        check=False,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
