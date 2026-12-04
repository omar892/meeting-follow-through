"""Grounding checks. A model claim survives only if the source text supports it.

- every item cites existing, non-blank lines and quotes them verbatim (else dropped as possibly fabricated)
- the owner must be on the roster AND named as the doer in a cited line (else the owner is blanked)
- the due date is computed from verbatim deadline words in a cited line (else blanked)
- commitment-looking lines the model neither used nor dismissed are reported
"""
from __future__ import annotations

import re

from .dates import has_deadline_cue, resolve_due
from .sources import line_map
from .util import short_hash, squash

OBJECT_CUES = {"to", "with", "ask", "asks", "asked", "email", "emails", "send", "sends", "remind", "tell",
               "cc", "for", "from", "thank", "invite", "ping", "call", "text", "message", "check"}
FIRST_PERSON = re.compile(r"\b(i'll|i will|i can|i'm going to|i am going to|i'll take|let me|on it)\b", re.I)
COMMITMENT = re.compile(
    r"\b(will|i'll|we'll|to do|todo|action|next step|follow up|follow-up|owner|assigned|needs? to|"
    r"by (mon|tue|wed|thu|fri|sat|sun|end|tomorrow|\d)|due)\b", re.I)
COMPLETION_CUE = re.compile(
    r"\b(done|sent|finished|completed|complete|shipped|submitted|booked|signed|paid|delivered|uploaded|"
    r"posted|confirmed|published|filed|closed|merged)\b", re.I)


def _contains(hay: str, needle: str) -> bool:
    return squash(needle).casefold() in squash(hay).casefold()


def _named_as_doer(person, text: str) -> bool:
    for name in person.names():
        for m in re.finditer(rf"(?<![\w]){re.escape(name)}(?![\w])", text, re.I):
            before = text[:m.start()].rstrip()
            after = text[m.end():]
            prev = re.findall(r"[a-z']+$", before.lower())
            tagged = re.match(r"\s*[:)]", after) or before.endswith("(")
            if tagged or not prev or prev[0] not in OBJECT_CUES:
                return True
    return False


def validate_extraction(cfg, src: dict, data: dict, open_items: dict[str, dict]) -> dict:
    """Return {"accepted": [...], "rejected": [...], "completions": [...], "warnings": [...]}."""
    lines = line_map(src)
    acc, rej, comps, warns = [], [], [], []
    if data.get("source_id") != src["source_id"]:
        raise ValueError(f"extraction is for {data.get('source_id')!r}, not {src['source_id']!r}")
    cited_all: set[int] = set()

    for raw in data["items"]:
        title = squash(raw.get("title", ""))[:200]
        reasons, notes = [], []
        nums = sorted(set(raw["lines"]))
        bad = [n for n in nums if n not in lines or not lines[n]["text"].strip()]
        if not nums or bad:
            rej.append({"title": title, "reason": f"cites missing or blank lines {bad or nums}"})
            continue
        cited = " ".join(lines[n]["text"] for n in nums)
        missing = [q for q in raw["quotes"] if not q.strip() or not _contains(cited, q)]
        if not raw["quotes"] or missing:
            rej.append({"title": title, "reason": "quote not found in cited lines (possible fabrication): "
                                                  + "; ".join(repr(q[:80]) for q in missing)})
            continue
        if len(title) < 3:
            rej.append({"title": title, "reason": "empty title"})
            continue
        cited_all.update(nums)

        # owner
        owner = None
        raw_owner = (raw.get("owner") or "").strip() or None
        if raw_owner:
            canon = cfg.resolve_person(raw_owner)
            if not canon:
                reasons.append(f"owner {raw_owner!r} is not on the roster")
            else:
                person = cfg.person(canon)
                spoken = any(src["kind"] == "chat" and cfg.resolve_person(lines[n].get("author")) == canon
                             and FIRST_PERSON.search(lines[n]["text"]) for n in nums)
                if spoken or _named_as_doer(person, cited):
                    owner = canon
                else:
                    reasons.append(f"owner {raw_owner!r} is not named as the doer in the cited lines")

        # due date
        due, due_quote = None, None
        rq = (raw.get("due_quote") or "").strip() or None
        if rq:
            if not _contains(cited, rq):
                reasons.append(f"due words {rq!r} are not in the cited lines")
            elif not has_deadline_cue(rq):
                reasons.append(f"{rq!r} has no deadline word (an event date is not a due date)")
            else:
                due, dnotes = resolve_due(rq, src["date"])
                notes.extend(dnotes)
                due_quote = rq

        quotes = [squash(q) for q in raw["quotes"]]
        acc.append({
            "key": f"{src['source_id']}:{short_hash(title.lower(), ','.join(map(str, nums)), n=10)}",
            "source_id": src["source_id"], "source_title": src["title"], "meeting_date": src["date"],
            "source_link": next((lines[n].get("link") for n in nums if lines[n].get("link")), None)
            or src.get("link"),
            "kind": raw["kind"], "title": title, "owner": owner, "due": due, "due_quote": due_quote,
            "lines": nums, "quotes": quotes, "issues": reasons, "notes": notes,
        })

    for c in data.get("completions") or []:
        res = check_completion(src, c["item_id"], c["lines"], c["quote"], open_items)
        if res.get("error"):
            rej.append({"title": f"completion of {c['item_id']}", "reason": res["error"]})
        else:
            comps.append(res)
            cited_all.update(c["lines"])

    dismissed = {n["line"] for n in data.get("not_tasks", [])}
    uncovered = [n for n, ln in lines.items()
                 if ln["text"].strip() and COMMITMENT.search(ln["text"]) and n not in cited_all and n not in dismissed]
    if uncovered:
        warns.append("commitment-like lines neither used nor dismissed by the extraction: "
                     + ", ".join(f"L{n}" for n in uncovered))
    return {"accepted": acc, "rejected": rej, "completions": comps, "warnings": warns}


def check_completion(src: dict, item_id: str, nums: list[int], quote: str, open_items: dict[str, dict]) -> dict:
    """Completion needs: a known open item, an existing cited line containing the quote verbatim, a
    completion word in that quote, and a source dated on/after the item's own meeting date."""
    lines = line_map(src)
    item = open_items.get(item_id)
    if not item:
        return {"error": f"{item_id} is not an open item on the board"}
    bad = [n for n in nums if n not in lines]
    if not nums or bad:
        return {"error": f"completion of {item_id} cites missing lines {bad or nums}"}
    cited = " ".join(lines[n]["text"] for n in nums)
    if not quote.strip() or not _contains(cited, quote):
        return {"error": f"completion quote for {item_id} not found in cited lines"}
    if not COMPLETION_CUE.search(quote):
        return {"error": f"completion quote for {item_id} does not say it is done: {quote!r}"}
    if item.get("meeting_date") and src["date"] < item["meeting_date"]:
        return {"error": f"evidence for {item_id} ({src['date']}) predates the item ({item['meeting_date']})"}
    return {"item_id": item_id, "source_id": src["source_id"], "source_title": src["title"],
            "source_date": src["date"], "lines": sorted(nums), "quote": squash(quote),
            "key": f"done:{item_id}:{src['source_id']}"}
