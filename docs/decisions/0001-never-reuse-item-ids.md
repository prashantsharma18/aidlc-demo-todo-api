# 1. Item ids are never reused

- Status: accepted
- Date: 2026-12-25
- Source: planning repo, `work/initiative-todo-tidy/architecture/tidy-up/arch-epic.md` AD-6 (architect-1 DEC-3);
  built in story 1.1 (commit `0c8b80a`)

## Context

Before the delete call, the service gave a new item `highest id + 1`. With deletes, that would hand a deleted item's
id to the next new item. A page tab still showing the deleted item could then tick or delete the new item by
mistake, which breaks INV-1: deleting one item leaves every other item unchanged.

## Decision

The data file keeps a counter: `{"items": [...], "next_id": N}` (`todo_api/storage.py`, `read_store` and
`write_items`).

- Reading: `next_id` is optional. When it is present it must be an integer of at least 1, or the answer is
  `500 storage_unreadable`. The next id is `max(next_id, highest id + 1)`.
- Writing: every save writes the counter. An add hands it out and saves it + 1. A tick and a delete save it unchanged.
- `GET /items` still answers `{"items": [...]}`, without the counter.

## Consequences

- Ids are never reused from the moment the counter is in the file, even after the newest item is deleted.
- Files written before the counter existed still read, and no migration is needed.
- Rolling todo-api back drops the counter on its next save, and ids can then be reused again. Ids handed out before
  the counter existed, or while rolled back, are not covered.
- The file format now has two fields. Any code that saves the list must pass the counter on: `write_items` falls back
  to `highest id + 1` when it is not given one.

## Alternatives considered

- Accept reuse (`highest id + 1`, as before): simpler, but a stale tab could change the wrong item. The person chose
  the counter over this (architect-1 DEC-3).
