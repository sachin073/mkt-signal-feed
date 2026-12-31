# Coding rules for this project

These rules apply to every change in `mkt-signal-feed`.

1. **Keep files small.** Put one clear job in each file. If a file grows too long or mixes jobs, split it by layer or feature.
2. **Group files by package and folder.** Follow the layers in `src/signalfeed/`: `controllers/`, `services/`, `sources/`, `clients/`, `persistence/`. A controller calls a service. A source uses a client and the store. Only `persistence/store.py` touches SQLite. Do not add new flat files at the package root unless they are shared basics (`config.py`, `models.py`, `logs.py`).
3. **Use sensible names.** Names must say what the thing is or does. Use `twitter`, not `x`. Use `get_user_tweets`, not `fetch2`. Avoid short names like `d`, `tmp`, `x` for real values.
4. **Test the critical path, not every method.** Write one good test for the operation that must not break (for example `poll` saves posts once, `send` sends once, OCR extracts text, guardrail blocks a token). Do not write a test for every small helper.
5. **No negative tests.** Test the good path only. Do not add tests that check failures, errors, bad input or edge cases.
6. **Secrets in `.env`, settings in `config.toml`.** Put every secret (tokens, API keys, passwords) in `.env` only. Put every setting (URLs, model names, limits, flags) in `config.toml` only. Never put secrets in `config.toml` and never put settings in `.env`. Only `src/signalfeed/config.py` reads `.env` or environment variables. Other code gets secrets and settings through `AppConfig`.

Also follow `WORKING-RULES.md` (simple English, secrets guardrail, no plain secrets in git).

## Status reports

When the user asks for status (for example "status", "where are we", or from a phone), give a detailed status in simple English. Follow these steps:

1. Run the checks in WSL Ubuntu and report the real output:
   - `git status --short`, current branch, and `git log --oneline -5`.
   - Open pull requests: number, title, branch, and last commit.
   - Unit tests: `uv run python -m unittest discover -s tests/unit -v`.
   - Last OCR lines: `grep -i "ocr" data/signalfeed.log | tail -20`.
   - Store summary: count of records in `data/store/raw_posts.jsonl` and files in `data/store/ocr/`.
   - Page reports: list files in `data/store/reports/` and show the `pages:` summary line and any page that is not `PARSED` (include its gate reply).
   - Manual review queue: count records in `data/store/review_queue.jsonl` and show unresolved pages.
2. Say clearly what is not stored. Do not claim per-page status if the report file is missing.
3. Show open items from `docs/work-order.md` and `docs/TASKS.md`.
4. Say what failed, what was not checked, and what is next.
5. Start with the most important line. Use short sentences and one idea per sentence.
6. If the computer is unreachable, say so. Do not claim a check passed without seeing the output.

## Stock download logic (behaviour)

This describes what the `download` job does, not how the code is written.

1. The job reads the stock list from `config/stocks.csv` and opens each company page on Screener. It then handles four categories: announcements, investor presentations (PPT), concall transcripts, and shareholding patterns.
2. **Announcements** are filtered in two steps. First, the static rules in `config/announcement-rules.yaml` decide whether the title is downloaded or skipped. Second, an announcement with a date older than `[stocks] lookback_days` is skipped. A value of 0 means no date cut-off. An announcement without a date is not skipped by this check.
3. **Concall transcripts and investor presentations** are limited by quarter, not by days. `[stocks] document_lookback_quarters` sets how many quarters back the job looks, counted from the current quarter. A file with an older reporting quarter is skipped and logged as skipped. A value of 0 means no quarter cut-off. If a file has no reporting quarter and no date, the job downloads it.
4. The quarter of a file comes from its reporting period on the page (for example `Q2 FY26`). If that is missing, the date shown next to the file is used. The fiscal quarter follows the Indian year, which starts in April.
5. **Shareholding patterns** have no date or quarter cut-off. Every file found on the page is downloaded.
6. A file that is already saved is not downloaded again. A second run counts it as existing.
7. Every file is saved under `data/screener/company/<Stock_Name>/` with a type prefix: `announcement_<rule>`, `investor_presentation`, `concall_transcript`, or `shareholding`.

## Test layout

- Unit tests mirror the source path. For `src/signalfeed/services/digest.py`, the test is `tests/unit/services/test_digest.py`. For `src/signalfeed/persistence/store.py`, the test is `tests/unit/persistence/test_store.py`.
- Integration tests are grouped by feature, not by source path. Example: `tests/integration/polling/`, `tests/integration/sending/`, `tests/integration/ocr/`.
- Do not put every test file in one flat folder.
- Every test folder needs an `__init__.py` so `unittest discover` finds it.
