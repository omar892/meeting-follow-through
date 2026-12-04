"""Fictional end-to-end demo on the offline local store. Prints every command and its real output."""
from __future__ import annotations

import contextlib
import io
import os
import re
import shutil
import tempfile
from importlib import resources

from .adapters.local import LocalStore


def _data_dir() -> str:
    return str(resources.files("meeting_follow_through") / "demo_data")


def run_demo(target: str | None = None) -> int:
    from .cli import main
    work = target or tempfile.mkdtemp(prefix="mft-demo-")
    os.makedirs(work, exist_ok=True)
    src = _data_dir()
    for name in os.listdir(src):
        if not name.startswith((".", "__")):
            shutil.copy(os.path.join(src, name), work)
    cfg = os.path.join(work, "config.json")
    print(f"# Demo workspace: {work} (fictional data, offline local store, nothing leaves this machine)\n")
    last = {"out": ""}

    def run(*argv, today=None, note=None):
        if note:
            print(f"## {note}")
        shown = " ".join(a if " " not in a else repr(a) for a in argv)
        print(f"$ mft {shown}" + (f"   (MFT_TODAY={today})" if today else ""))
        buf = io.StringIO()
        env_old = os.environ.get("MFT_TODAY")
        if today:
            os.environ["MFT_TODAY"] = today
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                code = main(["--config", cfg, *argv])
        finally:
            if today:
                if env_old is None:
                    os.environ.pop("MFT_TODAY", None)
                else:
                    os.environ["MFT_TODAY"] = env_old
        out = buf.getvalue().rstrip()
        print(out + (f"\n[exit {code}]" if code else "") + "\n")
        last["out"] = out
        return code

    def version() -> str:
        return re.search(r"\bv([0-9a-f]{6})\b", last["out"])[1]

    j = lambda n: os.path.join(work, n)   # noqa: E731
    run("ingest", "notes", j("garden-committee-2026-12-01.md"), "--title", "Garden committee",
        "--date", "2026-12-01", "--source-id", "garden-2026-12-01", note="1. Ingest meeting notes with provenance")
    run("extract", "garden-2026-12-01", "--from", j("extraction-committee.json"),
        note="2. Validate the host model's extraction (the JSON stands in for the host agent's model reply)")
    run("review", note="3. Numbered review list for chat")
    v = version()
    run("reply", "1 skip; 6 Lee; ok", "--by", "Dana Ortiz", "--version", v, today="2026-12-01",
        note="4. Reviewer replies in chat: skip 1, give 6 to Lee, approve the rest")
    run("apply", today="2026-12-01", note="5. Dry run first")
    run("apply", "--execute", today="2026-12-01", note="6. Apply with read-back")
    run("apply", "--execute", today="2026-12-01", note="7. Re-run apply: no duplicates")
    run("brief", today="2026-12-02", note="8. Daily brief, first appearance")
    run("brief", today="2026-12-02", note="9. Same day again: already-shown items are suppressed")

    print("## 10. A person edits the board by hand: newsletter owner changed to Priya Nair")
    store = LocalStore(os.path.join(work, "mft-data", "board.json"))
    rid = next(r["_id"] for r in store.list_items() if r["item_id"] == "MFT-0006")
    store.human_edit(rid, owner="Priya Nair", human_notes="Priya has the template")
    print("(simulated human edit on the board)\n")

    run("ingest", "chat", j("garden-chat-2026-12-03.jsonl"), "--title", "Garden chat",
        "--source-id", "garden-chat-2026-12-03", note="11. Ingest a chat export")
    run("extract", "garden-chat-2026-12-03", "--from", j("extraction-chat.json"),
        note="12. Validate: one completion has proof, one does not")
    run("review", note="13. Reconcile against the board: two conflicts, a fill-in, a new item, a completion")
    v2 = version()
    run("reply", "ok", "--by", "Dana Ortiz", "--version", v, today="2026-12-03",
        note="14. A reply to the old list is refused (stale)")
    run("reply", "ok", "--by", "Lee Chen", "--version", v2, today="2026-12-03",
        note="15. A non-approver cannot approve")
    run("reply", "ok", "--by", "Dana Ortiz", "--version", v2, today="2026-12-03",
        note="16. Blanket ok skips the conflict, which needs an explicit choice")
    v3 = version()
    conflicts = "; ".join(f"{n} use new" for n in conflict_numbers(work))
    run("reply", conflicts, "--by", "Dana", "--version", v3, today="2026-12-03",
        note="17. Reviewer takes the newer notes for both conflicts (a person's board edit still wins)")
    run("apply", "--execute", today="2026-12-03", note="18. Apply")
    run("done", "MFT-0004", "--source", "garden-chat-2026-12-03", "--line", "4", "--by", "Lee Chen", "--execute",
        today="2026-12-03", note="19. Completion without proof is refused")
    run("progress", "MFT-0003", "--note", "Sheet draft shared with the team", "--by", "Dana Ortiz", "--execute",
        today="2026-12-03", note="20. Progress note from chat")
    run("brief", today="2026-12-03", note="21. Next day's brief: due today/tomorrow, changes, closures")
    run("brief", today="2026-12-03", note="22. Again: only the due-tomorrow reminder repeats")
    run("draft", "garden-2026-12-01", note="23. Follow-up message draft (written to a file, never sent)")

    print("## Final board (local store)")
    for r in LocalStore(os.path.join(work, "mft-data", "board.json")).list_items():
        print(f"{r['item_id']} | {r['status']} | {r.get('owner') or '-'} | {r.get('due') or '-'} | {r['title']}"
              + (f" | notes: {r['human_notes']}" if r.get("human_notes") else ""))
    return 0


def conflict_numbers(work: str) -> list[int]:
    import json
    with open(os.path.join(work, "mft-data", "state.json"), encoding="utf-8") as f:
        st = json.load(f)
    return [e["n"] for e in st["proposal"]["entries"] if e["op"] == "conflict"]
