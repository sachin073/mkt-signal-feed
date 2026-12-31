# mkt-signal-feed

Reads posts from Telegram channels and X (Twitter) users, extracts text from PDF files and images with OCR, builds a short digest, and sends it to a target Telegram channel.

- [Working features infographic](docs/infographic.svg)
- [Stock data downloader infographic](docs/downloader-infographic.svg)
- [CLI rich dashboard](docs/dashboard-ui.svg)
- [Design](docs/DESIGN.md)
- [OCR and digest flow](docs/FLOW.md)
- [Task plan](docs/TASKS.md)
- [Ticket board](https://github.com/users/sachin073/projects/3)
- [Working rules](WORKING-RULES.md)

## Status

| Goal | State |
| --- | --- |
| Read Telegram channel posts (Bot API) | Done. Real poll works. |
| Read X (Twitter) posts of listed users | Code done. Needs a paid X API bearer token to test. |
| OCR for PDF and image posts | Done with Docling + RapidOCR, quality gate (investor presentations by default), optional local/cloud VLM fallback and manual review queue. |
| Digest and send | Done. Digest format: `title \| description \| media file name \| Source: <url>`. Real send not tested yet. |
| Parse and filter (M2) | Planned. Digest reads `raw_posts` directly now. |
| Knowledge base (vector DB) + RAG | Planned (M5). |
| LLM digest, local or cloud | Planned (M6). |
| Mobile web app | Planned (M7). |
| Continuous run (`run` command) | Polls Telegram/X on a timer and runs stock downloads in parallel. |

## Code layout (layers)

```
src/signalfeed/
  __main__.py              entry point: calls controllers.cli.main
  controllers/cli.py       command line controller: parse args, print output
  controllers/dashboard.py live pipeline dashboard panels
  controllers/progress.py  OCR progress bars and per-file failed page lines
  services/                business logic
    ingest.py              poll once: fetch, save, commit
    digest.py              build digest messages (split at 4096 chars)
    deliver.py             choose unsent posts, send digest, save sent items
    ocr.py                 download media, split pages, OCR pages, run gate + fallbacks
    pdf_pages.py           split PDF to page PDFs, build per-page report
    quality_gate.py        zero-LLM page check (OpenCV + rules)
    document_types.py      detect document type from the file name
    markdown_clean.py      clean OCR Markdown and add front matter
    ignored_posts.py       move short OCR Markdown and send keyword headers
    fallback.py            local VLM, LlamaParse, Google and cloud VLM adapters
    stock_universe.py      load config/stocks.csv or .md and resolve names
    announcement_rules.py  static keyword rules and filter decision
    company_download.py    download all four document types for one company
    company_ocr.py         OCR company documents under data/screener/company
    batch_download.py      batch parallel download cycle and status log
    download_scheduler.py  hourly timer, no overlapping cycles
  sources/                 turn API data into RawPost objects and page links
    base.py                PostSource interface
    telegram.py            Telegram channel posts
    twitter.py             X (Twitter) user posts
    screener.py            Screener company page link discovery
    html_tree.py           small HTML tree helper
  clients/                 raw HTTP API clients only
    telegram.py            Telegram Bot API
    twitter.py             X (Twitter) API v2
    vision.py              OpenAI-compatible vision chat client (local or cloud)
    llamaparse.py          LlamaParse REST client (upload page file, read Markdown)
    screener.py            Screener search, page fetch and file download
  persistence/store.py     file storage (JSONL + OCR text files)
  persistence/company_store.py  data/screener/company/<Stock_Name>/ files
  persistence/batch_log.py      logs/batch-job-status.log (JSON Lines)
  config.py                config.toml + .env loader
  models.py                RawPost model
  logs.py                  logging setup (stderr + file)
  guardrail.py             block secrets before any LLM call
```

Rule of thumb: controllers do not call clients directly. They call services. Sources use clients and the store. Only `persistence/store.py` touches SQLite.

## Setup

Needs Python 3.12+ (uv finds or downloads it) and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env                    # put your secrets here (never commit .env)
git config core.hooksPath .githooks     # block plain-text secrets on commit and push
```

Check the install:

```bash
uv run signalfeed --version
uv run python -m unittest discover -s tests/unit -v
```

OCR uses [Docling](https://docling-project.github.io/docling/) with RapidOCR on onnxruntime. Docling uses CUDA when PyTorch sees a GPU, and falls back to CPU. The project installs `docling[rapidocr]` from PyPI, which brings the CUDA PyTorch build. The first `ocr` run downloads the Docling models (about 0.5 GB or more) to the user cache. After that it runs offline. See [docs/FLOW.md](docs/FLOW.md) for the full OCR and digest flow.

## Configuration

Secrets go in `.env` (ignored by git), next to `config.toml`. Settings go in `config.toml` (also ignored). Do not put secrets in `config.toml` or settings in `.env`.

`.env` keys:

| Key | When needed |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | Always. Token from @BotFather. |
| `TWITTER_BEARER_TOKEN` | Only when `[twitter] enabled = true`. Paid X API v2 token. |
| `LOCAL_VLM_API_KEY` | Optional. Only when the level 1 local VLM endpoint needs a key. Not needed for Ollama. |
| `LLAMA_CLOUD_API_KEY` | Only when `[ocr.fallback_llamaparse] enabled = true`. Name can change with `api_key_env`. |
| `GOOGLE_AI_API_KEY` | Only when `[ocr.fallback_google] enabled = true`. Name can change with `api_key_env`. |
| `CLOUD_VLM_API_KEY` | Only when `[ocr.fallback_cloud] enabled = true`. Name can change with `api_key_env`. |

`config.toml` sections:

| Section | Key | Default | What it does |
| --- | --- | --- | --- |
| `[telegram]` | `api_base` | `https://api.telegram.org` | Official Bot API URL. Tests point it to a fake server. |
| `[schedule]` | `digest_interval_minutes` | `5` | Digest and send period in `run`. It also runs at startup and right away when a new post arrives. |
| `[schedule]` | `poll_interval_seconds` | `60` | Poll period. For the future `run` command. |
| `[storage]` | `data_dir` | `data/store` | Folder for the data files. |
| `[digest]` | `target_chat` | `""` | Target channel: `@username`, numeric id (`-100...`), or `source` for the channel the posts came from. Not a channel title. |
| `[digest]` | `max_items` | `10` | Item limit for `send` (not used by `digest`). |
| `[ocr]` | `enabled` | `true` | Turn OCR on or off. |
| `[ignored]` | `enabled`, `min_lines`, `data_dir`, `keywords`, `target_chat` | `true`, `50`, `data/ignored`, `["recommend", "trade setup", "btst"]`, `""` | Short Telegram OCR Markdown is moved to `data_dir`. Only files with a keyword send a header to `target_chat`. |
| `[ocr]` | `media_dir` | `data/telegram/media` | Where Telegram files are saved. Files go in `<media_dir>/<media_kind>/`. |
| `[ocr]` | `page_workers` | `4` | Page threads for OCR. Telegram and Screener use separate pools, so Screener load does not block Telegram OCR. Each thread loads its own Docling model copy. |
| `[ocr.quality]` | `enabled` | `true` | Zero-LLM quality gate after every extraction step. |
| `[ocr.quality]` | `doc_types` | `["investor_presentation"]` | Document types the gate runs on. Other files get `gate: off`. |
| `[ocr.quality]` | thresholds | see example | `min_words`, `min_table_rows`, `max_empty_table_cell_ratio`, `max_short_line_ratio`, `max_repeated_line_ratio`, `high_dark_pixel_ratio`, `high_visual_max_words`, `large_graphic_area_ratio`, `low_chars_for_visual`, `blank_dark_pixel_ratio`. |
| `[ocr.fallback_local]` | `enabled` | `false` | Level 1 fallback: local vision model on an OpenAI-compatible endpoint. |
| `[ocr.fallback_local]` | `base_url`, `model`, `timeout_seconds`, `max_output_tokens` | see example | Endpoint and model for level 1. Key from `LOCAL_VLM_API_KEY` if needed. |
| `[ocr.fallback_google]` | `enabled` | `false` | Fallback after local VLM: Google AI (Gemini) on its OpenAI-compatible endpoint. |
| `[ocr.fallback_google]` | `base_url`, `models`, `api_key_env`, `timeout_seconds`, `max_output_tokens`, `requests_per_minute`, `prompt`, `max_attempts`, `error_wait_seconds` | see example | Endpoint, model rotation list, key variable name, call limits, prompt and retry settings for the Google fallback. Each `models` entry has `name`, its own `requests_per_minute` and its own `parallel_requests` (calls running at the same time; 0 = no extra limit). Calls use the first model with a free slot; the next model runs in parallel when the first is full. A plain model name uses the section-level `requests_per_minute`. The `prompt` text is sent with every Google call; it must not be empty. Presentation files skip Docling and use only Google, with `max_attempts` tries per page and a wait of `error_wait_seconds` after an API error. |
| `[ocr.fallback_llamaparse]` | `enabled` | `false` | Fallback after Google: LlamaParse cloud document parser. |
| `[ocr.fallback_llamaparse]` | `base_url`, `api_key_env`, `tier`, `timeout_seconds`, `max_wait_seconds` | see example | Endpoint, key variable name, parse tier (`cost_effective` or `agentic`; `fast` is never used), wait limits for the LlamaParse fallback. |
| `[ocr.fallback_cloud]` | `enabled` | `false` | Last fallback: cloud vision model on an OpenAI-compatible endpoint. |
| `[ocr.fallback_cloud]` | `base_url`, `model`, `api_key_env`, `timeout_seconds`, `max_output_tokens` | see example | Endpoint, model and key variable name for level 2. |
| `[twitter]` | `enabled` | `false` | Read X posts with `poll`. Needs `TWITTER_BEARER_TOKEN`. |
| `[twitter]` | `api_base` | `https://api.x.com/2` | X API v2 URL. |
| `[twitter]` | `users` | `[]` | Handles to read, without `@`. |
| `[twitter]` | `max_results` | `10` | Posts asked per user per poll (5 to 100). |
| `[stocks]` | `file`, `rules_file` | `config/stocks.csv`, `config/announcement-rules.yaml` | Stock universe file and static announcement rules. |
| `[stocks]` | `data_dir`, `status_log` | `data/screener/company`, `logs/batch-job-status.log` | Document folder and append-only JSONL status log. |
| `[stocks]` | `lookback_days`, `document_lookback_quarters`, `api_base`, `max_retries`, `requests_per_minute` | see example | Announcement day look-back, concall and PPT quarter look-back, Screener URL, retry and throttle settings. |
| `[execution]` | `batch_size`, `parallel_processing` | `5`, `true` | Companies per batch and parallel run inside a batch. |
| `[scheduler]` | `run_on_startup`, `interval_minutes` | `true`, `60` | Start the first cycle at once, then repeat hourly. |

Use `--config path/to/config.toml` on any command to pick another config file.

## How ingestion works

### Telegram (Bot API)

The bot reads posts from channels where it is an admin. Telegram sends these posts as `channel_post` updates. `poll` fetches them with `getUpdates`, saves them to `raw_posts.jsonl` in the data folder, and drops duplicates by channel + message id. The update offset is saved in `meta.json`, so a second `poll` adds 0 new posts.

The bot must be an admin in the source channel. Telegram does not send old posts: post a new message after you add the bot as admin.

### X (Twitter)

`poll` reads recent posts from the handles in `[twitter] users` with the official X API v2. This needs a paid X API bearer token.

1. Put `TWITTER_BEARER_TOKEN=...` in `.env`.
2. In `config.toml`, set `[twitter] enabled = true` and `users = ["handle1", "handle2"]` (no `@`).
3. Run `poll`. It prints `poll [telegram]: ...` and `poll [twitter]: ...` so you see each source.

X posts get `Source: https://x.com/<handle>/status/<id>` in the digest. The newest tweet id per user is saved in `meta`, so a second `poll` adds 0 new posts. X photos are not downloaded for OCR yet.

## Commands

Run commands in the project root, in WSL Ubuntu. Use `uv run python -m signalfeed <command>` or `uv run signalfeed <command>`.

- `poll` — fetch new posts from Telegram and, when enabled, X. Prints per-source counts and a total.
  ```text
  poll [telegram]: fetched 0, saved 0 new
  poll [twitter]: fetched 2, saved 2 new
  poll done: fetched 2, saved 2 new
  ```
- `ocr` — first runs `poll` to fetch new posts, then downloads PDF and image posts from Telegram and extracts their text with Docling + RapidOCR. The text is saved as a readable file in `data/store/ocr/` (`.md` from Docling Markdown, else `.txt`). The file name comes from the title of the OCR text (up to five words joined with `_`). For a PDF, the file is first split into page PDFs and the pages run in parallel. Each page goes through a zero-LLM quality gate (OpenCV + rules) only when the file type is in `[ocr.quality] doc_types` (default `investor_presentation`). Other files get `gate: off`. The gate checks words (`min_words`, default 100; skipped on the first and last page and on presentation files, because slides can be blank), characters, dark pixel ratio and large graphic regions. It also checks page structure: a table with too few rows, too many empty cells, a row with the wrong cell count, or a text cell in a numeric column (for example `L66`); a high ratio of very short lines (slide labels split from values); a lowercase word glued to a number (for example `in2025`); and repeated lines on one page. These rules add RETRY reasons such as `table_bad_numeric`, `many_short_lines`, `glued_number` and `repeated_lines`. A page that fails the gate tries the local VLM, then LlamaParse, then Google (Gemini), then the cloud VLM, when enabled. Unresolved pages go to `MANUAL_REVIEW` and are saved in `data/store/review_queue.jsonl`. Each post gets a per-page status report in `data/store/reports/`, with one line per page: `PARSED`, `EMPTY`, `FAILED`, or `MANUAL_REVIEW`, plus the gate reply after each step (for example `gate: PASS` or `gate: RETRY [low_words]`). The text is also stored as `ocr_text` for the post. The digest uses it when a post has no caption. The same command also OCRs new PDFs and images under `data/screener/company/<Stock_Name>/` (from `download`); their text goes in `data/screener/company/<Stock_Name>/ocr/` and their reports in `data/store/reports/company_<Stock>_<file>.md`. The download cycle in `download` and `run` runs this company OCR too, so new stock files are picked up without a separate step. Prints the poll lines, then one line per post (first line of OCR text, or an error line), then `ocr done: processed X, failed Y, manual review pages Z`.
- `digest` — build the digest from every unsent post in the DB and print it. No time window, no item limit, no send, no state change.
- `send` — build the digest from unsent posts (up to `max_items` items and `max_messages` messages), send it to `digest.target_chat` with `sendMessage`, and save the digest and sent items. There is no time window, so old unsent posts are sent too. A second run sends nothing new.
- `download` — download stock documents (announcements, investor presentations, concall transcripts, shareholding patterns) for the stocks in `config/stocks.csv` or a Markdown list. It starts one collection at once, then repeats every `scheduler.interval_minutes` and skips a cycle if the old one is still running. Use `download --once` for one cycle. Files go in `data/screener/company/<Stock_Name>/` and status lines go in `logs/batch-job-status.log`. Announcements use static rules from `config/announcement-rules.yaml`.
- `clean` — delete stored data for a fresh run. Run `clean --yes` to confirm; without `--yes` it only prints what it will remove. It removes `data/store`, Telegram media, ignored files, Screener downloads, the batch status log (`logs/batch-job-status.log`) and empties `data/signalfeed.log`. It does not touch `.env`, `config.toml`, `config/stocks.csv` or the rules file.
- `run` — run the full cycle. A poll loop fetches Telegram/X posts every `schedule.poll_interval_seconds`, then a worker runs `ocr` (Telegram media posts), builds the digest, and sends it. A new post or a finished OCR run sends right away, so a post goes out in the same poll cycle. With no new work, digest and send run every `schedule.digest_interval_minutes`. The first cycle sends the whole unsent backlog in a burst (one send after another until none are left). The dashboard shows the latest new post titles and any ignored short post with its line count. When `[stocks] enabled = true`, the download scheduler runs in parallel (Screener download + company OCR). Polls and downloads do not overlap with their own previous run. Stop with Ctrl+C.

Each command writes short log lines to stderr and to `data/signalfeed.log`. The file shows the command start, each poll, each OCR step, each send, and errors.

The live dashboard shows the Telegram, Screener download, OCR pipeline, digest and send panels. The Screener download count goes up by one when each file is saved. During company OCR, the OCR panel shows file and page progress, plus one line per finished file with its failed page count (for example `VINCOFE concall.pdf: failed 2/10 pages`).

## Digest format

One line per item, four fields:

```text
1. Q4 results beat estimates | Profit up 12 percent | [PDF] report.pdf | Source: https://t.me/channel_name/123
```

- Title: first line of the caption (or OCR text when the caption is empty). For a one-line post, it ends at the first sentence, or at 120 characters with `...`.
- Description: text after the title, one line, cut at 300 characters with `...`. Left out when empty.
- Media file name: `[image]` for photos, `[PDF] <name>` for PDFs, `[file] <name>` for other documents. Left out for text posts.
- Source: the post link. Telegram: `https://t.me/...`. X: `https://x.com/...`.

For a PDF item, the digest adds a short parsing report under the item. A passing file shows one line:

```text
   OCR: passed (12 pages)
```

A file with issues shows the page count and one line per page that did not end as `PARSED`:

```text
   OCR: 12 pages, 7 with issues
   page 3: MANUAL_REVIEW (gate: RETRY [low_words])
```

Up to 5 issue pages are shown, then `+N more page(s) with issues`.

Each Telegram message is at most 4096 characters. Extra items go to a new message.

## Tests

```bash
# Fast unit tests (no network, no real OCR models)
uv run python -m unittest discover -s tests/unit -v

# Integration tests (fake Bot API server and real Docling OCR)
uv run python -m unittest discover -s tests/integration -v

# All tests
uv run python -m unittest discover -s tests -v
```

- `tests/unit` mirrors the source path like: `tests/unit/test_config.py`. Positive cases only.
- `tests/integration` is grouped by feature: `polling/` (poll twice against a local fake Bot API server), `sending/` (poll then send twice with PDF and image posts), `ocr/` (real Docling OCR on PDF and image files).

Tests must run inside WSL Ubuntu with `uv`. Never use Windows `uv` or Windows Python on this project.

## Security and secrets

- `.env`, `config.toml`, `data/` and `*.db` are in `.gitignore`. Never commit real values.
- Git hooks in `.githooks/` block commits and pushes that add plain-text tokens, API keys, private keys, secret `KEY=value` lines, `.env` or decrypted secret files. The hooks also scan `config.toml` and `.env.example` for plain-text secrets, even when they are not changed. Files under `tests/` are skipped, so fake tokens in tests do not block a commit. Enable the hooks with `git config core.hooksPath .githooks`. Use `git commit --no-verify` only to skip once after you check.
- Never send config values, tokens or `.env` content to an LLM. Use only names like `TELEGRAM_BOT_TOKEN`. Ask the user for permission first when a secret is needed. In code, all LLM input must pass through `signalfeed.guardrail.prepare_llm_text()`.
- SOPS integration for encrypted secrets in the repo is planned in M9 (`docs/TASKS.md`).


## Troubleshooting

- **`poll` says fetched 0**: check that the bot is an admin in the channel, post a new message, then poll again. For X, check `[twitter] enabled` and the token.
- **`error: TELEGRAM_BOT_TOKEN is not set`**: put the token in `.env` in the project root.
- **`error: digest.target_chat is not set`**: set `target_chat` to `@channel_username` or a numeric id like `-100...`. The bot must be an admin there too.
- **`ocr done: processed 0`**: those posts already have OCR text. New media posts get processed.
- **First OCR run is slow**: Docling downloads its models once to the user cache.
- **Hook blocks a commit**: remove the secret, use `.env` or SOPS, then commit again.
