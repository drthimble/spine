# Importing claude.ai chats

There are two ways to bring your **claude.ai** chats into the SSOT, and you may switch between
them at any time:

| Way | What you do | Attachments | Format | Files |
|---|---|---|---|---|
| **Official export** | request a data export at claude.ai, download its zips | no | `claude-chat-export` | `conversations-*.zip` |
| **Console** | paste a script into the browser's DevTools console | text attachments | `claude-chat` | `claude-export*.json` |

The official export is the simple way (and, in the app, a guided one). The console is for you if
you want the files you attached to a prompt as well: the official export leaves them out, and
without them a prompt such as "see the attached file" often cannot be understood later.

Both formats record the source `claude-chat` and give a chat the same events: the same id, the
same text, the same chain. So a chat that came first from an export and later from the console
(or the other way round) is not imported twice; the console only adds its attachments. Exports
and fetches that overlap are harmless too.

## What's captured

- **Text from text blocks.** claude.ai stores a message as a list of typed content blocks; only
  the blocks of type `text` become the message's content (joined with a blank line). Dropped:
  Claude's **thinking**, **tool calls and results**, and the memory blocks claude.ai injects into
  a prompt. The citation tags of a web search are dropped from Claude's answers too, so both
  ways give the same text. A message with no text (a prompt that was only a file) gives no event.
- **Text attachments** (console only): every uploaded file claude.ai extracted text from, whatever
  its extension.
- **Branches:** edits and regenerations are kept as branches of the chat.
- **Not captured:** images and other binary uploads; they carry no text the pipeline could take.

Each text attachment is a user event of its own, marked `attachment` in its meta with its
`file_name` and `file_type`. In the SSOT it is a leaf beside the chat: it hangs on its prompt, and
the chat goes on from the prompt, which keeps the chain the same both ways. When the chat is read
as branches (by the sinks, the enrichment and the wiki), each attachment follows its prompt, so
Hindsight and the summary read **prompt → attachment → answer**. A prompt that was only a file
has no event of its own; its attachment then follows the answer before it.

## Way 1: the official export

1. **Request the export** at claude.ai under **Settings › Privacy › Your data: Export data**.
   claude.ai prepares it and gives you a manifest file (`member-manifest-*.json`) with the
   download links. The links are valid for **24 hours** and often work only **once**; they need
   you to be logged in at claude.ai.
2. **Download the conversation parts**: `conversations-000.zip` (more parts as
   `conversations-001.zip` …), each holding one `conversations.json`. The other zips of the export
   (projects, memories, …) are not read.
3. **Put the zips in the source's folder** and ingest (see [Into the pipeline](#into-the-pipeline)).

In the app this is one guided flow: you upload the manifest, open the links one by one and upload
the zips (see [the app](app-settings.md#fetching-the-claudeai-export)).

**Time ranges.** An export covers "all", the last 30, 60 or 90 days, or a range of your own.
**"All" is the verified choice; the other ranges are untested.** A range that cuts off a chat's
earlier messages makes the file fail with `messages miss their parent in the conversation`: then
request an export of "all".

## Way 2: the browser console

claude.ai sits behind Cloudflare, which blocks HTTP clients outside a browser. The DevTools
console runs inside your logged-in tab, so the script needs no session key and no extension. It
calls claude.ai's own API (the endpoints the web app uses) and fetches each chat as the same
content blocks the official export has, plus the attachments.

1. Open a tab on **https://claude.ai** and make sure you are **logged in**.
2. Open DevTools → **Console**: `F12` (or `⌥⌘I` on macOS).
3. Copy the script: in the app, at the source (card **Sources**), open **Script to copy** and
   press **Copy**. Without the app it is
   [`spine_app/web/static/claude_chat_export.js`](../spine_app/web/static/claude_chat_export.js);
   copy its **entire** contents. Paste it into the console and press **Enter**.
4. Watch the log: your organizations, the number of chats, a line per fetched chat. **It paces on
   purpose** (the API is rate-limited), so ~100 chats take a few minutes; **let it finish**. On a
   `429` or `5xx` it waits and retries by itself.
5. At the end it downloads **`claude-export-<today>.json`**, a JSON array of the chats it
   fetched.

**Incremental.** The script remembers in your browser's `localStorage` (per organization) which
chats it has seen and when they last changed, so you paste the **same** script every time. The
first run fetches every chat, later runs only the changed ones; with no change it prints
`No changes since last run — nothing to download.` and downloads nothing. To fetch everything
again (a new browser, cleared site data, a rebuilt source), paste
`window.CLAUDE_EXPORT_FULL = true;` first, then the script.

**Several organizations?** The script takes the first one. To take another, paste this first,
then the script again:

```js
window.CLAUDE_EXPORT_ORG = "<the-org-uuid-from-the-printed-list>";
```

**Troubleshooting:** "no organizations" or a login page means you are not logged in on that tab.
A Cloudflare "Just a moment…" or a `403`: run it on a normal claude.ai page, not on an API URL
or a blank tab.

## Into the pipeline

Each way has its own folder, as the app sets them up:

```bash
mkdir -p knowledge/claude-chat-export knowledge/claude-chat
mv ~/Downloads/conversations-*.zip knowledge/claude-chat-export/   # official export
mv ~/Downloads/claude-export-*.json knowledge/claude-chat/         # console
spine ingest knowledge/claude-chat-export --source claude-chat-export
spine ingest knowledge/claude-chat --source claude-chat
```

Or add one `[[sources]]` entry per way you use to `spine.toml`, and `spine ingest` (or
`spine run`) reads them every time:

```toml
[[sources]]
path   = "knowledge/claude-chat-export"  # a folder, not a file: the files are removed once read
format = "claude-chat-export"

[[sources]]
path   = "knowledge/claude-chat"
format = "claude-chat"
```

The two formats look for different file names, so both entries could also share one folder.
Neither needs a `name`: each is named after its format, and only a second entry of the same
format needs one ([sources.md](sources.md)).

Both formats **delete each file once its chats are in the SSOT**, as every format but Claude Code
does ([sources.md](sources.md)); a rejected file stays. A one-off `spine ingest <file>` deletes
that file too, also one in `~/Downloads`: copy it first if you want to keep it. A lost console
file can be fetched again only with `window.CLAUDE_EXPORT_FULL = true`, a lost export only by a
new export.

To keep it current, run the script again (or request a new export of "all"), move the file into
its folder and run `spine run`. Sending a whole changed chat again loses nothing: ingest keeps
the turns it has, appends the new ones and records edits and regenerations as branches.

### When a file is rejected

A file that does not fit is rejected as a whole (`REJECTED <file>: <reason>`); the other files are
imported and the run ends with rc 2. The reason says what does not fit and how often:

| Reason | What to do |
|---|---|
| `old console format without content blocks (rendering_mode=raw)` | A file of an older console script: remove it and fetch again with the current script. |
| `messages miss their parent in the conversation` | The file holds part of a chat (an export of a time range, or a chat split across files): export "all". |
| `unknown content block type(s)` / `unknown sender(s)` | claude.ai changed its format; the normalizer needs an update. |
| `… the claude-chat normalizer does not know this shape` (e.g. `conversations have no chat_messages list`, `messages have no sender`, `messages have no uuid`) | The file is not a claude.ai chat export, or claude.ai changed its format; the normalizer needs an update. |
| `nodes that repeat another node's id` / `nodes that no root reaches` | Two messages of a chat share a uuid, or their parents form a cycle: the file is broken. Fetch or export again; if it persists, the normalizer needs an update. |
| `no message carries an attachments field` | The console fetch changed and the attachments would be lost; the script needs an update. |
| `the zip holds no conversations.json` / `more than one conversations.json` / `not a zip file` / `conversations.json is not UTF-8` | Use the `conversations-*.zip` part of the export, as downloaded. A download that broke off is `not a zip file` too: download it again, or request a new export. |

The normalizers are in `spine/normalizer/claude_chat.py`; the design is in
[`superpowers/specs/2026-11-17-v2-claude-chat-offizieller-export-design.md`](superpowers/specs/2026-11-17-v2-claude-chat-offizieller-export-design.md)
(German).
