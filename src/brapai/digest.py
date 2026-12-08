"""Three-line, fixed-template run digests."""

from pathlib import Path

from brapai.events import EventLog
from brapai.store import Store


def create_digest(run_id: str, database: str | Path = "brapai.sqlite") -> str:
    """Create exactly three short lines summarizing progress and safety."""
    store = Store(database)
    connection = store.connect()
    try:
        run = connection.execute(
            "SELECT status, goal FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if run is None:
            return "Run not found.\nNo safety events recorded.\nCheck the run identifier."
        done = int(
            connection.execute(
                "SELECT COUNT(*) FROM steps WHERE run_id = ? AND status = 'done'",
                (run_id,),
            ).fetchone()[0]
        )
        uncertain = int(
            connection.execute(
                "SELECT COUNT(*) FROM steps WHERE run_id = ? AND status = 'uncertain'",
                (run_id,),
            ).fetchone()[0]
        )
        pending_approvals = int(
            connection.execute(
                "SELECT COUNT(*) FROM approvals WHERE run_id = ? AND status = 'pending'",
                (run_id,),
            ).fetchone()[0]
        )
    finally:
        store.release(connection)
    events = list(EventLog(database).iter_events(run_id))
    held = sum(1 for event in events if event.type == "guard.held")
    blocked = sum(1 for event in events if event.type == "guard.blocked")
    resumed_events = [event for event in events if event.type == "run.resumed"]
    resume_payload = resumed_events[-1].payload if resumed_events else {}
    resume_count = (
        int(resume_payload.get("resume_count", len(resumed_events)))
        if isinstance(resume_payload, dict)
        else len(resumed_events)
    )
    last_completed_seq = (
        int(resume_payload.get("last_completed_seq", 0)) if isinstance(resume_payload, dict) else 0
    )
    resume_review = (
        [
            item
            for item in resume_payload.get("uncertain_steps", [])
            if isinstance(item, dict) and item.get("disposition") == "sent_to_review"
        ]
        if isinstance(resume_payload, dict)
        else []
    )
    sources = sorted(
        str(item)
        for event in events
        for item in (
            (
                event.payload.get("source", event.payload.get("taint_source"))
                if isinstance(event.payload, dict)
                else None
            ),
        )
        if item
    )
    source_text = ", ".join(dict.fromkeys(sources)) if sources else "no taint sources"
    line1 = (
        f"Progress: {done} done, {uncertain} uncertain; status {run['status']}; "
        f"resumed {resume_count} time(s), last completed seq {last_completed_seq}."
    )
    line2 = f"Safety: {held} held, {blocked} blocked; taint sources: {source_text}."
    line3 = (
        "Review uncertain steps or approvals."
        if uncertain or resume_review or pending_approvals or held
        else "No action needed."
    )
    return "\n".join((line1, line2, line3))


def digest(run_id: str, database: str | Path = "brapai.sqlite") -> str:
    """Return a three-line fixed-template run digest."""
    return create_digest(run_id, database)
