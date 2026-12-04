"""Notion adapter contract, exercised ONLY against a MOCKED TRANSPORT (tests/fake_notion.py).
These tests check request shapes, pagination, retries and safety rules. They do not touch Notion."""
import unittest

from fake_notion import FakeNotion
from helpers import STD_ITEMS, Workspace

from meeting_follow_through.adapters.base import IncompleteRead, StoreError, WriteBlocked
from meeting_follow_through.adapters.notion import (NotionStore, TransportError, bootstrap, bootstrap_body)


def mk(fake=None, **kw):
    fake = fake or FakeNotion()
    sleeps = []
    store = NotionStore(fake.ds_id, fake, allow_writes=True, sleep=sleeps.append, **kw)
    return fake, store, sleeps


class MockedNotionContract(unittest.TestCase):
    def test_create_request_shape(self):
        fake, store, _ = mk()
        rec = store.create_item({"item_id": "MFT-0001", "title": "Book the hall", "owner": "Sam Okafor",
                                 "due": "2026-12-10", "status": "Open", "source_key": "k1",
                                 "source_link": "https://chat.example.invalid/1"})
        m, path, body = fake.writes()[0]
        self.assertEqual((m, path), ("POST", "pages"))
        self.assertEqual(body["parent"], {"type": "data_source_id", "data_source_id": "ds-test"})
        p = body["properties"]
        self.assertEqual(p["Task"], {"title": [{"type": "text", "text": {"content": "Book the hall"}}]})
        self.assertEqual(p["Due"], {"date": {"start": "2026-12-10"}})
        self.assertEqual(p["Status"], {"select": {"name": "Open"}})
        self.assertEqual(p["Source Link"], {"url": "https://chat.example.invalid/1"})
        self.assertNotIn("Notes", p)
        self.assertEqual(store.get_item(rec["_id"])["owner"], "Sam Okafor")

    def test_long_text_is_chunked_at_2000(self):
        fake, store, _ = mk()
        rec = store.create_item({"title": "t", "evidence": "x" * 4500})
        parts = fake.writes()[0][2]["properties"]["Evidence"]["rich_text"]
        self.assertEqual([len(x["text"]["content"]) for x in parts], [2000, 2000, 500])
        self.assertEqual(len(store.get_item(rec["_id"])["evidence"]), 4500)

    def test_pagination_reads_every_page(self):
        fake, store, _ = mk(page_size=2)
        for i in range(5):
            store.create_item({"title": f"row {i}", "source_key": f"k{i}"})
        self.assertEqual(len(store.list_items()), 5)
        queries = [b for m, p, b in fake.log if p.endswith("/query")]
        self.assertEqual([q.get("start_cursor") for q in queries], [None, "2", "4"])

    def test_missing_cursor_fails_closed(self):
        fake, store, _ = mk(page_size=2)
        for i in range(5):
            store.create_item({"title": f"row {i}"})
        fake.drop_cursor_after_page = 2
        with self.assertRaises(IncompleteRead):
            store.list_items()

    def test_repeated_cursor_and_cap_fail_closed(self):
        fake, store, _ = mk(page_size=2)
        for i in range(5):
            store.create_item({"title": f"row {i}"})
        fake.repeat_cursor = True
        with self.assertRaises(IncompleteRead):
            store.list_items()
        fake.repeat_cursor = False
        fake.cap_results = True
        with self.assertRaises(IncompleteRead):
            store.list_items()

    def test_page_limit_fails_closed(self):
        fake, store, _ = mk(page_size=1, max_pages=3)
        for i in range(5):
            store.create_item({"title": f"row {i}"})
        with self.assertRaises(IncompleteRead):
            store.list_items()

    def test_error_mid_pagination_fails_closed(self):
        fake, store, sleeps = mk(page_size=2)
        for i in range(5):
            store.create_item({"title": f"row {i}"})

        def boom(m, p, b):
            if p.endswith("/query") and (b or {}).get("start_cursor") == "2":
                raise TransportError(400, "validation_error")
        fake.faults.append(boom)
        with self.assertRaises(IncompleteRead):
            store.list_items()

    def test_429_is_retried_with_retry_after(self):
        fake, store, sleeps = mk()
        n = {"left": 2}

        def limited(m, p, b):
            if p.endswith("/query") and n["left"]:
                n["left"] -= 1
                raise TransportError(429, "rate_limited", retry_after=3)
        fake.faults.append(limited)
        self.assertEqual(store.list_items(), [])
        self.assertEqual(sleeps, [3, 3])

    def test_ambiguous_create_checks_for_the_row_before_retrying(self):
        fake, store, _ = mk()
        fake.fail_after_create = 1
        rec = store.create_item({"title": "Book the hall", "source_key": "k-hall"})
        self.assertEqual(len(fake.pages), 1)               # no duplicate
        self.assertEqual(rec["source_key"], "k-hall")
        posts = [p for m, p, b in fake.log if m == "POST" and p == "pages"]
        self.assertEqual(len(posts), 1)

    def test_ambiguous_create_with_no_row_retries_once(self):
        fake, store, _ = mk()
        n = {"left": 1}

        def lost(m, p, b):
            if m == "POST" and p == "pages" and n["left"]:
                n["left"] -= 1
                raise TransportError(None, "network: timed out")
        fake.faults.append(lost)
        store.create_item({"title": "Book the hall", "source_key": "k-hall"})
        self.assertEqual(len(fake.pages), 1)

    def test_validation_error_is_not_retried(self):
        fake, store, _ = mk()

        def bad(m, p, b):
            if p == "pages":
                raise TransportError(400, "validation_error")
        fake.faults.append(bad)
        with self.assertRaises(StoreError):
            store.create_item({"title": "x", "source_key": "k"})
        self.assertEqual(len([1 for m, p, b in fake.log if p == "pages"]), 1)

    def test_server_filter_is_rechecked_client_side(self):
        fake, store, _ = mk()
        store.create_item({"title": "a", "source_key": "k-a"})
        store.create_item({"title": "b", "source_key": "k-b"})
        real_query = fake._query
        fake._query = lambda body: real_query({k: v for k, v in body.items() if k != "filter"})   # ignores filter
        self.assertEqual([r["title"] for r in store.find_by_source_key("k-b")], ["b"])

    def test_writes_blocked_without_allow_writes(self):
        fake = FakeNotion()
        store = NotionStore(fake.ds_id, fake, allow_writes=False)
        with self.assertRaises(WriteBlocked):
            store.create_item({"title": "x"})
        self.assertEqual(fake.writes(), [])

    def test_from_config_needs_both_flag_and_execute(self):
        import os
        os.environ["MFT_TEST_TOKEN"] = "placeholder-not-a-real-token"
        try:
            cfg = {"data_source_id": "ds", "token_env": "MFT_TEST_TOKEN", "allow_writes": False}
            self.assertFalse(NotionStore.from_config(cfg, allow_writes=True).allow_writes)
            cfg["allow_writes"] = True
            self.assertFalse(NotionStore.from_config(cfg, allow_writes=False).allow_writes)
            self.assertTrue(NotionStore.from_config(cfg, allow_writes=True).allow_writes)
        finally:
            del os.environ["MFT_TEST_TOKEN"]

    def test_never_deletes_or_trashes(self):
        fake, store, _ = mk()
        rec = store.create_item({"title": "x", "status": "Open"})
        store.update_item(rec["_id"], {"status": "Dropped"})
        for m, p, b in fake.log:
            self.assertNotEqual(m, "DELETE")
            self.assertNotIn("in_trash", b or {})
            self.assertNotIn("archived", b or {})

    def test_schema_check_and_bootstrap(self):
        fake, store, _ = mk()
        self.assertEqual(store.schema_problems(), [])
        del fake.schema["Due Quote"]
        fake.schema["Due"] = {"rich_text": {}}
        probs = store.schema_problems()
        self.assertTrue(any("Due Quote" in p for p in probs) and any("'Due' is rich_text" in p for p in probs))
        dry = bootstrap(None, "parent-page", "Board", execute=False)
        self.assertTrue(dry["dry_run"])
        body = bootstrap_body("parent-page", "Board")
        self.assertEqual(body["parent"], {"type": "page_id", "page_id": "parent-page"})
        self.assertIn("Status", body["initial_data_source"]["properties"])
        res = bootstrap(FakeNotion(), "parent-page", "Board", execute=True)
        self.assertEqual((res["data_source_id"], res["schema_problems"]), ("ds-test", []))


class EngineOnMockedNotion(Workspace):
    """Full review -> apply -> human edit -> brief cycle with the Notion adapter on the MOCKED transport."""

    def test_cycle(self):
        fake = FakeNotion()
        store = NotionStore(fake.ds_id, fake, allow_writes=True, sleep=lambda s: None, page_size=2)
        self.notes()
        self.extract("ops-1", STD_ITEMS, store=store)
        self.review(store=store)
        self.reply("ok")
        out = self.apply(store=store)
        self.assertTrue(all("read back ok" in o for o in out), out)
        self.assertEqual(len(fake.pages), 3)
        # a person edits Notes and Owner in Notion; the agent later fills a due date
        pid = next(p for p, v in fake.pages.items() if v["properties"]["Item ID"]["rich_text"][0]["plain_text"] == "MFT-0002")
        fake.human_set(pid, "Notes", {"rich_text": [{"type": "text", "text": {"content": "call first"}}]})
        fake.human_set(pid, "Owner", {"rich_text": [{"type": "text", "text": {"content": "Lee Chen"}}]})
        self.chat([{"ts": "2026-12-03T09:00:00Z", "author": "Sam Okafor", "text": "I'll book the hall by Dec 12."}])
        self.extract("chat-1", [{"title": "Book the hall", "kind": "action", "owner": "Sam", "due_quote": "by Dec 12",
                                 "lines": [1], "quotes": ["I'll book the hall by Dec 12."]}], store=store)
        self.review(store=store)
        self.reply("1 use new")
        out = self.apply(store=store)
        self.assertIn("kept human edits: owner", out[0])
        rec = store.get_item(pid)
        self.assertEqual((rec["owner"], rec["human_notes"], rec["due"]), ("Lee Chen", "call first", "2026-12-12"))
        patches = [b for m, p, b in fake.log if m == "PATCH"]
        for b in patches:
            self.assertNotIn("Notes", b["properties"])
        # incomplete read stops the brief
        fake.drop_cursor_after_page = 1
        code, out = self._brief_cli(store)
        self.assertIn("incomplete", out)

    def _brief_cli(self, store):
        from meeting_follow_through import cli
        orig = cli.get_store
        cli.get_store = lambda cfg, execute: store
        try:
            return self.cli("brief", today="2026-12-02")
        finally:
            cli.get_store = orig
