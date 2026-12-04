"""Store contract shared by the local demo store and the Notion adapter.

Every record is a dict of canonical fields plus "_id" (the store's own id). The engine never
writes HUMAN_FIELDS, and only writes GUARDED_FIELDS when nobody changed them since its last write.
"""
from __future__ import annotations

AGENT_FIELDS = ("item_id", "source_key", "source", "source_link", "evidence", "due_quote", "agent_update")
GUARDED_FIELDS = ("title", "owner", "due", "status")
HUMAN_FIELDS = ("human_notes",)
ALL_FIELDS = AGENT_FIELDS + GUARDED_FIELDS + HUMAN_FIELDS
STATUSES = ("Open", "In progress", "Waiting", "Done", "Dropped")
CLOSED = ("Done", "Dropped")


class StoreError(Exception):
    pass


class IncompleteRead(StoreError):
    """A list read did not finish (pagination gap, error mid-way). Callers must not act on partial data."""


class WriteBlocked(StoreError):
    """The store is read-only for this run (dry run, or writes not enabled in config)."""


class Store:
    name = "base"

    def __init__(self, allow_writes: bool = False):
        self.allow_writes = allow_writes

    # reads
    def list_items(self) -> list[dict]:
        raise NotImplementedError

    def get_item(self, rid: str) -> dict:
        raise NotImplementedError

    def find_by_source_key(self, key: str) -> list[dict]:
        return [r for r in self.list_items() if r.get("source_key") == key]

    # writes
    def create_item(self, fields: dict) -> dict:
        raise NotImplementedError

    def update_item(self, rid: str, fields: dict) -> dict:
        raise NotImplementedError

    def _check_write(self, fields: dict) -> None:
        if not self.allow_writes:
            raise WriteBlocked(f"{self.name} store is read-only in this run")
        bad = [k for k in fields if k in HUMAN_FIELDS or k not in ALL_FIELDS]
        if bad:
            raise StoreError(f"refusing to write non-agent fields: {bad}")
        st = fields.get("status")
        if st is not None and st not in STATUSES:
            raise StoreError(f"unknown status {st!r}")
