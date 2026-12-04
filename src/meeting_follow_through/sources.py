"""Ingest meeting notes or chat exports with provenance. Files only: the host agent (or a person)
exports notes from wherever they live (notes app, transcript tool, chat) and hands the file over.
No live connector is included."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os

from .util import now_iso, short_hash, squash


class SourceError(Exception):
    pass


def _finish(state, kind: str, title: str, date: str, lines: list[dict], raw: bytes,
            source_id: str | None, link: str | None, origin: str, replace: bool) -> tuple[dict, str]:
    dt.date.fromisoformat(date)  # validates
    sha = hashlib.sha256(raw).hexdigest()
    sid = source_id or f"{kind}-{date}-{short_hash(title, sha, n=8)}"
    old = state.get_source(sid)
    if old:
        if old["sha256"] == sha:
            return old, "unchanged"
        if not replace:
            raise SourceError(f"source {sid} already ingested with different content; use --replace "
                              "to supersede it (its pending candidates are dropped)")
    src = {"source_id": sid, "kind": kind, "title": title, "date": date, "link": link,
           "origin": origin, "sha256": sha, "imported_at": now_iso(), "lines": lines}
    state.put_source(src)
    if old:
        for k, c in list(state.data["candidates"].items()):
            if c["source_id"] == sid and c.get("state") == "pending":
                c["state"] = "superseded"
        return src, "replaced"
    return src, "new"


def ingest_notes(state, path: str, title: str, date: str, source_id: str | None = None,
                 link: str | None = None, replace: bool = False) -> tuple[dict, str]:
    with open(path, "rb") as f:
        raw = f.read()
    text = raw.decode("utf-8")
    lines = [{"n": i, "text": t.rstrip("\r")} for i, t in enumerate(text.split("\n"), 1)]
    return _finish(state, "notes", title, date, lines, raw, source_id, link,
                   os.path.basename(path), replace)


def ingest_chat(state, path: str, title: str, date: str | None = None, source_id: str | None = None,
                link: str | None = None, replace: bool = False) -> tuple[dict, str]:
    """JSONL, one message per line: {"ts": ISO time, "author": name, "text": str, "link": optional}."""
    with open(path, "rb") as f:
        raw = f.read()
    lines = []
    for i, row in enumerate(raw.decode("utf-8").splitlines(), 1):
        if not row.strip():
            continue
        try:
            m = json.loads(row)
        except ValueError as e:
            raise SourceError(f"{os.path.basename(path)} line {i}: not JSON ({e})") from None
        if not isinstance(m, dict) or not m.get("text") or not m.get("author"):
            raise SourceError(f"{os.path.basename(path)} line {i}: needs author and text")
        lines.append({"n": len(lines) + 1, "text": squash(m["text"]), "author": m["author"],
                      "ts": m.get("ts"), "link": m.get("link")})
    if not lines:
        raise SourceError("chat export has no messages")
    if not date:
        ts = lines[0].get("ts")
        if not ts:
            raise SourceError("chat export has no timestamps; pass --date")
        date = ts[:10]
    return _finish(state, "chat", title, date, lines, raw, source_id, link,
                   os.path.basename(path), replace)


def render_numbered(src: dict) -> str:
    out = []
    for ln in src["lines"]:
        if src["kind"] == "chat":
            out.append(f"L{ln['n']}: [{ln.get('ts') or ''}] {ln['author']}: {ln['text']}")
        else:
            out.append(f"L{ln['n']}: {ln['text']}")
    return "\n".join(out)


def line_map(src: dict) -> dict[int, dict]:
    return {ln["n"]: ln for ln in src["lines"]}
