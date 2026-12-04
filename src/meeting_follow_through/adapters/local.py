"""Offline board in one JSON file. Used by the demo, tests, and anyone who wants no remote board."""
from __future__ import annotations

from ..util import file_lock, read_json, write_json
from .base import ALL_FIELDS, Store, StoreError


class LocalStore(Store):
    name = "local"

    def __init__(self, path: str, allow_writes: bool = True):
        super().__init__(allow_writes)
        self.path = path
        self.lock = path + ".lock"

    def _load(self) -> dict:
        return read_json(self.path, {"items": {}, "next": 1})

    def list_items(self) -> list[dict]:
        data = self._load()
        return [dict(r, _id=rid) for rid, r in sorted(data["items"].items())]

    def get_item(self, rid: str) -> dict:
        data = self._load()
        if rid not in data["items"]:
            raise StoreError(f"no item {rid}")
        return dict(data["items"][rid], _id=rid)

    def create_item(self, fields: dict) -> dict:
        self._check_write(fields)
        with file_lock(self.lock):
            data = self._load()
            rid = f"local-{data['next']:04d}"
            data["next"] += 1
            rec = {k: None for k in ALL_FIELDS}
            rec.update(fields)
            data["items"][rid] = rec
            write_json(self.path, data)
        return self.get_item(rid)

    def update_item(self, rid: str, fields: dict) -> dict:
        self._check_write(fields)
        with file_lock(self.lock):
            data = self._load()
            if rid not in data["items"]:
                raise StoreError(f"no item {rid}")
            data["items"][rid].update(fields)
            write_json(self.path, data)
        return self.get_item(rid)

    # Test/demo helper standing in for a person editing the board by hand.
    def human_edit(self, rid: str, **fields) -> None:
        with file_lock(self.lock):
            data = self._load()
            data["items"][rid].update(fields)
            write_json(self.path, data)
