# Troubleshooting

## Installation errors

Use the interpreter you intend to run:

```powershell
python -m pip install .
python -m brapai.cli --version
```

For a published release, use `python -m pip install brapai`. If pip reports a
build-backend or compiler error, upgrade pip and retry in a fresh virtual
environment. The core has no runtime third-party dependencies.

## PowerShell execution policy

Activation is optional. Run the environment's executable directly:

```powershell
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\brapai.exe doctor
```

If you trust the environment and prefer activation, a process-scoped policy
change avoids modifying the machine or user policy:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

## Virtual-environment confusion

Confirm that the Python and BrapAI executable come from the same environment:

```powershell
Get-Command python
Get-Command brapai
python -m pip show brapai
```

Use `python -m pip`, not an unqualified `pip`, when multiple interpreters are
installed. Recreate a virtual environment if it points to an interpreter that
has been removed.

## Antivirus or endpoint protection

Some endpoint products inspect or quarantine newly installed executables and
SQLite files. Do not disable antivirus to work around this. Check the product's
quarantine and organization policy, verify the package source, and ask the
administrator to review a false positive.

## Python versions

BrapAI requires Python 3.10 or later. Python 3.10, 3.12, and 3.13 are tested in
CI. Python 3.14 is included as experimental, continue-on-error coverage; see
the release result for the current run.

## Database cannot be opened, written, or locked

Run `brapai doctor --target PATH` on the directory that will contain the
database. The doctor checks write access, WAL support, disk space, and warns
about network paths. Prefer a local disk; SQLite locking and WAL guarantees may
not hold on network filesystems. When another process has a write transaction,
SQLite waits for its busy timeout; an exhausted timeout is reported as a
database error.

After an unexpected exit, do not delete the database or WAL files. Run
`brapai verify RUN_ID` and use the SDK's resume API to review uncertain steps.
Ctrl+C exits with code 130; an interrupted external action may need review even
when the local event chain verifies.

## Shareable diagnostics

Create a redacted report with `brapai doctor --report diagnostics.json`. It
contains runtime and check information, not event data. Configuration values
are summarized rather than copied, and absolute paths in check messages are
replaced with placeholders. Review the report before attaching it to a support
request.
