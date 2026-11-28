# Getting the data to import

| Source | Where to get it | Format, and what to point at |
|---|---|---|
| **Perplexity** | Export **per chat**: each chat saves as one Markdown file. Collect them in a folder. The files carry **no timestamp**, so a one-off `spine ingest` can backdate them with `--ingested-at YYYY-MM-DD`. | `perplexity`: the folder of `*.md` |
| **ChatGPT** | Settings → **Data controls → Export data**; the emailed zip holds one `conversations.json` with *all* chats. A file in which a message's parent is missing (an incomplete export) or parents form a cycle is rejected as a whole. In answers from a web search, the citation markers are removed and the sources are appended as a list of links. | `chatgpt`: the folder holding `conversations.json` |
| **Claude Code** | The session logs in `~/.claude/projects/<encoded-path>/<session-id>.jsonl`. Claude Code **deletes them after about 30 days**: import promptly; Spine then keeps them. | `claude-code`: one project folder or the whole `~/.claude/projects` |
| **claude.ai** | Two ways, freely switchable, both recording the source `claude-chat`, so a chat that comes both ways is not doubled: the **official export** (`conversations-*.zip`, no attachments; in the app a guided flow) and the **console script** (`claude-export-<date>.json`, with text attachments). Step by step: [claude-chat-import.md](claude-chat-import.md). | `claude-chat-export`: the folder of `conversations-*.zip`; `claude-chat`: the folder of `claude-export*.json` |
| **Hermes** | The official session export (`hermes sessions export --format jsonl`, see [the export job](#hermes-the-export-job)), named `session_export*.jsonl`: **one flat JSON session per line**. Spine reads the full history, compacted turns included, each turn once without its repeats; cron and subagent sessions and runtime messages (tool output, Hermes' own notices, compaction summaries) are left out. A file with a line Spine cannot read as a session (a truncated export, a session without an id, a kept message without an id or `message_uid`) is rejected as a whole. | `hermes`: the folder of `session_export*.jsonl` |
| **OpenWebUI** | Two ways, freely mixed in one source, both recording the source `openwebui`, so a chat that comes both ways is not doubled: the **browser export** (Settings → Chats → Export Chats, a `chat-export-<number>.json`, no attachment texts) and the **fetch**: with the instance's `url` and an API key, each `ingest` and `run` of the config's sources fetches all your chats, with the text of their attached files. Step by step: [OpenWebUI](#openwebui-upload-or-fetch). | `openwebui`: the folder of `chat-export-*.json` |
| **Hermes, old format** | Your own assistant's session export from before the official one: `session_export*.jsonl`, **one JSON session per line**. Cron and subagent sessions and runtime messages (tool output, Hermes' own notices, compaction summaries) are left out. A file with a line Spine cannot read as a session (a truncated export, a session or kept message without an id) is rejected as a whole. Neither Hermes format recognizes the other's files: in a folder such a file is skipped and stays, named on its own it is rejected. Both import as source `hermes`, so a session that comes both ways lands in the same chat. Like the official reader, it unwraps Hermes' envelope around a user message and leaves out the repeats after a context compaction (here: a turn with the same role, text and time as an earlier one; a turn without a time is never taken for a repeat). Where the two readers still read a turn differently (runtime messages only the official export marks as such), the chat branches from that turn on. | `hermes-legacy`: the folder of `session_export*.jsonl` |

Each row is either a one-off `spine ingest <path> --source <format>` or a `[[sources]]` entry
in `spine.toml` with that `format`. A relative `path` in `spine.toml` lies below the config
file's folder, and `~` is expanded (`~/.claude/projects`); a one-off path is relative to the
current folder.

**Every source has a name**: its `name`, else its format (`format = "hermes"` is named
`hermes`). A name is a lowercase letter, then up to 39 lowercase letters, digits, `_` or `-`,
and no two sources share one: the second source of a format needs a `name` of its own, or the
config is rejected with that hint. The name marks the entry's line in the output of `ingest` and
`run` (`[home] <path>: …`, with the path as resolved), in `--strict`'s stop and in `spine check`, and every event
carries it as `source_name` in its meta. The meta is not part of an event's id: an event that
comes again, from another source too, keeps the meta of its first import. The name does not
change the source an event records (the normalizer's, `openwebui` say), which is what sinks
compare (`async_sources`). A one-off `spine ingest <path> --source <format>` takes the name
from `--name NAME` (default: the format).

```toml
[[sources]]
name   = "home"              # optional; default: the format
path   = "knowledge/home"
format = "openwebui"
```

**Every format but Claude Code deletes each file once its chats are in the SSOT** (also when all
were in already), so nothing piles up and the next run does not read it again. Point such an
entry at a folder of its own, never at the original files or a single file: a single file is gone
after the first run. A rejected file stays where it is, and one that cannot be deleted is
reported as `NOT REMOVED <file>: <reason>` (a warning). Claude Code's transcripts are only read.

A file that cannot be read or parsed (not UTF-8, say, or an export of an unexpected shape) is
rejected with its reason (`REJECTED <file>: <reason>`): nothing of it is imported, the other
files are, and `ingest`/`run` end with rc 2. A folder that cannot be listed is rejected the same
way. `--strict` stops at the first rejection instead and names the file.

## Hermes: the export job

Spine reads what `hermes sessions export` writes. A job on the Hermes host runs, for example once a week:

```bash
hermes sessions export --format jsonl --redact --newer-than <cursor minus overlap> export.jsonl
```

The file reaches Spine named `session_export*.jsonl` (e.g. `session_export_2026-11-23.jsonl`), by upload or copied into the source's folder. Spine leaves out cron sessions (`source` `cron`) itself.

- **Keep an overlap.** `--newer-than` does not compare exactly against a session's `ended_at`. Query from the cursor minus a few days (e.g. 7) and, if you like, drop sessions with `ended_at` up to the cursor yourself. The overlap costs nothing: Spine does not add a turn it already has (same chat, same role, same text after the same previous turn), and within a session it keeps each `message_uid` once. A session missed at the border, though, is lost.
- **Redact.** For `jsonl`, `--redact` is opt-in: turn it on. It works on the message content and knows no list of values of your own; redact those (e.g. the values of an `.env`) in a step of your own before the file leaves the host. Keep the redaction stable: when a turn Spine already has comes back with a different text, Spine keeps both versions, as two branches of the chat from that turn on.
- **Unattended runs: check the exit code.** Move the cursor on only after a successful export (exit code 0, file written). Otherwise a failed run silently skips the sessions of its window. Don't deliver an export without chats, or remove it: one with only cron sessions is rejected ("no events parsed"), one with no sessions at all is skipped, and either stays in the folder until you remove it by hand.

## OpenWebUI: upload or fetch

An `openwebui` source gets its chats two ways, which one source can mix:

- **Upload**: OpenWebUI's browser export (Settings → Chats → Export Chats), a file
  `chat-export-<epoch ms>.json`, into the source's folder (in the app: **Add files**).
- **Fetch**: with `url` and an API key, every `spine ingest` without a path and every
  `spine run` (in the app: **Update now**) first fetches the chats from the instance into the
  source's folder, then reads the folder, uploads too. There is no command of its own, and no
  incremental fetch: each fetch gets every chat of the key's owner, archived ones too, and what
  Spine has already adds nothing, as an event's id is a hash of its content. A one-off
  `spine ingest <path> --source openwebui` fetches nothing.

```toml
[[sources]]
name         = "home"
format       = "openwebui"
path         = "knowledge/home"
url          = "https://openwebui.example.org"   # the instance's base URL
api_key_file = "secrets/source-home-api-key"     # or api_key_env = "…"
# timeout    = 300                               # socket timeout in seconds (default 300)
```

`url` is an http(s) address without a user or password, like a sink's `base_url`, and it needs
`api_key_file` or `api_key_env` (one of them, never the key itself). Without `url` the source
takes uploads only. A key or `timeout` without `url`, and any of these keys on another format,
are config errors.

### Setting up the instance

The instance must let API keys read chats and files. Its settings (environment variables):

```
ENABLE_API_KEYS=true
ENABLE_API_KEYS_ENDPOINT_RESTRICTIONS=true
API_KEYS_ALLOWED_ENDPOINTS=/api/v1/chats,/api/v1/files
```

The restriction keeps every API key to these endpoints. A user who is not an admin also needs
the permission **API Keys** in their group (`USER_PERMISSIONS_FEATURES_API_KEYS`). Then create a
key in your account settings in OpenWebUI and, with the key on the clipboard (macOS), write it
into the key file, in the folder of `spine.toml`:

```bash
umask 077 && mkdir -p secrets && pbpaste > secrets/source-home-api-key
```

The key never goes into `spine.toml`, the output or a log. The app's **API key** field writes the
same file ([Sources](app-settings.md#sources)).

### What a fetch does

1. `GET <url>/api/v1/chats/all` with the key as a bearer token, which is never sent on to a
   redirect. Then, for each file a message refers to, `GET <url>/api/v1/files/{id}` for the text
   OpenWebUI extracted from it. `timeout` is each request's socket timeout: the longest wait
   for one step (connecting, each read), not a limit on the whole request.
2. It writes the chats as `chat-export-api.json` into the source's folder, whole or not at all.
   The run reads it like an upload and deletes it once its chats are in. The name is always the
   same: a fetch the normalizer rejects stays there to be looked at, and the next fetch replaces
   it, so scheduled runs never pile up copies. Uploads keep their own names.

An account without chats gets no file and no error. A source whose folder is missing fetches
nothing; the run rejects the folder as for any source. A `url` on a path that is a file, not a
folder, fetches nothing either and is one rejected file (`` `url` needs a folder; <path> is a
file``; `--strict` stops there); the file itself is read. A fetch that fails (no connection, a
timeout, an HTTP status other than 200, an answer that is no chat data such as a proxy's login
page, a file request that fails other than with 404, a key that cannot be read) writes nothing,
and an earlier `chat-export-api.json` stays. It counts as one rejected file,
`REJECTED <url>: <reason>` (`cannot fetch <url>: HTTP 403 Forbidden; check …`, say), and the run
ends with rc 2; on 401 and 403 the reason names the three settings above. The uploads in the
folder are still read. `--strict` stops at the failed fetch. No reason ever holds the key.

### What a chat becomes

- **The whole tree.** A regenerated answer, or several models asked at once, become branches of
  the chat.
- **The visible text only.** Thinking, tool calls and their results, error texts and the RAG
  sources of an answer are left out. Older OpenWebUI versions wrote thinking and tool calls into
  an answer as `<details>` blocks of `type="reasoning"`, `"tool_calls"` or
  `"code_interpreter"`: these are removed with their content. Any other `<details type>` in an
  answer rejects the file, as the normalizer does not know it yet. An answer whose text
  OpenWebUI kept only in its `output` is read from there.
- **No half answers.** An answer still being written (a fetch may catch one) gives no event; the
  next fetch brings it whole. A message without text (a broken-off answer, a message that is only
  an image) gives none either. Their replies hang on the nearest turn above them that is kept.
- **Titles.** OpenWebUI's placeholder `New Chat` counts as no title, since a chat keeps the title
  of its first import.
- A file whose chats or messages are not shaped as the normalizer expects is rejected with what
  does not fit and how often.

**Attachments come by the fetch only.** The browser export, like `/api/v1/chats/all`, holds only
a reference to an uploaded file; the fetch adds the text OpenWebUI extracted from it. Each such
text becomes a user event of its own, marked `attachment` in its meta (with `file_id`,
`file_name` and `content_type`), a leaf under its message: nothing hangs on it, so the chat is
the same both ways and the fetch only adds the leaves. A deleted file (404) or one without text
gives none, and neither does a text with a NUL or any other control character (Unicode
category Cc: U+0000–U+001F and U+007F–U+009F) other than a tab, a line break (`\n`, `\r`) or a
form feed: binary junk OpenWebUI "extracted", from a macOS alias say, whose bytes read as Latin-1
hold C1 controls. A file listed twice in one message gives one leaf. **Images are never
imported.**

### Two instances

Each instance is a source of its own, with a name, its own folder and its own key file:

```toml
[[sources]]
name         = "home"
format       = "openwebui"
path         = "knowledge/home"
url          = "https://openwebui.example.org"
api_key_file = "secrets/source-home-api-key"

[[sources]]
name         = "work"
format       = "openwebui"
path         = "knowledge/work"
url          = "https://ai.example.com"
api_key_file = "secrets/source-work-api-key"
```

A chat is identified by its OpenWebUI id alone, not by the source name. Ids are UUIDs, so two
instances never collide, and an instance restored from a backup under a new name or URL
continues its chats instead of doubling them. Each event's `source_name` says which instance it
first came from.

## Keeping the raw files

The raw-file archive is for further development, not for everyday use. Spine deletes an upload
once it is in the SSOT, and Claude Code deletes its own transcripts after ~30 days: what a
normalizer drops or misreads is gone then. The archive keeps the originals, so that chats can be
imported again from them once importing has been improved. It grows with every import, and Spine
never cleans it up, not even when a chat is deleted. Most instances never need it, and it can
stay off. The archive is never part of a backup ([Backup](backup.md)).

With an `[archive]` table in `spine.toml` (in the app the card **Archive raw data**, see
[The settings](app-settings.md#the-settings)), Spine keeps every raw file it reads, each packed on its own
with xz, on `spine ingest` and `spine run`:

```toml
[archive]
path = "knowledge/archive"   # relative to the folder of spine.toml, like db
level = 6                    # xz preset 0-9 (default 6)
ignore = [                   # names never archived (default: none)
  ".DS_Store", "._*", ".AppleDouble", ".Spotlight-V100", ".Trashes", ".fseventsd",
  ".TemporaryItems", ".DocumentRevisions-V100", "__MACOSX",          # macOS
  "Thumbs.db", "ehthumbs.db", "desktop.ini", "$RECYCLE.BIN",         # Windows
  ".directory", ".Trash-*", "*~", ".nfs*",                           # Linux
]
```

- **Uploads** (every format but Claude Code and OpenWebUI): each file is packed to
  `<archive>/<format>/<sha12>-<name>.xz` (`<sha12>`: the first 12 hex characters of its SHA-256)
  right before it is removed, also when all its chats were in already; the same content is kept
  once, whatever its name. A rejected file stays where it is and is not archived. When packing
  fails, the upload is not removed either: `NOT ARCHIVED <file>: <reason>`, rc 2, and the next run
  archives it again.
- **OpenWebUI** (uploads and fetches alike): each file holds the whole account, so the archive
  keeps only the newest download per source name, and a dated backup of the one before whenever
  the new one lost something of it:

  ```
  <archive>/openwebui/<name>/chat-export.json.xz                        the newest download
  <archive>/openwebui/<name>/chat-export.json.<YYYYMMDDTHHMMSS>[-n].xz  a backup, never deleted
  ```

  Each file read, in name order (OpenWebUI's export names, `chat-export-<digits>.json`, sort
  before the fetch's `chat-export-api.json`): with no newest download yet, it becomes the
  newest. When it **covers** the newest, it replaces it, and
  no backup is made. Otherwise the newest is first renamed to a backup (named by the time it was
  archived, UTC; `-2`, `-3`, … when that name is taken), and the file becomes the newest. A file
  covers the newest download when every message of the newest (by chat and message id) is in it
  with a text that begins with the old one (an answer that was still being written has grown),
  and every attachment text of the newest is in it unchanged; titles, tags and other fields do
  not count. So a deleted chat, a deleted or edited message, a reinstalled instance, or a browser
  export after a fetch that brought attachment texts each leave a backup, and an unchanged
  account adds nothing. A newest download that cannot be unpacked or read becomes a backup as it
  is. Together, the newest download and the backups hold every state of the account that Spine
  ever read, and a backup is added only when something was lost. When archiving fails, the file
  is not removed (`NOT ARCHIVED`, rc 2), as for the other uploads.
- **Claude Code** (read in place): after the entries, the section `--- archive ---` mirrors the
  **whole** folder of each entry — subagent files, tool results and images too, not only what the
  normalizer reads — to `<archive>/claude-code/<project folder>/….xz`, with a line
  `[i/n] <path> -> archived` per file written. Only a changed file (by its modification time) is
  looked at again: a session that grew replaces its archived version, a file rewritten otherwise
  keeps the old one as `<name>.<YYYYMMDDTHHMMSS>.xz` (its modification time, UTC), and a file
  deleted at the source stays. A one-off `spine ingest <folder> --source claude-code` mirrors that
  folder too; a single `.jsonl` given to it is not mirrored. The first run packs everything: a
  large `~/.claude/projects` (1.6 GB, say) takes a few minutes, later runs only what changed.
- `ignore` lists names a mirrored folder never archives: the usual junk of macOS (Finder's
  `.DS_Store`, AppleDouble `._*` files), Windows (`Thumbs.db`, `desktop.ini`) and Linux (a
  trash, an editor's `backup~`), which Spine would otherwise keep, and keep again as a dated
  version each time it changes. Each pattern is a glob (`*`, `?`, `[...]`) matched against the
  name of every file and folder below the entry's folder, never against a path, in any case; a
  matching folder is skipped with all it holds. Without the key nothing is ignored: the list is
  the one in spine.toml, there is none built in (`spine.toml.example` and the app, which writes
  it into a new `[archive]`, have the one above). A name with `/` or `\` is refused. Uploads
  are not affected: a run reads only the names its format's pattern matches anyway, and a file
  given to `spine ingest <file>` is archived whatever its name. What the archive holds already
  stays; to remove old junk, delete it by hand while no run is going, e.g.
  `find knowledge/archive -name '.DS_Store*.xz' -delete` (`-print` instead of `-delete` lists
  it first).
- Two Claude Code entries that overlap (a copy of another machine's folder, say) share one tree,
  and a session is stored once. That is meant as a one-off import: while both stay configured,
  every run unpacks and compares one of them again, as only one can match the modification time.
- Put the archive on a file system that keeps timestamps to the nanosecond (APFS, ext4, NTFS;
  not exFAT, FAT, SMB shares or HFS+): elsewhere the modification time never matches, and every
  run unpacks and compares every mirrored file.
- A file Claude Code removes or renames while the run reads it is skipped; the archive keeps
  what it has. A `NOT ARCHIVED` line that names a `.xz` inside the archive means that archive
  file is broken (cut short, or no xz): move it out of its folder. Spine keeps archiving the
  session meanwhile: it treats the broken file as a version that differs, never overwrites or
  deletes it, and archives the session's current content next to it as usual (a broken
  `<name>.xz` usually ends up renamed to a dated version; a broken dated version keeps its
  name). It reports the broken file on every run that compares that session.
- On Windows, a deep project path can exceed 260 characters; without `LongPathsEnabled` such a
  file fails loudly on every run (`NOT ARCHIVED`, rc 2).

Spine never deletes anything in the archive, not with `spine delete` either
([Deleting a chat](deleting.md)), and removing `[archive]` leaves the folder as it is; uploads
read while it is off are not archived. The archive is plain folders and `.xz` files: get a file
back with `xz -dk <file>.xz` (any unpacker does). To read an upload in again, rename the unpacked
`<sha12>-<name>` back to `<name>` and put it into its format's folder for the next run: a run
reads only the names its format's pattern matches (`conversations.json`, `conversations-*.zip`,
`claude-export*.json`, `session_export*.jsonl`, `chat-export-*.json`, `*.md`), and passes over
any other file without a word. Or give the file itself to a one-off
`spine ingest <file> --source <format>`, which reads it whatever its name. An OpenWebUI download
unpacks to `chat-export.json` (a backup to `chat-export.json.<YYYYMMDDTHHMMSS>`), which the
folder's pattern does not match: read it in with
`spine ingest <file> --source openwebui --name home`, the name of its source, so that its events
carry that name and, with the archive on, the file is archived under it again. Like any
download, it then becomes the newest one there: a backup read in usually turns the current
newest into a backup, and nothing is lost. A mirrored Claude Code main file `<name>.xz` unpacks
to its own name; a dated version `<name>.<YYYYMMDDTHHMMSS>.xz` unpacks to
`<name>.<YYYYMMDDTHHMMSS>`: rename it back to `<name>` (the `.jsonl`) before it is read in again,
or give it to a one-off `spine ingest <file> --source claude-code`.

## What a Claude Code session becomes

Only the visible conversation becomes events: the text the user and the assistant write.
Everything else is dropped: the assistant's thinking, tool calls and tool results, and the
scaffolding Claude Code injects under the user role (skill files, subagent reports, context
summaries, interrupt notices, slash-command expansions and their output). Two more things
become events:

- a text file attached to the session becomes a user event, marked `attachment` in its meta;
- a `.md` file the assistant writes with the Write tool becomes an assistant event of its own,
  marked `artifact` in its meta and carrying the `file_path`.

Every event carries the chat's title in its meta: the `customTitle` of the session file's last
`custom-title` record (the name Claude Code shows for the session). The title stays as it was
at the first ingest; a later rename does not reach Spine. A session without such a record has
no title, so `spine docs` shows the start of its first message instead.

The chat stays one line even with artifacts in it: Claude Code writes the assistant's text and
its tool calls as separate records, so the chat goes on after the artifact. Only a record that
yields more than one event (text and a Write, or several Writes) forks: the chat goes on from
the record's first event, and its other events form a side branch that ends in a leaf.
Hindsight gets each branch as a document of its own. The side branch (the chat up to that
point, plus the artifacts) is written before the chat goes on, so it is the
[trunk](architecture.md#branches--the-fork-doc-id) and keeps the chat's plain `document_id`;
the chat that goes on becomes `<document_id>#<hash>`. The radar takes only the user's turns, so
no artifact reaches it. The enrichment, and with it the wiki's chat file, follows the branch
with the newest turn, the one the chat went on in, so a forked artifact is not in them.
