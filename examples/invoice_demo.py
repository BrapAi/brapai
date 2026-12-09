from brapai.sdk import Session

with Session("Reconcile vendor invoices", "brapai.sqlite") as session:

    @session.guard("read_file", idempotent=True, idempotency_key="invoice-001")
    def read_invoice(path: str) -> str:
        return f"Read {path}"

    print(read_invoice("invoice"))
