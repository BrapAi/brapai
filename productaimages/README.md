# BrapAI product images

See manifest.json for the BrapAI version behind each asset. Terminal-style images are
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

The architecture SVG is available at [https://raw.githubusercontent.com/BrapAI/brapai/main/productaimages/architecture.svg](https://raw.githubusercontent.com/BrapAI/brapai/main/productaimages/architecture.svg).
The animated terminal demo is available as [demo-full-terminal.webm](https://raw.githubusercontent.com/BrapAI/brapai/main/productaimages/demo-full-terminal.webm); it reveals the captured CLI lines
in sequence without changing their text.

![Guard block terminal output](https://raw.githubusercontent.com/BrapAI/brapai/main/productaimages/guard-block-terminal.png)
![Full demo terminal output](https://raw.githubusercontent.com/BrapAI/brapai/main/productaimages/demo-full-terminal.png)
![Environment check output with paths redacted](https://raw.githubusercontent.com/BrapAI/brapai/main/productaimages/check-pass.png)
![Audit report summary in dark mode](https://raw.githubusercontent.com/BrapAI/brapai/main/productaimages/audit-report-summary-dark.png)
![Audit report summary in light mode](https://raw.githubusercontent.com/BrapAI/brapai/main/productaimages/audit-report-summary-light.png)
![Story strip from the real audit report in dark mode](https://raw.githubusercontent.com/BrapAI/brapai/main/productaimages/story-strip.png)
![Readable compact report timeline in dark mode](https://raw.githubusercontent.com/BrapAI/brapai/main/productaimages/timeline-compact.png)
![Mobile report summary in dark mode](https://raw.githubusercontent.com/BrapAI/brapai/main/productaimages/audit-report-mobile.png)
![BrapAI architecture](https://raw.githubusercontent.com/BrapAI/brapai/main/productaimages/architecture.png)
![BrapAI architecture on a dark background](https://raw.githubusercontent.com/BrapAI/brapai/main/productaimages/architecture-dark.png)
![Social sharing card](https://raw.githubusercontent.com/BrapAI/brapai/main/productaimages/og.png)
![GitHub social preview](https://raw.githubusercontent.com/BrapAI/brapai/main/productaimages/github-social-preview.png)
![Contact sheet of generated product images](https://raw.githubusercontent.com/BrapAI/brapai/main/productaimages/contact-sheet.png)

Not generated in this run:

- `actions-green.png` was skipped: optional image not attempted; no public all-green Actions run was verified in this workspace.
