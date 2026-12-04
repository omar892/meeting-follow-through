"""Shared fixtures for the offline tests. All names and data are fictional."""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from meeting_follow_through import engine  # noqa: E402
from meeting_follow_through.adapters.local import LocalStore  # noqa: E402
from meeting_follow_through.cli import main  # noqa: E402
from meeting_follow_through.config import load_config  # noqa: E402
from meeting_follow_through.sources import ingest_chat, ingest_notes  # noqa: E402
from meeting_follow_through.state import State  # noqa: E402
from meeting_follow_through.validate import validate_extraction  # noqa: E402

ROSTER = [{"name": "Dana Ortiz", "aliases": ["Dana"]}, {"name": "Priya Nair", "aliases": ["Priya"]},
          {"name": "Sam Okafor", "aliases": ["Sam"]}, {"name": "Lee Chen", "aliases": ["Lee"]}]

NOTES = """# Ops sync (fictional)
Attendees: Dana Ortiz, Priya Nair, Sam Okafor
- Priya will send the vendor list by Friday.
- Sam to book the hall, due Dec 10.
- Someone needs to refresh the sign-up form.
- Email Sam the hall contract.
- The fair is on Saturday.
- Dana will order banners by Monday 7 December.
"""


def item(title, lines, quotes, owner=None, due_quote=None, kind="action"):
    return {"title": title, "kind": kind, "owner": owner, "due_quote": due_quote, "lines": lines, "quotes": quotes}


class Workspace(unittest.TestCase):
    """Temp dir + config + local board. Subclasses call self.notes()/self.extract()/self.review() etc."""

    store_cfg = None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        cfg = {"state_dir": "data", "roster": ROSTER, "approvers": ["Dana Ortiz"],
               "store": self.store_cfg or {"type": "local"}}
        self.cfg_path = os.path.join(self.dir, "config.json")
        self.write_cfg(cfg)
        self.store = LocalStore(os.path.join(self.dir, "data", "board.json"), allow_writes=True)

    def tearDown(self):
        self.tmp.cleanup()

    def write_cfg(self, cfg):
        with open(self.cfg_path, "w") as f:
            json.dump(cfg, f)
        self.cfg = load_config(self.cfg_path)

    def file(self, name, text):
        p = os.path.join(self.dir, name)
        with open(p, "w") as f:
            f.write(text)
        return p

    def notes(self, text=NOTES, sid="ops-1", date="2026-12-01", replace=False):
        with State(self.cfg.state_dir) as s:
            src, how = ingest_notes(s, self.file(sid + ".md", text), "Ops sync", date, sid, None, replace)
            s.save()
        return src, how

    def chat(self, rows, sid="chat-1", date=None):
        p = self.file(sid + ".jsonl", "\n".join(json.dumps(r) for r in rows) + "\n")
        with State(self.cfg.state_dir) as s:
            src, how = ingest_chat(s, p, "Team chat", date, sid)
            s.save()
        return src

    def extract(self, sid, items, completions=None, not_tasks=None, store=None):
        store = store or self.store
        with State(self.cfg.state_dir) as s:
            src = s.get_source(sid)
            oi = engine.open_items_index(s, store.list_items())
            res = validate_extraction(self.cfg, src, {"source_id": sid, "items": items,
                                                      "completions": completions or [],
                                                      "not_tasks": not_tasks or []}, oi)
            for c in res["accepted"]:
                old = s.data["candidates"].get(c["key"])
                if old and old.get("state") != "superseded":
                    continue
                c["state"] = "pending"
                s.data["candidates"][c["key"]] = c
            s.data["rejected"] += [dict(r, source_id=sid) for r in res["rejected"]]
            for c in res["completions"]:
                s.data["completions_pending"][c["key"]] = c
            s.save()
        return res

    def review(self, store=None):
        store = store or self.store
        with State(self.cfg.state_dir) as s:
            p = engine.propose(s, store.list_items())
            s.save()
            return p, engine.render_review(s)

    def reply(self, text, by="Dana Ortiz", version=None, today="2026-12-01"):
        with State(self.cfg.state_dir) as s:
            v = version or s.data["proposal"]["version"]
            out = engine.apply_reply(s, self.cfg, text, by, v, today)
            s.save()
            return out

    def apply(self, store=None, execute=True, today="2026-12-01", ttl=72):
        store = store or self.store
        with State(self.cfg.state_dir) as s:
            out = engine.apply(s, self.cfg, store, execute, today, ttl)
            s.save()
            return out

    def state(self):
        with State(self.cfg.state_dir) as s:
            return s.data

    def board(self):
        return {r["item_id"]: r for r in self.store.list_items()}

    def cli(self, *argv, today=None):
        buf = io.StringIO()
        old = os.environ.get("MFT_TODAY")
        if today:
            os.environ["MFT_TODAY"] = today
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                code = main(["--config", self.cfg_path, *argv])
        finally:
            if today:
                if old is None:
                    os.environ.pop("MFT_TODAY", None)
                else:
                    os.environ["MFT_TODAY"] = old
        return code, buf.getvalue()

    def filed(self, items_spec, reply="ok"):
        """ingest NOTES, extract, review, approve, apply. Returns the board."""
        self.notes()
        self.extract("ops-1", items_spec)
        self.review()
        self.reply(reply)
        self.apply()
        return self.board()


STD_ITEMS = [
    item("Send the vendor list", [3], ["Priya will send the vendor list by Friday."], "Priya", "by Friday"),
    item("Book the hall", [4], ["Sam to book the hall, due Dec 10."], "Sam", "due Dec 10"),
    item("Order banners", [8], ["Dana will order banners by Monday 7 December."], "Dana", "by Monday 7 December"),
]
