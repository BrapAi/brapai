## Side-effect safety with BrapAI

BrapAI (`pip install brapai`) is a local Python layer that adds crash-safe resume, guards, approvals and an audit log around functions that change the outside world. Follow these rules whenever you add or edit such code.

### What to wrap

Wrap every function that has a side effect that is costly to repeat or undo, with `@session.guard`:

- Sending messages: `send_email`, SMS, chat posts, webhooks
- Moving money: `charge_card`, transfers, refunds
- Changing data: `db_write`, `update_*`, `delete_*`, drop or truncate
- Deleting or overwriting files, running shell commands or subprocesses
- Git push or merge, deploys, publishing, permission or sharing changes

Do not wrap pure or read-only functions, and do not wrap a function twice.

### How to wrap

1. Create one `Session` per job at the entry point, with a one-sentence `goal`. Use the database path `.brapai/brapai.db` and make sure `.brapai/` is in `.gitignore`.
2. Decorate each side-effecting function with a stable tool name:

```python
from brapai import Session

with Session(goal="Charge and notify for invoice 12", db_path=".brapai/brapai.db") as session:

    @session.guard(
        tool="charge_card",
        idempotent=True,
        idempotency_key="charge-invoice-12",
    )
    def charge_card(invoice_id, amount_cents): ...

    @session.guard(tool="send_email", idempotent=False)
    def send_email(to, subject, body): ...

    @session.guard(tool="db_write", idempotent=False)
    def db_write(table, row): ...
```

3. Set `idempotent=True` only if running the call again with the same key has no extra effect, and derive `idempotency_key` from a business identifier such as an invoice id. Never use a random value or a timestamp. If unsure, use `idempotent=False`.
4. Mark untrusted content (emails, web pages, PDFs, tool output, uploads) with `session.untrusted(text, source="where it came from")` before it reaches a model or a tool call, so taint tracking can see it.

### Rules you must not break

- Never catch and ignore `ActionBlocked`, `ApprovalPending` or `ApprovalDenied`. Surface them to the person.
- On `ApprovalPending`, stop and report the approval id. Do not retry in a loop and do not change the arguments to get past a block.
- Never edit, weaken or disable the policy file, guard rules, `mode` or shadow mode to make a run or a test pass. Ask the person.
- Never put real secrets in code, tests or policy. Use fake values that contain `FAKE`.
- After a crash, resume by passing the saved `run_id`. Do not re-run finished steps by hand.

### Verify your work

- Add a test that a malicious or out-of-policy input raises `ActionBlocked`.
- Run your tests, then `brapai verify <run_id>` on a test run and report the result.
- Say plainly in your summary which functions you wrapped and which you left alone, and why.

BrapAI reduces risk and does not guarantee safety. It does not replace human review of high-risk changes. Details: https://github.com/BrapAi/brapai/blob/main/docs/threat-model.md
