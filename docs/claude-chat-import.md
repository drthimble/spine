# Importing claude.ai chats

Your **claude.ai** chats come into the SSOT through claude.ai's official data export (format
`claude-chat-export`, files `conversations-*.zip`). In the app it is a guided flow. The chats are
recorded as source `claude-chat`; exports that overlap are harmless.

## What's captured

- **Text from text blocks.** claude.ai stores a message as a list of typed content blocks; only
  the blocks of type `text` become the message's content (joined with a blank line). Dropped:
  Claude's **thinking**, **tool calls and results**, and the memory blocks claude.ai injects into
  a prompt. The citation tags of a web search are dropped from Claude's answers too. A message
  with no text (a prompt that was only a file) gives no event.
- **Branches:** edits and regenerations are kept as branches of the chat.
- **Not captured:** attachments. The official export leaves out the files you attached to a
  prompt, so a prompt such as "see the attached file" may not be understood later.

## Getting the export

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

## Into the pipeline

The source reads its own folder, as the app sets it up:

```bash
mkdir -p knowledge/claude-chat-export
mv ~/Downloads/conversations-*.zip knowledge/claude-chat-export/
spine ingest knowledge/claude-chat-export --source claude-chat-export
```

Or add a `[[sources]]` entry to `spine.toml`, and `spine ingest` (or `spine run`) reads it every
time:

```toml
[[sources]]
path   = "knowledge/claude-chat-export"  # a folder, not a file: the files are removed once read
format = "claude-chat-export"
```

It needs no `name`: it is named after its format, and only a second entry of the same format
needs one ([sources.md](sources.md)).

The format **deletes each file once its chats are in the SSOT**, as every format but Claude Code
does ([sources.md](sources.md)); a rejected file stays. A one-off `spine ingest <file>` deletes
that file too, also one in `~/Downloads`: copy it first if you want to keep it. A lost export can
be replaced only by a new export.

To keep it current, request a new export of "all", move the zips into the folder and run
`spine run`. Sending a whole changed chat again loses nothing: ingest keeps the turns it has,
appends the new ones and records edits and regenerations as branches.

### When a file is rejected

A file that does not fit is rejected as a whole (`REJECTED <file>: <reason>`); the other files are
imported and the run ends with rc 2. The reason says what does not fit and how often:

| Reason | What to do |
|---|---|
| `messages miss their parent in the conversation` | The file holds part of a chat (an export of a time range): export "all". |
| `unknown content block type(s)` / `unknown sender(s)` | claude.ai changed its format; the normalizer needs an update. |
| `… the claude-chat normalizer does not know this shape` (e.g. `conversations have no chat_messages list`, `messages have no sender`, `messages have no uuid`) | The file is not a claude.ai chat export, or claude.ai changed its format; the normalizer needs an update. |
| `nodes that repeat another node's id` / `nodes that no root reaches` | Two messages of a chat share a uuid, or their parents form a cycle: the file is broken. Export again; if it persists, the normalizer needs an update. |
| `the zip holds no conversations.json` / `more than one conversations.json` / `not a zip file` / `conversations.json is not UTF-8` | Use the `conversations-*.zip` part of the export, as downloaded. A download that broke off is `not a zip file` too: download it again, or request a new export. |

The normalizers are in `spine/normalizer/claude_chat.py`; the design is in
[`superpowers/specs/2026-11-17-v2-claude-chat-offizieller-export-design.md`](superpowers/specs/2026-11-17-v2-claude-chat-offizieller-export-design.md)
(German).
