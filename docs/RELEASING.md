# Releasing

This document describes preparing and publishing a release. The workflow
publishes artifacts when a validated version tag is pushed.

## Install from source for local development

In a trusted source checkout, activate a Python 3.10+ virtual environment and run:

```console
python -m pip install .
brapai check
brapai demo --no-color
```

Use an empty working directory for the demo after installation. This is an
alternative to installing from PyPI, not a required additional step.

## Prepare and validate

1. Update `src/brapai/__init__.py` (the Hatch dynamic version source), the newest
   `CHANGELOG.md` entry, and any release-specific documentation.
2. Run the required checks listed below from a clean checkout:

   ```text
   ruff check .
   ruff format --check .
   mypy src
   pytest -q --cov=brapai
   python evals/run_eval.py
   python tools/release_check.py
   brapai check
   brapai demo --no-color
   ```

3. Review both red-team reports, the remaining miss and false-alarm lists, the
   coverage report, and the wheel member list printed by the release check.
4. Confirm the PyPI Trusted Publisher is configured for this repository,
   `.github/workflows/release.yml`, and the intended environment.

`tools/release_check.py` verifies version consistency, builds an sdist and
wheel, runs `twine check`, validates wheel contents, and writes an SPDX 2.3
SBOM beside the distributions in `dist/`. It checks an exact Git tag when the
workflow is running on a tag; it does not create tags.

## Publish and attest

The tag-triggered workflow builds and validates artifacts, then uploads them as
a workflow artifact. The publish job has only `id-token: write` permission and
uses the official PyPA `gh-action-pypi-publish` action pinned to a full commit
SHA. According to the current [PyPI attestations documentation](https://docs.pypi.org/attestations/producing-attestations/)
and [PyPA action documentation](https://github.com/pypa/gh-action-pypi-publish),
Trusted Publishing generates and uploads attestations automatically by
default; no separate manual attestation step is required. This only works after
the Trusted Publisher is configured on PyPI. TestPyPI publishing also requires
the matching TestPyPI publisher configuration.

The post-release canary installs the latest published package in clean virtual
environments across the supported OS/Python matrix and opens an issue when a
matrix run fails.

## Manual release-owner actions

- Review the immutable PyPI attestations and downloaded workflow artifact.
- Confirm the release notes and PyPI project metadata after publication.
- Create the GitHub Release after the publish workflow succeeds, and attach
  the validated wheel, source distribution, and SBOM.
