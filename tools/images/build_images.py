"""Generate product images from real CLI output and report exports."""

from __future__ import annotations

import asyncio
import getpass
import hashlib
import html
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import textwrap
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = ROOT / "pyproject.toml"
PACKAGE_CONSTANTS = ROOT / "src" / "brapai" / "__init__.py"
OUTPUT = ROOT / "productaimages"
SOURCE = OUTPUT / "source"
WEB = OUTPUT / "web"
TAGLINE = "Crash-safe resume. A guard for risky actions. A tamper-evident audit trail."
GUARD_START = "attack stopped:"
GUARD_END = "rules:"
SOCIAL_SIZES = {
    "og.png": (1200, 630),
    "github-social-preview.png": (1280, 640),
}
SOCIAL_BACKGROUND_COLOR = "#101a30"


def read_display_name(constants: Path = PACKAGE_CONSTANTS) -> str:
    """Read the single configured display name from the package entry point."""
    contents = constants.read_text(encoding="utf-8")
    display_name = re.search(r"""(?m)^DISPLAY_NAME\s*=\s*["']([^"']+)["']\s*$""", contents)
    if display_name is None:
        raise ValueError(f"No DISPLAY_NAME constant found in {constants.name}")
    return display_name[1]


def read_project_name(pyproject: Path = PYPROJECT) -> str:
    """Read the project name from the [project] table in pyproject.toml."""
    contents = pyproject.read_text(encoding="utf-8")
    project = re.search(r"(?ms)^\[project\]\s*\n(.*?)(?=^\[|\Z)", contents)
    if project is None:
        raise ValueError(f"No [project] table found in {pyproject.name}")
    name = re.search(r"""(?m)^\s*name\s*=\s*["']([^"']+)["']\s*(?:#.*)?$""", project[1])
    if name is None:
        raise ValueError(f"No project name found in {pyproject.name}")
    return name[1]


def read_project_version(pyproject: Path = PYPROJECT) -> str:
    """Read the project version from the [project] table in pyproject.toml."""
    contents = pyproject.read_text(encoding="utf-8")
    project = re.search(r"(?ms)^\[project\]\s*\n(.*?)(?=^\[|\Z)", contents)
    if project is None:
        raise ValueError(f"No [project] table found in {pyproject.name}")
    version = re.search(r"""(?m)^\s*version\s*=\s*["']([^"']+)["']\s*(?:#.*)?$""", project[1])
    if version is None and pyproject == PYPROJECT and 'dynamic = ["version"]' in project[1]:
        version = re.search(
            r"""(?m)^__version__\s*=\s*["']([^"']+)["']""",
            PACKAGE_CONSTANTS.read_text(encoding="utf-8"),
        )
    if version is None:
        raise ValueError(f"No project version found in {pyproject.name}")
    return version[1]


PACKAGE_NAME = read_project_name()
DISPLAY_NAME = read_display_name()


def social_card_svg(display_name: str, package_name: str, width: int, height: int) -> str:
    """Build the social card SVG with the display name and installable package name."""
    safe_name = html.escape(display_name, quote=True)
    safe_tagline = html.escape(TAGLINE, quote=True)
    install = html.escape(f"pip install {package_name}", quote=True)
    description = html.escape(f"{display_name}. {TAGLINE} {install}", quote=True)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}"
 viewBox="0 0 {width} {height}" role="img" aria-label="{description}">
<defs>
  <linearGradient id="accent" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#64e0b0"/>
    <stop offset="1" stop-color="#58a6ff"/>
  </linearGradient>
</defs>
<rect width="{width}" height="{height}" fill="{SOCIAL_BACKGROUND_COLOR}"/>
<path d="M24 24h12v{height - 48}H24z" fill="url(#accent)"/>
<circle cx="{width - 100}" cy="92" r="44" fill="#263753"/>
<path d="M{width - 116} 92l12 12 23-26" fill="none" stroke="#73e4bd"
 stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/>
<text x="76" y="{int(height * 0.39)}" fill="#f3f7ff" font-family="Segoe UI, Arial, sans-serif"
 font-size="{int(height * 0.14)}" font-weight="700">{safe_name}</text>
<text x="78" y="{int(height * 0.55)}" fill="#c6d2e6" font-family="Segoe UI, Arial, sans-serif"
 font-size="{int(height * 0.055)}" aria-label="{safe_tagline}">
  <tspan x="78" dy="0">Crash-safe resume. A guard for risky actions.</tspan>
  <tspan x="78" dy="{int(height * 0.075)}">A tamper-evident audit trail.</tspan>
</text>
<rect x="76" y="{int(height * 0.77)}" width="{int(width * 0.48)}" height="58" rx="12"
 fill="#263753" stroke="#405477"/>
<text x="108" y="{int(height * 0.77) + 38}" fill="#9ce9d0"
 font-family="Cascadia Mono, Consolas, monospace" font-size="21">{install}</text>
</svg>"""


def scan_for_leaks(
    text: str,
    usernames: tuple[str, ...] | None = None,
    machine_names: tuple[str, ...] | None = None,
) -> list[str]:
    """Return labels for personal-data and credential patterns found in text."""
    if usernames is None:
        usernames = tuple(
            value
            for value in (getpass.getuser(), os.getenv("USERNAME"), os.getenv("USER"))
            if value
        )
    if machine_names is None:
        machine_names = tuple(
            value for value in (socket.gethostname(), os.getenv("COMPUTERNAME")) if value
        )
    lowered = text.casefold()
    findings: list[str] = []
    if any(value.casefold() in lowered for value in usernames):
        findings.append("username")
    if any(value.casefold() in lowered for value in machine_names):
        findings.append("machine name")
    if re.search(r"(?i)(?:\b[A-Z]:[\\/]|\\\\\?\\[A-Z]:[\\/])", text):
        findings.append("drive path")
    if re.search(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", text):
        findings.append("email address")
    token_patterns = (
        r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b",
        r"\b(?:sk-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{30,})\b",
        r"\b(?:xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16})\b",
        r"\b(?:token|api[_-]?key)\s*[:=]\s*[\"']?[A-Za-z0-9._-]{8,}",
    )
    if any(re.search(pattern, text, re.IGNORECASE) for pattern in token_patterns):
        findings.append("token-like string")
    return findings


def _cli_executable() -> Path:
    """Locate the installed brapai entry point in the project environment."""
    scripts = "Scripts" if os.name == "nt" else "bin"
    executable = "brapai.exe" if os.name == "nt" else "brapai"
    candidate = ROOT / ".venv" / scripts / executable
    if candidate.is_file():
        return candidate
    located = shutil.which("brapai")
    if located:
        return Path(located)
    raise FileNotFoundError("Could not locate the installed brapai CLI entry point")


def _run_cli(
    executable: Path,
    arguments: list[str],
    working_directory: Path,
    environment: dict[str, str],
) -> tuple[str, str]:
    """Run the actual CLI with argv and return its captured text and command label."""
    result = subprocess.run(  # noqa: S603 - fixed CLI executable and argument vector.
        [str(executable), *arguments],
        cwd=working_directory,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    captured = result.stdout
    if result.stderr:
        captured += (
            result.stderr if not captured or captured.endswith("\n") else "\n" + result.stderr
        )
    command = "brapai " + " ".join(arguments)
    if result.returncode:
        raise RuntimeError(f"{command} failed with exit code {result.returncode}: {captured}")
    return captured, command


def _neutral_environment(directory: Path) -> dict[str, str]:
    """Set user and temporary environment variables to neutral demo locations."""
    environment = os.environ.copy()
    home = directory / "home"
    home.mkdir(exist_ok=True)
    for key in ("HOME", "USERPROFILE", "TMP", "TEMP"):
        environment[key] = str(home)
    environment["USER"] = "demo"
    environment["USERNAME"] = "demo"
    environment["LOGNAME"] = "demo"
    environment["COMPUTERNAME"] = "demo"
    return environment


def _write_source(name: str, text: str) -> Path:
    """Persist captured or rendered source text without altering its contents."""
    path = SOURCE / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="")
    return path


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _version_from_cli(executable: Path, workdir: Path, environment: dict[str, str]) -> str:
    captured, _ = _run_cli(executable, ["--version"], workdir, environment)
    _write_source("cli-version.txt", captured)
    leaks = scan_for_leaks(captured)
    if leaks:
        raise RuntimeError("CLI version output failed leak scan: " + ", ".join(leaks))
    version = captured.strip()
    if not version or "\n" in version:
        raise ValueError("The installed CLI did not return one version line")
    return version


def _git_commit() -> str:
    """Return a short Git commit id, or an explicit unavailable marker."""
    git = shutil.which("git")
    if git is None:
        return "unavailable"
    result = subprocess.run(  # noqa: S603 - fixed Git metadata query; no shell.
        [git, "rev-parse", "--short", "HEAD"],
        cwd=ROOT,
        capture_output=True,
        check=False,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    return result.stdout.strip() if result.returncode == 0 else "unavailable"


def stale_manifest_files(
    manifest: dict[str, Any],
    project_version: str,
    head_commit: str | None,
) -> list[tuple[str, str]]:
    """Return manifest files whose recorded version or commit is stale."""
    images = manifest.get("images")
    if not isinstance(images, list):
        raise ValueError("Manifest must contain an images list")
    stale: list[tuple[str, str]] = []
    for entry in images:
        if not isinstance(entry, dict) or not isinstance(entry.get("filename"), str):
            raise ValueError("Manifest image entries must contain a filename")
        filename = entry["filename"]
        reasons: list[str] = []
        if entry.get("product_version") != project_version:
            reasons.append(
                f"version {entry.get('product_version')!r} != pyproject {project_version!r}"
            )
        recorded_commit = entry.get("git_commit_short")
        if head_commit is None:
            reasons.append("HEAD commit is unavailable")
        elif recorded_commit != head_commit:
            reasons.append(f"commit {recorded_commit!r} != HEAD {head_commit!r}")
        if reasons:
            stale.append((filename, "; ".join(reasons)))
    return stale


def check_manifest_versions() -> int:
    """Compare every manifest entry with the project version and current Git HEAD."""
    manifest_path = OUTPUT / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("Manifest root must be an object")
        expected_version = read_project_version()
    except (OSError, json.JSONDecodeError, ValueError) as error:
        print(f"Version check failed: {error}")
        return 1
    head_commit = _git_commit()
    stale = stale_manifest_files(
        manifest,
        expected_version,
        None if head_commit == "unavailable" else head_commit,
    )
    if stale:
        for filename, reason in stale:
            print(f"STALE {filename}: {reason}")
        return 1
    print(f"Manifest versions and commits match pyproject.toml and HEAD ({head_commit}).")
    return 0


def _font(size: int) -> Any:
    """Load a system monospace font with portable fallbacks."""
    from PIL import ImageFont

    candidates = (
        Path(os.getenv("WINDIR", r"C:\Windows")) / "Fonts" / "CascadiaMono.ttf",
        Path(os.getenv("WINDIR", r"C:\Windows")) / "Fonts" / "consola.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
        Path("/Library/Fonts/Menlo.ttc"),
    )
    for candidate in candidates:
        if candidate.is_file():
            return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default(size=size)


def _wrap_output(text: str, columns: int = 100) -> list[str]:
    """Wrap captured lines for display while preserving their characters."""
    lines: list[str] = []
    for line in text.splitlines():
        if not line:
            lines.append("")
            continue
        lines.extend(
            textwrap.wrap(
                line,
                width=columns,
                break_long_words=True,
                break_on_hyphens=False,
                drop_whitespace=False,
                replace_whitespace=False,
            )
        )
    return lines


def _render_terminal(text: str, caption: str, destination: Path) -> tuple[int, int]:
    """Render captured ASCII CLI output as a two-times-resolution terminal card."""
    from PIL import Image, ImageDraw

    if not text.isascii():
        raise ValueError("Terminal output contains non-ASCII text; refusing to alter it")
    content = text.rstrip("\r\n")
    scan_text = f"{content}\nterminal\n{caption}"
    leaks = scan_for_leaks(scan_text)
    if leaks:
        raise ValueError("terminal image failed leak scan: " + ", ".join(leaks))
    scale = 2
    padding = 24 * scale
    font = _font(16 * scale)
    footer_font = _font(10 * scale)
    lines = _wrap_output(content)
    sample_width = int(font.getlength("M" * 100))
    width = sample_width + 2 * padding
    line_height = int(16 * 1.4 * scale)
    title_height = 30 * scale
    footer_height = 28 * scale
    height = title_height + 2 * padding + len(lines) * line_height + footer_height + padding
    image = Image.new("RGB", (width, height), "#0b1020")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=20, fill="#0b1020")
    draw.rounded_rectangle((0, 0, width - 1, title_height + 15), radius=20, fill="#151d2e")
    draw.rectangle((0, title_height, width - 1, title_height + 15), fill="#151d2e")
    draw.text((padding, 14), "terminal", font=footer_font, fill="#a8b3c7")
    y = title_height + padding
    for line in lines:
        draw.text((padding, y), line, font=font, fill="#e5eaf2")
        y += line_height
    footer_y = height - padding - footer_height
    draw.line((padding, footer_y - 10, width - padding, footer_y - 10), fill="#263247", width=2)
    draw.text((padding, footer_y), caption, font=footer_font, fill="#91a0b7")
    destination.parent.mkdir(parents=True, exist_ok=True)
    image.save(destination, format="PNG", optimize=True)
    return image.size


def _render_terminal_video(
    text: str,
    caption: str,
    destination: Path,
    recording_directory: Path,
) -> tuple[int, int]:
    """Record the captured terminal text appearing line by line in Chromium."""
    if not text.isascii():
        raise ValueError("Terminal output contains non-ASCII text; refusing to alter it")
    leaks = scan_for_leaks(f"{text}\nterminal\n{caption}")
    if leaks:
        raise ValueError("terminal video failed leak scan: " + ", ".join(leaks))
    recording_directory.mkdir(parents=True, exist_ok=True)
    safe_caption = html.escape(caption, quote=True)
    document = f"""<!doctype html>
<html><head><meta charset="utf-8"><style>
* {{ box-sizing: border-box; }}
html, body {{ margin: 0; width: 100%; height: 100%; background: #070b14; }}
body {{ display: grid; place-items: center; color: #e5eaf2; }}
.terminal {{ width: min(1120px, calc(100vw - 48px)); border-radius: 16px;
  overflow: hidden; background: #0b1020; font-family: Cascadia Mono, Consolas, monospace; }}
header {{ height: 46px; padding: 14px 24px; background: #151d2e;
  color: #a8b3c7; font-size: 14px; }}
pre {{ min-height: 180px; margin: 0; padding: 24px; white-space: pre-wrap;
  overflow-wrap: anywhere; font: 16px/1.4 Cascadia Mono, Consolas, monospace; }}
footer {{ margin: 0 24px 20px; border-top: 1px solid #263247; padding-top: 12px;
  color: #91a0b7; font-size: 11px; }}
</style></head><body>
<main class="terminal"><header>terminal</header><pre id="output"></pre>
<footer>{safe_caption}</footer></main></body></html>"""
    chunks = text.splitlines(keepends=True)

    async def render() -> Path:
        from playwright.async_api import async_playwright

        async with async_playwright() as playwright:
            executable_path = _browser_executable()
            try:
                browser = await playwright.chromium.launch(headless=True)
            except Exception:
                if executable_path is None:
                    raise
                browser = await playwright.chromium.launch(
                    headless=True, executable_path=executable_path
                )
            context = await browser.new_context(
                viewport={"width": 1280, "height": 720},
                record_video_dir=str(recording_directory),
                record_video_size={"width": 1280, "height": 720},
            )
            page = await context.new_page()
            await page.set_content(document)
            await page.wait_for_timeout(500)
            output = page.locator("#output")
            for chunk in chunks:
                await output.evaluate(
                    "(element, value) => { element.textContent += value; }",
                    chunk,
                )
                await page.wait_for_timeout(420)
            await page.wait_for_timeout(1800)
            video = page.video
            if video is None:
                raise RuntimeError("Chromium did not start a video recording")
            await context.close()
            path = Path(await video.path())
            await browser.close()
            return path

    recorded_path = asyncio.run(render())
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(recorded_path, destination)
    return 1280, 720


def _render_architecture_svg(dark: bool = False) -> str:
    """Return the hand-authored architecture diagram in light or dark colors."""
    background = "#101827" if dark else "#f6f8fb"
    layer_start, layer_end = ("#1a2c39", "#1e2d45") if dark else ("#eaf7f2", "#edf3ff")
    surface = "#1b2638" if dark else "#ffffff"
    text = "#edf2fa" if dark else "#17243a"
    muted = "#b4c3d8" if dark else "#37566a"
    line = "#52627a" if dark else "#52627a"
    border = "#42516a" if dark else "#c7d1df"
    display_name = html.escape(DISPLAY_NAME, quote=True)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="1160" height="480"
 viewBox="0 0 1160 480" role="img" aria-labelledby="title description">
<title id="title">{display_name} architecture</title>
<desc id="description">An agent connects through {display_name}, which contains event log,
guard, Manager for digest and approvals, Audit report, checkpoints, and a local SQLite file,
to tools and systems. The layer calls no AI service.</desc>
<defs>
  <linearGradient id="layer" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="{layer_start}"/>
    <stop offset="1" stop-color="{layer_end}"/>
  </linearGradient>
  <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5"
    markerWidth="8" markerHeight="8" orient="auto-start-reverse">
    <path d="M0 0l10 5-10 5z" fill="{line}"/>
  </marker>
</defs>
<rect width="1160" height="480" fill="{background}"/>
<rect x="28" y="188" width="194" height="112" rx="18" fill="{surface}"
 stroke="{border}" stroke-width="2"/>
<text x="125" y="254" text-anchor="middle" fill="{text}"
 font-family="Segoe UI, Arial, sans-serif" font-size="32" font-weight="650">Agent</text>
<path d="M222 244h42" stroke="{line}" stroke-width="4" marker-end="url(#arrow)"/>
<rect x="276" y="56" width="606" height="368" rx="22" fill="url(#layer)"
 stroke="{border}" stroke-width="2"/>
<text x="579" y="100" text-anchor="middle" fill="{text}"
 font-family="Segoe UI, Arial, sans-serif" font-size="27" font-weight="650">{display_name}</text>
<g fill="{surface}" stroke="{border}" stroke-width="2">
  <rect x="302" y="124" width="270" height="72" rx="13"/>
  <rect x="586" y="124" width="266" height="72" rx="13"/>
  <rect x="302" y="210" width="270" height="72" rx="13"/>
  <rect x="586" y="210" width="266" height="72" rx="13"/>
  <rect x="302" y="296" width="270" height="72" rx="13"/>
  <rect x="586" y="296" width="266" height="72" rx="13"/>
</g>
<g fill="{text}" font-family="Segoe UI, Arial, sans-serif" text-anchor="middle">
  <text x="437" y="168" font-size="21">Event log</text>
  <text x="719" y="168" font-size="21">Guard</text>
  <text x="437" y="242" font-size="21">Manager</text>
  <text x="437" y="266" font-size="16">digest and approvals</text>
  <text x="719" y="254" font-size="21">Audit report</text>
  <text x="437" y="340" font-size="21">Checkpoints</text>
  <text x="719" y="340" font-size="19">local SQLite file</text>
</g>
<text x="579" y="398" text-anchor="middle" fill="{muted}"
 font-family="Segoe UI, Arial, sans-serif" font-size="17">the layer calls no AI service</text>
<path d="M882 244h42" stroke="{line}" stroke-width="4" marker-end="url(#arrow)"/>
<rect x="936" y="188" width="196" height="112" rx="18" fill="{surface}"
 stroke="{border}" stroke-width="2"/>
<text x="1034" y="235" text-anchor="middle" fill="{text}"
 font-family="Segoe UI, Arial, sans-serif" font-size="23" font-weight="650">Tools and</text>
<text x="1034" y="267" text-anchor="middle" fill="{text}"
 font-family="Segoe UI, Arial, sans-serif" font-size="23" font-weight="650">systems</text>
</svg>"""


def _render_svg_png(
    svg: str,
    destination: Path,
    logical_width: int,
    logical_height: int,
) -> tuple[int, int]:
    """Render SVG using Chromium at device scale factor two."""

    async def render() -> tuple[int, int]:
        from playwright.async_api import async_playwright

        async with async_playwright() as playwright:
            executable_path = _browser_executable()
            try:
                browser_instance = await playwright.chromium.launch(headless=True)
            except Exception:
                if executable_path is None:
                    raise
                browser_instance = await playwright.chromium.launch(
                    headless=True, executable_path=executable_path
                )
            page = await browser_instance.new_page(
                viewport={"width": logical_width, "height": logical_height},
                device_scale_factor=2,
            )
            await page.set_content(
                f"""<!doctype html><html><head><style>
html, body {{ margin: 0; width: 100%; height: 100%; }}
svg {{ display: block; width: 100%; height: 100%; }}
</style></head><body>{svg}</body></html>"""
            )
            await page.screenshot(path=str(destination), type="png")
            await page.close()
            await browser_instance.close()
        return logical_width * 2, logical_height * 2

    return asyncio.run(render())


async def _report_screenshots(report_path: Path, output: Path) -> dict[str, tuple[int, int]]:
    """Test report responsiveness and capture real report elements."""
    from playwright.async_api import async_playwright

    screenshots: dict[str, tuple[int, int]] = {}
    async with async_playwright() as playwright:
        executable_path = _browser_executable()
        try:
            browser_instance = await playwright.chromium.launch(headless=True)
        except Exception:
            if executable_path is None:
                raise
            browser_instance = await playwright.chromium.launch(
                headless=True, executable_path=executable_path
            )
        for width in (320, 390, 768):
            for scheme in ("light", "dark"):
                page = await browser_instance.new_page(
                    viewport={"width": width, "height": 1200},
                    color_scheme=scheme,
                )
                await page.goto(report_path.as_uri(), wait_until="load")
                await page.emulate_media(color_scheme=scheme)
                metrics = await page.evaluate(
                    """() => {
                      const strip = document.querySelector(".story-strip");
                      const summary = document.querySelector("#summary");
                      const cards = [...document.querySelectorAll(".summary dl div")];
                      const tables = [...document.querySelectorAll(".table-wrap")];
                      const footer = document.querySelector("footer");
                      return {
                        viewport: window.innerWidth,
                        page: document.documentElement.scrollWidth,
                        stripWidth: strip.clientWidth,
                        stripScrollWidth: strip.scrollWidth,
                        stripWrap: getComputedStyle(strip).flexWrap,
                        stripOverflowWrap: getComputedStyle(strip).overflowWrap,
                        summaryWithin: summary.getBoundingClientRect().right <= window.innerWidth,
                        cardsWithin: cards.every(card =>
                          card.getBoundingClientRect().left >= 0 &&
                          card.getBoundingClientRect().right <= window.innerWidth
                        ),
                        tablesContained: tables.every(table =>
                          ["auto", "scroll"].includes(getComputedStyle(table).overflowX)
                        ),
                        timelineScrollsInside:
                          tables[0].scrollWidth > tables[0].clientWidth &&
                          getComputedStyle(tables[0]).overflowX === "auto",
                        footerWithin: footer.getBoundingClientRect().right <= window.innerWidth
                      };
                    }"""
                )
                if metrics["page"] > width:
                    raise RuntimeError(
                        f"Horizontal page overflow at {width}px in {scheme} mode: {metrics}"
                    )
                if metrics["stripScrollWidth"] > metrics["stripWidth"]:
                    raise RuntimeError(
                        f"Story strip is clipped at {width}px in {scheme} mode: {metrics}"
                    )
                if metrics["stripWrap"] != "wrap" or metrics["stripOverflowWrap"] != "anywhere":
                    raise RuntimeError(
                        f"Story strip wrapping is broken at {width}px in {scheme} mode: {metrics}"
                    )
                if not metrics["summaryWithin"] or not metrics["cardsWithin"]:
                    raise RuntimeError(
                        f"Summary card overflow at {width}px in {scheme} mode: {metrics}"
                    )
                if not metrics["tablesContained"]:
                    raise RuntimeError(
                        f"Timeline table is not contained at {width}px in {scheme} mode: {metrics}"
                    )
                if not metrics["timelineScrollsInside"]:
                    raise RuntimeError(
                        f"Timeline table does not scroll inside its own container at "
                        f"{width}px in {scheme} mode: {metrics}"
                    )
                if not metrics["footerWithin"]:
                    raise RuntimeError(f"Footer overflow at {width}px in {scheme} mode: {metrics}")
                await page.close()
        views = (
            ("audit-report-summary-dark.png", 1280, 2400, "dark", "summary"),
            ("audit-report-summary-light.png", 1280, 2400, "light", "summary"),
            ("audit-report-mobile.png", 390, 2400, "dark", "summary"),
        )
        for filename, width, height, scheme, view in views:
            page = await browser_instance.new_page(
                viewport={"width": width, "height": height},
                device_scale_factor=2,
                color_scheme=scheme,
            )
            await page.goto(report_path.as_uri(), wait_until="load")
            await page.emulate_media(color_scheme=scheme)
            await page.evaluate("document.fonts.ready")
            if view == "summary":
                summary = await page.locator("#summary").bounding_box()
                story = await page.locator(".story-strip").bounding_box()
                if summary is None or story is None:
                    raise RuntimeError("Report summary/story selectors were not found")
                clip = {
                    "x": 0 if width == 390 else summary["x"],
                    "y": summary["y"],
                    "width": width if width == 390 else summary["width"],
                    "height": story["y"] + story["height"] - summary["y"],
                }
            destination = output / filename
            await page.screenshot(path=str(destination), clip=clip, type="png")
            from PIL import Image

            with Image.open(destination) as image:
                screenshots[filename] = image.size
            await page.close()

        story_page = await browser_instance.new_page(
            viewport={"width": 1200, "height": 1200},
            device_scale_factor=2,
            color_scheme="dark",
        )
        await story_page.goto(report_path.as_uri(), wait_until="load")
        await story_page.emulate_media(color_scheme="dark")
        story_path = output / "story-strip.png"
        await story_page.locator(".story-strip").screenshot(path=str(story_path), type="png")
        from PIL import Image

        with Image.open(story_path) as image:
            screenshots["story-strip.png"] = image.size
        await story_page.close()

        timeline_page = await browser_instance.new_page(
            viewport={"width": 1200, "height": 5000},
            device_scale_factor=2,
            color_scheme="dark",
        )
        await timeline_page.goto(report_path.as_uri(), wait_until="load")
        await timeline_page.emulate_media(color_scheme="dark")
        timeline_text_size = await timeline_page.locator(
            "#compact-timeline tbody td"
        ).first.evaluate("(element) => parseFloat(getComputedStyle(element).fontSize)")
        if timeline_text_size < 14:
            raise AssertionError(
                f"Timeline text is too small for a 1200px web copy: {timeline_text_size}px"
            )
        wrapper = timeline_page.locator(".timeline-section .table-wrap")
        table_fits = await wrapper.evaluate(
            "(element) => element.scrollWidth <= element.clientWidth"
        )
        timeline_section = await timeline_page.locator(".timeline-section").bounding_box()
        if timeline_section is None:
            raise RuntimeError("Report timeline selector was not found")
        if table_fits:
            timeline_filename = "timeline-compact.png"
            await timeline_page.screenshot(
                path=str(output / timeline_filename),
                clip=timeline_section,
                type="png",
            )
            with Image.open(output / timeline_filename) as image:
                screenshots[timeline_filename] = image.size
        else:
            for filename, css in (
                (
                    "timeline-compact-part1.png",
                    "#compact-timeline th:nth-child(n+4), "
                    "#compact-timeline td:nth-child(n+4) { display:none !important; }",
                ),
                (
                    "timeline-compact-part2.png",
                    "#compact-timeline th:nth-child(-n+3), "
                    "#compact-timeline td:nth-child(-n+3) { display:none !important; }",
                ),
            ):
                style_tag = await timeline_page.add_style_tag(content=css)
                clip = await timeline_page.locator(".timeline-section").bounding_box()
                if clip is None:
                    raise RuntimeError("Report timeline selector was not found")
                await timeline_page.screenshot(
                    path=str(output / filename),
                    clip=clip,
                    type="png",
                )
                with Image.open(output / filename) as image:
                    screenshots[filename] = image.size
                await style_tag.evaluate("element => element.remove()")
        timeline_files = (
            ("timeline-compact.png",)
            if "timeline-compact.png" in screenshots
            else ("timeline-compact-part1.png", "timeline-compact-part2.png")
        )
        for filename in timeline_files:
            screenshot_width = screenshots[filename][0]
            web_copy_width = min(1200, screenshot_width)
            effective_font_size = timeline_text_size * 2 * web_copy_width / screenshot_width
            if effective_font_size < 14:
                raise AssertionError(
                    f"{filename} web copy text is {effective_font_size:.1f}px, below 14px"
                )
        await timeline_page.close()
        await browser_instance.close()
    return screenshots


def _browser_executable() -> str | None:
    """Find an installed Edge or Chrome executable for Playwright fallback."""
    candidates = [
        shutil.which("msedge"),
        shutil.which("msedge.exe"),
        shutil.which("chrome"),
        shutil.which("chrome.exe"),
        str(
            Path(os.getenv("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))
            / "Microsoft"
            / "Edge"
            / "Application"
            / "msedge.exe"
        ),
        str(
            Path(os.getenv("PROGRAMFILES", r"C:\Program Files"))
            / "Google"
            / "Chrome"
            / "Application"
            / "chrome.exe"
        ),
    ]
    return next(
        (candidate for candidate in candidates if candidate and Path(candidate).is_file()), None
    )


def _render_social_svg(
    svg: str,
    destination: Path,
    physical_size: tuple[int, int],
) -> tuple[int, int]:
    """Render a social-card SVG to its exact requested pixel dimensions."""

    async def render() -> tuple[int, int]:
        from playwright.async_api import async_playwright

        logical_width, logical_height = physical_size[0] // 2, physical_size[1] // 2
        async with async_playwright() as playwright:
            executable_path = _browser_executable()
            try:
                browser_instance = await playwright.chromium.launch(headless=True)
            except Exception:
                if executable_path is None:
                    raise
                browser_instance = await playwright.chromium.launch(
                    headless=True, executable_path=executable_path
                )
            page = await browser_instance.new_page(
                viewport={"width": logical_width, "height": logical_height},
                device_scale_factor=2,
            )
            background = SOCIAL_BACKGROUND_COLOR
            await page.set_content(
                f'<html style="margin:0;width:{logical_width}px;height:{logical_height}px;'
                f'background:{background}"><head><style>'
                f"html,body{{margin:0;width:100%;height:100%;background:{background}}}"
                f"svg{{display:block;width:100%;height:100%}}"
                f'</style></head><body><div style="width:{logical_width}px;'
                f'height:{logical_height}px;background:{background}">{svg}</div>'
                "</body></html>"
            )
            await page.screenshot(path=str(destination), type="png")
            await page.close()
            await browser_instance.close()
        return physical_size

    return asyncio.run(render())


def _assert_social_corners(path: Path) -> None:
    """Verify all social-card corners are the exact solid background color."""
    from PIL import Image

    expected = tuple(bytes.fromhex(SOCIAL_BACKGROUND_COLOR.lstrip("#")))
    with Image.open(path) as source:
        image = source.convert("RGB")
        corners = (
            image.getpixel((0, 0)),
            image.getpixel((image.width - 1, 0)),
            image.getpixel((0, image.height - 1)),
            image.getpixel((image.width - 1, image.height - 1)),
        )
    if any(pixel != expected for pixel in corners):
        raise ValueError(f"{path.name} has an unexpected corner pixel: {corners}")


def _make_webp(
    source_path: Path,
    destination: Path,
    max_width: int = 1600,
) -> tuple[int, int]:
    """Write a WebP copy no wider than 1600 pixels."""
    from PIL import Image

    with Image.open(source_path) as source_image:
        image = source_image.convert("RGB")
        if image.width > max_width:
            new_height = round(image.height * max_width / image.width)
            image = image.resize((max_width, new_height), Image.Resampling.LANCZOS)
        destination.parent.mkdir(parents=True, exist_ok=True)
        image.save(destination, format="WEBP", quality=88, method=6)
        return image.size


def _contact_sheet(paths: list[Path], destination: Path) -> tuple[int, int, str]:
    """Create a labeled thumbnail sheet from all generated PNG assets."""
    from PIL import Image, ImageDraw

    columns = 3
    tile_width, tile_height = 440, 330
    padding, label_height = 24, 34
    rows = (len(paths) + columns - 1) // columns
    sheet = Image.new(
        "RGB",
        (padding + columns * (tile_width + padding), padding + rows * (tile_height + padding)),
        "#101827",
    )
    draw = ImageDraw.Draw(sheet)
    label_font = _font(18)
    for index, path in enumerate(paths):
        col, row = index % columns, index // columns
        x = padding + col * (tile_width + padding)
        y = padding + row * (tile_height + padding)
        draw.rounded_rectangle((x, y, x + tile_width, y + tile_height), radius=12, fill="#1b2638")
        with Image.open(path) as image:
            thumbnail = image.convert("RGB")
            thumbnail.thumbnail((tile_width - 24, tile_height - label_height - 18))
            position = (
                x + (tile_width - thumbnail.width) // 2,
                y + 8 + (tile_height - label_height - 18 - thumbnail.height) // 2,
            )
            sheet.paste(thumbnail, position)
        draw.text(
            (x + 12, y + tile_height - label_height),
            path.name,
            font=label_font,
            fill="#edf2fa",
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(destination, format="PNG", optimize=True)
    labels = "\n".join(path.name for path in paths)
    return sheet.size[0], sheet.size[1], labels


def _manifest_entry(
    filename: str,
    kind: str,
    command: str,
    version: str,
    commit: str,
    generated_at: str,
    source_text: str,
    pixel_size: tuple[int, int],
    alt_text: str,
    path: Path,
) -> dict[str, object]:
    return {
        "filename": filename,
        "kind": kind,
        "source_command": command,
        "product_version": version,
        "git_commit_short": commit,
        "generated_at": generated_at,
        "source_text_sha256": _sha256(source_text),
        "pixel_size": {"width": pixel_size[0], "height": pixel_size[1]},
        "file_size_bytes": path.stat().st_size,
        "alt_text": alt_text,
        "leak_scan": "passed",
    }


def _write_readme(version: str, skipped: list[dict[str, object]]) -> None:
    """Write regeneration notes and absolute PyPI-safe image URLs."""
    base_url = "https://raw.githubusercontent.com/BrapAI/brapai/main/productaimages"
    image_options = (
        ("guard-block-terminal.png", "Guard block terminal output"),
        ("demo-full-terminal.png", "Full demo terminal output"),
        ("check-pass.png", "Environment check output with paths redacted"),
        ("audit-report-summary-dark.png", "Audit report summary in dark mode"),
        ("audit-report-summary-light.png", "Audit report summary in light mode"),
        ("story-strip.png", "Story strip from the real audit report in dark mode"),
        ("timeline-compact.png", "Readable compact report timeline in dark mode"),
        ("timeline-compact-part1.png", "First column group from the report timeline"),
        ("timeline-compact-part2.png", "Second column group from the report timeline"),
        ("audit-report-mobile.png", "Mobile report summary in dark mode"),
        ("architecture.png", f"{DISPLAY_NAME} architecture"),
        ("architecture-dark.png", f"{DISPLAY_NAME} architecture on a dark background"),
        ("og.png", "Social sharing card"),
        ("github-social-preview.png", "GitHub social preview"),
        ("contact-sheet.png", "Contact sheet of generated product images"),
    )
    images = tuple(
        (filename, alt) for filename, alt in image_options if (OUTPUT / filename).is_file()
    )
    rows = "\n".join(f"![{alt}]({base_url}/{filename})" for filename, alt in images)
    video_link = f"[demo-full-terminal.webm]({base_url}/demo-full-terminal.webm)"
    skipped_notes = "\n".join(
        f"- `{item['filename']}` was skipped: {item['reason']}." for item in skipped
    )
    skipped_section = f"\nNot generated in this run:\n\n{skipped_notes}\n" if skipped_notes else ""
    content = f"""# {DISPLAY_NAME} product images

These assets were generated for {DISPLAY_NAME} {version}. Terminal-style images are
rendered from captured real CLI output, not screenshots of a terminal window. The
captured text is kept under `source/`; report images come from a real CLI export.

Regenerate from the repository root with:

```powershell
python tools/images/build_images.py
python tools/images/build_images.py --check
```

Install the image tooling only into its isolated environment first:

```powershell
python -m venv tools/images/.venv
tools/images/.venv/Scripts/python -m pip install -r tools/images/requirements.txt
tools/images/.venv/Scripts/python -m playwright install chromium
tools/images/.venv/Scripts/python tools/images/build_images.py
```

For PyPI descriptions, the image links below use absolute `raw.githubusercontent.com`
URLs. Copy website-ready WebP files to the site repository under `assets/img`.

The architecture SVG is available at [{base_url}/architecture.svg]({base_url}/architecture.svg).
The animated terminal demo is available as {video_link}; it reveals the captured CLI lines
in sequence without changing their text.

{rows}
{skipped_section}
"""
    _write_source("readme.txt", content)
    leaks = scan_for_leaks(content)
    if leaks:
        raise RuntimeError("README source failed leak scan: " + ", ".join(leaks))
    (OUTPUT / "README.md").write_text(content, encoding="utf-8", newline="")


def build() -> None:
    """Capture CLI output, render requested assets, and write the manifest."""

    OUTPUT.mkdir(parents=True, exist_ok=True)
    SOURCE.mkdir(parents=True, exist_ok=True)
    WEB.mkdir(parents=True, exist_ok=True)
    executable = _cli_executable()
    temp_parent = Path(os.getenv("PUBLIC", r"C:\Users\Public")) / "Documents"
    if not temp_parent.is_dir():
        temp_parent = None
    with tempfile.TemporaryDirectory(prefix="demo-", dir=temp_parent) as temp_name:
        workdir = Path(temp_name)
        environment = _neutral_environment(workdir)
        version = _version_from_cli(executable, workdir, environment)

        demo_text, demo_command = _run_cli(executable, ["demo", "--no-color"], workdir, environment)
        _write_source("demo.txt", demo_text)
        demo_leaks = scan_for_leaks(demo_text)
        demo_lines = demo_text.splitlines()
        image_sources: dict[str, dict[str, object]] = {}
        skipped: list[dict[str, object]] = [
            {
                "filename": "actions-green.png",
                "reason": (
                    "optional image not attempted; no public all-green Actions run "
                    "was verified in this workspace"
                ),
                "leak_scan": "not applicable",
            }
        ]

        if demo_leaks:
            skipped.extend(
                {
                    "filename": filename,
                    "reason": "leak scan found " + ", ".join(demo_leaks),
                    "leak_scan": "failed",
                }
                for filename in ("guard-block-terminal.png", "demo-full-terminal.png")
            )
        else:
            if not all(line.isascii() for line in demo_lines):
                skipped.extend(
                    {
                        "filename": filename,
                        "reason": "captured CLI output is not plain ASCII",
                        "leak_scan": "passed",
                    }
                    for filename in ("guard-block-terminal.png", "demo-full-terminal.png")
                )
            else:
                guard_start = next(
                    (i for i, line in enumerate(demo_lines) if line.startswith(GUARD_START)),
                    None,
                )
                guard_end = next(
                    (
                        i
                        for i, line in enumerate(demo_lines)
                        if line.startswith(GUARD_END)
                        and guard_start is not None
                        and i >= guard_start
                    ),
                    None,
                )
                if guard_start is None or guard_end is None:
                    skipped.append(
                        {
                            "filename": "guard-block-terminal.png",
                            "reason": "real demo output did not contain both line markers",
                            "leak_scan": "passed",
                        }
                    )
                else:
                    guard_text = "\n".join(demo_lines[guard_start : guard_end + 1])
                    _write_source("guard-block.txt", guard_text)
                    image_sources["guard-block-terminal.png"] = {
                        "text": guard_text,
                        "kind": "terminal",
                        "command": demo_command,
                        "alt": (
                            "Real demo output showing the blocked attack, its taint source, "
                            "and guard rules."
                        ),
                    }
                image_sources["demo-full-terminal.png"] = {
                    "text": demo_text,
                    "kind": "terminal",
                    "command": demo_command,
                    "alt": (
                        "Full real demo output showing crash recovery, the blocked attack, "
                        "guard rules, and audit verification."
                    ),
                }

        check_text, check_command = _run_cli(
            executable,
            ["check", "--redact-paths"],
            workdir,
            environment,
        )
        _write_source("check.txt", check_text)
        check_leaks = scan_for_leaks(check_text)
        if check_leaks:
            skipped.append(
                {
                    "filename": "check-pass.png",
                    "reason": "leak scan found " + ", ".join(check_leaks),
                    "leak_scan": "failed",
                }
            )
        elif not check_text.isascii():
            skipped.append(
                {
                    "filename": "check-pass.png",
                    "reason": "captured CLI output is not plain ASCII",
                    "leak_scan": "passed",
                }
            )
        else:
            image_sources["check-pass.png"] = {
                "text": check_text,
                "kind": "terminal",
                "command": check_command,
                "alt": (
                    "Real environment check output showing runtime and environment checks "
                    "with paths redacted."
                ),
            }

        db_path = workdir / "brapai.sqlite"
        if db_path.is_file():
            connection = sqlite3.connect(db_path)
            try:
                row = connection.execute(
                    "SELECT run_id FROM runs ORDER BY rowid DESC LIMIT 1"
                ).fetchone()
            finally:
                connection.close()
            if row is None:
                raise RuntimeError("The real demo did not create a run in its database")
            run_id = str(row[0])
            export_text, export_command = _run_cli(
                executable,
                [
                    "export",
                    run_id,
                    "--format",
                    "html",
                    "--output",
                    "brapai-report.html",
                ],
                workdir,
                environment,
            )
            _write_source("export.txt", export_text)
            report_path = workdir / "brapai-report.html"
            report_html = report_path.read_text(encoding="utf-8")
            _write_source("report.html.txt", report_html)
            report_leaks = scan_for_leaks(report_html)
            if report_leaks:
                skipped.extend(
                    {
                        "filename": filename,
                        "reason": "leak scan found " + ", ".join(report_leaks),
                        "leak_scan": "failed",
                    }
                    for filename in (
                        "audit-report-summary-dark.png",
                        "audit-report-summary-light.png",
                        "story-strip.png",
                        "timeline-compact.png",
                        "timeline-compact-part1.png",
                        "timeline-compact-part2.png",
                        "audit-report-mobile.png",
                    )
                )
            else:
                for filename, alt in (
                    (
                        "audit-report-summary-dark.png",
                        "Dark-mode report summary panel and story strip "
                        "from the real exported run.",
                    ),
                    (
                        "audit-report-summary-light.png",
                        "Light-mode report summary panel and story strip "
                        "from the real exported run.",
                    ),
                    (
                        "timeline-compact.png",
                        "Readable compact event timeline table from the real exported run "
                        "in dark mode.",
                    ),
                    (
                        "story-strip.png",
                        "Dark-mode story strip captured from the real exported report element.",
                    ),
                    (
                        "audit-report-mobile.png",
                        "Mobile-width report summary panel and story strip in dark mode.",
                    ),
                ):
                    image_sources[filename] = {
                        "text": report_html,
                        "kind": "report",
                        "command": export_command,
                        "alt": alt,
                    }
        else:
            skipped.extend(
                {
                    "filename": filename,
                    "reason": "demo did not produce its SQLite run database",
                    "leak_scan": "passed",
                }
                for filename in (
                    "audit-report-summary-dark.png",
                    "audit-report-summary-light.png",
                    "story-strip.png",
                    "timeline-compact.png",
                    "timeline-compact-part1.png",
                    "timeline-compact-part2.png",
                    "audit-report-mobile.png",
                )
            )

        architecture_svg = _render_architecture_svg()
        architecture_dark_svg = _render_architecture_svg(dark=True)
        _write_source("architecture.svg.txt", architecture_svg)
        _write_source("architecture-dark.svg.txt", architecture_dark_svg)
        architecture_leaks = scan_for_leaks(architecture_svg)
        architecture_dark_leaks = scan_for_leaks(architecture_dark_svg)
        if architecture_leaks:
            skipped.extend(
                {
                    "filename": filename,
                    "reason": "leak scan found " + ", ".join(architecture_leaks),
                    "leak_scan": "failed",
                }
                for filename in ("architecture.svg", "architecture.png")
            )
        else:
            image_sources["architecture.svg"] = {
                "text": architecture_svg,
                "kind": "diagram",
                "command": "hand-authored inline SVG",
                "alt": (
                    f"Agent connects through {DISPLAY_NAME}, with event log, Guard, "
                    "Manager for digest and approvals, Audit report, checkpoints, and a "
                    "local SQLite file; note: the layer calls no AI service."
                ),
            }
            image_sources["architecture.png"] = image_sources["architecture.svg"]
        if architecture_dark_leaks:
            skipped.append(
                {
                    "filename": "architecture-dark.png",
                    "reason": "leak scan found " + ", ".join(architecture_dark_leaks),
                    "leak_scan": "failed",
                }
            )
        else:
            image_sources["architecture-dark.png"] = {
                "text": architecture_dark_svg,
                "kind": "diagram",
                "command": "hand-authored inline SVG",
                "alt": (
                    f"{DISPLAY_NAME} architecture on a dark background with Manager, "
                    "Audit report, local SQLite file, and the note that the layer "
                    "calls no AI service."
                ),
            }

        social_svgs: dict[str, str] = {}
        for filename, size in SOCIAL_SIZES.items():
            svg = social_card_svg(DISPLAY_NAME, PACKAGE_NAME, size[0] // 2, size[1] // 2)
            _write_source(filename.replace(".png", ".svg.txt"), svg)
            leaks = scan_for_leaks(svg)
            if leaks:
                skipped.append(
                    {
                        "filename": filename,
                        "reason": "leak scan found " + ", ".join(leaks),
                        "leak_scan": "failed",
                    }
                )
            else:
                social_svgs[filename] = svg
                image_sources[filename] = {
                    "text": svg,
                    "kind": "social",
                    "command": (f"generated card text: {DISPLAY_NAME}; pip install {PACKAGE_NAME}"),
                    "alt": (
                        f"{DISPLAY_NAME} social card with the requested tagline and "
                        f"pip install {PACKAGE_NAME} command."
                    ),
                }

        png_files: list[Path] = []
        record_specs: dict[str, tuple[str, str, str, str, tuple[int, int]]] = {}
        for filename in ("guard-block-terminal.png", "demo-full-terminal.png", "check-pass.png"):
            source_data = image_sources.get(filename)
            if source_data is None:
                continue
            source_text = str(source_data["text"])
            caption = f"Rendered from real output: {source_data['command']} (v{version})"
            if filename == "check-pass.png":
                caption += " (paths redacted)"
            image_path = OUTPUT / filename
            size = _render_terminal(source_text, caption, image_path)
            png_files.append(image_path)
            record_specs[filename] = (
                str(source_data["kind"]),
                str(source_data["command"]),
                source_text,
                str(source_data["alt"]),
                size,
            )

        full_demo = image_sources.get("demo-full-terminal.png")
        if full_demo is not None:
            video_caption = f"Rendered from real output: {full_demo['command']} (v{version})"
            try:
                video_path = OUTPUT / "demo-full-terminal.webm"
                video_size = _render_terminal_video(
                    str(full_demo["text"]),
                    video_caption,
                    video_path,
                    workdir / "video-recordings",
                )
                record_specs["demo-full-terminal.webm"] = (
                    "video",
                    str(full_demo["command"]),
                    str(full_demo["text"]),
                    (
                        "Animated terminal rendering of the full real demo output, "
                        "revealed line by line."
                    ),
                    video_size,
                )
            except Exception as error:
                skipped.append(
                    {
                        "filename": "demo-full-terminal.webm",
                        "reason": f"video rendering failed: {error}",
                        "leak_scan": "passed",
                    }
                )

        browser_error: str | None = None
        try:
            import playwright.async_api  # noqa: F401
        except Exception as error:
            browser_error = f"browser unavailable: {error}"

        report_sources_exist = all(
            filename in image_sources
            for filename in (
                "audit-report-summary-dark.png",
                "audit-report-summary-light.png",
                "story-strip.png",
                "timeline-compact.png",
                "audit-report-mobile.png",
            )
        )
        if report_sources_exist and browser_error is None:
            try:
                report_sizes = asyncio.run(_report_screenshots(report_path, OUTPUT))
                for filename, size in report_sizes.items():
                    source_data = image_sources.get(filename)
                    if source_data is None and filename.startswith("timeline-compact-part"):
                        source_data = image_sources["timeline-compact"].copy()
                        source_data["alt"] = (
                            "Column group from the real exported report timeline, "
                            "shown in dark mode with readable body text."
                        )
                        image_sources[filename] = source_data
                    if source_data is None:
                        raise RuntimeError(f"No real report source for {filename}")
                    png_files.append(OUTPUT / filename)
                    record_specs[filename] = (
                        str(source_data["kind"]),
                        str(source_data["command"]),
                        str(source_data["text"]),
                        str(source_data["alt"]),
                        size,
                    )
            except AssertionError:
                raise
            except Exception as error:
                browser_error = f"report rendering failed: {error}"
                for filename in (
                    "audit-report-summary-dark.png",
                    "audit-report-summary-light.png",
                    "story-strip.png",
                    "timeline-compact.png",
                    "timeline-compact-part1.png",
                    "timeline-compact-part2.png",
                    "audit-report-mobile.png",
                ):
                    if filename in image_sources:
                        (OUTPUT / filename).unlink(missing_ok=True)
                        skipped.append(
                            {
                                "filename": filename,
                                "reason": browser_error,
                                "leak_scan": "passed",
                            }
                        )
        elif report_sources_exist:
            for filename in (
                "audit-report-summary-dark.png",
                "audit-report-summary-light.png",
                "story-strip.png",
                "timeline-compact.png",
                "timeline-compact-part1.png",
                "timeline-compact-part2.png",
                "audit-report-mobile.png",
            ):
                skipped.append(
                    {
                        "filename": filename,
                        "reason": browser_error or "browser unavailable",
                        "leak_scan": "passed",
                    }
                )

        if "architecture.svg" in image_sources:
            svg = architecture_svg
            svg_path = OUTPUT / "architecture.svg"
            svg_path.write_text(svg, encoding="utf-8", newline="")
            size = (1160, 480)
            record_specs["architecture.svg"] = (
                "diagram",
                "hand-authored inline SVG",
                svg,
                str(image_sources["architecture.svg"]["alt"]),
                size,
            )
            if browser_error is None:
                try:
                    png_size = _render_svg_png(svg, OUTPUT / "architecture.png", 1160, 480)
                    png_files.append(OUTPUT / "architecture.png")
                    record_specs["architecture.png"] = (
                        "diagram",
                        "hand-authored inline SVG",
                        svg,
                        str(image_sources["architecture.svg"]["alt"]),
                        png_size,
                    )
                    dark_source = image_sources.get("architecture-dark.png")
                    if dark_source is not None:
                        dark_png_size = _render_svg_png(
                            architecture_dark_svg,
                            OUTPUT / "architecture-dark.png",
                            1160,
                            480,
                        )
                        png_files.append(OUTPUT / "architecture-dark.png")
                        record_specs["architecture-dark.png"] = (
                            "diagram",
                            "hand-authored inline SVG",
                            architecture_dark_svg,
                            str(dark_source["alt"]),
                            dark_png_size,
                        )
                except Exception as error:
                    browser_error = f"diagram PNG rendering failed: {error}"
                    skipped.append(
                        {
                            "filename": "architecture.png",
                            "reason": browser_error,
                            "leak_scan": "passed",
                        }
                    )
                    if "architecture-dark.png" in image_sources:
                        skipped.append(
                            {
                                "filename": "architecture-dark.png",
                                "reason": browser_error,
                                "leak_scan": "passed",
                            }
                        )
            else:
                skipped.append(
                    {
                        "filename": "architecture.png",
                        "reason": browser_error,
                        "leak_scan": "passed",
                    }
                )
                if "architecture-dark.png" in image_sources:
                    skipped.append(
                        {
                            "filename": "architecture-dark.png",
                            "reason": browser_error,
                            "leak_scan": "passed",
                        }
                    )

        for filename, svg in social_svgs.items():
            if browser_error is not None:
                skipped.append(
                    {
                        "filename": filename,
                        "reason": browser_error,
                        "leak_scan": "passed",
                    }
                )
                continue
            try:
                size = _render_social_svg(svg, OUTPUT / filename, SOCIAL_SIZES[filename])
                _assert_social_corners(OUTPUT / filename)
                if (OUTPUT / filename).stat().st_size >= 1_000_000:
                    raise AssertionError(f"{filename} exceeds the 1 MB size limit")
                png_files.append(OUTPUT / filename)
                source_data = image_sources[filename]
                record_specs[filename] = (
                    str(source_data["kind"]),
                    str(source_data["command"]),
                    str(source_data["text"]),
                    str(source_data["alt"]),
                    size,
                )
            except AssertionError:
                raise
            except Exception as error:
                skipped.append(
                    {
                        "filename": filename,
                        "reason": f"social card rendering failed: {error}",
                        "leak_scan": "passed",
                    }
                )

        for png_path in list(png_files):
            source_spec = record_specs[png_path.name]
            webp_path = WEB / f"{png_path.stem}.webp"
            max_width = 1200 if png_path.stem.startswith("timeline-compact") else 1600
            webp_size = _make_webp(png_path, webp_path, max_width=max_width)
            source_kind, command, source_text, alt_text, _ = source_spec
            record_specs[f"web/{webp_path.name}"] = (
                source_kind,
                command,
                source_text,
                alt_text,
                webp_size,
            )

        active_png_names = {path.name for path in png_files}
        for stale_name in (
            "timeline-compact.png",
            "timeline-compact-part1.png",
            "timeline-compact-part2.png",
        ):
            if stale_name not in active_png_names:
                (OUTPUT / stale_name).unlink(missing_ok=True)
                (WEB / f"{Path(stale_name).stem}.webp").unlink(missing_ok=True)

        sheet_text = "\n".join(path.name for path in png_files)
        sheet_leaks = scan_for_leaks(sheet_text)
        if sheet_leaks:
            raise RuntimeError("Contact sheet labels failed leak scan: " + ", ".join(sheet_leaks))
        sheet_path = OUTPUT / "contact-sheet.png"
        sheet_width, sheet_height, sheet_labels = _contact_sheet(png_files, sheet_path)
        _write_source("contact-sheet.txt", sheet_labels)
        record_specs["contact-sheet.png"] = (
            "contact sheet",
            "generated from the product image PNG files",
            sheet_labels,
            "Labeled thumbnails of every generated PNG product image.",
            (sheet_width, sheet_height),
        )
        webp_sheet_size = _make_webp(sheet_path, WEB / "contact-sheet.webp")
        record_specs["web/contact-sheet.webp"] = (
            "contact sheet",
            "generated from the product image PNG files",
            sheet_labels,
            "Labeled thumbnails of every generated PNG product image.",
            webp_sheet_size,
        )

        generated_at = datetime.now(timezone.utc).isoformat()
        commit = _git_commit()
        entries = []
        for filename, spec in record_specs.items():
            kind, command, source_text, alt_text, pixel_size = spec
            image_path = OUTPUT / filename
            if not image_path.is_file():
                continue
            entries.append(
                _manifest_entry(
                    filename,
                    kind,
                    command,
                    version,
                    commit,
                    generated_at,
                    source_text,
                    pixel_size,
                    alt_text,
                    image_path,
                )
            )
        _write_readme(version, skipped)
        manifest = {"images": entries, "skipped": skipped}
        (OUTPUT / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=True) + "\n",
            encoding="utf-8",
            newline="",
        )

        print(f"Product: {DISPLAY_NAME} v{version}")
        for entry in entries:
            dimensions = entry["pixel_size"]
            print(
                f"{entry['filename']}: {dimensions['width']}x{dimensions['height']} px, "
                f"{entry['file_size_bytes']} bytes; leak scan passed"
            )
        for item in skipped:
            print(f"SKIPPED {item['filename']}: {item['reason']}")
        print(f"Contact sheet: {sheet_path}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check manifest versions and commits")
    arguments = parser.parse_args()
    if arguments.check:
        raise SystemExit(check_manifest_versions())
    build()
