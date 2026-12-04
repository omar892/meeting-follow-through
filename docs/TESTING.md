# Testing record

Run 2026-12-04 from a clean temporary directory (fresh copy of the repo, fresh venv), no network.

## Commands
```bash
python3 -m venv venv && ./venv/bin/pip install ./repo
cd repo && ../venv/bin/python -m unittest discover -s tests -t tests      # Python 3.14.9
python3.11 -m unittest discover -s tests -t tests                         # Python 3.11.15
cd ../elsewhere && ../venv/bin/mft demo --dir ./demo
```

## Results
- Python 3.14.9: `Ran 87 tests ... OK`
- Python 3.11.15: `Ran 87 tests ... OK`
- Also run with `-W error::ResourceWarning`: OK
- `mft demo` from the installed package: exit 0; output identical to `docs/demo-output.txt` apart from the temp path.

## What is covered (87 tests)
- `test_grounding.py` (20): fabricated quotes, quotes from the wrong line, missing/blank lines, no quotes;
  owners not in cited lines, not on the roster, object-of-verb names, aliases, chat first person; event date vs
  due date, fabricated due words, script-computed dates, weekday/date disagreement, unresolvable deadlines;
  uncovered commitment lines; non-JSON and malformed model replies; re-ingest and `--replace`.
- `test_review_apply.py` (26): duplicate rerun, reworded rerun, repeat from a new source, apply twice,
  partial failure resume, crash after remote create (row adopted, not duplicated); board conflicts, keep vs use new,
  contradictions inside one batch, fill-in updates, possible duplicates never auto-skipped; nothing written without
  approval, non-approver replies, stale version, edit after approval, approval TTL, approver removed from config,
  excluded items kept in history, all-or-nothing replies, assignment and due edits, dry run, read-only store;
  human owner edit survives "use new", human/unknown fields refused, rows made outside the tool, unrelated rows untouched.
- `test_progress_brief.py` (15): completion with proof, without completion words, quote not in line, evidence
  older than the item, unknown source, unauthorized closer, model-claimed completions need proof and approval,
  person-reopened items not closed; progress authorization and append-only history; brief first appearance and
  suppression, due today/tomorrow repeats, overdue once, changes/closures once, cap remainder not marked seen,
  dry run records nothing, missing owner/date visible.
- `test_notion_contract.py` (17, **MOCKED TRANSPORT**, `tests/fake_notion.py`): create request shape, 2,000-char
  chunking, pagination across pages, missing cursor / repeated cursor / result cap / page limit / error mid-way all
  fail closed, 429 with Retry-After, ambiguous create checked by key (no duplicate), validation errors not retried,
  server filter re-checked, writes blocked without allow_writes, config flag + execute both required, no
  delete/trash, schema check, bootstrap dry run and execute; a full engine cycle on the mocked adapter including a
  human Notion edit and an incomplete read stopping the brief.
- `test_cli.py` (9): full CLI cycle, exit codes, Notion config defaults to no writes, config validation, the
  optional model adapter (off by default, no tools in the request, mocked transport), and the full demo.

## Not tested
- No live Notion workspace was used. The Notion tests prove request shapes and safety logic against a mock
  written from the public docs, not Notion's real behaviour.
- No live model call. The demo's model replies are fixed fictional JSON files.
- No chat platform or scheduler integration (out of scope by design; the host provides them).
