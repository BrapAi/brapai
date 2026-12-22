"""Review lifecycles across gateway reconnects, timeouts and SDK retries."""

import asyncio
import json
from datetime import timedelta

import pytest

import brapai.approvals as approvals
from brapai.cli import main
from brapai.guard.policy import Policy, PolicyError, load_policy
from brapai.guard.types import ActionContext, Decision
from brapai.runtime import Reply, Runtime
from brapai.sdk import ActionBlocked, Session


@pytest.mark.parametrize(
    "raw",
    [
        '{"blocked_tool":["read_file"]}',
        '{"version":2}',
        '{"version":true}',
        '{"max_steps_per_run":true}',
        '{"approval_ttl_seconds":0}',
        '{"budget_limit":NaN}',
        '{"budget_limit":-1}',
        '{"capability_map":{"invoice":"read_file"}}',
        '{"blocked_tools":["write_file"],"blocked_tools":[]}',
    ],
)
def test_invalid_policy_cannot_silently_use_defaults(tmp_path, raw):
    path = tmp_path / "rules.json"
    path.write_text(raw)
    with pytest.raises(PolicyError):
        load_policy(path)


def test_invoice_path_is_not_an_amount(tmp_path):
    session = Session("invoice", tmp_path / "numbers.db")
    data = {"path": "invoice-101"}
    assert session.evaluate_action(ActionContext("invoice", "read_file", data)).action == "allow"
    priced = ActionContext("invoice", "read_file", dict(data, amount=101))
    assert "R004" in session.evaluate_action(priced).rule_ids


def test_denied_expired_changed_and_reconnected(tmp_path, monkeypatch):
    db = tmp_path / "review.sqlite"

    def connect():
        return Runtime("invoice", db, Policy(approval_ttl_seconds=60), {"write_file": "key"})

    cases = []

    async def write(args):
        cases.append(args)
        return Reply("ok")

    async def scenario():
        first = connect()
        manager = first.session.approvals
        args = {"path": "draft", "key": "operation"}

        async def call(runtime=first, **changes):
            return await runtime.execute("write_file", dict(args, **changes), write)

        held = await call()
        assert (await call()).reference == held.reference
        manager.deny(held.reference)
        assert (await call()).code == "BLOCK"
        assert (await call()).code == "BLOCK"
        second = connect()
        old = await call(second)
        assert old.reference != held.reference
        manager.approve(old.reference)
        third = connect()
        fresh = await call(third)
        assert fresh.code == "HOLD" and fresh.reference != old.reference
        changed = await call(second, path="DRAFT")
        assert changed.code == "HOLD" and changed.reference != old.reference
        future = approvals._now() + timedelta(minutes=2)
        monkeypatch.setattr(approvals, "_now", lambda: future)
        with pytest.raises(approvals.ApprovalDenied):
            manager.approve(fresh.reference)
        assert (await call(third)).code == "BLOCK"
        assert (await call(second)).code == "BLOCK"
        assert (await call(second, path="DRAFT")).code == "BLOCK"
        states = {r.approval_id: r.status for r in manager.list()}
        assert states[old.reference] == states[fresh.reference] == "expired"
        assert not cases
        renewed = await call(third)
        assert renewed.code == "HOLD" and renewed.reference != fresh.reference
        manager.approve(renewed.reference)
        assert (await call(third)).value == "ok"
        assert (await call(second)).code == "DUPLICATE"
        assert cases == [args]

    asyncio.run(scenario())


def test_sdk_reuses_held_keyed_step(tmp_path, monkeypatch):
    session = Session("invoice", tmp_path / "sdk.db")
    monkeypatch.setattr(session.engine, "evaluate", lambda _: Decision("hold", 1, ["review"]))
    action = session.guard("read_file", idempotency_key="draft-1")(lambda path: path)
    with pytest.raises(approvals.ApprovalPending) as held:
        action("draft")
    session.approvals.approve(held.value.approval_id)
    assert action("draft") == "draft"
    assert session.approvals.list()[0].status == "consumed"


def test_sdk_respects_blocked_tools(tmp_path):
    session = Session("invoice", tmp_path / "blocked.db", Policy(blocked_tools=["read_file"]))
    with pytest.raises(ActionBlocked):
        session.guard("read_file")(lambda: pytest.fail("unexpected dispatch"))()


def test_review_preserves_types_and_case():
    keys = {
        approvals.canonical_action_hash("write_file", {"path": value})
        for value in [1, "1", "A", "a", "a" * 300000 + "b", "a" * 300000 + "c"]
    }
    assert len(keys) == 6


def test_show_review_does_not_decide(tmp_path, capsys):
    db = tmp_path / "review.db"
    session = Session("invoice", db)
    record = session.approvals.request(session.run_id, "write_file", {"path": "draft"})
    cmd = ["--db", str(db), "approvals", "show"]
    assert main([*cmd, record.approval_id]) == 0
    item = json.loads(capsys.readouterr().out)
    assert item["request"] == {"tool": "write_file", "arguments": {"path": "draft"}}
    assert item["status"] == "pending"
    assert main([*cmd, "missing"]) == 1
