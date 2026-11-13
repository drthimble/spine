# Importing Claude.ai web chats

How to pull your **claude.ai** web conversations into the SSOT — without the admin-gated
full data export. You run a small snippet in your browser; the pipeline does the rest.

> **Why a browser snippet and not a script?** claude.ai sits behind Cloudflare, which blocks
> non-browser HTTP clients (stdlib `urllib` can't pass it on any network), and corporate
> machines often add TLS inspection on top. The DevTools console runs *inside* your already
> authenticated, already Cloudflare-cleared tab, so it just works — no `sessionKey` to copy,
> no extension to install. It calls claude.ai's internal API (the same endpoints the web app
> uses); it does **not** scrape the page.

## What you get / what's captured

- **Incremental delta files.** The snippet downloads a dated `claude-export-<YYYY-MM-DD>.json` (a
  JSON array of conversations). The **first** run (or after `window.CLAUDE_EXPORT_FULL = true`)
  is a full baseline; later runs contain only conversations that changed since the last run. It
  remembers what it has seen in your browser's `localStorage` (per org) — you paste the **same**
  snippet every time, with no date or other input to supply.
- **Captured:** human + assistant message text, and **text attachments** — any uploaded file
  Claude extracted text from (e.g. `.txt`/`.md`/`.py`/`.csv`). The gate is simply "has
  server-extracted text," not the file extension. Edits and regenerations are preserved as
  conversation **branches** (every-fork-wins).
- **Not captured (yet, v2):** image/binary uploads (`files[]`) and web-search citations
  (`sync_sources`). These are excluded automatically.

## Step 1 — Export from claude.ai (the one manual step)

1. Open a tab on **https://claude.ai** and make sure you're **logged in**.
2. Open DevTools → **Console**: `F12` (or `⌥⌘I` on macOS), then click the **Console** tab.
3. Open [`tools/claude_chat_export.js`](../tools/claude_chat_export.js), copy its **entire**
   contents, paste into the console, and press **Enter**.
4. Watch the log. It prints your org(s), the conversation count, and a paced `[i/N]` line per
   conversation. **It paces on purpose** (the API is rate-limited and monitored) — a sweep of
   ~100 chats takes a few minutes. **Let it finish.** On a `429`/`5xx` it backs off and retries
   automatically (honoring `Retry-After`), so you can leave it running.
5. When it's done it downloads **`claude-export-<today>.json`** (typically to `~/Downloads`). If
   nothing changed since the last run it prints `No changes since last run — nothing to download.`
   and downloads nothing — that's expected. To force a full re-baseline (e.g. on a new browser,
   or after clearing site data), paste `window.CLAUDE_EXPORT_FULL = true;` first, then the snippet.

**Multiple organizations?** If the log shows more than one org and it picked the wrong one,
re-run after telling it which to use — paste this first, then the snippet again:

```js
window.CLAUDE_EXPORT_ORG = "<the-org-uuid-from-the-printed-list>";
```

**Troubleshooting:**
- *"no organizations" / a login page* → you're not logged in on that tab. Log in and retry.
- *A Cloudflare "Just a moment…" / `403`* → run it on a normal logged-in `claude.ai` page tab
  (the snippet must execute in the page context), not on an API URL or a fresh blank tab.

## Step 2 — Drop the file into the pipeline

The pipeline reads import sources from `knowledge/<source>/` (gitignored — your data never gets
committed). Put the export there:

```bash
mkdir -p knowledge/claude-chat
mv ~/Downloads/claude-export-*.json knowledge/claude-chat/   # keep the dated deltas alongside each other
```

## Step 3 — Ingest into the SSOT

One-off:

```bash
python -m spine ingest knowledge/claude-chat --source claude-chat
python -m spine stats          # sanity-check: count + sources={'claude-chat': N}
```

Or, if you keep a `spine.toml` (see `spine.toml.example`), add the block once:

```toml
[[knowledge]]
path   = "knowledge/claude-chat"     # folder of claude-export*.json deltas
format = "claude-chat"
```

…and then just `python -m spine ingest` (ingests every configured source).

## Step 4 — Project into your memory brain (optional)

```bash
python -m spine sync           # uses the `[[sink]]` tables from spine.toml
# or do both at once:
python -m spine run            # ingest-all, then sync
```

## The weekly routine

Suggested cadence: **the end of the week, in the afternoon** — so you start the next
week up to date.

1. Run the snippet (Step 1). A normal week fetches only the handful of changed conversations, so
   it's quick; it downloads a dated `claude-export-<date>.json`.
2. Move it into the folder alongside the previous deltas (Step 2) — the deltas accumulate there.
3. `python -m spine run` (ingest-all → sync), or `python -m spine ingest knowledge/claude-chat`.

The whole pipeline is **idempotent**: ingest reads every `claude-export*.json` in the folder,
dedups turns it has already stored, appends new ones, and records edits/regenerations as branches.
Re-sending a whole changed conversation in a delta is therefore lossless. State on the export side
lives in `localStorage`; if it's ever lost the snippet just does a full baseline next time (a
bigger run, never data loss).

## How it fits together

```
claude.ai  ──(tools/claude_chat_export.js, in your browser)──▶  claude-export.json
   └▶ knowledge/claude-chat/  ──(spine ingest, --source claude-chat)──▶  SSOT (events)
        └▶ spine sync  ──▶  memory brain (Hindsight, …)
```

The normalizer is `spine/normalizer/claude_chat.py`; design rationale and the verified API
shape are in [`superpowers/specs/2026-06-11-claude-chat-normalizer-design.md`](superpowers/specs/2026-06-11-claude-chat-normalizer-design.md).
