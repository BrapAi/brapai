"""Versioned JSON command output contract tests."""

import json
from pathlib import Path

from brapai.approvals import ApprovalManager
from brapai.cli import main
from brapai.events import EventLog
from brapai.runs import RunManager


def _json_command(args: list[str], capsys) -> dict[str, object]:
    assert main(args) == 0
    return json.loads(capsys.readouterr().out)


def test_list_digest_verify_and_approval_json_schemas(tmp_path: Path, capsys) -> None:
    database = tmp_path / "json.sqlite"
    runs = RunManager(database)
    run_id = runs.start_run("JSON output test")
    approvals = ApprovalManager(database)
    approval = approvals.request(run_id, "send_email", {"to": "review@example.com"})

    listed = _json_command(["--db", str(database), "runs", "--json"], capsys)
    assert listed["schema_version"] == 1
    assert listed["runs"] == [{"run_id": run_id, "status": "running", "goal": "JSON output test"}]

    digest = _json_command(["--db", str(database), "digest", run_id, "--json"], capsys)
    assert digest["schema_version"] == 1
    assert digest["run_id"] == run_id
    assert isinstance(digest["digest"], str)

    verified = _json_command(["--db", str(database), "verify", run_id, "--json"], capsys)
    assert verified == {
        "schema_version": 1,
        "run_id": run_id,
        "ok": True,
        "first_bad_seq": None,
    }

    pending = _json_command(
        ["--db", str(database), "approvals", "list", "--run-id", run_id, "--json"],
        capsys,
    )
    assert pending["schema_version"] == 1
    assert pending["approvals"][0]["approval_id"] == approval.approval_id
    assert pending["approvals"][0]["status"] == "pending"

    assert EventLog(database).verify_chain(run_id).ok
