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

- **One file, all chats.** The snippet downloads a single `claude-export.json` (a JSON array of
  full conversations, each with its complete message tree).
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
5. When it's done it downloads **`claude-export.json`** (typically to `~/Downloads`).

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
mv ~/Downloads/claude-export.json knowledge/claude-chat/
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
path   = "knowledge/claude-chat"     # folder holding claude-export.json
format = "claude-chat"
```

…and then just `python -m spine ingest` (ingests every configured source).

## Step 4 — Project into your memory brain (optional)

```bash
python -m spine sync           # uses the [sink] from spine.toml
# or do both at once:
python -m spine run            # ingest-all, then sync
```

## Re-running later

Export and re-ingest whenever you like — it's **idempotent**. Re-importing the same chats is a
no-op; conversations that grew get only their new turns appended; edits/regenerations show up as
new branches. There's no incremental cursor to manage on the export side — just re-run the
snippet and re-ingest.

## How it fits together

```
claude.ai  ──(tools/claude_chat_export.js, in your browser)──▶  claude-export.json
   └▶ knowledge/claude-chat/  ──(spine ingest, --source claude-chat)──▶  SSOT (events)
        └▶ spine sync  ──▶  memory brain (Hindsight, …)
```

The normalizer is `spine/normalizer/claude_chat.py`; design rationale and the verified API
shape are in [`specs/2026-06-11-claude-chat-normalizer-design.md`](specs/2026-06-11-claude-chat-normalizer-design.md).
