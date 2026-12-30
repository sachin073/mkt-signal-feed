# mkt-signal-feed — Task plan

Milestones follow the three goals. Each task has a check so we know it is done.

## Priority order (open tasks)

Order from the `prioritize-work` skill. Pick the lowest step first. Do not start a higher step while a lower step has an open critical gap. A real secret leak goes before step 1.

### Step 1 — Minimal working output

1. **M3-T6** — handle the 4096-character digest limit so `digest` works with many items.
2. **M4-T1** — `run` command: poll on a timer and send digests.
3. **M2-T1, M2-T2, M2-T3** — parser, rule filter and duplicate drop.
4. **M5-T1 to M5-T5** — vector DB, indexing, retrieval and RAG in digest.
5. **M6-T2, M6-T3** — LLM title and description, saved in DB, with fallback.

### Step 2 — Testing by human

6. **M3-T4** — real send test to a private target channel. (Box is marked `[x]`, but the note says real send is not done.)
7. **M4-T3** — setup steps in README.
8. **M2-T4, M2-T5** — unit tests and `digest --dry-run`.
9. **M5-T7, M5-T9** — RAG tests and plain stock search.
10. **M6-T6, M6-T8, M6-T10** — local model compare, tests and verification mode.
11. **M8-T5** — real X bearer token test with 2 handles.

### Step 3 — Enhancement: more breadth

12. **M4-T2** — logging and retry on network errors.
13. **M5-T6, M5-T8** — `[rag]` config and ticker/company tags.
14. **M6-T4, M6-T5, M6-T7, M6-T9** — LLM config, local backend, cost cap and stock analysis.
15. **M8-T6** — X photo OCR.

### Step 4 — Refactor for people and AI tokens

16. **M6-T1** — check Docling Rust for faster parsing.

### Step 5 — Security

17. **M9-T1 to M9-T5** — SOPS encrypted secrets.

### Step 6 — UI and end to end

18. **M7-T1 to M7-T12** — mobile web app and end-to-end flows.

## M0 — Project setup

- [x] **M0-T1** Add project files: `.gitignore`, `.env.example`, `config.example.toml`, `src/signalfeed/` package skeleton. Also `pyproject.toml` for `uv`.
- [x] **M0-T2** Config loader: read `config.toml` and secrets from environment (or `.env`). Digest timing is configurable in `[schedule]`.
- [x] **M0-T3** SQLite store with tables `raw_posts` and `meta` for ingestion. (Tables `feed_items`, `sent_items`, `digests` come with M2 and M3.)
- [x] **M0-T4** CLI skeleton with commands `poll`, `digest`, `send`, `run`. `poll` works; the others are placeholders.
- [x] **M0-T5** Logging: every command writes short lines to stderr and to `data/signalfeed.log`.
- [x] **M0-T6** Split tests into `tests/unit` (fast, mocked) and `tests/integration` (fake Bot API server and real Docling OCR).

**Done when:** `python -m signalfeed --help` shows the commands, and the first command creates the DB file.

## M1 — Read Telegram channels (Goal 1)

Decision: Option A (Bot API). The bot is an admin in our own channel.

- [x] **M1-T1** Bot API client: `getMe`, `getUpdates` via official `api.telegram.org`. No third-party library.
- [x] **M1-T2** `PostSource` interface and `TelegramBotSource`: turn channel posts into `RawPost` objects.
- [x] **M1-T3** `poll` command: fetch new posts, save to DB, skip duplicates by channel + message id.
- [x] **M1-T4** Test: add bot as admin to a test channel, post 3 messages, run `poll`.

**Done when:** 3 posts are stored once each, and a second `poll` adds 0 posts.

Note on M1-T4: done with the real bot and channel (`@mkt_feeder_bot` admin in the channel, 4 posts stored, second `poll` adds 0). `tests/integration/test_poll_e2e.py` checks the same flow with a local fake Bot API server.

## M2 — Parse and filter (Goal 2)

- [ ] **M2-T1** Parser: clean text, extract links, tickers, hashtags, content hash.
- [ ] **M2-T2** Rule filter from config: watchlist, include keywords, exclude keywords, score.
- [ ] **M2-T3** Drop repeated content across channels (same content hash).
- [ ] **M2-T4** Unit tests with sample posts. Tests pass.
- [ ] **M2-T5** `digest --dry-run` prints kept items with score and reason, no send.

**Done when:** sample posts give the expected keep/drop result and tests pass.

## M3 — Digest and send (Goal 3)

Decision (19 Dec 2026): most posts are PDF files and images. M3 runs before M2.
`poll` saves the media type, file name and file id of each post. The digest lists
`[PDF] file.pdf`, `[image]` or `[file]`, the caption, and the source post link.
`send` reads `raw_posts` directly. M2 filter comes later.

Decision (19 Dec 2026): OCR uses Docling 2.159 with RapidOCR on onnxruntime.
No Tesseract. On CPU it is the fast path. `ocr` downloads each PDF or image post
from Telegram (`getFile`) and saves the extracted text in `raw_posts.ocr_text`.
The digest uses the OCR text when a post has no caption.

- [x] **M3-T1** Digest builder: top N items in the time window, short lines, source links, fit 4096 characters.
- [x] **M3-T2** `send`: post digest to target channel with official `sendMessage`.
- [x] **M3-T3** Save sent items. Next run sends only new items.
- [x] **M3-T4** Test post to a private target channel.
- [x] **M3-T5** `ocr` command: download PDF and image posts and extract text with Docling + RapidOCR.
- [x] **M3-T5a** OCR output and quiet libraries: print the first line of OCR text for each post, or an error line. Hide Docling and RapidOCR log lines and progress bars.
- [x] **M3-T5b** Digest item format: `title | description | media file name | Source: <url>`. `digest` prints all unsent posts in the DB.
- [ ] **M3-T6** Handle the 4096-character Telegram message limit when there are many items. Pick one way instead of sending unlimited extra messages:
  - Option A: shrink the digest into a short summary that fits in one message (for example short title + source link per item), or
  - Option B: send at most `max_messages` (for example 2 or 3) extra messages, and note how many items were left out.
  Add `[digest] max_messages` to config, save the skipped items state so they are not lost, and add a unit test for the split and limit.

**Done when:** one digest posts with the kept items, and a second `send` with no new posts sends nothing.

Note on M3-T4: not done yet. Real `ocr` works on 3 media posts (2 images, 1 PDF).
Real `send` is not done: the DB has 0 digests, and `digest.target_chat` is still
`mkt_feed_channel` (needs `@mkt_feed_channel`). `tests/integration/test_send_e2e.py`
proves the same flow with a local fake Bot API server: poll 3 posts (PDF, text,
image), first `send` posts 1 digest message, second `send` posts nothing.

## M4 — Run it daily

- [ ] **M4-T1** `run` command: poll every X minutes, send digest every Y hours.
- [ ] **M4-T2** Logging and retry on network errors.
- [ ] **M4-T3** Setup steps in README (env vars, run, cron or service in WSL).

**Done when:** it runs for 1 hour on WSL and sends at least one digest with no errors.

## M5 — Knowledge base (vector DB) and RAG

Goal: before digest creation, save OCR text in a vector DB to build a knowledge base. Then use RAG to fetch related past posts and give that context to the digest step.

- [ ] **M5-T1** Choose the vector DB (for example sqlite-vec, Chroma or Qdrant) and the embedding model. Prefer a local setup that runs on this machine with no paid service.
- [ ] **M5-T2** Chunk the OCR text and caption into small pieces. Store metadata with each chunk: channel, message_id, posted_at, title, media file name, source link.
- [ ] **M5-T3** Index each new post after `ocr`. Re-run is safe: update or skip by `channel:message_id` and content hash. Do not index failed or empty OCR.
- [ ] **M5-T4** Retrieval: for a new post, ask the vector DB for the top K related past posts (same ticker, company, or similar text).
- [ ] **M5-T5** Put RAG in the digest step: send the new post text plus the retrieved past chunks as context to the LLM step. Keep the plain text path as fallback when there are no hits or the vector DB fails.
- [ ] **M5-T6** Add `[rag]` config: `enabled`, vector DB path, `top_k`, `min_score`, embedding model.
- [ ] **M5-T7** Tests: unit tests with fake embeddings and a temp vector DB; one integration test that indexes sample posts, retrieves related posts, and checks the digest uses the context; check the fallback path.
- [ ] **M5-T8** Tag each post with its stock tickers and company names (from text, OCR and file name). Store them in the DB and in the vector DB metadata.
- [ ] **M5-T9** Simple search per stock, no LLM: search by ticker or company name. Show all matching posts (date, title, source link, media name) and simple counts (mentions per day, channels, PDF vs image). This is the manual path for work and verification.

**Done when:** a new PDF or image post is indexed after OCR, related old posts come back from the vector DB, a stock search shows its posts and counts without an LLM, and the digest uses that context. Tests pass without network or paid keys.

## M6 — LLM digest from OCR

Goal: turn the OCR text of each PDF or image (with RAG context from M5) into a clean title and description with an LLM. Also check Docling Rust for faster parsing.

- [ ] **M6-T1** Check Docling Rust (or another fast Rust parser) as a faster replacement for the Python Docling step. Compare speed and text quality on our sample PDFs and images.
- [ ] **M6-T2** Add an LLM step: send the post caption + OCR text + RAG context to an LLM and get back `title`, `description` and a short `key points` list. All input must pass through `prepare_llm_text()` (M9-T6); no config or secret values.
- [ ] **M6-T3** Save the LLM output in the DB (new table or columns). Keep the old title/description builder as fallback when the LLM fails or the text is empty.
- [ ] **M6-T4** Add `[llm]` config (provider, model, timeout, max input chars) and put the API key in `.env` (never commit).
- [ ] **M6-T5** Support a local LLM backend (for example Ollama or llama.cpp) next to a cloud LLM. Set `provider = local` or `provider = cloud` in `[llm]`. With local, no post text leaves the machine and no API key is needed.
- [ ] **M6-T6** Compare local LLM models on our sample OCR text: check title/description quality and speed. Pick one small local model as the default.
- [ ] **M6-T7** Limit cost: cap OCR text and context sent to the LLM, skip very small or empty posts, log token use.
- [ ] **M6-T8** Tests: unit tests with a fake LLM client; one integration test with real sample OCR text; check the fallback path and the local/cloud switch.
- [ ] **M6-T9** LLM stock analysis: for a ticker, take the posts found by the M5 stock search and RAG, and make a rich summary (key points, numbers, risks, recent changes). Each point must cite its source post link so it can be checked.
- [ ] **M6-T10** Verification mode: show the same data in two ways: the plain M5 list and counts (no LLM) next to the LLM summary. Flag any LLM point that has no source post.

**Done when:** a PDF or image post gets a clean LLM title and description in `digest`, a stock page shows both a plain search list and an LLM analysis with source links, the LLM can run local (Ollama or llama.cpp) or cloud, and tests pass without network or API keys.

## M7 — Mobile application

Goal: bundle the feed and digest in a mobile web app. The mobile web UI is the main output. Telegram send becomes an option, not the only output.

- [ ] **M7-T1** Choose the app stack and the backend API shape (feed list, item detail, mark read/sent, send). Build the first version as a mobile web UI (works in a phone browser, can be added to the home screen).
- [ ] **M7-T2** Backend API: read digest items, post status, mark items read/sent, trigger send. Keep the Telegram bot token on the server, never in the app.
- [ ] **M7-T3** Mobile web UI screens:
  - Feed list: title, description, media name, source link, time.
  - Item detail: PDF/image preview, full OCR text, open source link, share.
  - Rich actions: search, filter by channel or date, mark read, mark sent, star/save.
  - Settings: target channel, turn Telegram send on or off.
- [ ] **M7-T4** Make send optional: add a `[delivery]` config (or CLI flag) with `telegram_send = true/false`. When off, `digest` only saves items for the web UI and does not call Telegram `sendMessage`. When on, it sends to Telegram and still shows items in the web UI.
- [ ] **M7-T5** One item state in the DB (for example `shown`, `read`, `sent`, `starred`) so the web UI and Telegram send do not repeat or clash.
- [ ] **M7-T6** Auth between app and backend (token or login), and safe storage on the phone.
- [ ] **M7-T7** Offline handling: show last saved feed when the network is down.
- [ ] **M7-T8** Tests: unit tests for the API and delivery switch; one end-to-end flow on an emulator or real phone.
- [ ] **M7-T9** On-device lite LLM: run a small mobile model (for example Gemma 3n, Qwen small, or SmolLM via llama.cpp, MLC or MediaPipe) on the phone for title/description/key points and simple RAG answers. It must work offline and without a server.
- [ ] **M7-T10** Check phone limits for the lite LLM: RAM, storage size of the model file, speed per post, and battery. Pick a small default model (around 0.5B to 2B parameters). If the phone cannot run it, fall back to the server LLM or the plain title/description builder.
- [ ] **M7-T11** Stock page in the app: search a ticker or company, see the plain post list and counts (no LLM), and a tab with the LLM analysis with source links. Works with local server LLM or the phone lite LLM.
- [ ] **M7-T12** Package and install (PWA install or APK for Android first; store later).

**Done when:** a user can open the app on a phone, see new digest items, open a PDF/image post, search or filter items, search a stock and see both plain data and LLM analysis, mark items sent, turn Telegram send on or off, and run a lite LLM on the phone (or fall back cleanly when the phone is too weak).

## M8 — X.com (Twitter) ingestion

Goal: read recent posts from people listed in `config.toml` under `[twitter] users`, using the official X API v2. Each post keeps its source link.

- [x] **M8-T1** X API v2 client with bearer token from `.env` (`TWITTER_BEARER_TOKEN`): resolve user id, fetch recent posts per user. Code in `clients/twitter.py`.
- [x] **M8-T2** `TwitterUserSource` implements `PostSource`: turn tweets into `RawPost` with `source = "twitter"` and save the newest tweet id per user in `meta`, so a second poll fetches only new posts. Code in `sources/twitter.py`.
- [x] **M8-T3** Config `[twitter]`: `enabled`, `api_base`, `users`, `max_results`. `poll` reads Telegram and X (when enabled).
- [x] **M8-T4** `poll` output names the source: `poll [telegram]: ...`, `poll [twitter]: ...`, then the total line. Digest source link for X posts is `https://x.com/<handle>/status/<id>`.
- [ ] **M8-T5** Test with a real X bearer token and 2 handles (paid X API tier).
- [ ] **M8-T6** X media OCR: download X photo files and run OCR on them (Telegram `getFile` is not used for X).

**Done when:** `poll` with `[x] enabled = true` saves posts from the configured handles, shows source lines, and a second poll adds 0 new posts.

## M9 — Protect secrets in the repo with SOPS

Goal: keep secrets (Telegram bot token, Twitter bearer token, LLM keys) encrypted in the repo with Mozilla SOPS. No plain secret in git.

- [ ] **M9-T1** Pick the SOPS key method (age key is simple and local) and store the private key outside the repo (for example `~/.config/sops/age/keys.txt`). Write the public key in `.sops.yaml` creation rules for the secret files.
- [ ] **M9-T2** Add an encrypted secrets file (for example `secrets.enc.yaml` with `TELEGRAM_BOT_TOKEN`, `TWITTER_BEARER_TOKEN`, LLM keys) and commit it. Keep `.env` and `*.dec.yaml` in `.gitignore`. Add a `.env.example` with names only.
- [ ] **M9-T3** Add a small script or command to run signalfeed with decrypted secrets (for example `sops exec-env secrets.enc.yaml 'uv run python -m signalfeed poll'`) so no plain `.env` file is needed.
- [ ] **M9-T4** Update the config loader and tests: secrets come from environment after SOPS decrypt; a local `.env` still works for development. Unit test with fake env values.
- [ ] **M9-T5** Document in README: first-time setup, how to edit secrets (`sops secrets.enc.yaml`), key rotation, and what to do if a secret leaks (rotate the token, re-encrypt).
- [x] **M9-T6** LLM secrets guardrail: `src/signalfeed/guardrail.py` blocks tokens, API keys, `KEY=value` secret lines and known secret values before any LLM call. It asks for user permission first (`approved=True` only after a clear yes). Rule added to `WORKING-RULES.md`; unit tests in `tests/unit/test_guardrail.py`.
- [x] **M9-T7** Git hooks `.githooks/pre-commit` and `.githooks/pre-push` with `.githooks/check_secrets.py`: block commits and pushes that add plain-text tokens, API keys, private keys, secret `KEY=value` lines, `.env`, `config.toml` or decrypted secret files. Enable with `git config core.hooksPath .githooks`.

**Done when:** the repo has an encrypted secrets file, README shows how to run `poll` and `send` with `sops exec-env`, and no secret value is stored in plain text in git.

## Later (not now)

- TDLib source, if we start with the Bot API.
- AI summary of items.
- More delivery targets.

## Risks and limits

- The Bot API cannot read other people's channels. If your channels are not yours, we need TDLib and a phone login.
- Edited or deleted posts are not handled in the first version.
- Telegram message limit is 4096 characters.