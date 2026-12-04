"""Notion adapter (REST API, data-source endpoints).

API reference (checked 2026-12-04):
  Query a data source   POST /v1/data_sources/{id}/query   https://developers.notion.com/reference/query-a-data-source
  Retrieve data source  GET  /v1/data_sources/{id}         https://developers.notion.com/reference/retrieve-a-data-source
  Create page           POST /v1/pages                     https://developers.notion.com/reference/post-page
  Update page           PATCH /v1/pages/{id}               https://developers.notion.com/reference/patch-page
  Create database       POST /v1/databases                 https://developers.notion.com/reference/create-database
  Limits / 429          https://developers.notion.com/reference/request-limits
  Versioning            https://developers.notion.com/reference/versioning

Pinned header: Notion-Version 2025-09-03 (the data-source API). Version 2026-12-01 makes queries return
only `title` unless `filter_properties` is passed; this adapter has not been exercised on it, so it is
opt-in via config `notion_version` and documented as untested.

The transport is injectable so the contract can be tested offline with a mocked transport.
Nothing here deletes or trashes pages.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

from .base import GUARDED_FIELDS, IncompleteRead, Store, StoreError, WriteBlocked

API = "https://api.notion.com/v1/"
DEFAULT_VERSION = "2025-09-03"
RETRY_STATUS = {429, 500, 502, 503, 504, 529}
RT_LIMIT = 2000          # characters per rich text object
RT_MAX_PARTS = 100       # rich text objects per property
AGENT_UPDATE_KEEP = 12000

# canonical field -> (Notion property name, Notion property type)
DEFAULT_PROPERTIES = {
    "title": ("Task", "title"),
    "item_id": ("Item ID", "rich_text"),
    "owner": ("Owner", "rich_text"),
    "due": ("Due", "date"),
    "status": ("Status", "select"),
    "source_key": ("Source Key", "rich_text"),
    "source": ("Source", "rich_text"),
    "source_link": ("Source Link", "url"),
    "evidence": ("Evidence", "rich_text"),
    "due_quote": ("Due Quote", "rich_text"),
    "agent_update": ("Agent Update", "rich_text"),
    "human_notes": ("Notes", "rich_text"),
}
STATUS_OPTIONS = [("Open", "blue"), ("In progress", "yellow"), ("Waiting", "orange"),
                  ("Done", "green"), ("Dropped", "gray")]


class TransportError(Exception):
    def __init__(self, status: int | None, message: str, retry_after: float | None = None, data=None):
        super().__init__(f"HTTP {status}: {message}")
        self.status, self.retry_after, self.data = status, retry_after, data


class UrllibTransport:
    """Real HTTP. Token comes from an environment variable named in config, never from a file in the repo."""

    def __init__(self, token: str, version: str = DEFAULT_VERSION, timeout: float = 60):
        if not token:
            raise StoreError("Notion token missing (set the env var named by store.token_env)")
        self.token, self.version, self.timeout = token, version, timeout

    def __call__(self, method: str, path: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(
            API + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": "Bearer " + self.token, "Notion-Version": self.version,
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                data = json.loads(raw)
            except ValueError:
                data = {"message": raw[:300]}
            ra = e.headers.get("Retry-After")
            raise TransportError(e.code, data.get("message", ""), float(ra) if ra else None, data) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise TransportError(None, f"network: {e}") from None


def _rt(text: str | None) -> list[dict]:
    text = text or ""
    parts = [text[i:i + RT_LIMIT] for i in range(0, len(text), RT_LIMIT)][:RT_MAX_PARTS]
    return [{"type": "text", "text": {"content": p}} for p in parts]


def _plain(rich: list | None) -> str:
    return "".join((x.get("plain_text") or x.get("text", {}).get("content", "")) for x in (rich or []))


class NotionStore(Store):
    name = "notion"

    def __init__(self, data_source_id: str, transport, allow_writes: bool = False,
                 properties: dict | None = None, sleep=time.sleep, max_retries: int = 4,
                 max_pages: int = 200, page_size: int = 100):
        super().__init__(allow_writes)
        self.ds = data_source_id
        self.t = transport
        self.props = dict(DEFAULT_PROPERTIES)
        for k, v in (properties or {}).items():   # config may rename properties, not change types
            self.props[k] = (v, self.props[k][1])
        self.sleep, self.max_retries = sleep, max_retries
        self.max_pages, self.page_size = max_pages, page_size
        self.calls: list[tuple[str, str]] = []

    @classmethod
    def from_config(cls, store_cfg: dict, allow_writes: bool) -> "NotionStore":
        token = os.environ.get(store_cfg.get("token_env", "NOTION_TOKEN"), "")
        t = UrllibTransport(token, store_cfg.get("notion_version", DEFAULT_VERSION))
        return cls(store_cfg["data_source_id"], t,
                   allow_writes=allow_writes and bool(store_cfg.get("allow_writes")),
                   properties=store_cfg.get("properties"))

    # ------------------------------------------------------------------ transport with retries
    def _call(self, method: str, path: str, body: dict | None = None, retry_ambiguous: bool = True) -> dict:
        attempt = 0
        while True:
            self.calls.append((method, path))
            try:
                return self.t(method, path, body)
            except TransportError as e:
                attempt += 1
                ambiguous = e.status is None or e.status >= 500
                if attempt > self.max_retries or (e.status not in RETRY_STATUS and e.status is not None):
                    raise
                if ambiguous and not retry_ambiguous:
                    raise
                self.sleep(e.retry_after if e.retry_after is not None else min(2 ** attempt, 30))

    # ------------------------------------------------------------------ mapping
    def to_props(self, fields: dict) -> dict:
        out = {}
        for k, v in fields.items():
            name, typ = self.props[k]
            if typ == "title":
                out[name] = {"title": _rt(v)}
            elif typ == "rich_text":
                out[name] = {"rich_text": _rt(v)}
            elif typ == "date":
                out[name] = {"date": {"start": v} if v else None}
            elif typ == "select":
                out[name] = {"select": {"name": v} if v else None}
            elif typ == "url":
                out[name] = {"url": v or None}
        return out

    def from_page(self, page: dict) -> dict:
        p = page.get("properties", {})
        rec = {"_id": page["id"], "_edited": page.get("last_edited_time")}
        for k, (name, typ) in self.props.items():
            v = p.get(name)
            if v is None:
                rec[k] = None
            elif typ == "title":
                rec[k] = _plain(v.get("title")) or None
            elif typ == "rich_text":
                rec[k] = _plain(v.get("rich_text")) or None
            elif typ == "date":
                rec[k] = (v.get("date") or {}).get("start")
            elif typ == "select":
                rec[k] = (v.get("select") or {}).get("name")
            elif typ == "url":
                rec[k] = v.get("url")
        return rec

    # ------------------------------------------------------------------ reads
    def _query_all(self, body: dict) -> list[dict]:
        out, cursor, seen = [], None, set()
        for _ in range(self.max_pages):
            q = dict(body, page_size=self.page_size)
            if cursor:
                q["start_cursor"] = cursor
            try:
                r = self._call("POST", f"data_sources/{self.ds}/query", q)
            except TransportError as e:
                raise IncompleteRead(f"query failed after {len(out)} rows: {e}") from None
            if r.get("object") != "list" or not isinstance(r.get("results"), list):
                raise IncompleteRead("query returned an unexpected shape")
            if r.get("request_status"):
                raise IncompleteRead(f"query capped by Notion: {r['request_status']}")
            out.extend(x for x in r["results"] if not (x.get("in_trash") or x.get("archived")))
            if not r.get("has_more"):
                return out
            cursor = r.get("next_cursor")
            if not cursor or cursor in seen:
                raise IncompleteRead(f"has_more without a usable next_cursor after {len(out)} rows")
            seen.add(cursor)
        raise IncompleteRead(f"more than {self.max_pages} pages; refusing to act on a partial board")

    def list_items(self) -> list[dict]:
        return [self.from_page(p) for p in self._query_all({})]

    def find_by_source_key(self, key: str) -> list[dict]:
        name = self.props["source_key"][0]
        rows = [self.from_page(p) for p in
                self._query_all({"filter": {"property": name, "rich_text": {"equals": key}}})]
        return [r for r in rows if r.get("source_key") == key]   # re-check: never trust a server filter alone

    def get_item(self, rid: str) -> dict:
        try:
            return self.from_page(self._call("GET", f"pages/{rid}"))
        except TransportError as e:
            raise StoreError(f"read-back failed for {rid}: {e}") from None

    # ------------------------------------------------------------------ writes
    def create_item(self, fields: dict) -> dict:
        self._check_write(fields)
        body = {"parent": {"type": "data_source_id", "data_source_id": self.ds},
                "properties": self.to_props(fields)}
        key = fields.get("source_key")
        try:
            page = self._call("POST", "pages", body, retry_ambiguous=False)
        except TransportError as e:
            if not (e.status is None or e.status >= 500) or not key:
                raise StoreError(f"create failed: {e}") from None
            # Ambiguous failure: the page may exist. Look for it by key before any retry.
            found = self.find_by_source_key(key)
            if len(found) == 1:
                return found[0]
            if found:
                raise StoreError(f"create ambiguous and {len(found)} rows share key {key}") from None
            page = self._call("POST", "pages", body, retry_ambiguous=False)
        return self.from_page(page)

    def update_item(self, rid: str, fields: dict) -> dict:
        self._check_write(fields)
        if "agent_update" in fields and fields["agent_update"] and len(fields["agent_update"]) > AGENT_UPDATE_KEEP:
            fields = dict(fields, agent_update="..." + fields["agent_update"][-AGENT_UPDATE_KEEP:])
        try:
            page = self._call("PATCH", f"pages/{rid}", {"properties": self.to_props(fields)})
        except TransportError as e:
            raise StoreError(f"update failed for {rid}: {e}") from None
        return self.from_page(page)

    # ------------------------------------------------------------------ schema
    def schema_problems(self) -> list[str]:
        try:
            ds = self._call("GET", f"data_sources/{self.ds}")
        except TransportError as e:
            return [f"cannot read data source: {e}"]
        have = {name: v.get("type") for name, v in (ds.get("properties") or {}).items()}
        probs = []
        for k, (name, typ) in self.props.items():
            if name not in have:
                probs.append(f"missing property {name!r} ({typ}) for {k}")
            elif have[name] != typ:
                probs.append(f"property {name!r} is {have[name]}, expected {typ}")
        return probs


def schema_properties(props: dict | None = None) -> dict:
    """Property schema for a new database, in the create-database `initial_data_source` shape."""
    m = dict(DEFAULT_PROPERTIES)
    for k, v in (props or {}).items():
        m[k] = (v, m[k][1])
    out = {}
    for k, (name, typ) in m.items():
        if typ == "select" and k == "status":
            out[name] = {"select": {"options": [{"name": n, "color": c} for n, c in STATUS_OPTIONS]}}
        else:
            out[name] = {typ: {}}
    return out


def bootstrap_body(parent_page_id: str, title: str, props: dict | None = None) -> dict:
    return {"parent": {"type": "page_id", "page_id": parent_page_id},
            "title": [{"type": "text", "text": {"content": title}}],
            "initial_data_source": {"properties": schema_properties(props)}}


def bootstrap(transport, parent_page_id: str, title: str, execute: bool, props: dict | None = None) -> dict:
    """Create the board database. Dry run returns the request body only. Execute reads the schema back."""
    body = bootstrap_body(parent_page_id, title, props)
    if not execute:
        return {"dry_run": True, "request": {"method": "POST", "path": "databases", "body": body}}
    db = transport("POST", "databases", body)
    sources = db.get("data_sources") or []
    if len(sources) != 1:
        raise StoreError(f"expected one data source on the new database, got {len(sources)}")
    ds_id = sources[0]["id"]
    store = NotionStore(ds_id, transport)
    probs = store.schema_problems()
    return {"dry_run": False, "database_id": db.get("id"), "data_source_id": ds_id,
            "url": db.get("url"), "schema_problems": probs}


__all__ = ["NotionStore", "UrllibTransport", "TransportError", "bootstrap", "bootstrap_body",
           "schema_properties", "DEFAULT_PROPERTIES", "GUARDED_FIELDS", "WriteBlocked"]
