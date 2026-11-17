# Importing Claude.ai web chats

How to pull your **claude.ai** web conversations into the SSOT. There are two ways, and you may
switch between them at any time:

| Way | What you do | Attachments | Format | Files in the folder |
|---|---|---|---|---|
| **Official export** | request a data export at claude.ai, download its zips | no | `claude-chat-export` | `conversations-*.zip` |
| **Console** | paste a snippet into the browser's DevTools console | text attachments | `claude-chat` | `claude-export*.json` |

The official export is the simple way (and, in the app, a guided one). The console is for you if
you want the files you attached to a prompt as well: the official export leaves them out, and
without them a prompt such as "see the attached file" often cannot be understood later.

Both formats import as the same source, `claude-chat`, and project a chat to the same events:
the same conversation id, the same text, the same chain. So a chat that came first from an
export and later from the console (or the other way round) is not imported twice; the console
only adds its attachments. Exports and fetches that overlap are harmless too: ingest is
idempotent.

## What's captured

- **Text from text blocks.** claude.ai stores a message as a list of typed content blocks. Only
  the blocks of type `text` become the message's content (joined with a blank line). Dropped:
  Claude's **thinking**, **tool calls and tool results**, and the memory blocks claude.ai injects
  into a prompt. A message with no text (say, a prompt that was only a file) gives no event of
  its own.
- **Text attachments** (console only): every uploaded file Claude extracted text from (e.g.
  `.txt`/`.md`/`.py`/`.csv`). The gate is simply "has server-extracted text", not the file
  extension.
- **Branches:** edits and regenerations are kept as conversation branches (every fork wins).
- **Not captured:** images and other binary uploads (`files`). claude.ai keeps them, but they
  carry no text the pipeline could take.

### How attachments appear

Each text attachment is a user event of its own, marked `attachment` in its meta with its
`file_name` and `file_type`. In the SSOT it is a leaf beside the chat: it hangs on its prompt,
and the chat goes on from the prompt, not from the attachment. That is what keeps the chain the
same both ways.

When the chat is read as branches (by the sinks, the enrichment and the wiki's chat file), each
attachment is folded in right after its prompt, so Hindsight and the summary see **prompt →
attachment → answer**. A prompt that was only a file has no event of its own; its attachment
then follows the answer before it. If that answer has several prompts after it (the prompt was
edited), the attachment shows in each of their branches.

## Way 1 — the official export

1. **Request the export** in your claude.ai settings. claude.ai prepares it and gives you a
   manifest file (`member-manifest-*.json`) with the download links. The links are valid for
   **24 hours** and often work only **once**; they need you to be logged in at claude.ai.
2. **Download the conversation parts** — `conversations-000.zip` (more parts as
   `conversations-001.zip` …), each holding one `conversations.json`. The other zips of the
   export (projects, memories, …) are not read.
3. **Put the zips in the source's folder** and ingest (see
   [Into the pipeline](#into-the-pipeline)).

In the app this is one guided flow: you upload the manifest, open the links one by one and
upload the zips — see [the local app](app.md).

**Time ranges.** An export covers "all", the last 30, 60 or 90 days, or a range of your own, so
it is often a subset of your chats. Any range is fine, and exports that overlap import nothing
twice. If an export cuts a chat apart (some of its messages are missing), the file is rejected
with `messages miss their parent in the conversation`: request an export of **"all"** instead.

## Way 2 — the browser console

> **Why a browser snippet and not a script?** claude.ai sits behind Cloudflare, which blocks
> non-browser HTTP clients (stdlib `urllib` can't pass it on any network), and corporate
> machines often add TLS inspection on top. The DevTools console runs *inside* your already
> authenticated, already Cloudflare-cleared tab, so it just works — no `sessionKey` to copy,
> no extension to install. It calls claude.ai's internal API (the same endpoints the web app
> uses); it does **not** scrape the page.

The snippet fetches each conversation as content blocks
(`?tree=True&rendering_mode=messages&render_all_tools=true`), the same blocks the official
export has, plus the attachments.

1. Open a tab on **https://claude.ai** and make sure you're **logged in**.
2. Open DevTools → **Console**: `F12` (or `⌥⌘I` on macOS), then click the **Console** tab.
3. Open [`tools/claude_chat_export.js`](../tools/claude_chat_export.js), copy its **entire**
   contents, paste into the console, and press **Enter**.
4. Watch the log. It prints your org(s), the conversation count, and a paced line per fetched
   conversation. **It paces on purpose** (the API is rate-limited and monitored) — a sweep of
   ~100 chats takes a few minutes. **Let it finish.** On a `429`/`5xx` it backs off and retries
   automatically (honoring `Retry-After`), so you can leave it running.
5. When it's done it downloads **`claude-export-<today>.json`** (typically to `~/Downloads`), a
   JSON array of the conversations it fetched.

**Incremental.** The snippet remembers in your browser's `localStorage` (per org) which
conversations it has seen and when they last changed; you paste the **same** snippet every time,
with no date or other input to supply. The first run fetches every conversation; later runs
fetch only the ones that changed. If nothing changed it prints
`No changes since last run — nothing to download.` and downloads nothing — that's expected. To
fetch everything again (on a new browser, after clearing site data, or to rebuild the source),
paste `window.CLAUDE_EXPORT_FULL = true;` first, then the snippet.

**Files from the earlier fetch.** The snippet used to fetch `rendering_mode=raw`, whose message
text mixes Claude's thinking and tool placeholders into the answer. Such `claude-export*.json`
files are rejected (`old console format without content blocks`) and belong out of the folder.
You need no extra step to replace them: the first run of the current snippet fetches every
conversation again by itself.

**Multiple organizations?** If the log shows more than one org and it picked the wrong one,
re-run after telling it which to use — paste this first, then the snippet again:

```js
window.CLAUDE_EXPORT_ORG = "<the-org-uuid-from-the-printed-list>";
```

**Troubleshooting:**
- *"no organizations" / a login page* → you're not logged in on that tab. Log in and retry.
- *A Cloudflare "Just a moment…" / `403`* → run it on a normal logged-in `claude.ai` page tab
  (the snippet must execute in the page context), not on an API URL or a fresh blank tab.

## Into the pipeline

The pipeline reads import sources from `knowledge/<source>/` (gitignored — your data never gets
committed). Put the files there:

```bash
mkdir -p knowledge/claude-chat
mv ~/Downloads/conversations-*.zip knowledge/claude-chat/      # official export
mv ~/Downloads/claude-export-*.json knowledge/claude-chat/     # console
```

One-off:

```bash
python -m spine ingest knowledge/claude-chat --source claude-chat-export   # the zips
python -m spine ingest knowledge/claude-chat --source claude-chat          # the console files
python -m spine stats          # sanity-check: count + sources={'claude-chat': N}
```

Or, with a `spine.toml` (see `spine.toml.example`), add the entry once — one per way you use. The
two formats look for different file names, so both may point at the same folder:

```toml
[[knowledge]]
path   = "knowledge/claude-chat"     # a folder, not a file: the files are removed once read
format = "claude-chat-export"        # conversations-*.zip

[[knowledge]]
path   = "knowledge/claude-chat"
format = "claude-chat"               # claude-export*.json
```

…and then just `python -m spine ingest` (ingests every configured source), or `python -m spine
run` (ingest, then sync to the `[[sink]]` tables).

### The files are removed once read

Both formats **delete each file once its events are in the SSOT** — also when they were all
there already (an overlapping export). So nothing piles up in the folder, and the next run does
not read the file again. The raw data stays at claude.ai: to rebuild the source, request a new
export, or run the snippet with `window.CLAUDE_EXPORT_FULL = true`.

- A **rejected** file stays where it is, so you see the problem and can try again after an
  update.
- A file that cannot be deleted is reported as `NOT REMOVED <file>: <reason>`. That is a warning,
  not a rejection (its events are in the SSOT already): remove the file yourself.
- Point a `[[knowledge]]` entry of these formats at a **folder**. An entry naming a single file
  works once; the file is then gone, and every later run fails with `cannot read`.

No other format deletes anything; Claude Code's transcripts in particular are only read.

### When a file is rejected

A file that does not fit is rejected as a whole (`REJECTED <file>: <reason>`); the other files
are imported and the run ends with rc 2. The reason says what does not fit and how often:

| Reason | What to do |
|---|---|
| `old console format without content blocks (rendering_mode=raw)` | A file from the earlier fetch: remove it; the current snippet fetches everything again. |
| `messages miss their parent in the conversation` | The file holds part of a chat (an export of a time range, or a chat split across files): export "all". |
| `unknown content block type(s)` / `unknown sender(s)` | claude.ai changed its format; the normalizer needs an update. |
| `no message carries an attachments field` | The console fetch changed and the attachments would be lost; the snippet needs an update. |
| `the zip holds no conversations.json` / `more than one conversations.json` / `not a zip file` | Use the `conversations-*.zip` part of the export, as downloaded. |

## The weekly routine

Suggested cadence: **the end of the week, in the afternoon** — so you start the next
week up to date.

1. Run the snippet (Way 2) — a normal week fetches only the handful of changed conversations —
   or request an export (Way 1) whose time range covers the week (say, the last 30 days).
2. Move the file(s) into `knowledge/claude-chat/`.
3. `python -m spine run` (ingest → sync). The files are removed once read.

Re-sending a whole changed conversation is lossless: ingest dedups the turns it has stored,
appends the new ones, and records edits/regenerations as branches. If the snippet's state in
`localStorage` is ever lost, it just fetches everything next time (a bigger run, never data
loss).

## How it fits together

```
claude.ai ──(official export: conversations-*.zip)──────────────┐
claude.ai ──(tools/claude_chat_export.js: claude-export*.json)──┤
                                                                 ▼
   knowledge/claude-chat/ ──(spine ingest, source claude-chat)──▶ SSOT (events)
        └▶ spine sync ──▶ memory brain (Hindsight, …)
```

The normalizers are in `spine/normalizer/claude_chat.py`; the design is in
[`superpowers/specs/2026-11-17-v2-claude-chat-offizieller-export-design.md`](superpowers/specs/2026-11-17-v2-claude-chat-offizieller-export-design.md).
