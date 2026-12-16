"""README links, captured examples, and distribution metadata tests."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from email import policy
from email.parser import BytesParser
from pathlib import Path
from urllib.parse import unquote, urlparse

import pytest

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
    urls = [
        markdown_url or html_url
        for markdown_url, html_url in re.findall(
            r"!\[[^\]]*\]\((https://[^)]+)\)|<img[^>]+src=\"(https://[^\"]+)\"",
            text,
        )
    ]
    assert urls
    for url in urls:
        prefixes = (
            "https://raw.githubusercontent.com/BrapAi/brapai/main/",
            "https://raw.githubusercontent.com/BrapAi/brapai/v0.1.1/",
        )
        prefix = next((item for item in prefixes if url.startswith(item)), None)
        if prefix is not None:
            relative = unquote(url[len(prefix) :])
            image_path = ROOT.joinpath(*relative.split("/"))
            assert image_path.is_file(), url
        else:
            assert "img.shields.io" in url or "badge.svg" in url


def test_readme_has_limits_and_alpha_status() -> None:
    text = README.read_text(encoding="utf-8")
    assert "## Boundaries worth knowing" in text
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


def test_readme_quickstart_commands_run() -> None:
    text = README.read_text(encoding="utf-8")
    match = re.search(r"```console\n(.*?)\n```", text, flags=re.DOTALL)
    assert match is not None
    commands = [line.strip() for line in match.group(1).splitlines() if line.strip()]
    assert commands == [
        "python -m pip install brapai",
        "brapai doctor",
        "brapai demo --no-color",
    ]

    environment = os.environ.copy()
    environment["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"

    with tempfile.TemporaryDirectory() as temporary_directory:
        root = Path(temporary_directory)
        venv_dir = root / ".quickstart-venv"
        subprocess.run(
            [sys.executable, "-m", "venv", str(venv_dir)],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
        scripts = venv_dir / ("Scripts" if os.name == "nt" else "bin")
        python = scripts / ("python.exe" if os.name == "nt" else "python")
        cli = scripts / ("brapai.exe" if os.name == "nt" else "brapai")
        install = subprocess.run(
            [str(python), "-m", "pip", "install", "brapai"],
            cwd=root,
            env=environment,
            capture_output=True,
            check=False,
            text=True,
            timeout=180,
        )
        assert install.returncode == 0, install.stdout + install.stderr
        assert cli.is_file(), f"CLI entry point not found: {cli}"
        for command in commands[1:]:
            result = subprocess.run(
                [str(cli), *command.split()[1:]],
                cwd=root,
                env=environment,
                capture_output=True,
                check=False,
                text=True,
                timeout=60,
            )
            assert result.returncode == 0, result.stdout + result.stderr


def test_built_distributions_render_readme_as_markdown_long_description() -> None:
    version_text = (ROOT / "src" / "brapai" / "__init__.py").read_text(encoding="utf-8")
    version_match = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', version_text, re.M)
    assert version_match is not None
    version = version_match.group(1)
    distributions = [
        path for path in (ROOT / "dist").glob("*") if path.name.startswith(f"brapai-{version}")
    ]
    if not distributions:
        pytest.skip("Build distributions first")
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
