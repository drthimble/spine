# Importing claude.ai chats

Your **claude.ai** chats come into the SSOT through claude.ai's official data export (format
`claude-chat`, files `conversations*.zip`, or the `conversations*.json` a browser unpacked from
one). In the app it is a guided flow. Exports that overlap are harmless, and one source takes the
exports of any number of accounts: a chat is known by its id.

## What's captured

- **Text from text blocks.** claude.ai stores a message as a list of typed content blocks; only
  the blocks of type `text` become the message's content (joined with a blank line). Dropped:
  Claude's **thinking**, **tool calls and results**, and the memory blocks claude.ai injects into
  a prompt. The citation tags of a web search are dropped from Claude's answers too. A message
  with no text (a prompt that was only a file) gives no event.
- **Branches:** edits and regenerations are kept as branches of the chat.
- **The account:** each event keeps the id of the account the export names (`account_uuid` in its
  meta). Nothing uses it yet, and no sink gets it.
- **Text attachments**, each as a message of its own behind its prompt, as far as the export
  has them. **For older chats they may be missing**, also in a new export of "all": in exports of
  December 2026 a text file attached that month was there, while those attached from April to
  November 2026 were not, and nothing in the export says that they are missing. A prompt such as
  "see the attached file" may then not be understood later. Attachments Spine already has stay.
  The content of images and PDFs is in no export, so it is not captured.

## Getting the export

1. **Request the export** at claude.ai under **Settings › Privacy › Your data: Export data**.
   claude.ai prepares it and gives you a manifest file (`manifest-*.json`) with the
   download links. The links are valid for **24 hours** and often work only **once**; they need
   you to be logged in at claude.ai.
2. **Download the conversation parts**: `conversations-000.zip` (more parts as
   `conversations-001.zip` …), each holding one `conversations.json`. Safari unpacks a zip on its
   own; the `conversations.json` it leaves does as well. The other zips of the export
   (projects, memories, …) are not read.
3. **Put the files in the source's folder** and ingest (see [Into the pipeline](#into-the-pipeline)).

In the app this is one guided flow: you upload the manifest, open the links one by one and upload
the files (see [the app](app-settings.md#fetching-the-claudeai-export)).

**Time ranges.** An export covers "all", the last 30, 60 or 90 days, or a range of your own.
**"All" is the verified choice; the other ranges are untested.** A range that cuts off a chat's
earlier messages makes the file fail with `messages miss their parent in the conversation`: then
request an export of "all".

## Into the pipeline

The source reads its own folder, as the app sets it up:

```bash
mkdir -p knowledge/claude-chat
mv ~/Downloads/conversations-*.zip knowledge/claude-chat/
spine ingest knowledge/claude-chat --source claude-chat
```

Or add a `[[sources]]` entry to `spine.toml`, and `spine ingest` (or `spine run`) reads it every
time:

```toml
[[sources]]
path   = "knowledge/claude-chat"  # a folder, not a file: the files are removed once read
format = "claude-chat"
```

Up to Spine 2.1.0 this format was called `claude-chat-export`. An entry of that name keeps
working and reads the same files.

It needs no `name`: it is named after its format, and only a second entry of the same format
needs one ([sources.md](sources.md)).

The format **deletes each file once its chats are in the SSOT**, as every format but Claude Code
does ([sources.md](sources.md)); a rejected file stays. A one-off `spine ingest <file>` deletes
that file too, also one in `~/Downloads`: copy it first if you want to keep it. A lost export can
be replaced only by a new export.

To keep it current, request a new export of "all", move the files into the folder and run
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
| `this is a ChatGPT export: add it to a ChatGPT source` | ChatGPT's export has a `conversations.json` too. Move the file to the other source. |
| `nodes that repeat another node's id` / `nodes that no root reaches` | Two messages of a chat share a uuid, or their parents form a cycle: the file is broken. Export again; if it persists, the normalizer needs an update. |
| `the zip holds no conversations.json` / `more than one conversations.json` / `not a zip file` / `conversations.json is not UTF-8` | Use the `conversations-*.zip` part of the export, as downloaded. A download that broke off is `not a zip file` too: download it again, or request a new export. |

The normalizers are in `spine/normalizer/claude_chat.py`; the design is in
[`superpowers/specs/2026-11-17-v2-claude-chat-offizieller-export-design.md`](superpowers/specs/2026-11-17-v2-claude-chat-offizieller-export-design.md)
(German).
