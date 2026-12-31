# OCR and digest flow

This file explains how `ocr`, `digest` and `send` work today. M2 (parse and filter) is not active yet, so the digest reads `raw_posts` directly.

## 1. Short picture

```
poll  -> raw_posts.jsonl (text, media_kind, file_name, file_id)
ocr   -> ocr/<channel>_<message_id>.md + ocr_file in raw_posts.jsonl
digest -> prints the digest text (no send)
send  -> sends the digest to digest.target_chat, saves digests.jsonl + sent_items.jsonl
```

Run the steps in this order: `poll`, then `ocr`, then `send`. `digest` is for looking at the output before you send.

## 2. OCR flow (`uv run python -m signalfeed ocr`)

1. The command loads `config.toml`. If `[ocr] enabled = false`, it prints `ocr done: disabled in config` and stops.
2. It asks the store for `posts_missing_ocr()`: posts where:
   - `media_kind` is `photo` or `document`,
   - `file_id` is not empty,
   - `ocr_text` is empty.
   Posts already processed are skipped, so you can run `ocr` again safely. Use `ocr --force` to process all media posts again, even those that already have OCR text.
3. For each post, it calls the official Bot API:
   - `getFile` with the post `file_id` → gets `file_path`.
   - Downloads the file from `https://api.telegram.org/file/bot<token>/<file_path>` to `[ocr] media_dir` (default `data/telegram/media`) inside the media type folder: `photo/` or `document/`.
   - The file name is `<channel>_<message_id><ext>`. The extension comes from `file_name` or `file_path`; photos default to `.jpg`.
4. For a PDF, the file is first split into one PDF per page under `[ocr] media_dir/pages/<channel>_<message_id>/page_NNN.pdf`. Image posts are one page.
5. Docling extracts the text from each page (`extract_document_text`):
   - Pages run in parallel with `[ocr] page_workers` threads (default 4). Telegram OCR and company OCR use separate pools. For company OCR all pages of all pending files share one pool, so files do not wait for each other. A busy Screener pool does not block Telegram OCR.
   - `DocumentConverter` with a PDF pipeline. Layout and table models use the GPU when PyTorch sees one (`AcceleratorDevice.AUTO`), and fall back to CPU when not.
   - RapidOCR on onnxruntime reads text from images and scanned PDF pages.
   - The converter is built once per worker thread. Models load on first use. The first run downloads the models (about 0.5 GB or more) to the user cache. Later runs use the cache.
   - Each page gets a final state: `PARSED`, `EMPTY` (blank page or no text found), `FAILED`, or `MANUAL_REVIEW` (still unresolved after the fallbacks). The post report is saved in `data/store/reports/<channel>_<message_id>.md` with one line per page, and every step shows its quality gate reply (`gate: PASS`, `gate: RETRY [rules]`, `gate: BLANK`, `gate: off`, or `gate: unavailable`). Company OCR progress shows file and page bars and one line per finished file with its failed page count (pages that did not end as `PARSED`).
   - **Quality gate (zero-LLM):** runs only for document types in `[ocr.quality] doc_types` (default `["investor_presentation"]`); other files get `gate: off`. After each extraction step, OpenCV measures the page image (dark and white pixel ratio, connected components, text-like regions, large graphic regions) and the text (characters, words, figure placeholders). Rules: fewer than `min_words` words (skipped on the first and last page of a file, and on presentation files, because slides can be blank), zero characters, high dark pixel ratio with few words, large dark graphic region with almost no text. Structure rules (`services/page_structure.py`) also flag: a table with fewer than `min_table_rows` rows, empty cell ratio above `max_empty_table_cell_ratio`, a row with a cell count that differs from the header, or a text cell in a numeric column (`table_bad_numeric`); a ratio of lines with 3 words or less above `max_short_line_ratio` (`many_short_lines`, skipped on presentation files because slides have many short labels); a lowercase word glued to a number such as `in2025` (`glued_number`); and repeated lines on one page above `max_repeated_line_ratio` (`repeated_lines`). Thresholds live in `[ocr.quality]`. A blank page (no text, almost no dark pixels) is `EMPTY`. The gate is an extraction-completeness check only. It does not check meaning.
   - **First fallback (local VLM):** when `[ocr.fallback_local] enabled = true`, a page that fails the gate is sent (page image + Docling text + JSON prompt) to an OpenAI-compatible local endpoint (for example Ollama with Granite Vision). The gate runs again on the reply.
   - **Google fallback:** when local did not resolve the page and `[ocr.fallback_google] enabled = true`, the page image (rendered at 220 DPI) goes to Google AI (Gemini) through its OpenAI-compatible endpoint with a clean Markdown prompt from `prompt` in config. Models run in rotation (`models` list), and each model has its own `requests_per_minute` limit (shared by all OCR workers) and its own `parallel_requests` limit (calls in flight at the same time). A call uses the first model with a free slot. When the first model is at its limit, the next model runs in parallel up to its own limit. If a model fails or returns no text, the next model is tried. Calls wait only when every model is at its limit. The reply is used as plain Markdown. The gate runs again on the reply.
   - **Presentations (PPT):** for a presentation file (file name or caption has `presentation`, `investor`, `ppt` or `slide`), Docling is skipped when Google is enabled. Every page goes to Google only, with up to `max_attempts` tries (default 3) before the page goes to `MANUAL_REVIEW`. PPT pages use a separate worker pool sized to the total parallel limit (20 with two models at `parallel_requests = 10`). A quality gate failure is retried at once. An API error such as HTTP 503 is retried after `error_wait_seconds` (default 30 seconds). Page stitching and Markdown cleaning run as usual.
   - **LlamaParse fallback:** when Google did not resolve the page and `[ocr.fallback_llamaparse] enabled = true`, the page file is uploaded to LlamaParse without a custom prompt. The tier is `cost_effective` by default or `agentic`; `fast` is never sent. The job is polled until it finishes, and the Markdown reply goes through the gate again. The API key comes from `.env` (`api_key_env`, default `LLAMA_CLOUD_API_KEY`).
   - **Last fallback (cloud VLM):** when Google did not resolve the page and `[ocr.fallback_cloud] enabled = true`, the page goes to a configurable cloud vision model. The API key comes from `.env` (`api_key_env`). Cloud is never required.
   - Each fallback level runs once per page. If a model returns bad JSON, the raw reply text is kept and the gate runs on it. A page that stays unresolved goes to `MANUAL_REVIEW` and is added to `data/store/review_queue.jsonl` (channel, message_id, page, file, method, reasons). Its Docling text is still used in the post OCR text. No page is retried forever.
6. The page text is joined in page order and cleaned by `services/markdown_clean.py` (code only, no LLM): page numbers, logos (for example `|POLYMED`) and repeated page headers or footers are removed, a sentence cut by a page break is joined, exact duplicate paragraphs are dropped, paragraphs over 1,200 characters are split at sentence ends, and tables and lists stay together. Presentation files (file name or caption has `presentation`, `investor`, `ppt` or `slide`) are never treated as transcripts. They keep line breaks and pipe tables, get a `---` rule between pages, fix glued words like `in2025` to `in 2025`, drop short lines that repeat on the same slide (20 characters or more), and keep a lowercase `#` line as plain text instead of a heading. For transcript files (file name or caption has `concall`, `transcript` or `earnings call`, or the text has speaker turns), speaker turns on one line are split to `**Name:** text` with no role; heading markers, table markup and list markers are removed, and each table row becomes a plain line, so the transcript is a seamless talk with only the speaker name in bold. Image placeholder lines (`<!-- image -->`) are not touched. The text is cut to 4,000,000 characters and saved to `ocr/<title>.md` using Docling's Markdown export. A page resolved by a JSON fallback keeps the model JSON as a fenced `json` block after the readable text. The file name comes from the title of the OCR text: up to five words from the first non-empty line, joined with `_`. The `.md` file starts with YAML front matter: `channel`, `message_id`, `posted_at`, `source`, `source_url`, `media_kind`, `file`, `file_name`, `file_id`, `ocr_note`, plus `doc_type`, `source_type`, `quarter` and `title` when they are found in the file name or text. Company OCR files keep `stock` and `file` and add the same found fields. The store removes this block when it reads the text for the digest. If Markdown is empty or fails, plain text is saved to `<title>.txt` instead. When the text is cut, a warning is logged and the post gets `ocr_note` in `raw_posts.jsonl`, with a message like `OCR text cut off: saved 4000000 of 5234567 chars`.
7. A failed file does not stop the run. It logs a warning, counts as `failed`, and the loop continues.
8. For each post, it prints one line: `<channel> <message_id>: <first line of OCR text>` when it works, or `<channel> <message_id>: OCR failed: <error>` when it fails. A file with no text counts as failed.
9. Last line: `ocr done: processed X, failed Y, manual review pages Z`. The exit code is 1 when `failed > 0`, else 0.
10. Docling, RapidOCR and Transformers log lines, warnings and progress bars are hidden, so the terminal shows only the result lines.

Limits to know:

- The Bot API download limit for bots is 20 MB per file. Larger files fail.
- Only PDFs and images with `media_kind` `photo` or `document` are processed.
- OCR text is text only. Tables and layout are flattened to plain text.

## 3. Digest flow

### 3.1 Pick posts (`select_unsent_posts`)

Used by both `digest` and `send`:

1. Read every post from `raw_posts`. There is no time window.
2. Drop posts whose key `channel:message_id` is already in `sent_items`.
3. Sort newest first by `posted_at`, then `message_id`.
4. Keep the first `[digest] max_items` posts (default 10). For `digest` only, skip this limit.

M2 filter (watchlist, keywords, score) is not applied yet.

### 3.2 Build the text (`build_digest`)

Header: `mkt-signal-feed — DD Mon, HH:MM` (UTC time).

Each item is one line with four fields: title | description | media file name | source.

```
1. Q4 results beat estimates | Profit up 12 percent | [PDF] report.pdf | Source: https://t.me/channel_name/123
```

- Title: the first non-empty line of the post text (caption first, else OCR text). If the post is one long line, the title ends at the first sentence, or at 120 characters with `...`. When there is no text, the media label is used, then the channel name.
- Description: the text after the title. All whitespace is collapsed, and the text is cut to 300 characters with `...`. It is left out when empty.
- Media label: `[image]` for photos, `[PDF] <file name>` for PDF files, `[file] <file name>` for other documents. Left out for text posts.
- Source link: `https://t.me/<username>/<message_id>` for `@username` channels, or `https://t.me/c/<id>/<message_id>` for numeric channel ids. Shown as `Source: <url>`.

For a PDF item, a short parsing report is added under the item: `OCR: passed (N pages)` when every page is `PARSED`, else `OCR: N pages, K with issues` and up to 5 lines like `page 3: MANUAL_REVIEW (gate: RETRY [low_words])`, then `+N more page(s) with issues`.

Footer: `N items from M channels` (M = count of different channels in that message).

Size limit: each Telegram message is at most 4096 characters. When a message is full, the builder starts a new message with the same header and continues the numbering. The footer reserve is 48 characters. A single item longer than the limit is cut with `...`.

### 3.3 Print or send

- `digest` takes every unsent post in the DB (no `max_items` limit), runs step 3.2, joins the messages with blank lines, and prints them. It does not send and does not save anything. If there are no unsent posts, it prints `digest: no new posts`. The `--dry-run` flag is accepted but does not change the output yet.
- `send` runs steps 3.1 and 3.2, then:
  1. Checks `[digest] target_chat` is set. If not, it stops with a config error. Use `@channel_username`, a numeric chat id like `-100...`, or `source`. With `source`, the chat is the channel id of the first post in the batch. This works for a private channel with no username.
  2. Sends each message with the official `sendMessage` call (link preview off).
  3. Saves one row in `digests` (time, full body, item count) and one row per item in `sent_items` (`channel:message_id`, digest id, time).
  4. Prints `send done: sent N items in M message(s)`, or `send done: nothing new` when there are no new posts.

Because `sent_items` is saved, a second `send` with no new posts sends nothing. The Digest panel in `run` uses the same selection as `send` (the `max_items` and `max_messages` limits), so the panel matches what is sent.

In `run`, the poll loop fetches new posts every `poll_interval_seconds`. A worker thread then runs Telegram OCR, the digest, and send, so a slow OCR step does not delay the next poll. A new post or a finished OCR run sends right away, in the same poll cycle. With no new work, `run` tries to send every `digest_interval_minutes` minutes. The first cycle drains the whole backlog in one burst: it repeats `send` until no unsent posts are left. Each send takes up to `max_items` posts and `max_messages` messages. The dashboard shows the latest new post titles and each ignored short post with its line count and the `min_lines` limit.

## 4. Things to remember

- The bot must be an admin in the source channel (to get posts) and in the target channel (to send the digest).
- `target_chat` must be `@username`, a numeric id, or `source`. A channel title does not work. A private channel has no username, so use a numeric id or `source`.
- If a post has a caption, OCR text is saved but not shown in the digest.
- Edited or deleted posts are not handled yet.
- `run` polls Telegram/X, runs OCR, builds and sends the digest, and runs the stock download scheduler in parallel when `[stocks] enabled = true`. It stops on the first poll or download error and keeps running on a send error. Send errors show in the Send digest panel.
