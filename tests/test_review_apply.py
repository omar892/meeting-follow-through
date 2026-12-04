"""Reconcile, numbered review, authorization, stale approvals, journaled apply, human-field preservation."""
import datetime as dt

from helpers import NOTES, STD_ITEMS, Workspace, item

from meeting_follow_through import engine
from meeting_follow_through.adapters.base import StoreError, WriteBlocked
from meeting_follow_through.adapters.local import LocalStore
from meeting_follow_through.state import State


class Dedupe(Workspace):
    def test_rerun_same_extraction_creates_nothing_new(self):
        self.filed(STD_ITEMS)
        self.assertEqual(len(self.board()), 3)
        self.extract("ops-1", STD_ITEMS)        # same keys -> ignored
        p, _ = self.review()
        self.assertEqual(p["entries"], [])
        self.apply()
        self.assertEqual(len(self.board()), 3)

    def test_reworded_rerun_of_same_lines_is_a_duplicate(self):
        self.filed(STD_ITEMS)
        self.extract("ops-1", [item("Email out the vendor list", [3], ["Priya will send the vendor list"], "Priya")])
        p, _ = self.review()
        self.assertEqual(p["entries"], [])
        self.assertTrue(any("same lines" in i for i in p["info"]))

    def test_same_task_from_new_source_with_nothing_new_is_not_refiled(self):
        self.filed(STD_ITEMS)
        self.chat([{"ts": "2026-12-02T09:00:00Z", "author": "Sam Okafor", "text": "Reminder: Sam to book the hall."}])
        self.extract("chat-1", [item("Book the hall", [1], ["Sam to book the hall"], "Sam")])
        p, _ = self.review()
        self.assertEqual(p["entries"], [])

    def test_apply_twice_is_a_noop(self):
        self.filed(STD_ITEMS)
        out = self.apply()
        self.assertEqual(out, ["nothing pending: every approved item is already applied"])
        self.assertEqual(len(self.board()), 3)

    def test_partial_failure_resumes_without_duplicates(self):
        self.notes()
        self.extract("ops-1", STD_ITEMS)
        self.review()
        self.reply("ok")

        class Flaky(LocalStore):
            n = 0

            def create_item(self, fields):
                Flaky.n += 1
                if Flaky.n == 2:
                    raise StoreError("network down")
                return super().create_item(fields)
        flaky = Flaky(self.store.path)
        out = self.apply(store=flaky)
        self.assertTrue(any("FAILED" in o for o in out))
        self.assertEqual(len(self.board()), 1)
        self.apply()
        self.assertEqual(sorted(self.board()), ["MFT-0001", "MFT-0002", "MFT-0003"])

    def test_crash_after_remote_create_adopts_the_row(self):
        self.notes()
        self.extract("ops-1", STD_ITEMS[:1])
        self.review()
        self.reply("ok")

        class LostReply(LocalStore):
            def create_item(self, fields):
                super().create_item(fields)
                raise StoreError("timeout after write")
        self.apply(store=LostReply(self.store.path))
        out = self.apply()
        self.assertIn("adopted existing row", out[0])
        self.assertEqual(len(self.store.list_items()), 1)


class Conflicts(Workspace):
    def test_board_conflict_needs_explicit_choice(self):
        self.filed(STD_ITEMS)
        self.chat([{"ts": "2026-12-03T09:00:00Z", "author": "Sam Okafor", "text": "I'll book the hall by Dec 12."}])
        self.extract("chat-1", [item("Book the hall", [1], ["I'll book the hall by Dec 12."], "Sam", "by Dec 12")])
        p, text = self.review()
        e = p["entries"][0]
        self.assertEqual(e["op"], "conflict")
        self.assertTrue(e["blocking"])
        self.assertIn("notes disagree", text)
        out = self.reply("ok")
        self.assertIn("still needs a decision: 1", out[-2])
        with self.assertRaises(engine.ReviewError):
            self.reply("1 ok")                         # conflicts need keep / use new
        self.reply("1 keep")
        self.apply()
        hall = self.board()["MFT-0002"]
        self.assertEqual(hall["due"], "2026-12-10")
        self.assertIn("notes disagree", hall["agent_update"])

    def test_use_new_updates_board(self):
        self.filed(STD_ITEMS)
        self.chat([{"ts": "2026-12-03T09:00:00Z", "author": "Sam Okafor", "text": "I'll book the hall by Dec 12."}])
        self.extract("chat-1", [item("Book the hall", [1], ["I'll book the hall by Dec 12."], "Sam", "by Dec 12")])
        self.review()
        self.reply("1 use new")
        self.apply()
        self.assertEqual(self.board()["MFT-0002"]["due"], "2026-12-12")

    def test_contradiction_inside_one_batch_blocks_both(self):
        self.notes(NOTES + "- Priya will send the vendor list by Monday.\n")
        self.extract("ops-1", [
            item("Send the vendor list", [3], ["Priya will send the vendor list by Friday."], "Priya", "by Friday"),
            item("Send the vendor list", [9], ["Priya will send the vendor list by Monday."], "Priya", "by Monday")])
        p, _ = self.review()
        self.assertEqual([e["blocking"] for e in p["entries"]], [True, True])
        self.reply("ok")
        self.apply()
        self.assertEqual(self.board(), {})            # nothing filed on a blanket ok
        self.reply("1 ok; 2 skip")
        self.apply()
        self.assertEqual(self.board()["MFT-0001"]["due"], "2026-12-04")

    def test_fill_in_update_only_fills_empty_fields(self):
        self.filed([item("Refresh the sign-up form", [5], ["Someone needs to refresh the sign-up form."])])
        self.chat([{"ts": "2026-12-03T09:00:00Z", "author": "Lee Chen", "text": "I'll refresh the sign-up form by Friday."}])
        self.extract("chat-1", [item("Refresh the sign-up form", [1], ["I'll refresh the sign-up form by Friday."],
                                     "Lee", "by Friday")])
        p, _ = self.review()
        self.assertEqual(p["entries"][0]["op"], "update")
        self.reply("ok")
        self.apply()
        r = self.board()["MFT-0001"]
        self.assertEqual((r["owner"], r["due"]), ("Lee Chen", "2026-12-04"))

    def test_possible_duplicate_is_never_auto_skipped(self):
        self.filed([STD_ITEMS[1]])
        self.chat([{"ts": "2026-12-03T09:00:00Z", "author": "Sam Okafor", "text": "I'll book the hall caterer."}])
        self.extract("chat-1", [item("Book the hall caterer", [1], ["I'll book the hall caterer."], "Sam")])
        p, text = self.review()
        self.assertEqual(len(p["entries"]), 1)
        self.assertIn("maybe the same as MFT-0001", text)
        self.assertTrue(p["entries"][0]["blocking"])


class Approval(Workspace):
    def setUp(self):
        super().setUp()
        self.notes()
        self.extract("ops-1", STD_ITEMS)
        self.review()

    def test_nothing_is_written_without_approval(self):
        out = self.apply()
        self.assertEqual(self.board(), {})
        self.assertTrue(all("waiting for a decision" in o for o in out))

    def test_non_approver_cannot_approve(self):
        with self.assertRaises(engine.ReviewError):
            self.reply("ok", by="Sam Okafor")
        with self.assertRaises(engine.ReviewError):
            self.reply("ok", by="Someone Else")
        self.assertEqual(self.state()["decisions"], {})

    def test_stale_version_is_refused(self):
        with self.assertRaises(engine.ReviewError) as e:
            self.reply("ok", version="abc123")
        self.assertIn("stale", str(e.exception))

    def test_edit_after_approval_makes_approval_stale(self):
        self.reply("ok")
        with State(self.cfg.state_dir) as s:     # content changes after approval (e.g. re-extraction edit)
            s.data["proposal"]["entries"][0]["title"] = "Send a different list"
            s.data["proposal"]["entries"][0]["hash"] = engine.entry_hash(s.data["proposal"]["entries"][0])
            s.save()
        out = self.apply()
        self.assertIn("approval is stale", out[0])
        self.assertEqual(len(self.board()), 2)

    def test_old_approvals_expire(self):
        self.reply("ok")
        with State(self.cfg.state_dir) as s:
            old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=100)).replace(microsecond=0).isoformat()
            for d in s.data["decisions"].values():
                d["at"] = old
            s.save()
        out = self.apply(ttl=72)
        self.assertTrue(all("old" in o for o in out))
        self.assertEqual(self.board(), {})

    def test_approver_removed_from_config_blocks_apply(self):
        self.reply("ok")
        self.write_cfg({"state_dir": "data", "roster": [{"name": "Dana Ortiz"}, {"name": "Priya Nair"}],
                        "approvers": ["Priya Nair"]})
        out = self.apply()
        self.assertTrue(all("no longer an approver" in o for o in out))

    def test_excluded_items_are_kept_in_history_not_written(self):
        out = self.reply("ok except 2")
        self.assertIn("2: skip", out)
        self.apply()
        self.assertEqual(len(self.board()), 2)
        st = self.state()
        ex = [c for c in st["candidates"].values() if c["state"] == "excluded"]
        self.assertEqual(len(ex), 1)
        self.assertEqual(ex[0]["title"], "Book the hall")
        self.assertEqual([j["status"] for j in st["journal"].values()].count("excluded"), 1)

    def test_reply_is_all_or_nothing(self):
        with self.assertRaises(engine.ReviewError):
            self.reply("1 skip; 2 Morgan")             # Morgan is not on the roster
        with self.assertRaises(engine.ReviewError):
            self.reply("ok; 9 skip")                   # no item 9
        with self.assertRaises(engine.ReviewError):
            self.reply("please do whatever")
        self.assertEqual(self.state()["decisions"], {})

    def test_assignment_and_due_edits(self):
        out = self.reply("2 mine; 3 due Dec 20; 1 Lee; ok")
        self.assertIn("2: owner -> Dana Ortiz", out)
        self.apply()
        b = self.board()
        self.assertEqual(b["MFT-0001"]["owner"], "Lee Chen")
        self.assertEqual(b["MFT-0002"]["owner"], "Dana Ortiz")
        self.assertEqual(b["MFT-0003"]["due"], "2026-12-20")

    def test_dry_run_writes_nothing(self):
        self.reply("ok")
        out = self.apply(execute=False, store=LocalStore(self.store.path, allow_writes=False))
        self.assertIn("dry run", out[-1])
        self.assertEqual(self.board(), {})

    def test_read_only_store_blocks_writes(self):
        ro = LocalStore(self.store.path, allow_writes=False)
        with self.assertRaises(WriteBlocked):
            ro.create_item({"title": "x"})


class HumanFields(Workspace):
    def test_human_owner_edit_survives_use_new(self):
        self.filed(STD_ITEMS)
        rid = self.board()["MFT-0002"]["_id"]
        self.store.human_edit(rid, owner="Priya Nair", human_notes="Priya knows the venue")
        self.chat([{"ts": "2026-12-03T09:00:00Z", "author": "Sam Okafor", "text": "I'll book the hall by Dec 12."}])
        self.extract("chat-1", [item("Book the hall", [1], ["I'll book the hall by Dec 12."], "Sam", "by Dec 12")])
        self.review()
        self.reply("1 use new")
        out = self.apply()
        self.assertIn("kept human edits: owner", out[0])
        r = self.board()["MFT-0002"]
        self.assertEqual(r["owner"], "Priya Nair")
        self.assertEqual(r["human_notes"], "Priya knows the venue")
        self.assertEqual(r["due"], "2026-12-12")       # untouched field still updates

    def test_store_refuses_human_and_unknown_fields(self):
        with self.assertRaises(StoreError):
            self.store.create_item({"title": "x", "human_notes": "agent must not write this"})
        with self.assertRaises(StoreError):
            self.store.create_item({"title": "x", "Priority": "High"})

    def test_rows_made_outside_the_tool_are_not_overwritten(self):
        rec = self.store.create_item({"item_id": "MFT-0900", "title": "Book the hall", "owner": "Lee Chen",
                                      "status": "Open"})
        with State(self.cfg.state_dir) as s:
            s.data["items"]["MFT-0900"] = {"rid": rec["_id"], "source_id": "manual", "lines": [],
                                           "meeting_date": "2026-11-01"}
            s.save()
        self.notes()
        self.extract("ops-1", [STD_ITEMS[1]])
        p, _ = self.review()
        self.assertEqual(p["entries"][0]["op"], "conflict")
        self.reply("1 use new")
        out = self.apply()
        self.assertIn("set outside this tool", out[0])
        self.assertEqual(self.board()["MFT-0900"]["owner"], "Lee Chen")

    def test_unrelated_rows_untouched_and_nothing_deleted(self):
        other = self.store.create_item({"title": "Unrelated row someone keeps here", "status": "Waiting"})
        self.filed(STD_ITEMS)
        rows = {r["_id"]: r for r in self.store.list_items()}
        self.assertEqual(rows[other["_id"]]["title"], "Unrelated row someone keeps here")
        self.assertEqual(rows[other["_id"]]["status"], "Waiting")
        self.assertEqual(len(rows), 4)
