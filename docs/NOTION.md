# Notion integration

Status: implemented against Notion's REST API docs and tested only with a mocked transport
(`tests/fake_notion.py`). It has not been run against a live workspace. Treat the first live run as a test.

## Sources (Notion developer docs, checked 2026-12-04)
- Versioning: https://developers.notion.com/reference/versioning
- Changelog (2026-12-01 release notes): https://developers.notion.com/page/changelog
- Upgrade guide 2026-12-01: https://developers.notion.com/guides/get-started/upgrade-guide-2026-12-01
- Create a database: https://developers.notion.com/reference/create-database
- Query a data source: https://developers.notion.com/reference/query-a-data-source
- Retrieve a data source: https://developers.notion.com/reference/retrieve-a-data-source
- Create a page: https://developers.notion.com/reference/post-page
- Update page properties: https://developers.notion.com/reference/patch-page
- Property values: https://developers.notion.com/reference/property-value-object
- Request limits: https://developers.notion.com/reference/request-limits

## API version
The adapter sends `Notion-Version: 2025-09-03`, the release that introduced data sources
(`/v1/data_sources/{id}/query`, page parent `{"type": "data_source_id"}`). Notion's latest version is
2026-12-01, under which a query returns only `title` unless `filter_properties` is passed. That would make the
board look empty of owners and dates, so 2026-12-01 is not supported yet. `store.notion_version` can override the
header but doing so is untested.

## Schema
`mft notion bootstrap` creates a database with one data source holding these properties.
Property names can be renamed in config (`store.properties`), types cannot.

| Property | Type | Written by | Notes |
|---|---|---|---|
| Task | title | engine (guarded) | verb-first outcome |
| Item ID | rich_text | engine | `MFT-0001`, stable |
| Owner | rich_text | engine (guarded) | roster name; rich text, not people, so no Notion user ids are needed |
| Due | date | engine (guarded) | computed from deadline words |
| Status | select | engine (guarded) | Open, In progress, Waiting, Done, Dropped |
| Source Key | rich_text | engine | idempotency and dedupe key |
| Source | rich_text | engine | meeting title, date, line numbers |
| Source Link | url | engine | link to the original notes or message |
| Evidence | rich_text | engine (append) | verbatim quotes; proof of completion |
| Due Quote | rich_text | engine | the deadline words the date came from |
| Agent Update | rich_text | engine (append) | dated history of every change and approval |
| Notes | rich_text | people only | never written by the engine |

"Guarded" means the engine writes the field only if its current value still equals what the engine last wrote.
If a person changed it in Notion, the person's value stays and the apply output says "kept human edits".
Rows the engine did not create are never overwritten, only filled where empty, and only after approval.
Any other properties a team adds are never read or written.

## Setup
1. In Notion: Settings, Connections, develop or manage integrations, create an internal integration for one
   workspace. Give it read content, update content, insert content. Copy the token into the host's environment
   as `NOTION_TOKEN` (never into config or git).
2. Share one parent page with the integration (page menu, Connections). Use a test page first.
3. Dry run: `mft --config cfg.json notion bootstrap --parent-page <page-id>` prints the exact request.
4. Create: add `--execute`. It prints `database_id`, `data_source_id` and any schema problems read back.
5. Put `data_source_id` in config, keep `"allow_writes": false`, run `mft notion check` (expects `schema ok`).
6. Run one full cycle with dry-run applies. Then set `allow_writes: true` and run `apply --execute` on the test page.
7. Check the rows in Notion by hand: owners, dates, statuses, Evidence and Agent Update.

## Safety behaviour
- Reads: every list read pages through `has_more` / `next_cursor` (page size 100). A missing or repeated cursor,
  a `request_status` cap (Notion stops at 10,000 results), more than 200 pages, or an error mid-way raises
  `IncompleteRead`. Review, extract and brief stop instead of acting on a partial board.
- Rate limits: 429/529 and 5xx on reads are retried up to 4 times, honouring `Retry-After`.
- Creates: a 429 is retried (Notion refused it, nothing was created). After a timeout or 5xx the outcome is
  unknown, so the adapter queries by Source Key first; it adopts a single match, refuses on several, and retries
  once only if none exists.
- Server-side filters are re-checked client-side before use.
- Rich text is split into 2,000-character chunks (Notion's limit), up to 100 chunks.
- No DELETE calls, no `in_trash` or `archived` writes. "Dropped" is a status.
- Every write is followed by a GET of the page and a field-by-field comparison.

## Not covered
- Notion `people` properties, relations, rollups and formulas are not used.
- Webhooks are not used; the brief reads the board when it runs.
- One data source per board. Multi-source databases are not handled.
