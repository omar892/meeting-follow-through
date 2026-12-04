"""Follow-up message drafts. Written to a file for a person to review and send themselves. Never sent."""
from __future__ import annotations

import os

BANNER = "DRAFT - NOT SENT. A person reviews, edits and sends this from their own account."


def followup_draft(state, source_id: str, board: list[dict] | None = None) -> str:
    src = state.get_source(source_id)
    if not src:
        raise ValueError(f"unknown source {source_id}")
    cands = [c for c in state.data["candidates"].values() if c["source_id"] == source_id]
    filed = {k: j for k, j in state.data["journal"].items() if j.get("status") == "done"}
    current = {r.get("item_id"): r for r in (board or []) if r.get("item_id")}
    actions = []
    for c in cands:
        if c["kind"] == "action" and c["key"] in filed:
            r = current.get(filed[c["key"]].get("item_id"))   # use today's board values when we have them
            actions.append(dict(c, owner=r.get("owner"), due=r.get("due")) if r else c)
    decisions = [c for c in cands if c["kind"] == "decision"]
    questions = [c for c in cands if c["kind"] == "question"]
    out = [BANNER, "", f"Subject: Follow-up: {src['title']} ({src['date']})", "",
           "Thanks all. Here is what we agreed.", ""]
    if decisions:
        out.append("Decisions")
        out += [f"- {c['title']}" for c in decisions]
        out.append("")
    by_owner: dict[str, list] = {}
    for c in actions:
        by_owner.setdefault(c.get("owner") or "", []).append(c)
    if actions:
        out.append("Actions")
        for owner in sorted(o for o in by_owner if o):
            out.append(f"{owner}")
            out += [f"- {c['title']}" + (f", by {c['due']}" if c.get("due") else "") for c in by_owner[owner]]
        if by_owner.get(""):
            out.append("Needs an owner")
            out += [f"- {c['title']}" for c in by_owner[""]]
        out.append("")
    if questions:
        out.append("Open questions")
        out += [f"- {c['title']}" for c in questions]
        out.append("")
    if not (decisions or actions or questions):
        out.append("(No approved items from this source yet. Approve the review list first.)")
    return "\n".join(out).rstrip() + "\n"


def write_draft(state, source_id: str, board: list[dict] | None = None) -> str:
    text = followup_draft(state, source_id, board)
    d = os.path.join(state.dir, "drafts")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"{source_id}-followup.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path
