# mkt-signal-feed — Design

## 1. What it does

Reads posts from a few Telegram channels. Keeps the useful posts. Posts a short curated digest to one Telegram channel.

First version is Telegram only. X.com comes later.

## 2. Goals (first version)

- **Goal 1:** Read posts from a few Telegram channels.
- **Goal 2:** Parse posts into clean feed items and filter out noise.
- **Goal 3:** Build a small digest and send it to a target Telegram channel.

Not in the first version: X.com, web page, AI summary, mobile app.

## 3. Rule: official tools only

We use only tools and APIs that Telegram itself publishes.

**Allowed:**

- Telegram Bot API (`https://api.telegram.org`).
- TDLib (Telegram Database Library) by Telegram, with `api_id` and `api_hash` from `my.telegram.org`.

**Not allowed:**

- Unofficial client libraries (Telethon, Pyrogram, GramJS).
- Scraping `t.me` web pages.
- Third-party paid "read Telegram" APIs.

## 4. How we read channels (main decision)

The official Bot API has one limit: **a bot can only read a channel if the bot is an admin in that channel.** A bot cannot read other people's channels.

So there are two official paths:

| | Option A: Bot API | Option B: TDLib with your account |
|---|---|---|
| Reads channels you own/control | Yes, bot must be admin | Yes |
| Reads channels you follow (others' channels) | No | Yes, public and private |
| Setup | Easy: token from @BotFather | Harder: install TDLib, login with phone and 2FA |
| Risk | None | Uses your personal account |

**Plan:** hide both paths behind one interface `PostSource`. Start with the one that matches your channels. Package `signalfeed.sources.telegram` and later `signalfeed.sources.telegram_tdlib`. X (Twitter) posts use `signalfeed.sources.twitter`. The rest of the system does not change.

If you want to read channels you do **not** control, Option B is the only official way.

## 5. Flow

```
Telegram channels
      |
  [ Source ]  poll new posts
      |
  raw_posts (SQLite)  drop duplicates by channel + message id
      |
  [ Parse ]  text, links, tickers, keywords
      |
  [ Filter ]  score and keep/drop rules
      |
  feed_items (SQLite)
      |
  [ Digest ]  top N items from the last X hours
      |
  [ Sender ]  post to target channel, log sent items
      |
Target Telegram channel
```

## 6. Tech stack

- Python 3.12 (already common on WSL).
- Standard library only for Option A: `urllib`, `sqlite3`, `json`, `tomllib`, `logging`. No third-party packages, so no unofficial code.
- Secrets in `.env` (never committed) or environment variables.
- Settings in `config.toml`.
- Tests with `unittest`.

## 7. Data (SQLite file `data/signalfeed.db`)

- `raw_posts`: channel, message_id, posted_at, text, links, fetched_at. Primary key: (channel, message_id).
- `meta`: key, value. Small settings and state, such as the Telegram update offset.
- `feed_items`: id, channel, message_id, tickers, score, reason, created_at.
- `sent_items`: dedupe key (content hash), digest_id, sent_at.
- `digests`: id, created_at, body, item_count.

First version (ingestion only) creates `raw_posts` and `meta`. The other tables come with M2 and M3.

## 8. Filter rules (config)

- `watchlist`: tickers or words that matter (for example `RELIANCE`, `NIFTY`).
- `include_keywords`: must match at least one.
- `exclude_keywords`: drop the post if it matches.
- `min_score`: keep items at or above this score.
- Score idea: watchlist ticker +3, include keyword +1, has a link +1. Exclude keyword → drop.
- `window_hours`: only use posts from the last X hours.
- `max_items`: maximum items in one digest.

Keep the reason for each kept item, so we can see why it passed.

## 9. Digest format

```
mkt-signal-feed — 19 Dec, 09:00

1. RELIANCE — Q4 results beat estimates
   Source: @channel_name | link
2. ...

3 items from 2 channels
```

- Maximum 4096 characters per Telegram message. Split into 2 messages if needed.
- Only new items go in. Sent items never repeat.

## 10. Repo layout

```
mkt-signal-feed/
  README.md
  WORKING-RULES.md
  pyproject.toml       uv project and package metadata
  config.example.toml
  .env.example
  .gitignore
  docs/
    DESIGN.md
    TASKS.md
  src/signalfeed/
    __init__.py
    __main__.py        entry: calls controllers.cli.main
    config.py          config.toml + .env loader
    models.py          RawPost
    logs.py            logging setup
    controllers/
      cli.py           argparse commands, call services
    services/
      ingest.py        poll flow: fetch, save, commit
      digest.py        digest text builder
      deliver.py       select unsent posts, send digest
      ocr.py           download and extract text with Docling
    sources/
      base.py          PostSource interface
      telegram.py      Telegram source (Bot API updates to RawPost)
      twitter.py       X (Twitter) source (tweets to RawPost)
    clients/
      telegram.py      Telegram Bot API client
      twitter.py       X (Twitter) API v2 client
    persistence/
      store.py         SQLite store
  tests/
    unit/              fast tests, mocked clients/OCR
    integration/       fake Bot API server and real Docling OCR
  data/                local DB, not committed
```

## 11. CLI

- `python -m signalfeed poll` — fetch new posts and save them. (done)
- `python -m signalfeed digest` — build digest text and print it (no send). (planned)
- `python -m signalfeed send` — send new digest to the target channel. (planned)
- `python -m signalfeed run` — poll and send on a schedule. (planned)

Run inside the uv virtual env: `uv run python -m signalfeed poll` or `uv run signalfeed poll`. Use `--config path` to pick another config file.

## 12. Decisions (confirmed 19 Dec 2026)

1. **Read path:** Option A, official Bot API. The bot is an admin in our own channel. You push the posts you want processed into that channel.
2. **Scope now:** ingestion only (Goal 1). Parse, filter, digest and sender are skipped for now.
3. **Digest timing:** not decided yet. It is configurable in `config.toml` under `[schedule]`: `digest_interval_minutes` (default 1440 = daily) and `poll_interval_seconds`.
4. **Python and env:** Python 3.12+. Virtual env and package managed by `uv`. Package layout is `src/signalfeed`. Standard library only.
5. **Tests:** minimal unit tests (positive cases only) with `unittest`, plus one end-to-end test. The end-to-end test runs `poll` twice against a local fake Bot API server and checks that 3 posts are stored once and the second poll adds 0.