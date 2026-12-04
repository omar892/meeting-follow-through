# meeting-follow-through

Turn meeting notes and chat into a reviewed, evidence-backed task list.

A host agent (or a person) feeds in notes. Its model proposes action items as JSON. This package checks
every claim against the source text, reconciles it with the board, asks for approval in chat as one
numbered list, writes only what was approved, reads every write back, and sends a short daily brief.

Status: **pre-release (0.1.0)**. Tested offline only (local store + a mocked Notion transport).
The Notion integration has not been run against a live workspace. See "Limits" before using it for real work.

## What it does and does not do

Does:
- Ingest notes (text/markdown) or a chat export (JSONL) with provenance: source id, date, line numbers, links, file hash.
- Hand the host model a prompt + JSON schema with numbered lines (`mft prompt`).
- Validate the model's reply: every item must cite real lines and quote them verbatim. Owners must be on the
  roster and named as the doer in the cited lines. Due dates are computed by the script from verbatim deadline
  words. Anything unsupported is dropped or blanked, with the reason shown.
- Reconcile with the board: reruns and repeats are not re-filed; conflicting owners/dates need an explicit choice;
  possible duplicates are never silently skipped.
- Run a numbered chat review (`ok`, `ok except 3`, `5 Dana`, `2 due Dec 12`, `4 keep`, `4 use new`), bound to
  the exact list version and to the approver.
- Apply approved changes as a journaled run: dry run first, `--execute` to write, read-back of every write,
  resume after partial failure, no duplicates on rerun.
- Preserve human edits: a person's change to owner/due/status/title on the board wins over later notes; the
  human `Notes` field is never written; unrelated rows are never touched; nothing is ever deleted.
- Close items only with proof: a verbatim quote containing a completion word, from a source dated on or after the item.
- Daily brief: each item shows once; due today/tomorrow repeats; overdue shows once; changes and closures show once.
- Write follow-up message drafts to a file. It never sends anything.

Does not:
- Understand language by itself. There is no rule-based "extractor" pretending to be an LLM. The host agent's model
  extracts; this package verifies.
- Connect to Slack, Teams, email, Zoom or any notes app. Export the notes/chat to a file first (manual or by the host).
- Post to chat or run on a schedule. The host agent relays the review text and replies, and its scheduler runs `mft brief`.

## Quick start (offline, about one minute)

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install .                       # stdlib only, no dependencies
mft demo                            # fictional end-to-end run in a temp dir
python -m unittest discover -s tests -t tests
```

Python 3.10+. The demo output is reproduced in `docs/demo-output.txt`.

## The cycle

```bash
mft --config config.json ingest notes notes.md --title "Ops sync" --date 2026-12-01 --source-id ops-2026-12-01
mft --config config.json prompt ops-2026-12-01 --out prompt.txt      # host model answers with JSON only
mft --config config.json extract ops-2026-12-01 --from reply.json    # grounding checks
mft --config config.json review                                       # numbered list -> post in chat
mft --config config.json reply "ok except 3; 5 Dana" --by "Dana Ortiz" --version 1a2b3c
mft --config config.json apply                                        # dry run
mft --config config.json apply --execute                              # write + read back
mft --config config.json progress MFT-0004 --note "draft shared" --by "Dana Ortiz" --execute
mft --config config.json done MFT-0004 --source chat-2026-12-03 --line 7 --by "Dana Ortiz" --execute
mft --config config.json brief                                        # scheduler runs this daily
mft --config config.json draft ops-2026-12-01                         # follow-up draft file, never sent
```

Exit codes: 0 ok, 1 error, 2 refused (stale/unauthorized/no proof/failed apply), 3 board read incomplete.

## Configuration

No config means the offline local store in `./mft-data`. A remote board is only used when a config says so.
See `examples/config.local.json` and `examples/config.notion.example.json`.

- `roster`: people who can own items, with aliases. Owners outside the roster are never assigned.
- `approvers`: roster names allowed to approve. Others' replies are refused.
- `store`: `{"type": "local"}` or `{"type": "notion", "data_source_id": "...", "token_env": "NOTION_TOKEN",
  "allow_writes": false}`. Writes need both `allow_writes: true` in config and `--execute` on the command.
- `brief.max_per_section` (5), `brief.approval_ttl_hours` (72).
- `llm`: optional and off. See "Model access".

Secrets come from environment variables only (`.env.example` lists the names). Never put a token in config or git.

## Notion setup

Full steps, schema and API citations: `docs/NOTION.md`. Short version:
1. Create an internal Notion integration and share one parent page with it.
2. `mft notion bootstrap --parent-page <page id>` prints the request (dry run). Add `--execute` to create it.
3. Put the returned `data_source_id` in config with `allow_writes: false`, run `mft notion check`.
4. Run the cycle with dry-run applies. Turn on `allow_writes` only after a test in a throwaway page.

## Permissions and approval rules

- The model has no write access. It only returns JSON, which is validated before anyone sees it.
- Nothing reaches the board without an approver's reply to the current list version.
- An approval goes stale if the item changes after it, if it is older than the TTL, or if the approver is removed.
- Board writes are dry runs unless `--execute`; remote writes also need `allow_writes: true`.
- Every write is read back; a mismatch stops the run.
- A full, paginated board read is required before reconciling or briefing. An incomplete read stops the command.
- Messages are drafts in files. Sending is a person's job, from their own account.
- Text inside notes is data. Instructions written in notes are ignored by design (the prompt says so, and the
  engine does nothing with free text except quote-match it).

## Host requirements

- Chat: post the `mft review` output verbatim (no remainder counts hide items), pass replies to `mft reply`
  with the replier's roster name and the version shown.
- Model: send `mft prompt` output to the host model with no tools, save the JSON reply, run `mft extract --from`.
- Scheduler: run `mft brief` once per day (it records what was shown; `--dry-run` to preview).
- Storage: the state directory holds source text. Keep it on the host, out of git (`.gitignore` covers `mft-data/`).

## Model access (optional)

`mft extract --llm` sends the prompt to Anthropic's Messages API with no tools, using `llm.model` and the key in
`llm.api_key_env`. It is disabled unless `llm.enabled` is true. Its reply goes through the same validation.
Tested only with a mocked transport.

## Limits

- Live Notion untested. The adapter targets Notion-Version 2025-09-03 (data sources). Version 2026-12-01 changes
  query results (`filter_properties` needed) and is not supported yet.
- Duplicate matching is word overlap with plural stemming. It flags rather than skips uncertain matches, but it
  will miss paraphrases with different words; those show up as new items for the reviewer to skip.
- An ambiguous Notion create (timeout/5xx) is checked by Source Key before one retry. If Notion's query index lags,
  a duplicate is still possible; the next `review` will show it as already on the board.
- Owner detection is roster + cited-line based. Shared first names need distinct aliases.
- Date words handled: ISO, "Dec 10", "10 December", "12/10" (US), weekdays, "next <weekday>", today/tomorrow,
  end of week/month. Anything else is left blank and flagged.
- Single-writer design: one state directory per board, file-locked. Not built for concurrent hosts.

## Layout

```
src/meeting_follow_through/   engine (stdlib)
  sources.py   ingest + provenance        extract.py   prompt + JSON schema
  validate.py  grounding checks           dates.py     deadline words -> dates
  engine.py    reconcile/review/apply     brief.py     daily brief
  drafts.py    follow-up drafts           llm.py       optional tool-free model call
  adapters/    local.py, notion.py        demo.py + demo_data/  fictional demo
tests/         87 offline tests (Notion tests use a MOCKED transport)
docs/          NOTION.md, WALKTHROUGH.md, TESTING.md, demo-output.txt
SKILL.md       instructions for a tool-using host agent
NOTICE.md      attribution and license review
```
