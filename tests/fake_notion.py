"""MOCKED TRANSPORT. An in-memory stand-in for the Notion REST API, used only by offline tests.

It mimics the request/response shapes this package relies on (data-source query with pagination,
page create/update/retrieve, data-source retrieve, database create). It is not Notion, and passing
these tests does not prove the live integration works.
"""
from __future__ import annotations

import copy
import itertools

from meeting_follow_through.adapters.notion import TransportError, schema_properties


def _text(prop: dict) -> str:
    for k in ("title", "rich_text"):
        if k in prop:
            return "".join(x["text"]["content"] for x in prop[k])
    return ""


def _render(prop: dict) -> dict:
    """Request property value -> response property value (adds plain_text and type like Notion does)."""
    p = copy.deepcopy(prop)
    for k in ("title", "rich_text"):
        if k in p:
            for x in p[k]:
                x["plain_text"] = x["text"]["content"]
            p["type"] = k
    for k in ("date", "select", "url"):
        if k in p:
            p["type"] = k
    return p


class FakeNotion:
    def __init__(self, ds_id: str = "ds-test", schema: dict | None = None):
        self.ds_id = ds_id
        self.schema = schema or schema_properties()
        self.pages: dict[str, dict] = {}
        self.log: list[tuple[str, str, dict | None]] = []
        self.ids = itertools.count(1)
        self.faults: list = []           # callables (method, path, body) -> raise or return None
        self.drop_cursor_after_page = None
        self.repeat_cursor = False
        self.cap_results = False
        self.fail_after_create = 0       # N creates that succeed server-side but answer 500 (ambiguous)

    # API surface -------------------------------------------------------
    def __call__(self, method: str, path: str, body: dict | None = None) -> dict:
        self.log.append((method, path, copy.deepcopy(body)))
        for f in list(self.faults):
            f(method, path, body)       # a fault raises TransportError to simulate a failure
        if method == "POST" and path == f"data_sources/{self.ds_id}/query":
            return self._query(body or {})
        if method == "POST" and path == "pages":
            return self._create(body)
        if method == "PATCH" and path.startswith("pages/"):
            return self._update(path.split("/", 1)[1], body)
        if method == "GET" and path.startswith("pages/"):
            pid = path.split("/", 1)[1]
            if pid not in self.pages:
                raise TransportError(404, "object_not_found")
            return copy.deepcopy(self.pages[pid])
        if method == "GET" and path == f"data_sources/{self.ds_id}":
            return {"object": "data_source", "id": self.ds_id,
                    "properties": {n: {"type": next(iter(v))} for n, v in self.schema.items()}}
        if method == "POST" and path == "databases":
            self.schema = body["initial_data_source"]["properties"]
            return {"object": "database", "id": "db-new", "url": "https://notion.example.invalid/db-new",
                    "data_sources": [{"id": self.ds_id, "name": "Meeting follow-through"}]}
        raise TransportError(400, f"fake: unsupported {method} {path}")

    def _create(self, body):
        assert body["parent"] == {"type": "data_source_id", "data_source_id": self.ds_id}
        for name in body["properties"]:
            if name not in self.schema:
                raise TransportError(400, f"{name} is not a property that exists")
        pid = f"page-{next(self.ids):04d}"
        self.pages[pid] = {"object": "page", "id": pid, "in_trash": False, "last_edited_time": "2026-12-01T00:00:00Z",
                           "properties": {n: _render(v) for n, v in body["properties"].items()}}
        if self.fail_after_create:
            self.fail_after_create -= 1
            raise TransportError(500, "fake: created, but the response was lost")
        return copy.deepcopy(self.pages[pid])

    def _update(self, pid, body):
        if pid not in self.pages:
            raise TransportError(404, "object_not_found")
        assert set(body) <= {"properties"}, "adapter must only send properties"
        for n, v in body["properties"].items():
            self.pages[pid]["properties"][n] = _render(v)
        return copy.deepcopy(self.pages[pid])

    def _query(self, body):
        rows = list(self.pages.values())
        f = body.get("filter")
        if f:
            name, want = f["property"], f["rich_text"]["equals"]
            rows = [r for r in rows if _text(r["properties"].get(name, {})) == want]
        size = body.get("page_size", 100)
        start = int(body.get("start_cursor") or 0)
        chunk = rows[start:start + size]
        more = start + size < len(rows)
        page_no = start // size + 1
        cursor = str(start + size) if more else None
        if self.drop_cursor_after_page and page_no >= self.drop_cursor_after_page and more:
            cursor = None
        if self.repeat_cursor and more:
            cursor = "0"
        out = {"object": "list", "results": copy.deepcopy(chunk), "has_more": more, "next_cursor": cursor}
        if self.cap_results:
            out["request_status"] = {"type": "incomplete", "reason": "query_result_limit_reached"}
        return out

    # helpers for tests ------------------------------------------------
    def human_set(self, pid: str, name: str, value: dict):
        self.pages[pid]["properties"][name] = _render(value)

    def writes(self):
        return [(m, p, b) for m, p, b in self.log if m in ("POST", "PATCH", "DELETE") and "query" not in p]
