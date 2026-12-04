"""Extraction grounding: fabricated quotes, owners and dates; deadline words; uncovered lines."""
from helpers import NOTES, Workspace, item

from meeting_follow_through.dates import resolve_due
from meeting_follow_through.extract import ExtractionError, parse_reply


class Grounding(Workspace):
    def setUp(self):
        super().setUp()
        self.notes()

    def one(self, it, **kw):
        res = self.extract("ops-1", [it], **kw)
        return res

    def test_fabricated_quote_is_dropped(self):
        res = self.one(item("Confirm insurance", [3], ["Priya confirmed the insurance"], "Priya"))
        self.assertEqual(res["accepted"], [])
        self.assertIn("possible fabrication", res["rejected"][0]["reason"])

    def test_quote_must_come_from_the_cited_line_not_elsewhere(self):
        res = self.one(item("Book the hall", [3], ["Sam to book the hall, due Dec 10."], "Sam"))
        self.assertEqual(res["accepted"], [])

    def test_missing_or_blank_lines_are_dropped(self):
        self.assertEqual(self.one(item("X task", [99], ["x"]))["accepted"], [])
        self.assertEqual(self.one(item("X task", [], ["x"]))["accepted"], [])

    def test_no_quotes_is_dropped(self):
        self.assertEqual(self.one(item("Send the vendor list", [3], []))["accepted"], [])

    def test_owner_not_in_cited_lines_is_blanked(self):
        res = self.one(item("Refresh the sign-up form", [5], ["Someone needs to refresh the sign-up form."], "Lee"))
        c = res["accepted"][0]
        self.assertIsNone(c["owner"])
        self.assertTrue(any("not named as the doer" in i for i in c["issues"]))

    def test_owner_not_on_roster_is_blanked(self):
        res = self.one(item("Send the vendor list", [3], ["Priya will send the vendor list"], "Morgan"))
        self.assertIsNone(res["accepted"][0]["owner"])
        self.assertIn("not on the roster", res["accepted"][0]["issues"][0])

    def test_object_of_verb_is_not_the_owner(self):
        res = self.one(item("Email the hall contract", [6], ["Email Sam the hall contract."], "Sam"))
        self.assertIsNone(res["accepted"][0]["owner"])

    def test_missing_owner_stays_unresolved(self):
        res = self.one(item("Refresh the sign-up form", [5], ["Someone needs to refresh the sign-up form."], None))
        self.assertIsNone(res["accepted"][0]["owner"])
        self.assertEqual(res["accepted"][0]["issues"], [])

    def test_alias_resolves_to_roster_name(self):
        res = self.one(item("Send the vendor list", [3], ["Priya will send the vendor list"], "priya"))
        self.assertEqual(res["accepted"][0]["owner"], "Priya Nair")

    def test_event_date_is_not_a_due_date(self):
        res = self.one(item("Prepare the fair", [7], ["The fair is on Saturday."], None, "on Saturday"))
        c = res["accepted"][0]
        self.assertIsNone(c["due"])
        self.assertIn("no deadline word", c["issues"][0])

    def test_fabricated_due_words_are_blanked(self):
        res = self.one(item("Book the hall", [4], ["Sam to book the hall"], "Sam", "by Thursday"))
        self.assertIsNone(res["accepted"][0]["due"])
        self.assertIn("not in the cited lines", res["accepted"][0]["issues"][0])

    def test_due_is_computed_by_script_from_meeting_date(self):
        res = self.one(item("Send the vendor list", [3], ["Priya will send the vendor list by Friday."],
                            "Priya", "by Friday"))
        self.assertEqual(res["accepted"][0]["due"], "2026-12-04")   # meeting Tue Dec 1

    def test_uncovered_commitment_lines_are_reported(self):
        res = self.one(item("Send the vendor list", [3], ["Priya will send the vendor list"], "Priya"))
        self.assertTrue(res["warnings"] and "L4" in res["warnings"][0] and "L8" in res["warnings"][0])
        res = self.one(item("Send the vendor list", [3], ["Priya will send the vendor list"], "Priya"),
                       not_tasks=[{"line": 4, "reason": "x"}, {"line": 5, "reason": "x"}, {"line": 8, "reason": "x"}])
        self.assertEqual(res["warnings"], [])

    def test_chat_author_first_person_counts_as_owner(self):
        self.chat([{"ts": "2026-12-02T10:00:00Z", "author": "Lee Chen", "text": "I'll fix the gate by Thursday."}])
        res = self.extract("chat-1", [item("Fix the gate", [1], ["I'll fix the gate by Thursday."], "Lee", "by Thursday")])
        self.assertEqual(res["accepted"][0]["owner"], "Lee Chen")
        self.assertEqual(res["accepted"][0]["due"], "2026-12-03")

    def test_chat_other_author_cannot_be_owner_without_name(self):
        self.chat([{"ts": "2026-12-02T10:00:00Z", "author": "Lee Chen", "text": "I'll fix the gate."}])
        res = self.extract("chat-1", [item("Fix the gate", [1], ["I'll fix the gate."], "Sam")])
        self.assertIsNone(res["accepted"][0]["owner"])

    def test_reply_parsing_rejects_non_json_and_bad_shape(self):
        with self.assertRaises(ExtractionError):
            parse_reply("Here are the items: ...")
        with self.assertRaises(ExtractionError):
            parse_reply('{"source_id": "x", "items": [{"title": "a"}], "not_tasks": []}')
        ok = parse_reply('```json\n{"source_id": "x", "items": [], "not_tasks": []}\n```')
        self.assertEqual(ok["items"], [])


class Dates(Workspace):
    def test_resolution(self):
        self.assertEqual(resolve_due("by Friday", "2026-12-04")[0], "2026-12-11")      # Friday -> next Friday
        self.assertEqual(resolve_due("by next Monday", "2026-12-01")[0], "2026-12-07")
        self.assertEqual(resolve_due("by tomorrow", "2026-12-01")[0], "2026-12-02")
        self.assertEqual(resolve_due("by end of week", "2026-12-01")[0], "2026-12-04")
        self.assertEqual(resolve_due("due Jan 5", "2026-12-01")[0], "2027-01-05")       # rolls the year
        self.assertEqual(resolve_due("by 2026-12-20", "2026-12-01")[0], "2026-12-20")
        self.assertEqual(resolve_due("by 12/15", "2026-12-01")[0], "2026-12-15")
        d, notes = resolve_due("by next sprint", "2026-12-01")
        self.assertIsNone(d)
        self.assertIn("without a date", notes[0])

    def test_weekday_and_date_disagree(self):
        d, notes = resolve_due("by Friday 7 December", "2026-12-01")   # Dec 7 2026 is a Monday
        self.assertEqual(d, "2026-12-04")
        self.assertIn("is a Monday", notes[0])


class Sources(Workspace):
    def test_reingest_same_content_is_noop_and_changed_needs_replace(self):
        _, how = self.notes()
        self.assertEqual(how, "new")
        _, how = self.notes()
        self.assertEqual(how, "unchanged")
        from meeting_follow_through.sources import SourceError
        with self.assertRaises(SourceError):
            self.notes(NOTES + "- extra line\n")
        _, how = self.notes(NOTES + "- extra line\n", replace=True)
        self.assertEqual(how, "replaced")

    def test_replace_supersedes_pending_candidates(self):
        self.notes()
        self.extract("ops-1", [item("Send the vendor list", [3], ["Priya will send the vendor list"], "Priya")])
        self.notes(NOTES + "- extra\n", replace=True)
        states = {c["state"] for c in self.state()["candidates"].values()}
        self.assertEqual(states, {"superseded"})
