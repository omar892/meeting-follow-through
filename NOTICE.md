# Attribution and license review

Reviewed 2026-12-04 before the first commit.

## License of this repository
No license has been chosen. Until the owner picks one, all rights are reserved and this code must not be
published or redistributed. `pyproject.toml` says so. Choose a license before any public release.

## Code
- All Python in `src/` and `tests/` was written new for this package in December 2026. Standard library only.
- No code was copied from other repositories, client deployments or third-party packages.

## Ideas adapted (no text or code copied)
The design follows rules from two internal agent skills. Both carry an MIT license field in their metadata:
- "client-task-board-sync" (metadata author: Hermes Agent): numbered chat approval, approval bound to the exact
  proposal, journaled apply with read-back, never overwrite human decision fields, close only with proof,
  first-appearance briefs, deadline words quoted by the model and dated by the script.
- "meeting-action-items" (metadata authors: Ben Barclay (benbarclay), Hermes Agent): separate decisions,
  actions and questions; unresolved owners and dates stay visible; search before create; drafting is not sending.

Ideas are not copyrightable and no wording was reused, so MIT's notice requirement should not apply. If any part
is later judged derived from those skills, keep the MIT copyright and permission notice of the original with it.
Treat this as a non-lawyer's review.

## External references
- Notion REST API documentation is cited in `docs/NOTION.md`. Request shapes follow the public docs; no
  documentation text is reproduced beyond field names.
- The optional model adapter calls Anthropic's public Messages API.

## Data
- Everything under `demo_data/`, `examples/` and `tests/` is fictional. No client names, identifiers,
  credentials, links or meeting content are included. Links use the reserved `.invalid` domain.
