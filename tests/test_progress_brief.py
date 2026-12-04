"""Evidence-based completion, progress authorization, and the daily brief's suppression rules."""
import datetime as dt

from helpers import STD_ITEMS, Workspace, item

from meeting_follow_through import engine
from meeting_follow_through.brief import render_brief
from meeting_follow_through.state import State


class Completion(Workspace):
    def setUp(self):
        super().setUp()
        self.filed(STD_ITEMS)

    def done(self, item_id, sid, lines, quote=None, by="Dana Ortiz"):
        with State(self.cfg.state_dir) as s:
            msg = engine.complete(s, self.cfg, self.store, item_id, sid, lines, quote, by, True, "2026-12-03")
            s.save()
            return msg

    def test_completion_with_proof(self):
        self.chat([{"ts": "2026-12-03T09:00:00Z", "author": "Priya Nair", "text": "Sent the vendor list to everyone."}])
        self.assertIn("Done (read back ok)", self.done("MFT-0001", "chat-1", [1], by="Priya Nair"))
        r = self.board()["MFT-0001"]
        self.assertEqual(r["status"], "Done")
        self.assertIn("Sent the vendor list", r["evidence"])

    def test_completion_without_completion_words_is_refused(self):
        self.chat([{"ts": "2026-12-03T09:00:00Z", "author": "Priya Nair", "text": "Working on the vendor list."}])
        self.assertIn("REFUSED", self.done("MFT-0001", "chat-1", [1]))
        self.assertEqual(self.board()["MFT-0001"]["status"], "Open")

    def test_quote_not_in_line_is_refused(self):
        self.chat([{"ts": "2026-12-03T09:00:00Z", "author": "Priya Nair", "text": "Working on it."}])
        self.assertIn("REFUSED", self.done("MFT-0001", "chat-1", [1], quote="Vendor list sent."))

    def test_evidence_older_than_the_item_is_refused(self):
        self.chat([{"ts": "2026-11-20T09:00:00Z", "author": "Priya Nair", "text": "Sent the vendor list."}], sid="old")
        self.assertIn("predates", self.done("MFT-0001", "old", [1]))

    def test_unknown_source_and_unauthorized_closer(self):
        self.assertIn("no ingested source", self.done("MFT-0001", "nope", [1]))
        self.chat([{"ts": "2026-12-03T09:00:00Z", "author": "Priya Nair", "text": "Sent the vendor list."}])
        self.assertIn("neither the owner", self.done("MFT-0001", "chat-1", [1], by="Lee Chen"))

    def test_model_claimed_completion_needs_proof_and_review(self):
        self.chat([{"ts": "2026-12-03T09:00:00Z", "author": "Sam Okafor", "text": "Hall is booked, confirmation attached."},
                   {"ts": "2026-12-03T09:05:00Z", "author": "Priya Nair", "text": "Still chasing two vendors."}])
        res = self.extract("chat-1", [], completions=[
            {"item_id": "MFT-0002", "lines": [1], "quote": "Hall is booked"},
            {"item_id": "MFT-0001", "lines": [2], "quote": "Vendor list sent"},
            {"item_id": "MFT-0077", "lines": [1], "quote": "Hall is booked"}])
        self.assertEqual(len(res["completions"]), 1)
        self.assertEqual(len(res["rejected"]), 2)
        p, text = self.review()
        self.assertIn("close MFT-0002", text)
        self.assertEqual(self.board()["MFT-0002"]["status"], "Open")     # not closed until approved
        self.reply("ok", today="2026-12-03")
        self.apply(today="2026-12-03")
        self.assertEqual(self.board()["MFT-0002"]["status"], "Done")
        self.assertEqual(self.board()["MFT-0001"]["status"], "Open")

    def test_person_reopened_item_is_not_closed_by_agent(self):
        rid = self.board()["MFT-0001"]["_id"]
        self.store.human_edit(rid, status="Waiting")
        self.chat([{"ts": "2026-12-03T09:00:00Z", "author": "Priya Nair", "text": "Sent the vendor list."}])
        self.assertIn("NOT CLOSED", self.done("MFT-0001", "chat-1", [1]))
        self.assertEqual(self.board()["MFT-0001"]["status"], "Waiting")

    def test_progress_by_owner_or_approver_only(self):
        with State(self.cfg.state_dir) as s:
            self.assertIn("REFUSED", engine.progress(s, self.cfg, self.store, "MFT-0001", "x", "Sam Okafor", True, "2026-12-02"))
            self.assertIn("updated", engine.progress(s, self.cfg, self.store, "MFT-0001", "list half done",
                                                     "Priya", True, "2026-12-02"))
            s.save()
        r = self.board()["MFT-0001"]
        self.assertEqual(r["status"], "In progress")
        self.assertIn("list half done", r["agent_update"])
        self.assertIn("filed from", r["agent_update"])      # append-only: earlier history kept


class Brief(Workspace):
    def brief(self, today, record=True, max_per=5):
        with State(self.cfg.state_dir) as s:
            out = render_brief(s, self.store.list_items(), dt.date.fromisoformat(today), max_per, record)
            s.save()
            return out

    def test_first_appearance_then_suppressed(self):
        self.filed(STD_ITEMS)
        a = self.brief("2026-12-01")
        self.assertIn("**New (3)**", a)
        b = self.brief("2026-12-01")
        self.assertIn("Nothing new.", b)
        self.assertIn("3 open items unchanged", b)

    def test_due_today_or_tomorrow_repeats(self):
        self.filed(STD_ITEMS)
        self.brief("2026-12-01")
        for _ in range(2):
            out = self.brief("2026-12-03")               # vendor list due Fri Dec 4 = tomorrow
            self.assertIn("Due today or tomorrow (1)", out)
            self.assertIn("Send the vendor list", out)

    def test_overdue_shows_once(self):
        self.filed(STD_ITEMS)
        self.brief("2026-12-01")
        self.assertIn("**Overdue (1)**", self.brief("2026-12-06"))
        self.assertNotIn("Overdue", self.brief("2026-12-06"))

    def test_changes_and_closures_show_once(self):
        self.filed(STD_ITEMS)
        self.brief("2026-12-01")
        rid = self.board()["MFT-0002"]["_id"]
        self.store.human_edit(rid, owner="Lee Chen")
        rid1 = self.board()["MFT-0003"]["_id"]
        self.store.human_edit(rid1, status="Done")
        out = self.brief("2026-12-02")
        self.assertIn("**Changed (1)**", out)
        self.assertIn("**Closed (1)**", out)
        again = self.brief("2026-12-02")
        self.assertNotIn("Changed", again)
        self.assertNotIn("Closed", again)

    def test_items_over_the_cap_are_not_marked_seen(self):
        self.filed(STD_ITEMS)
        out = self.brief("2026-12-01", max_per=2)
        self.assertIn("1 more, next brief", out)
        nxt = self.brief("2026-12-01", max_per=2)
        self.assertIn("**New (1)**", nxt)

    def test_dry_run_records_nothing(self):
        self.filed(STD_ITEMS)
        self.brief("2026-12-01", record=False)
        self.assertIn("**New (3)**", self.brief("2026-12-01"))

    def test_missing_owner_and_date_are_visible(self):
        self.filed([item("Refresh the sign-up form", [5], ["Someone needs to refresh the sign-up form."])])
        out = self.brief("2026-12-01")
        self.assertIn("**No owner** Refresh the sign-up form (MFT-0001, no date)", out)
