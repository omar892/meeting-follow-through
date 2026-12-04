"""Reconcile -> numbered chat review -> authorized, journaled apply -> progress and evidence-based completion."""
from __future__ import annotations

import datetime as dt
import json
import re

from .adapters.base import CLOSED, GUARDED_FIELDS, IncompleteRead, StoreError
from .dates import resolve_due
from .util import now_iso, short_hash, similarity, squash

DUP = 0.85        # at or above with nothing new: silently counted as already on the board
SAME = 0.6        # at or above: compared field by field (conflict / fill-in), always shown
MAYBE = 0.4       # MAYBE..DUP with nothing new: shown as a possible duplicate, needs an explicit decision
MISSING = object()


class ReviewError(Exception):
    pass


# --------------------------------------------------------------------------- helpers
def entry_hash(e: dict) -> str:
    body = {k: v for k, v in e.items() if k not in ("n", "hash")}
    return short_hash(json.dumps(body, sort_keys=True), n=10)


def _eq(a, b) -> bool:
    return squash(str(a or "")) == squash(str(b or ""))


def _fmt_due(d: str | None) -> str:
    if not d:
        return "no date"
    day = dt.date.fromisoformat(d)
    return f"due {day.strftime('%a')} {d}"


def board_items(store) -> list[dict]:
    """Full board read. IncompleteRead propagates: callers must stop rather than act on partial data."""
    return store.list_items()


def open_items_index(state, board: list[dict]) -> dict[str, dict]:
    out = {}
    for r in board:
        iid = r.get("item_id")
        if iid and r.get("status") not in CLOSED:
            meta = state.data["items"].get(iid, {})
            out[iid] = dict(r, meeting_date=meta.get("meeting_date"))
    return out


# --------------------------------------------------------------------------- reconcile
def propose(state, board: list[dict]) -> dict:
    """Rebuild the review list from pending candidates and completions, keeping numbers stable."""
    old = state.data.get("proposal") or {"entries": []}
    jr = state.data["journal"]
    old_live = [e for e in old["entries"] if jr.get(e["key"], {}).get("status") not in ("done", "excluded")]
    old_n = {e["key"]: e["n"] for e in old_live}   # numbers stay stable while their entries are open
    next_n = max(old_n.values(), default=0) + 1
    entries, info = [], []
    meta = state.data["items"]
    pending = [c for c in state.data["candidates"].values()
               if c.get("state") == "pending" and c["kind"] == "action"]
    pending.sort(key=lambda c: (c["meeting_date"], c["source_id"], c["lines"][0]))
    by_key = {r.get("source_key"): r for r in board if r.get("source_key")}

    built: list[dict] = []
    for c in pending:
        e = {"key": c["key"], "op": "create", "title": c["title"], "owner": c["owner"], "due": c["due"],
             "due_quote": c["due_quote"], "source_id": c["source_id"], "source_title": c["source_title"],
             "meeting_date": c["meeting_date"], "lines": c["lines"], "quotes": c["quotes"],
             "source_link": c.get("source_link"), "target": None, "flags": list(c.get("issues", [])) +
             list(c.get("notes", [])), "blocking": False, "fill": {}}
        if c["key"] in by_key:
            info.append(f"already on the board: {by_key[c['key']].get('item_id')} {c['title']}")
            c["state"] = "duplicate"
            continue
        rerun = None
        for r in board:
            m = meta.get(r.get("item_id") or "", {})
            if m.get("source_id") == c["source_id"] and set(m.get("lines", [])) & set(c["lines"]) \
                    and similarity(r.get("title") or "", c["title"]) >= 0.3:
                rerun = r
                break
        if rerun:
            info.append(f"already on the board (same lines of the same source): {rerun.get('item_id')} "
                        f"{rerun.get('title')}")
            c["state"] = "duplicate"
            continue
        scored = sorted(((similarity(r.get("title") or "", c["title"]), r) for r in board),
                        key=lambda x: -x[0])
        best_s, best = scored[0] if scored else (0.0, None)
        if best is not None and best_s >= SAME:
            tgt = {"item_id": best.get("item_id"), "rid": best["_id"], "title": best.get("title"),
                   "owner": best.get("owner"), "due": best.get("due"), "status": best.get("status")}
            if best.get("status") in CLOSED:
                if best_s >= DUP:
                    info.append(f"already closed ({best.get('status')}): {best.get('item_id') or best['_id']} "
                                f"{best.get('title')}")
                    c["state"] = "duplicate"
                    continue
                e["flags"].append(f"maybe the same as closed {best.get('item_id') or best['_id']} "
                                  f"\"{best.get('title')}\"")
                e["blocking"] = True
                built.append(e)
                continue
            clash = [f for f in ("owner", "due") if c[f] and best.get(f) and not _eq(c[f], best.get(f))]
            fill = {f: c[f] for f in ("owner", "due") if c[f] and not best.get(f)}
            if clash:
                e.update(op="conflict", target=tgt, blocking=True)
                e["flags"].append("notes disagree with " + (best.get("item_id") or "a board row") + ": " +
                                  ", ".join(f"{f} {best.get(f)} on board vs {c[f]} in notes" for f in clash))
            elif fill:
                e.update(op="update", target=tgt, fill=fill)
            elif best_s < DUP:
                e["flags"].append(f"maybe the same as {best.get('item_id') or best['_id']} \"{best.get('title')}\"")
                e["blocking"] = True
            else:
                info.append(f"already on the board: {best.get('item_id') or best['_id']} {best.get('title')}")
                c["state"] = "duplicate"
                continue
        elif best is not None and best_s >= MAYBE and best.get("status") not in CLOSED:
            e["flags"].append(f"maybe the same as {best.get('item_id') or best['_id']} \"{best.get('title')}\"")
            e["blocking"] = True
        built.append(e)

    # contradictions and repeats inside the new batch
    for i, a in enumerate(built):
        for b in built[i + 1:]:
            if a["op"] != "create" or b["op"] != "create" or similarity(a["title"], b["title"]) < SAME:
                continue
            diff = [f for f in ("owner", "due") if a[f] and b[f] and not _eq(a[f], b[f])]
            if diff:
                for x, y in ((a, b), (b, a)):
                    x["flags"].append(f"notes disagree with \"{y['title']}\" ({y['source_id']}): "
                                      + ", ".join(f"{f} {x[f]} vs {y[f]}" for f in diff))
                    x["blocking"] = True
            elif "repeat_of" not in b:
                b["repeat_of"] = a["key"]
    for e in built:
        if e.pop("repeat_of", None):
            info.append(f"repeated in a later source, filed once: {e['title']}")
            state.data["candidates"][e["key"]]["state"] = "duplicate"
            continue
        entries.append(e)

    for comp in state.data.get("completions_pending", {}).values():
        r = next((x for x in board if x.get("item_id") == comp["item_id"]), None)
        if not r or r.get("status") in CLOSED:
            continue
        entries.append({"key": comp["key"], "op": "complete", "title": r.get("title"), "owner": r.get("owner"),
                        "due": r.get("due"), "source_id": comp["source_id"], "source_title": comp["source_title"],
                        "meeting_date": comp["source_date"], "lines": comp["lines"], "quotes": [comp["quote"]],
                        "target": {"item_id": comp["item_id"], "rid": r["_id"]}, "flags": [], "blocking": False})

    for e in entries:
        if e["key"] in old_n:
            e["n"] = old_n[e["key"]]
        else:
            e["n"], next_n = next_n, next_n + 1
        e["hash"] = entry_hash(e)
    entries.sort(key=lambda e: e["n"])
    prop = {"version": short_hash(json.dumps([e["hash"] for e in entries]), n=6), "created_at": now_iso(),
            "entries": entries, "info": info}
    state.data["proposal"] = prop
    return prop


# --------------------------------------------------------------------------- review rendering
def _line(e: dict, decision: dict | None) -> str:
    who = e.get("owner") or "no owner"
    src = f"[{e['source_title']} {e['meeting_date']} L{','.join(map(str, e['lines']))}]"
    tid = (e.get("target") or {}).get("item_id") or "board row"
    verb = {"create": "", "update": f"add to {tid}: ", "conflict": f"{tid}: ", "complete": f"close {tid}: "}[e["op"]]
    tail = ""
    if e["op"] == "update":
        tail = " (fills " + ", ".join(f"{k} {v}" for k, v in e["fill"].items()) + ")"
    if e["op"] == "complete":
        tail = f" (proof: \"{e['quotes'][0]}\")"
    dline = "" if e["op"] == "complete" else f", {_fmt_due(e.get('due'))}"
    mark = f" -> {decision['action']}" if decision else ""
    out = f"{e['n']}. {who}: {verb}{e['title']}{dline}{tail} {src}{mark}"
    for f in e.get("flags", []):
        out += f"\n    ! {f}"
    return out


def render_review(state) -> str:
    p = state.data.get("proposal")
    if not p or not p["entries"]:
        lines = ["Nothing to review."]
        if p and p.get("info"):
            lines.append(f"Already handled, not repeated: {len(p['info'])}")
        return "\n".join(lines)
    dec = state.data["decisions"]
    done = state.data["journal"]
    live = [e for e in p["entries"] if done.get(e["key"], {}).get("status") not in ("done", "excluded")]
    block = [e for e in live if e["blocking"]]
    rest = [e for e in live if not e["blocking"]]
    out = [f"**Follow-through review v{p['version']}** ({len(live)} items)"]
    if block:
        out.append(f"**Needs your decision ({len(block)})**")
        out += [_line(e, dec.get(e["key"])) for e in block]
    if rest:
        out.append(f"**Ready to file ({len(rest)})**")
        out += [_line(e, dec.get(e["key"])) for e in rest]
    live_src = {e["source_id"] for e in live}
    rej = [r for r in state.data.get("rejected", []) if r.get("source_id") in live_src]
    if rej:
        out.append(f"**Not filed, failed checks ({len(rej)})**")
        out += [f"- {r['title']}: {r['reason']}" for r in rej[-10:]]
    for sid, ws in state.data.get("warnings", {}).items():
        if sid in live_src:
            out += [f"- check {sid}: {w}" for w in ws]
    if p.get("info"):
        out.append(f"Already handled, not repeated: {len(p['info'])}")
    out.append(f"Reply with v{p['version']}: ok | ok except 3 | 3 skip | 5 <name> | 5 mine | 2 due Dec 12 | "
               "4 keep | 4 use new | 4 ok")
    return "\n".join(out)


# --------------------------------------------------------------------------- reply parsing
NUMS = r"(\d+(?:\s*(?:,|and)\s*\d+)*)"


def _nums(s: str) -> list[int]:
    return [int(x) for x in re.findall(r"\d+", s)]


def parse_reply(text: str) -> list[tuple]:
    """Turn a chat reply into commands. Raises ReviewError on anything it does not understand."""
    cmds = []
    for raw in re.split(r"[;\n]+", text):
        c = squash(raw).lower().rstrip(".!")
        if not c:
            continue
        if re.fullmatch(r"(ok|okay|approve|approved|yes|go)( all)?", c):
            cmds.append(("approve_all", [])); continue
        m = re.fullmatch(rf"(?:ok|okay|approve|yes) (?:all )?(?:except|but) {NUMS}", c)
        if m:
            cmds.append(("approve_all", _nums(m[1]))); continue
        m = re.fullmatch(rf"{NUMS} (ok|okay|approve|approved|yes)", c) or \
            re.fullmatch(rf"(?:ok|okay|approve|yes) {NUMS}", c)
        if m:
            cmds.append(("approve", _nums(m[1]))); continue
        m = re.fullmatch(rf"{NUMS} (skip|drop|no|exclude|remove)", c) or \
            re.fullmatch(rf"(?:skip|drop|exclude|remove) {NUMS}", c)
        if m:
            cmds.append(("exclude", _nums(m[1]))); continue
        m = re.fullmatch(rf"{NUMS} (keep|keep board|keep old)", c)
        if m:
            cmds.append(("keep", _nums(m[1]))); continue
        m = re.fullmatch(rf"{NUMS} (use new|new|take new)", c)
        if m:
            cmds.append(("use_new", _nums(m[1]))); continue
        m = re.fullmatch(r"(\d+) due (.+)", c)
        if m:
            cmds.append(("due", [int(m[1])], squash(raw).split(" due ", 1)[1].strip())); continue
        m = re.fullmatch(r"(\d+) (?:owner |assign(?:ed)? to |to )?(mine|me)", c)
        if m:
            cmds.append(("owner_me", [int(m[1])])); continue
        m = re.fullmatch(r"(\d+) (?:owner |assign(?:ed)? to |to )?([a-z][a-z .'-]*)", c)
        if m:
            name = re.sub(r"^(?:owner |assign(?:ed)? to |to )", "", squash(raw).split(" ", 1)[1].strip(), flags=re.I)
            cmds.append(("owner", [int(m[1])], name)); continue
        raise ReviewError(f"did not understand {raw.strip()!r}")
    if not cmds:
        raise ReviewError("empty reply")
    return cmds


def apply_reply(state, cfg, text: str, by: str, version: str, today: str) -> list[str]:
    """Record a reviewer's reply. All-or-nothing: any bad clause records nothing."""
    p = state.data.get("proposal")
    if not p:
        raise ReviewError("no review list to answer")
    if not cfg.is_approver(by):
        raise ReviewError(f"{by!r} is not an approver; nothing recorded")
    if version.lstrip("v") != p["version"]:
        raise ReviewError(f"stale reply: it answers v{version.lstrip('v')} but the list is now v{p['version']}. "
                          "Show the review again.")
    by = cfg.resolve_person(by) or by
    cmds = parse_reply(text)
    entries = {e["n"]: e for e in p["entries"]}
    journal = state.data["journal"]
    live = {n for n, e in entries.items() if journal.get(e["key"], {}).get("status") not in ("done", "excluded")}

    def need(ns):
        bad = [n for n in ns if n not in live]
        if bad:
            raise ReviewError(f"no open item numbered {', '.join(map(str, bad))}")
    # validate everything first
    edits, acts = [], []
    for cmd in cmds:
        op, ns = cmd[0], cmd[1]
        need(ns)
        if op == "owner":
            canon = cfg.resolve_person(cmd[2])
            if not canon:
                raise ReviewError(f"{cmd[2]!r} is not on the roster")
            edits.append((ns[0], "owner", canon))
        elif op == "owner_me":
            edits.append((ns[0], "owner", by))
        elif op == "due":
            if cmd[2].lower() in ("none", "no date", "clear"):
                edits.append((ns[0], "due", None))
            else:
                d, notes = resolve_due("by " + cmd[2], today)
                if not d:
                    raise ReviewError(f"could not read a date in {cmd[2]!r}")
                edits.append((ns[0], "due", d))
        else:
            for n in ns:
                if op in ("keep", "use_new") and entries[n]["op"] != "conflict":
                    raise ReviewError(f"{n} is not a conflict; use ok or skip")
                if op == "approve" and entries[n]["op"] == "conflict":
                    raise ReviewError(f"{n} is a conflict: reply '{n} keep' or '{n} use new'")
            acts.append((op, ns))
    for n, f, v in edits:
        if entries[n]["op"] in ("complete",):
            raise ReviewError(f"{n} is a completion; owner/date edits do not apply")
    # apply edits (content changes -> new hashes; earlier approvals on those entries go stale)
    out = []
    for n, f, v in edits:
        e = entries[n]
        e[f] = v
        if e["op"] in ("update",):
            e["fill"][f] = v
        if f == "owner":
            e["flags"] = [x for x in e["flags"] if not x.startswith("owner ")]
        else:
            e["flags"] = [x for x in e["flags"] if "due" not in x and "deadline" not in x]
        e.setdefault("edited_by", []).append(f"{f} set by {by}")
        cand = state.data["candidates"].get(e["key"])
        if cand:
            cand[f] = v
        e["hash"] = entry_hash(e)
        out.append(f"{n}: {f} -> {v or 'none'}")
    explicit = {n for op, ns in acts for n in ns}
    stamp = now_iso()
    for op, ns in acts:
        if op == "approve_all":
            for n in sorted(live):
                e = entries[n]
                if n in ns:
                    state.data["decisions"][e["key"]] = {"action": "exclude", "by": by, "at": stamp, "hash": e["hash"]}
                    out.append(f"{n}: skip")
                elif e["blocking"] or n in explicit:
                    continue
                elif e["key"] in state.data["decisions"] and \
                        state.data["decisions"][e["key"]]["hash"] == e["hash"]:
                    continue
                else:
                    state.data["decisions"][e["key"]] = {"action": "approve", "by": by, "at": stamp, "hash": e["hash"]}
                    out.append(f"{n}: ok")
        else:
            action = {"approve": "approve", "exclude": "exclude", "keep": "keep", "use_new": "use_new"}[op]
            for n in ns:
                e = entries[n]
                state.data["decisions"][e["key"]] = {"action": action, "by": by, "at": stamp, "hash": e["hash"]}
                out.append(f"{n}: {action.replace('_', ' ')}")
    p["version"] = short_hash(json.dumps([e["hash"] for e in p["entries"]]), n=6)
    held = [str(e["n"]) for e in p["entries"] if e["blocking"] and e["key"] not in state.data["decisions"]
            and e["n"] in live]
    if held:
        out.append("still needs a decision: " + ", ".join(held))
    out.append(f"list is now v{p['version']}")
    return out


# --------------------------------------------------------------------------- apply
def _guarded(state, item_id: str | None, current: dict, wanted: dict) -> tuple[dict, list[str]]:
    lw = state.data["last_written"].get(item_id or "", {})
    write, kept = {}, []
    for f, v in wanted.items():
        if f not in GUARDED_FIELDS:
            write[f] = v
            continue
        prev = lw.get(f, MISSING)
        cur = current.get(f)
        if prev is MISSING:
            if cur in (None, "") or _eq(cur, v):
                write[f] = v
            else:
                kept.append(f"{f} (board has {cur!r}, set outside this tool)")
        elif _eq(cur, prev):
            write[f] = v
        else:
            kept.append(f"{f} (a person changed it to {cur!r})")
    return write, kept


def _verify(rb: dict, fields: dict) -> list[str]:
    bad = []
    for f, v in fields.items():
        a, b = rb.get(f), v
        if f == "due":
            a, b = (a or "")[:10], (b or "")[:10]
        if not _eq(a, b):
            bad.append(f"{f}: wrote {b!r}, read back {a!r}")
    return bad


def _append(cur: str | None, line: str) -> str:
    return (cur + "\n" if cur else "") + line


def _write(store, state, item_id, rid, wanted: dict) -> tuple[dict, list[str]]:
    cur = store.get_item(rid)
    fields, kept = _guarded(state, item_id, cur, wanted)
    if "agent_update" in fields:
        fields["agent_update"] = _append(cur.get("agent_update"), fields["agent_update"])
    if "evidence" in fields:
        fields["evidence"] = _append(cur.get("evidence"), fields["evidence"])
    if not fields:
        return cur, kept
    store.update_item(rid, fields)
    rb = store.get_item(rid)
    bad = _verify(rb, fields)
    if bad:
        raise StoreError("read-back mismatch on " + (item_id or rid) + ": " + "; ".join(bad))
    if item_id:
        lw = state.data["last_written"].setdefault(item_id, {})
        for f in GUARDED_FIELDS:
            if f in fields:
                lw[f] = fields[f]
    return rb, kept


def apply(state, cfg, store, execute: bool, today: str, ttl_hours: float = 72) -> list[str]:
    p = state.data.get("proposal")
    if not p:
        return ["nothing to apply"]
    out, journal, dec = [], state.data["journal"], state.data["decisions"]
    now = dt.datetime.fromisoformat(now_iso())
    for e in p["entries"]:
        k = e["key"]
        j = journal.get(k, {})
        if j.get("status") in ("done", "excluded"):
            continue
        d = dec.get(k)
        if not d:
            out.append(f"{e['n']}: waiting for a decision")
            continue
        if d["hash"] != e["hash"]:
            out.append(f"{e['n']}: NOT APPLIED, approval is stale (item changed after it was approved); review again")
            continue
        age = (now - dt.datetime.fromisoformat(d["at"])).total_seconds() / 3600
        if age > ttl_hours:
            out.append(f"{e['n']}: NOT APPLIED, approval is {age:.0f}h old (limit {ttl_hours:.0f}h); review again")
            continue
        if not cfg.is_approver(d["by"]):
            out.append(f"{e['n']}: NOT APPLIED, {d['by']} is no longer an approver")
            continue
        if d["action"] == "exclude":
            if execute:
                journal[k] = {"status": "excluded", "by": d["by"], "at": d["at"]}
                c = state.data["candidates"].get(k)
                if c:
                    c["state"] = "excluded"
            out.append(f"{e['n']}: skipped by {d['by']} (kept in history, not filed)")
            continue
        plan = _plan(e, d)
        if not execute:
            out.append(f"{e['n']}: would {plan}")
            continue
        try:
            msg = _execute(state, store, e, d, j, today)
        except Exception as exc:  # noqa: BLE001  (journal and stop; a rerun resumes here)
            journal[k] = dict(journal.get(k, {}), status="failed", error=str(exc)[:300], at=now_iso())
            out.append(f"{e['n']}: FAILED, {exc}. Stopped; rerun apply to resume.")
            break
        out.append(f"{e['n']}: {msg}")
    if not out:
        out.append("nothing pending: every approved item is already applied")
    if not execute:
        out.append("dry run: nothing written. Re-run with --execute to apply.")
    return out


def _plan(e, d) -> str:
    if e["op"] == "create":
        return f"create \"{e['title']}\" owner {e.get('owner') or 'none'}, {_fmt_due(e.get('due'))}"
    if e["op"] == "update":
        return f"fill {e['fill']} on {e['target']['item_id']}"
    if e["op"] == "conflict":
        return (f"keep {e['target']['item_id']} as is and note the disagreement" if d["action"] == "keep"
                else f"set owner/due on {e['target']['item_id']} from the newer notes")
    return f"mark {e['target']['item_id']} Done with proof"


def _src_label(e) -> str:
    return f"{e['source_title']} {e['meeting_date']} L{','.join(map(str, e['lines']))}"


def _execute(state, store, e, d, j, today) -> str:
    k, journal = e["key"], state.data["journal"]
    stamp = f"{today} {d['by']} approved"
    if e["op"] == "create":
        item_id = j.get("item_id") or state.new_item_id()
        journal[k] = {"status": "started", "item_id": item_id, "at": now_iso()}
        state.save()                                   # item id survives a crash mid-write
        fields = {"item_id": item_id, "title": e["title"], "owner": e.get("owner"), "due": e.get("due"),
                  "status": "Open", "source_key": k, "source": _src_label(e), "source_link": e.get("source_link"),
                  "evidence": " | ".join(f"\"{q}\"" for q in e["quotes"]), "due_quote": e.get("due_quote"),
                  "agent_update": f"{stamp}: filed from {_src_label(e)}"}
        found = store.find_by_source_key(k)            # resume after a partial run: never create twice
        if len(found) > 1:
            raise StoreError(f"{len(found)} board rows share key {k}; fix by hand first")
        rec = found[0] if found else store.create_item(fields)
        rb = store.get_item(rec["_id"])
        bad = _verify(rb, fields)
        if bad:
            raise StoreError("read-back mismatch: " + "; ".join(bad))
        state.data["items"][item_id] = {"rid": rec["_id"], "source_id": e["source_id"], "lines": e["lines"],
                                        "meeting_date": e["meeting_date"], "created_at": now_iso()}
        state.data["last_written"][item_id] = {f: fields[f] for f in GUARDED_FIELDS}
        journal[k] = {"status": "done", "item_id": item_id, "rid": rec["_id"], "at": now_iso(), "readback": "ok"}
        state.data["candidates"][k]["state"] = "applied"
        return f"created {item_id} (read back ok)" + (" [adopted existing row]" if found else "")
    t = e["target"]
    if e["op"] == "update":
        wanted = dict(e["fill"], agent_update=f"{stamp}: also raised in {_src_label(e)}; filled "
                      + ", ".join(e["fill"]))
    elif e["op"] == "conflict" and d["action"] == "keep":
        wanted = {"agent_update": f"{stamp}: notes disagree, {_src_label(e)} says owner {e.get('owner') or 'none'}, "
                                  f"{_fmt_due(e.get('due'))}; kept the board values"}
    elif e["op"] == "conflict":
        wanted = {f: e[f] for f in ("owner", "due") if e.get(f)}
        wanted["agent_update"] = f"{stamp}: updated from newer notes {_src_label(e)}"
    else:   # complete
        wanted = {"status": "Done", "evidence": f"Done: \"{e['quotes'][0]}\" ({_src_label(e)})",
                  "agent_update": f"{stamp}: closed with proof from {_src_label(e)}"}
    rb, kept = _write(store, state, t["item_id"], t["rid"], wanted)
    journal[k] = {"status": "done", "item_id": t["item_id"], "rid": t["rid"], "at": now_iso(),
                  "readback": "ok", "kept_human_edits": kept}
    if k in state.data["candidates"]:
        state.data["candidates"][k]["state"] = "applied"
    state.data.get("completions_pending", {}).pop(k, None)
    msg = f"updated {t['item_id']} (read back ok)"
    if kept:
        msg += "; kept human edits: " + "; ".join(kept)
    return msg


# --------------------------------------------------------------------------- progress and completion
def _authorized(cfg, by: str, rec: dict) -> bool:
    canon = cfg.resolve_person(by)
    return bool(canon) and (cfg.is_approver(canon) or canon == rec.get("owner"))


def find_item(state, store, item_id: str) -> dict:
    meta = state.data["items"].get(item_id)
    if not meta:
        raise ReviewError(f"unknown item {item_id}")
    return store.get_item(meta["rid"])


def progress(state, cfg, store, item_id: str, note: str, by: str, execute: bool, today: str,
             status: str = "In progress") -> str:
    rec = find_item(state, store, item_id)
    if not _authorized(cfg, by, rec):
        return f"REFUSED: {by} is neither the owner of {item_id} nor an approver"
    if rec.get("status") in CLOSED:
        return f"REFUSED: {item_id} is {rec['status']}; reopen it on the board first"
    wanted = {"status": status, "agent_update": f"{today} {cfg.resolve_person(by)}: {squash(note)}"}
    if not execute:
        return f"would set {item_id} to {status} and add note. Dry run: nothing written."
    _, kept = _write(store, state, item_id, state.data["items"][item_id]["rid"], wanted)
    return f"{item_id} updated (read back ok)" + ("; kept human edits: " + "; ".join(kept) if kept else "")


def complete(state, cfg, store, item_id: str, source_id: str, lines: list[int], quote: str | None, by: str,
             execute: bool, today: str) -> str:
    from .validate import check_completion
    rec = find_item(state, store, item_id)
    if not _authorized(cfg, by, rec):
        return f"REFUSED: {by} is neither the owner of {item_id} nor an approver"
    src = state.get_source(source_id)
    if not src:
        return f"REFUSED: no ingested source {source_id}; ingest the proof first"
    if quote is None:
        lm = {ln["n"]: ln["text"] for ln in src["lines"]}
        quote = " ".join(lm.get(n, "") for n in lines)
    meta = state.data["items"][item_id]
    res = check_completion(src, item_id, lines, quote,
                           {item_id: dict(rec, meeting_date=meta.get("meeting_date"))}
                           if rec.get("status") not in CLOSED else {})
    if res.get("error"):
        return "REFUSED (no proof): " + res["error"]
    if not execute:
        return f"would mark {item_id} Done with proof \"{res['quote']}\". Dry run: nothing written."
    label = f"{src['title']} {src['date']} L{','.join(map(str, lines))}"
    wanted = {"status": "Done", "evidence": f"Done: \"{res['quote']}\" ({label})",
              "agent_update": f"{today} {cfg.resolve_person(by)}: closed with proof from {label}"}
    _, kept = _write(store, state, item_id, meta["rid"], wanted)
    if kept:
        return f"NOT CLOSED: {item_id} status was changed by a person ({'; '.join(kept)}); left as is"
    return f"{item_id} Done (read back ok)"


__all__ = ["propose", "render_review", "parse_reply", "apply_reply", "apply", "progress", "complete",
           "ReviewError", "IncompleteRead", "board_items", "open_items_index"]
