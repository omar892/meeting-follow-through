# Examples

All data is fictional (a community garden committee). Nothing here refers to a real organisation or person.

- `config.local.json`: offline local store, four fictional people, one approver.
- `config.notion.example.json`: Notion store template with placeholder ids. Writes stay off until you set
  `allow_writes: true` and pass `--execute`.
- Demo inputs ship inside the package so `mft demo` works after `pip install`:
  `src/meeting_follow_through/demo_data/`
  - `garden-committee-2026-12-01.md`: meeting notes, including a prompt-injection line treated as data
  - `garden-chat-2026-12-03.jsonl`: chat export
  - `extraction-committee.json`, `extraction-chat.json`: what a host model might return, including deliberate
    mistakes (a fabricated quote, a wrong owner, an event date given as a due date, a completion without proof)
    so the checks are visible
