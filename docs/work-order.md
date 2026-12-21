# mkt-signal-feed — Work order

This file is the work queue for open tasks. It follows `docs/TASKS.md` and the
`prioritize-work` skill. Task details live in `docs/TASKS.md`.

## Rules

1. Do the lowest step first (Step 1 before Step 2, and so on).
2. Do one queue item at a time. Mark it `doing`, then `done`.
3. Move a task only when its check in `docs/TASKS.md` passes.
4. A real secret leak goes before Step 1.
5. When this file and `docs/TASKS.md` disagree, `docs/TASKS.md` is the source of truth.

## Status words

- `next` — start here.
- `waiting` — not started yet.
- `doing` — in progress now.
- `blocked` — needs a person or a key first.
- `done` — finished and checked.

## Queue

| Order | Step | Task | What to do | Status |
| --- | --- | --- | --- | --- |
| 1 | 1 | M3-T6 | Handle the 4096-character digest limit. Add `[digest] max_messages` and save skipped items. | next |
| 2 | 1 | M4-T1 | `run` command: poll on a timer and send digests. | waiting |
| 3 | 1 | M2-T1, M2-T2, M2-T3 | Parser, rule filter and duplicate drop. | waiting |
| 4 | 1 | M5-T1 to M5-T5 | Vector DB, indexing, retrieval and RAG in digest. | waiting |
| 5 | 1 | M6-T2, M6-T3 | LLM title and description, saved in DB, with fallback. | waiting |
| 6 | 2 | M3-T4 | Real send test to a private target channel. Box is `[x]` but the note says not done. | blocked: needs real target channel |
| 7 | 2 | M4-T3 | Setup steps in README. | waiting |
| 8 | 2 | M2-T4, M2-T5 | Unit tests and `digest --dry-run`. | waiting |
| 9 | 2 | M5-T7, M5-T9 | RAG tests and plain stock search. | waiting |
| 10 | 2 | M6-T6, M6-T8, M6-T10 | Local model compare, tests and verification mode. | waiting |
| 11 | 2 | M8-T5 | Real X bearer token test with 2 handles. | blocked: needs paid X API token |
| 12 | 3 | M4-T2 | Logging and retry on network errors. | waiting |
| 13 | 3 | M5-T6, M5-T8 | `[rag]` config and ticker/company tags. | waiting |
| 14 | 3 | M6-T4, M6-T5, M6-T7, M6-T9 | LLM config, local backend, cost cap and stock analysis. | waiting |
| 15 | 3 | M8-T6 | X photo OCR. | waiting |
| 16 | 4 | M6-T1 | Check Docling Rust for faster parsing. | waiting |
| 17 | 5 | M9-T1 to M9-T5 | SOPS encrypted secrets. | waiting |
| 18 | 6 | M7-T1 to M7-T12 | Mobile web app and end-to-end flows. | waiting |

## Done

No queue items are done yet.

## Notes

- M3-T6 and M4-T1 finish the daily working output.
- Step 1 must be finished and checked by a person before Step 2 starts, unless the
  user says otherwise.
- X tasks need a real paid X bearer token. Do not put the token in this file.
