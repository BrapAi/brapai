"""Tests for product image source safety and distribution boundaries."""

from __future__ import annotations

import importlib.util
import json
import struct
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD_IMAGES_PATH = ROOT / "tools" / "images" / "build_images.py"
SPEC = importlib.util.spec_from_file_location("build_images", BUILD_IMAGES_PATH)
if SPEC is None or SPEC.loader is None:
    raise ImportError(f"Unable to load image tooling from {BUILD_IMAGES_PATH}")
BUILD_IMAGES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILD_IMAGES)
OUTPUT = BUILD_IMAGES.OUTPUT


def test_manifest_entries_match_image_files_on_disk() -> None:
    """Every manifest image exists and reports its actual dimensions and size."""
    manifest_path = OUTPUT / "manifest.json"
    assert manifest_path.is_file(), "Run tools/images/build_images.py before this test"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = manifest["images"]
    filenames = [entry["filename"] for entry in entries]
    assert len(filenames) == len(set(filenames))
    disk_images = {
        path.relative_to(OUTPUT).as_posix()
        for path in OUTPUT.rglob("*")
        if path.is_file() and path.suffix.lower() in {".png", ".webp", ".svg", ".webm"}
    }
    assert set(filenames) == disk_images
    for entry in entries:
        image_path = OUTPUT / entry["filename"]
        assert image_path.is_file()
        assert image_path.stat().st_size == entry["file_size_bytes"]
        if entry["filename"].startswith("web/"):
            assert entry["pixel_size"]["width"] <= 1600
        if image_path.suffix.lower() == ".png":
            with image_path.open("rb") as image_file:
                header = image_file.read(24)
            assert header[:8] == b"\x89PNG\r\n\x1a\n"
            width, height = struct.unpack(">II", header[16:24])
            assert entry["pixel_size"] == {"width": width, "height": height}
        elif image_path.suffix.lower() == ".webm":
            with image_path.open("rb") as media_file:
                assert media_file.read(4) == b"\x1aE\xdf\xa3"


def test_leak_scanner_detects_personal_data_and_token_patterns() -> None:
    """The leak scanner rejects usernames, machine names, paths, emails, and tokens."""
    samples = (
        ("profile for unique-user-name", ("username",)),
        ("workstation at demo-machine-42", ("machine name",)),
        (r"open C:\Users\someone\demo.txt", ("drive path",)),
        ("contact person@example.invalid", ("email address",)),
        ("credential ghp_" + "A" * 36, ("token-like string",)),
    )
    for text, expected in samples:
        assert BUILD_IMAGES.scan_for_leaks(
            text,
            usernames=("unique-user-name",),
            machine_names=("demo-machine-42",),
        ) == list(expected)


def test_project_name_flows_into_social_image_text(tmp_path: Path) -> None:
    """The display name stays branded while the install command uses pyproject."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "renamed-product"\n', encoding="utf-8")
    package_name = BUILD_IMAGES.read_project_name(pyproject)
    svg = BUILD_IMAGES.social_card_svg(BUILD_IMAGES.DISPLAY_NAME, package_name, 600, 315)
    assert f">{BUILD_IMAGES.DISPLAY_NAME}</text>" in svg
    assert "pip install renamed-product" in svg


def test_manifest_version_check_identifies_stale_files() -> None:
    """Version-check logic is deterministic and does not invoke image rendering."""
    manifest = {
        "images": [
            {"filename": "current.png", "product_version": "1.2", "git_commit_short": "abc123"},
            {"filename": "old-version.png", "product_version": "1.1", "git_commit_short": "abc123"},
            {"filename": "old-commit.png", "product_version": "1.2", "git_commit_short": "def456"},
        ]
    }

    assert BUILD_IMAGES.stale_manifest_files(manifest, "1.2", "abc123") == [
        ("old-version.png", "version '1.1' != pyproject '1.2'"),
        ("old-commit.png", "commit 'def456' != HEAD 'abc123'"),
    ]


def test_wheel_and_sdist_exclude_generation_tooling_and_images(distributions: list[Path]) -> None:
    """Built distributions contain neither product images nor generation tooling."""
    for archive in distributions:
        if archive.suffix == ".whl":
            with zipfile.ZipFile(archive) as package:
                members = package.namelist()
        else:
            with tarfile.open(archive, "r:gz") as package:
                members = package.getnames()
        assert not any("/productaimages/" in f"/{member}" for member in members), archive.name
        scripts = {member.split("/", 1)[-1] for member in members if "/tools/" in f"/{member}"}
        expected = (
            set()
            if archive.suffix == ".whl"
            else {"tools/bootstrap.py", "tools/prepare_plugins.py"}
        )
        assert scripts == expected, archive.name
        assert not any(
            member.endswith(("BRAPAI_CONTEXT.md", ".sqlite", ".key", ".sqlite-wal", ".sqlite-shm"))
            or "/.venv" in member
            for member in members
        ), archive.name
