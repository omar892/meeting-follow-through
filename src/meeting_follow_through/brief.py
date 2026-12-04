"""Daily brief. An item appears once; after that it is suppressed unless it changes. Exceptions:
due today or tomorrow repeats every run; overdue shows once per due date; closures show once."""
from __future__ import annotations

import datetime as dt

from .adapters.base import CLOSED
from .util import short_hash


def _fp(r: dict) -> str:
    return short_hash(r.get("title") or "", r.get("owner") or "", r.get("due") or "", r.get("status") or "")


def _row(r: dict, today: dt.date) -> str:
    who = r.get("owner") or "No owner"
    if r.get("due"):
        d = dt.date.fromisoformat(r["due"][:10])
        rel = {0: "today", 1: "tomorrow"}.get((d - today).days)
        due = f"due {rel + ' ' if rel else ''}{d.strftime('%a %b')} {d.day}"
    else:
        due = "no date"
    return f"- **{who}** {r.get('title')} ({r.get('item_id')}, {due})"


def render_brief(state, board: list[dict], today: dt.date, max_per: int = 5, record: bool = True) -> str:
    mem = state.data["brief"]
    seen, overdue_shown, closed_shown = mem["seen"], mem["overdue_shown"], mem["closed_shown"]
    ours = [r for r in board if r.get("item_id")]
    open_ = [r for r in ours if r.get("status") not in CLOSED]
    soon = sorted([r for r in open_ if r.get("due") and 0 <= (dt.date.fromisoformat(r["due"][:10]) - today).days <= 1],
                  key=lambda r: r["due"])
    soon_ids = {r["item_id"] for r in soon}
    overdue = [r for r in open_ if r.get("due") and dt.date.fromisoformat(r["due"][:10]) < today
               and overdue_shown.get(r["item_id"]) != r["due"]]
    new = [r for r in open_ if r["item_id"] not in seen and r["item_id"] not in soon_ids
           and r not in overdue]
    changed = [r for r in open_ if r["item_id"] in seen and seen[r["item_id"]] != _fp(r)
               and r["item_id"] not in soon_ids and r not in overdue]
    closed = [r for r in ours if r.get("status") in CLOSED and r["item_id"] not in closed_shown]

    shown: list[tuple[str, dict]] = []
    sections = []

    def section(name, rows, kind):
        if not rows:
            return
        sections.append(f"**{name} ({len(rows)})**")
        for r in rows[:max_per]:
            sections.append(_row(r, today) if kind != "closed" else
                            f"- {r.get('item_id')} {r.get('title')} ({r.get('status')})")
            shown.append((kind, r))
        if len(rows) > max_per:
            sections.append(f"- {len(rows) - max_per} more, next brief")

    section("Due today or tomorrow", soon, "soon")
    section("Overdue", overdue, "overdue")
    section("New", new, "new")
    section("Changed", changed, "changed")
    section("Closed", closed, "closed")
    quiet = len([r for r in open_ if r["item_id"] in seen and r not in changed and r["item_id"] not in soon_ids
                 and r not in overdue])
    title = f"**Follow-through brief, {today.strftime('%a %b')} {today.day}**"
    if not sections:
        body = ["Nothing new."]
    else:
        body = sections
    if quiet:
        body.append(f"{quiet} open items unchanged, not repeated.")
    if record:
        for kind, r in shown:
            if kind == "closed":
                closed_shown[r["item_id"]] = r.get("status")
                continue
            seen[r["item_id"]] = _fp(r)
            if kind == "overdue":
                overdue_shown[r["item_id"]] = r["due"]
        mem["runs"] = (mem.get("runs", []) + [today.isoformat()])[-30:]
    return "\n".join([title] + body)
