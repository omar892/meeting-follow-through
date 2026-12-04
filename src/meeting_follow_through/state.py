"""Local engine state: ingested sources, candidates, the review proposal, decisions, apply journal,
item index, last-written values and brief memory. One JSON file per concern, written atomically."""
from __future__ import annotations

import os

from .util import file_lock, read_json, write_json

DEFAULT = {
    "candidates": {},      # key -> validated candidate (pending, applied, excluded)
    "rejected": [],        # extraction items that failed grounding, with reasons
    "proposal": None,      # current numbered review list
    "decisions": {},       # entry key -> {action, by, at, hash, edits}
    "journal": {},         # entry key -> apply result
    "items": {},           # item_id -> {rid, source_id, meeting_date, created_at}
    "last_written": {},    # item_id -> guarded field values the engine last wrote
    "brief": {"seen": {}, "overdue_shown": {}, "closed_shown": {}, "runs": []},
    "next_item": 1,
    "warnings": {},        # source_id -> list of warnings from the last extraction
    "completions_pending": {},  # key -> validated completion awaiting review
}


class State:
    def __init__(self, state_dir: str):
        self.dir = os.path.abspath(state_dir)
        self.path = os.path.join(self.dir, "state.json")
        self.src_dir = os.path.join(self.dir, "sources")
        self.lock_path = os.path.join(self.dir, ".lock")
        self.data: dict = {}

    def __enter__(self):
        os.makedirs(self.src_dir, exist_ok=True)
        self._lock = file_lock(self.lock_path)
        self._lock.__enter__()
        loaded = read_json(self.path, {})
        self.data = {k: (loaded[k] if k in loaded else _copy(v)) for k, v in DEFAULT.items()}
        return self

    def save(self):
        write_json(self.path, self.data)

    def __exit__(self, *exc):
        self._lock.__exit__(*exc)
        return False

    # sources
    def source_path(self, source_id: str) -> str:
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in source_id)
        return os.path.join(self.src_dir, safe + ".json")

    def get_source(self, source_id: str) -> dict | None:
        return read_json(self.source_path(source_id), None)

    def put_source(self, src: dict) -> None:
        write_json(self.source_path(src["source_id"]), src)

    def list_sources(self) -> list[dict]:
        out = []
        for name in sorted(os.listdir(self.src_dir)):
            if name.endswith(".json"):
                out.append(read_json(os.path.join(self.src_dir, name), {}))
        return out

    def new_item_id(self) -> str:
        n = self.data["next_item"]
        self.data["next_item"] = n + 1
        return f"MFT-{n:04d}"


def _copy(v):
    import copy
    return copy.deepcopy(v)
