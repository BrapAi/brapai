"""Build and validate BrapAI release artifacts without relying on a Git checkout."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _check_release_surface(root: Path, version: str) -> None:
    """Reject a mixed checkout before producing a distribution."""
    readme = (root / "README.md").read_text(encoding="utf-8")
    server = json.loads((root / "server.json").read_bytes())
    setup = json.loads((root / "agent-setup.json").read_bytes())
    packages = [p for p in server["packages"] if p["registryType"] == "pypi"]
    bootstrap = (root / "tools/bootstrap.py").read_text(encoding="utf-8")
    expected = f"brapai[mcp]=={version}"
    if not re.search(r"^# BrapAI$", readme, re.M):
        raise ValueError("README heading must be BrapAI without a version")
    for requirement in (f"brapai=={version}", expected):
        if f'python -m pip install "{requirement}"' not in readme:
            raise ValueError("README installation pin does not match the package")
    if f"<!-- mcp-name: {server['name']} -->" not in readme:
        raise ValueError("Registry name missing from README")
    if not re.search(rf'^VERSION = "{re.escape(version)}"$', bootstrap, re.M):
        raise ValueError("Bootstrap version mismatch")
    if server["version"] != version or setup["version"] != version:
        raise ValueError("Server or setup version mismatch")
    if len(packages) != 1 or packages[0]["identifier"] != "brapai":
        raise ValueError("Expected one BrapAI PyPI package")
    package = packages[0]
    if package["version"] != version or not any(
        arg.get("value") == expected for arg in package.get("runtimeArguments", [])
    ):
        raise ValueError("MCP runtime pin does not match the package")
    for target in re.findall(
        r"https://(?:github.com/BrapAi/brapai/blob|raw.githubusercontent.com/BrapAi/brapai)"
        r'/main/([^#)\s"<>]+)',
        readme,
    ):
        if not (root / target).is_file():
            raise ValueError(f"README links to missing file: {target}")


def _read_version() -> tuple[str, str]:
    init_text = (ROOT / "src" / "brapai" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', init_text, re.M)
    if match is None:
        raise ValueError("src/brapai/__init__.py does not define __version__")
    source_version = match.group(1)

    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    project_match = re.search(r"(?ms)^\[project\]\s*(.*?)(?=^\[|\Z)", pyproject)
    if project_match is None:
        raise ValueError("pyproject.toml has no [project] section")
    project = project_match.group(1)
    explicit = re.search(r'^version\s*=\s*["\']([^"\']+)["\']', project, re.M)
    if explicit is not None:
        metadata_version = explicit.group(1)
    else:
        dynamic = re.search(r"(?m)^dynamic\s*=\s*\[([^\]]*)\]", project)
        hatch_version = re.search(r"(?ms)^\[tool\.hatch\.version\]\s*(.*?)(?=^\[|\Z)", pyproject)
        if (
            dynamic is None
            or "version" not in dynamic.group(1)
            or hatch_version is None
            or not re.search(
                r'^path\s*=\s*["\']src/brapai/__init__\.py["\']',
                hatch_version.group(1),
                re.M,
            )
        ):
            raise ValueError("pyproject.toml must use __init__.py as its dynamic version source")
        metadata_version = source_version

    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    changelog_match = re.search(r"(?m)^##\s+\[?v?(\d+\.\d+\.\d+)\]?\s*$", changelog)
    if changelog_match is None:
        raise ValueError("CHANGELOG.md has no newest semantic-version heading")
    changelog_version = changelog_match.group(1)
    if len({source_version, metadata_version, changelog_version}) != 1:
        raise ValueError(
            "Version mismatch: "
            f"pyproject={metadata_version}, __init__={source_version}, "
            f"newest CHANGELOG={changelog_version}"
        )
    _check_release_surface(ROOT, source_version)
    return source_version, pyproject


def _release_tag(version: str) -> str | None:
    ref = os.environ.get("GITHUB_REF", "")
    if ref.startswith("refs/tags/"):
        tag = ref.removeprefix("refs/tags/")
    else:
        git = shutil.which("git")
        if git is None:
            print("Git is unavailable; no local tag can be checked.")
            return None
        result = subprocess.run(  # noqa: S603 - fixed Git metadata query; no shell.
            [git, "describe", "--exact-match", "--tags", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            check=False,
            text=True,
        )
        tag = result.stdout.strip() if result.returncode == 0 else ""
    if not tag:
        print("No exact release tag is present; leaving the version untagged.")
        return None
    if tag.removeprefix("v") != version:
        raise ValueError(f"Git release tag {tag!r} does not match version {version!r}")
    return tag


def _spdx(version: str, artifacts: list[Path], destination: Path) -> None:
    packages = [
        {
            "name": "brapai",
            "SPDXID": "SPDXRef-Package-BrapAI",
            "versionInfo": version,
            "downloadLocation": "NOASSERTION",
            "filesAnalyzed": False,
            "licenseConcluded": "Apache-2.0",
            "licenseDeclared": "Apache-2.0",
            "copyrightText": "NOASSERTION",
        }
    ]
    files = []
    relationships = []
    for index, artifact in enumerate(artifacts, start=1):
        digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
        file_id = f"SPDXRef-Artifact-{index}"
        files.append(
            {
                "fileName": artifact.name,
                "SPDXID": file_id,
                "checksums": [{"algorithm": "SHA256", "checksumValue": digest}],
                "licenseConcluded": "NOASSERTION",
                "copyrightText": "NOASSERTION",
            }
        )
        relationships.append(
            {
                "spdxElementId": "SPDXRef-Package-BrapAI",
                "relationshipType": "CONTAINS",
                "relatedSpdxElement": file_id,
            }
        )
    document = {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": f"brapai-{version}-artifacts",
        "documentNamespace": f"https://brapai.example/sbom/brapai-{version}",
        "creationInfo": {
            "creators": ["Tool: BrapAI release_check"],
            "created": datetime.now(timezone.utc)
            .replace(microsecond=0)
            .isoformat()
            .replace("+00:00", "Z"),
        },
        "packages": packages,
        "files": files,
        "relationships": relationships,
    }
    destination.write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def main() -> int:
    try:
        version, _ = _read_version()
        tag = _release_tag(version)
        with tempfile.TemporaryDirectory(prefix="brapai-release-check-") as directory:
            build_dir = Path(directory)
            subprocess.run(  # noqa: S603 - fixed build command; no shell.
                [
                    sys.executable,
                    "-m",
                    "build",
                    "--sdist",
                    "--wheel",
                    "--outdir",
                    str(build_dir),
                ],
                cwd=ROOT,
                check=True,
            )
            distributions = sorted(build_dir.iterdir())
            if not any(path.suffix == ".whl" for path in distributions) or not any(
                path.name.endswith(".tar.gz") for path in distributions
            ):
                raise ValueError("Build did not produce both a wheel and source distribution")
            subprocess.run(  # noqa: S603 - fixed Twine validation argv; no shell.
                [sys.executable, "-m", "twine", "check", *(str(path) for path in distributions)],
                cwd=ROOT,
                check=True,
            )

            wheel = next(path for path in distributions if path.suffix == ".whl")
            with zipfile.ZipFile(wheel) as archive:
                entries = archive.infolist()
                names = [entry.filename for entry in entries]
                required = {"brapai/runtime.py", "brapai/gateway.py", "brapai/onboarding.py"}
                if required.difference(names):
                    raise ValueError("Wheel missing runtime or onboarding modules")
                script_file = next(n for n in names if n.endswith(".dist-info/entry_points.txt"))
                if b"brapai-mcp" not in archive.read(script_file):
                    raise ValueError("Wheel missing MCP entry point")
                lower_names = [name.lower() for name in names]
                if not any(name == "license" or name.endswith("/license") for name in lower_names):
                    raise ValueError("Wheel does not contain LICENSE")
                if not any(
                    name == "brapai/py.typed" or name.endswith("/brapai/py.typed")
                    for name in lower_names
                ):
                    raise ValueError("Wheel does not contain brapai/py.typed")
                excluded = ("tests/", "training/", "tools/", "productaimages/")
                forbidden = [name for name in lower_names if any(part in name for part in excluded)]
                if forbidden:
                    raise ValueError(f"Wheel contains excluded paths: {forbidden}")
                print("Wheel contents (uncompressed bytes):")
                for entry in entries:
                    print(f"  {entry.filename} {entry.file_size}")

            outdir = ROOT / "dist"
            outdir.mkdir(parents=True, exist_ok=True)
            copied = []
            for artifact in distributions:
                destination = outdir / artifact.name
                shutil.copy2(artifact, destination)
                copied.append(destination)
            sbom_path = outdir / f"brapai-{version}-sbom.spdx.json"
            _spdx(version, copied, sbom_path)
            print("Release artifacts:")
            for artifact in (*copied, sbom_path):
                print(f"  {artifact.name} {artifact.stat().st_size} bytes")
            print(f"Version {version} validated" + (f" for tag {tag}" if tag else ""))
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        print(f"Release check failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
