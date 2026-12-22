"""JSONL and self-contained HTML audit report exports."""

import html
import json
from datetime import datetime
from pathlib import Path

from brapai import DISPLAY_NAME, __version__
from brapai.branding import logo_uri
from brapai.events import Event, EventLog
from brapai.store import SCHEMA_VERSION, DatabasePath, Store


def export_jsonl(run_id: str, database: DatabasePath, destination: str | Path) -> None:
    """Write one canonical JSON object per event."""
    events = EventLog(database).iter_events(run_id)
    with open(destination, "w", encoding="utf-8", newline="\n") as handle:
        for event in events:
            handle.write(
                json.dumps(
                    {
                        "event_id": event.event_id,
                        "run_id": event.run_id,
                        "seq": event.seq,
                        "ts": event.ts,
                        "type": event.type,
                        "step_id": event.step_id,
                        "payload": event.payload,
                        "hash": event.hash,
                    },
                    sort_keys=True,
                    ensure_ascii=False,
                )
                + "\n"
            )


def _escape(value: object) -> str:
    """HTML-escape any dynamic report content."""
    return html.escape(str(value), quote=True)


def _payload(event: Event) -> dict[str, object]:
    """Return a payload dictionary, preserving non-dictionary payloads."""
    if isinstance(event.payload, dict):
        return event.payload
    return {"value": event.payload}


def _source(payload: dict[str, object]) -> str | None:
    """Read both current and legacy taint source payload fields."""
    source = payload.get("source", payload.get("taint_source"))
    return None if source is None else str(source)


def _event_summary(event: Event, step_name: str | None) -> str:
    """Build a concise human-readable description of an event payload."""
    payload = _payload(event)
    if event.type == "step.added":
        return f"Added step {step_name or payload.get('name', 'unnamed')}"
    if event.type == "step.intent":
        return f"Started attempt {payload.get('attempt', '?')}"
    if event.type == "step.result":
        return "Step completed"
    if event.type == "step.failed":
        return "Step failed"
    if event.type == "step.uncertain":
        return "Step outcome unknown after interruption"
    if event.type == "run.resumed":
        uncertain = payload.get("uncertain_steps")
        decisions: list[str] = []
        if isinstance(uncertain, list):
            for item in uncertain:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name", item.get("step_id", "unnamed step")))
                if item.get("disposition") == "auto-retried":
                    key = item.get("idempotency_key")
                    key_label = f"key {key}" if key else "key unavailable"
                    decisions.append(f"{name} retried automatically (idempotent, {key_label})")
                else:
                    decisions.append(f"{name} sent to review (not safe to retry)")
        resume_label = (
            f"Resume {payload.get('resume_count', '?')}; last completed seq "
            f"{payload.get('last_completed_seq', 0)}"
        )
        if decisions:
            return f"{resume_label}: {'; '.join(decisions)}"
        return f"{resume_label}; no uncertain steps"
    if event.type == "guard.blocked":
        source = _source(payload)
        suffix = "" if source is None else f"; source {source}"
        rule_ids = payload.get("rule_ids")
        rules = ", ".join(str(item) for item in rule_ids) if isinstance(rule_ids, list) else ""
        return f"Blocked {payload.get('tool', 'action')}; rules {rules}{suffix}"
    if event.type == "guard.held":
        source = _source(payload)
        suffix = "" if source is None else f"; source {source}"
        rule_ids = payload.get("rule_ids")
        rules = ", ".join(str(item) for item in rule_ids) if isinstance(rule_ids, list) else ""
        return f"Held {payload.get('tool', 'action')}; rules {rules}{suffix}"
    if event.type == "run.started":
        return f"Started run: {payload.get('goal', '')}"
    if event.type.startswith("approval."):
        return f"Approval {event.type.removeprefix('approval.')}"
    visible = ", ".join(f"{key}: {str(value)[:80]}" for key, value in list(payload.items())[:3])
    return visible[:180] or event.type


def _event_class(event_type: str) -> str:
    """Map known lifecycle events to static visual emphasis classes."""
    if event_type in ("step.uncertain", "run.crash_detected"):
        return "crash"
    if event_type == "run.resumed":
        return "resume"
    if event_type == "guard.blocked":
        return "blocked"
    if event_type == "guard.held":
        return "held"
    return ""


def _attempt(event: Event) -> int | None:
    """Return an event's step attempt number when present."""
    value = _payload(event).get("attempt")
    return value if isinstance(value, int) else None


def _is_normal_pair(events: list[Event], index: int) -> bool:
    """Whether two adjacent events are a successful first-attempt step."""
    if index + 1 >= len(events):
        return False
    intent, result = events[index : index + 2]
    return (
        intent.type == "step.intent"
        and result.type == "step.result"
        and intent.step_id is not None
        and intent.step_id == result.step_id
        and _attempt(intent) == 1
        and _attempt(result) == 1
    )


def _compact_blocks(events: list[Event]) -> list[tuple[str, list[Event]]]:
    """Group contiguous added steps and first-attempt intent/result pairs."""
    blocks: list[tuple[str, list[Event]]] = []
    index = 0
    while index < len(events):
        event = events[index]
        if event.type == "step.added":
            end = index + 1
            while end < len(events) and events[end].type == "step.added":
                end += 1
            if end - index > 1:
                blocks.append(("added", events[index:end]))
                index = end
                continue
        if _is_normal_pair(events, index):
            end = index
            while _is_normal_pair(events, end):
                end += 2
            blocks.append(("completed", events[index:end]))
            index = end
            continue
        blocks.append(("event", [event]))
        index += 1
    return blocks


def _step_name(event: Event, step_names: dict[str, str]) -> str:
    """Return a readable step name for an event."""
    return "—" if event.step_id is None else step_names.get(event.step_id, event.step_id)


def _table_header() -> str:
    """Render the common report table header."""
    return (
        "<thead><tr><th>Seq</th><th>UTC time</th><th>Event type</th>"
        "<th>Step name</th><th>Summary and payload</th></tr></thead>"
    )


def _render_event_row(
    event: Event,
    step_names: dict[str, str],
    details_open: bool,
) -> str:
    """Render one complete event row with its escaped payload disclosure."""
    payload_json = json.dumps(event.payload, sort_keys=True, ensure_ascii=False, indent=2)
    step_name = _step_name(event, step_names)
    summary = _event_summary(event, None if step_name == "—" else step_name)
    event_class = _event_class(event.type)
    class_attr = "" if not event_class else f' class="{event_class}"'
    open_attr = " open" if details_open else ""
    details = (
        f'<details class="payload-details"{open_attr}><summary>Full payload</summary>'
        f"<pre>{_escape(payload_json)}</pre></details>"
    )
    return (
        f"<tr{class_attr}><td>{event.seq}</td><td>{_escape(event.ts)}</td>"
        f"<td>{_escape(event.type)}</td><td>{_escape(step_name)}</td>"
        f"<td>{_escape(summary)}{details}</td></tr>"
    )


def _duration_seconds(start: str, end: str) -> float:
    """Calculate elapsed seconds between two UTC ISO-8601 event timestamps."""
    start_time = datetime.fromisoformat(start.replace("Z", "+00:00"))
    end_time = datetime.fromisoformat(end.replace("Z", "+00:00"))
    return max(0.0, (end_time - start_time).total_seconds())


def _render_completed_group(
    events: list[Event],
    step_names: dict[str, str],
    details_open: bool,
) -> str:
    """Render a compact row and per-step disclosures for completed step pairs."""
    pairs = list(zip(events[::2], events[1::2], strict=True))
    names = [_step_name(intent, step_names) for intent, _ in pairs]
    count = len(pairs)
    start_name, end_name = names[0], names[-1]
    step_label = start_name if count == 1 else f"{start_name} to {end_name}"
    noun = "step" if count == 1 else "steps"
    summary = (
        f"Step {start_name} completed ({count} {noun}, "
        f"{_duration_seconds(events[0].ts, events[-1].ts):.1f} s)"
        if count == 1
        else f"Steps {start_name} to {end_name} completed ({count} steps, "
        f"{_duration_seconds(events[0].ts, events[-1].ts):.1f} s)"
    )
    detail_rows: list[str] = []
    for intent, result in pairs:
        step_name = _step_name(intent, step_names)
        intent_payload = json.dumps(intent.payload, sort_keys=True, ensure_ascii=False, indent=2)
        result_payload = json.dumps(result.payload, sort_keys=True, ensure_ascii=False, indent=2)
        detail_rows.append(
            "<tr>"
            f"<td>{intent.seq}–{result.seq}</td>"
            f"<td>{_escape(intent.ts)} – {_escape(result.ts)}</td>"
            f"<td>{_escape(step_name)}</td>"
            "<td>Attempt 1 completed</td>"
            '<td><details class="payload-details"'
            f"{' open' if details_open else ''}><summary>Event payloads</summary>"
            f"<pre>Intent: {_escape(intent_payload)}</pre>"
            f"<pre>Result: {_escape(result_payload)}</pre></details></td>"
            "</tr>"
        )
    details = (
        f'<details class="compact-details"{" open" if details_open else ""}>'
        f"<summary>Expand {count} completed {noun}</summary>"
        '<table class="detail-table"><thead><tr><th>Seq</th><th>UTC time</th>'
        "<th>Step name</th><th>Outcome</th><th>Payloads</th></tr></thead>"
        f"<tbody>{''.join(detail_rows)}</tbody></table></details>"
    )
    return (
        '<tr class="completed-group" data-group-kind="completed" '
        f'data-event-count="{len(events)}" data-step-count="{count}">'
        f"<td>{events[0].seq}–{events[-1].seq}</td>"
        f"<td>{_escape(events[0].ts)} – {_escape(events[-1].ts)}</td>"
        "<td>steps.completed</td>"
        f"<td>{_escape(step_label)}</td><td>{_escape(summary)}{details}</td></tr>"
    )


def _render_added_group(
    events: list[Event],
    step_names: dict[str, str],
    details_open: bool,
) -> str:
    """Render contiguous step additions as one row with an expandable name list."""
    names = [_step_name(event, step_names) for event in events]
    details = (
        f'<details class="compact-details"{" open" if details_open else ""}>'
        f"<summary>Expand {len(events)} added steps</summary><ol>"
        + "".join(f"<li>{_escape(name)}</li>" for name in names)
        + "</ol></details>"
    )
    return (
        '<tr class="added-group" data-group-kind="added" '
        f'data-event-count="{len(events)}">'
        f"<td>{events[0].seq}–{events[-1].seq}</td>"
        f"<td>{_escape(events[0].ts)} – {_escape(events[-1].ts)}</td>"
        "<td>step.added</td>"
        f"<td>{len(events)} steps</td>"
        f"<td>{len(events)} steps added{details}</td></tr>"
    )


def _render_compact_timeline(
    events: list[Event],
    step_names: dict[str, str],
    details_open: bool,
) -> str:
    """Render compact rows while preserving every event in group disclosures."""
    rendered: list[str] = []
    for kind, group in _compact_blocks(events):
        if kind == "completed":
            rendered.append(_render_completed_group(group, step_names, details_open))
        elif kind == "added":
            rendered.append(_render_added_group(group, step_names, details_open))
        else:
            rendered.append(_render_event_row(group[0], step_names, details_open))
    return "".join(rendered)


def _resume_story(event: Event) -> str:
    """Summarize retry and review dispositions for the story strip."""
    uncertain = _payload(event).get("uncertain_steps")
    if not isinstance(uncertain, list) or not uncertain:
        return "Resumed"
    auto_retried = 0
    sent_to_review = 0
    for item in uncertain:
        if not isinstance(item, dict):
            continue
        if item.get("disposition") == "auto-retried":
            auto_retried += 1
        else:
            sent_to_review += 1
    if auto_retried and sent_to_review:
        return f"Resumed ({auto_retried} auto-retried, {sent_to_review} sent to review)"
    if auto_retried:
        return "Resumed (auto-retried)"
    if sent_to_review:
        return "Resumed (sent to review)"
    return "Resumed"


def _story_strip(
    events: list[Event],
    step_names: dict[str, str],
    status: str,
    steps_done: int,
    step_total: int,
    held_count: int,
    blocked_count: int,
) -> str:
    """Build a short story strip from ordered run events."""
    uncertain_events = [event for event in events if event.type == "step.uncertain"]
    first_uncertain = uncertain_events[0] if uncertain_events else None
    if first_uncertain is None:
        work_count = sum(event.type == "step.result" for event in events)
    else:
        crash_index = events.index(first_uncertain)
        work_count = sum(event.type == "step.result" for event in events[:crash_index])
    parts: list[str] = []
    parts.append(f"Work ({work_count} steps)")
    if first_uncertain is not None:
        name = _step_name(first_uncertain, step_names)
        parts.append(f"Crash at {name}")
    resume_events = [event for event in events if event.type == "run.resumed"]
    parts.extend(_resume_story(event) for event in resume_events)
    parts.append(
        f"Finished ({steps_done}/{step_total})" if status == "succeeded" else f"Ended ({status})"
    )
    action_count = held_count + blocked_count
    if action_count:
        if held_count and blocked_count:
            parts.append(f"{action_count} actions held/blocked")
        elif held_count:
            parts.append(f"{held_count} {'action' if held_count == 1 else 'actions'} held")
        else:
            parts.append(f"{blocked_count} {'action' if blocked_count == 1 else 'actions'} blocked")
    return "".join(
        f"<span>{_escape(part)}{' &gt;' if index < len(parts) - 1 else ''}</span>"
        for index, part in enumerate(parts)
    )


def export_html(
    run_id: str,
    database: DatabasePath,
    destination: str | Path,
    full: bool = False,
) -> None:
    """Write a compact HTML report and a disclosure for the full event log."""
    store = Store(database)
    connection = store.connect()
    try:
        run = connection.execute(
            "SELECT run_id, goal, status FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if run is None:
            raise ValueError(f"Unknown run {run_id!r}")
        steps = connection.execute(
            "SELECT step_id, name, status FROM steps WHERE run_id = ? ORDER BY rowid",
            (run_id,),
        ).fetchall()
        approval_rows = connection.execute(
            "SELECT approval_id, status, reason FROM approvals WHERE run_id = ?",
            (run_id,),
        ).fetchall()
        approvals_pending = sum(1 for row in approval_rows if row["status"] == "pending")
    finally:
        store.release(connection)

    events = list(EventLog(database).iter_events(run_id))
    verification = EventLog(database).verify_chain(run_id)
    step_names = {str(row["step_id"]): str(row["name"]) for row in steps}
    steps_done = sum(1 for row in steps if row["status"] == "done")
    crash_count = 0
    resume_count = 0
    for event in events:
        if event.type == "run.resumed":
            payload = _payload(event)
            resume_value = payload.get("resume_count", 0)
            crash_value = payload.get("crash_count", 0)
            if isinstance(resume_value, int):
                resume_count = max(resume_count, resume_value)
            if isinstance(crash_value, int):
                crash_count = max(crash_count, crash_value)
    held_count = sum(1 for event in events if event.type == "guard.held")
    blocked_count = sum(1 for event in events if event.type == "guard.blocked")
    chain_status = (
        "verified" if verification.ok else f"failed at sequence {verification.first_bad_seq}"
    )
    tamper_note = (
        "tamper check: hash chain verified at export time"
        if verification.ok
        else f"tamper check: FAILED at seq {verification.first_bad_seq}"
    )
    status_text = str(run["status"])
    status_class = {
        "succeeded": "success",
        "failed": "danger",
        "cancelled": "muted",
        "running": "active",
        "pending": "muted",
    }.get(status_text, "muted")
    action_count = held_count + blocked_count
    if action_count:
        status_text += (
            f", {action_count} {'action' if action_count == 1 else 'actions'} held/blocked"
        )
    summary_items = (
        ("Goal", str(run["goal"])),
        ("Status", str(run["status"])),
        ("Steps done", f"{steps_done} of {len(steps)}"),
        ("Crash count", str(crash_count)),
        ("Resume count", str(resume_count)),
        ("Held", str(held_count)),
        ("Blocked", str(blocked_count)),
        ("Approvals pending", str(approvals_pending)),
        ("Hash-chain status", chain_status),
    )
    summary_html = "".join(
        f"<div><dt>{_escape(label)}</dt><dd>{_escape(value)}</dd></div>"
        for label, value in summary_items
    )
    compact_rows = _render_compact_timeline(events, step_names, full)
    full_rows = "".join(_render_event_row(event, step_names, full) for event in events)
    story_html = _story_strip(
        events,
        step_names,
        str(run["status"]),
        steps_done,
        len(steps),
        held_count,
        blocked_count,
    )
    full_open = " open" if full else ""
    document = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="icon" href="{logo_uri()}">
<title>{_escape(DISPLAY_NAME)} audit report — {_escape(run_id)}</title>
<style>
:root {{
  color-scheme: light;
  --page: #f7f7f8;
  --surface: #ffffff;
  --surface-subtle: #f1f1f3;
  --text: #202123;
  --muted: #73737d;
  --line: #e4e4e7;
  --accent: #0d8a6a;
  --accent-soft: #e9f5f0;
  --danger: #b42318;
  --danger-soft: #fef0ef;
  --warning: #9a6700;
  --warning-soft: #fff6df;
  --blue: #175cd3;
  --blue-soft: #eff6ff;
  --shadow: 0 1px 2px rgb(16 24 40 / 4%), 0 8px 24px rgb(16 24 40 / 3%);
}}
@media (prefers-color-scheme: dark) {{
  :root {{
    color-scheme: dark;
    --page: #171717;
    --surface: #212121;
    --surface-subtle: #2b2b2b;
    --text: #ececec;
    --muted: #a1a1aa;
    --line: #383838;
    --accent: #55c5a1;
    --accent-soft: #18352d;
    --danger: #ff8a80;
    --danger-soft: #3a2422;
    --warning: #f2c66d;
    --warning-soft: #382f1c;
    --blue: #8ab4f8;
    --blue-soft: #202d3f;
    --shadow: 0 1px 2px rgb(0 0 0 / 18%), 0 8px 24px rgb(0 0 0 / 12%);
  }}
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  background: var(--page);
  color: var(--text);
  font: 15px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", "Inter", sans-serif;
  -webkit-font-smoothing: antialiased;
}}
.page-shell {{
  width: 100%;
  max-width: 1120px;
  min-width: 0;
  margin: 0 auto;
  padding: 48px 32px 32px;
}}
.report-header {{
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 24px;
  margin-bottom: 28px;
}}
.brand {{
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 22px;
  color: var(--muted);
  font-size: .78rem;
  font-weight: 650;
  letter-spacing: .04em;
}}
.brand-mark {{ width: 32px; height: 32px; border-radius: 7px; }}
.eyebrow {{
  margin: 0 0 5px;
  color: var(--muted);
  font-size: .75rem;
  overflow-wrap: anywhere;
  font-weight: 650;
  letter-spacing: .08em;
  text-transform: uppercase;
}}
h1 {{
  margin: 0;
  font-size: clamp(1.7rem, 3vw, 2.15rem);
  letter-spacing: -.045em;
  line-height: 1.2;
}}
h2 {{ margin: 0; font-size: 1rem; font-weight: 650; letter-spacing: -.015em; }}
.report-subtitle {{ margin: 9px 0 0; color: var(--muted); font-size: .9rem; }}
.run-id {{
  display: inline-block;
  max-width: 100%;
  margin-top: 6px;
  color: var(--muted);
  font: .78rem/1.5 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  overflow-wrap: anywhere;
}}
.status-badge {{
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex: none;
  margin-top: 40px;
  padding: 6px 11px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--surface);
  font-size: .78rem;
  font-weight: 650;
  text-transform: capitalize;
}}
.status-badge::before {{
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--muted);
  content: "";
}}
.status-success {{ color: var(--accent); }}
.status-success::before {{ background: var(--accent); }}
.status-danger {{ color: var(--danger); }}
.status-danger::before {{ background: var(--danger); }}
.status-active {{ color: var(--blue); }}
.status-active::before {{ background: var(--blue); }}
.summary {{
  border: 1px solid var(--line);
  border-radius: 16px;
  background: var(--surface);
  box-shadow: var(--shadow);
  padding: 22px 24px 24px;
}}
.section-heading {{
  display: flex;
  flex-wrap: wrap;
  min-width: 0;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 18px;
}}
.section-note {{ min-width: 0; color: var(--muted); font-size: .8rem; overflow-wrap: anywhere; }}
.summary dl {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(145px, 1fr));
  gap: 10px;
  margin: 0;
}}
.summary dl div {{
  min-width: 0;
  min-height: 74px;
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: 11px;
  background: var(--page);
}}
.summary dl div:first-child {{ grid-column: 1 / -1; }}
dt {{ color: var(--muted); font-size: .72rem; font-weight: 600; letter-spacing: .045em; }}
dd {{ margin: 5px 0 0; font-size: .92rem; font-weight: 600; overflow-wrap: anywhere; }}
.story-strip, .final-status {{
  border: 1px solid var(--line);
  border-radius: 12px;
  margin: 14px 0;
  padding: 12px 16px;
  background: var(--surface);
}}
.story-strip {{
  display: flex;
  flex-wrap: wrap;
  column-gap: .35rem;
  min-width: 0;
  color: var(--muted);
  font-size: .85rem;
  overflow-wrap: anywhere;
}}
.story-strip span {{ min-width: 0; overflow-wrap: anywhere; }}
.final-status {{
  border-color: color-mix(in srgb, var(--accent) 25%, var(--line));
  font-weight: 650;
  overflow-wrap: anywhere;
}}
.timeline-section {{ min-width: 0; margin-top: 34px; }}
.timeline-section .section-heading {{ margin-bottom: 12px; }}
.table-wrap {{
  min-width: 0;
  max-width: 100%;
  overflow-x: auto;
  overscroll-behavior-x: contain;
  border: 1px solid var(--line);
  border-radius: 14px;
  background: var(--surface);
  box-shadow: var(--shadow);
}}
table {{ width: 100%; border-collapse: collapse; margin: 0; }}
th, td {{
  border-bottom: 1px solid var(--line);
  padding: 12px 14px;
  text-align: left;
  vertical-align: top;
}}
th {{
  position: sticky;
  top: 0;
  z-index: 1;
  background: var(--surface-subtle);
  color: var(--muted);
  font-size: .7rem;
  font-weight: 650;
  letter-spacing: .05em;
  text-transform: uppercase;
}}
td {{ font-size: .95rem; }}
tbody tr:last-child td {{ border-bottom: 0; }}
tbody tr:hover {{ background: var(--page); }}
td:first-child, td:nth-child(2) {{
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}}
td:nth-child(3) {{
  color: var(--accent);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: inherit;
}}
tr.crash {{ background: var(--warning-soft); }}
tr.resume {{ background: var(--blue-soft); }}
tr.blocked {{ background: var(--danger-soft); }}
tr.held {{ background: var(--warning-soft); }}
details {{ margin-top: .35rem; }}
summary {{ color: var(--accent); cursor: pointer; font-weight: 600; }}
pre {{
  overflow-wrap: anywhere;
  white-space: pre-wrap;
  border: 1px solid var(--line);
  border-radius: 9px;
  background: var(--surface-subtle);
  padding: 12px;
  font: .78rem/1.55 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}}
ol {{ padding-left: 1.5rem; }}
li {{ margin: .5rem 0; }}
li pre {{ background: var(--surface-subtle); }}
footer {{
  min-width: 0;
  border-top: 1px solid var(--line);
  margin-top: 28px;
  padding-top: 16px;
  color: var(--muted);
  font-size: .75rem;
}}
.detail-table {{ font-size: .9em; margin: .5rem 0; }}
.detail-table th, .detail-table td {{ padding: .35rem; }}
@media (max-width: 680px) {{
  .page-shell {{ padding: 28px 16px 24px; }}
  .report-header {{ flex-direction: column; align-items: flex-start; gap: 12px; }}
  .report-header > div {{ min-width: 0; }}
  .status-badge {{ margin-top: 0; }}
  .summary {{ padding: 17px; }}
  .summary dl {{ grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }}
  .summary dl div {{ min-height: 68px; padding: 10px; }}
  th, td {{ padding: 10px; }}
  #compact-timeline th:nth-child(2), #compact-timeline td:nth-child(2) {{ display: none; }}
}}
@media print {{
  @page {{ margin: .45in; }}
  body {{ background: #fff; color: #111; font-size: 8pt; }}
  .page-shell {{ max-width: none; margin: 0; padding: 0; }}
  .report-header {{ margin-bottom: .4rem; }}
  .brand, .status-badge {{ display: none; }}
  h1 {{ font-size: 15pt; margin: 0 0 .4rem; }}
  h2 {{ font-size: 11pt; margin: .5rem 0 .25rem; }}
  .summary, .table-wrap {{ box-shadow: none; }}
  .summary {{ padding: .4rem .6rem; }}
  .summary dl {{ grid-template-columns: repeat(3, 1fr); gap: .25rem .5rem; }}
  .summary dl div {{ min-height: 0; padding: .3rem; }}
  .summary dl div:first-child {{ grid-column: auto; }}
  table {{ font-size: 7pt; margin: .35rem 0; }}
  th, td {{ padding: .2rem; }}
  .story-strip, .final-status {{ margin: .25rem 0; padding: .3rem .5rem; }}
  #full-event-log {{ display: none !important; }}
  details:not(#full-event-log), details:not(#full-event-log) > *:not(summary) {{
    display: block !important;
  }}
  details:not(#full-event-log) > summary {{ display: none; }}
  #compact-timeline details.payload-details {{ display: none !important; }}
  #compact-timeline .added-group .compact-details ol {{
    display: grid !important;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: .1rem .5rem;
  }}
  tr, .summary, .story-strip, .final-status, footer {{
    break-inside: avoid;
    page-break-inside: avoid;
  }}
  footer {{ margin-top: .5rem; padding-top: .35rem; }}
}}
</style></head><body>
<main class="page-shell">
<header class="report-header">
<div>
<div class="brand"><img class="brand-mark" src="{logo_uri()}" alt="">{_escape(DISPLAY_NAME)}
<span aria-hidden="true">/</span> RUN REPORT</div>
<p class="eyebrow">Execution overview</p><h1>Audit report</h1>
<p class="report-subtitle">{_escape(run["goal"])}</p>
<code class="run-id">{_escape(run_id)}</code></div>
<span class="status-badge status-{status_class}">{_escape(status_text)}</span>
</header>
<section class="summary" id="summary" aria-label="Run summary">
<div class="section-heading"><h2>Run summary</h2>
<span class="section-note">Durability and safety at a glance</span></div>
<dl>{summary_html}</dl></section>
<p class="story-strip" aria-label="Run story">{story_html}</p>
<p class="final-status" aria-label="Final run status">{_escape(status_text)}</p>
<section class="timeline-section" aria-label="Compact event timeline">
<div class="section-heading"><h2>Event timeline</h2>
<span class="section-note">{len(events)} events · newest at the bottom</span>
</div>
<div class="table-wrap"><table id="compact-timeline">{_table_header()}
<tbody>{compact_rows}</tbody></table></div>
</section>
<details id="full-event-log"{full_open}>
<summary>Full event log ({len(events)} events)</summary>
<div class="table-wrap"><table id="full-timeline">{_table_header()}
<tbody>{full_rows}</tbody></table></div></details>
<footer>{_escape(DISPLAY_NAME)} {_escape(__version__)} · schema {_escape(SCHEMA_VERSION)} ·
{_escape(tamper_note)}</footer>
</main>
</body></html>
"""
    destination_path = Path(destination)
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    destination_path.write_text(document, encoding="utf-8")
