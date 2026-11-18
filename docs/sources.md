# Getting the data to import

| Source | Where to get it | Import as |
|---|---|---|
| **Perplexity** | Export **per chat** — each conversation saves as one Markdown file. Collect them in a folder. Exports carry **no native timestamp**, so pass `--ingested-at YYYY-MM-DD` to backdate them (it sets both `ingested_at` and `ts`). | `--source perplexity` · `format = "perplexity"` — point at the folder of `*.md`. Spine **deletes each file once it is in the SSOT** (a rejected file stays), so an entry that points at the original folder loses its files there |
| **ChatGPT** | Settings → **Data controls → Export data**; the emailed zip contains a single `conversations.json` with *all* chats. | `--source chatgpt` · `format = "chatgpt"` — point at the folder holding `conversations.json`. Spine **deletes each file once it is in the SSOT** (a rejected file stays), so an entry that points at the original folder loses its files there. A file in which a message's parent is missing (an incomplete export), or in which parents form a cycle, is rejected as a whole |
| **Claude Code** | Session logs live in `~/.claude/projects/<encoded-path>/<session-id>.jsonl`. ⚠️ Claude Code **deletes them after ~30 days** (a desktop update has wiped history before) — import promptly; this importer doubles as a backup. | `--source claude-code` · `format = "claude-code"` — point at one project folder or the whole `~/.claude/projects` |
| **Claude (web)** | Two ways, freely switchable (both import as source `claude-chat`, so a chat that comes both ways is not doubled). **Export** (simple, no attachments): request a data export at claude.ai and download its `conversations-*.zip` parts — in the app a guided flow ([the local app](app.md)). Export "all": that is the verified choice, the other time ranges are untested (a range that cuts off a chat's earlier messages makes the file fail with the missing-parent message — then export "all"); overlapping exports are harmless. **Console** (with text attachments): paste the console script (in the app: card **Quellen**, at the source, **Skript zum Kopieren**; in the package [`spine_app/web/static/claude_chat_export.js`](../spine_app/web/static/claude_chat_export.js)) into the DevTools console on a logged-in **claude.ai** tab; it downloads `claude-export-<date>.json` with the chats changed since its last run. ⚠️ It paces deliberately (the API is rate-limited) — let it finish. Both formats **delete each file once it is in the SSOT** (a rejected file stays); to rebuild, request a new export or run the snippet after `window.CLAUDE_EXPORT_FULL = true`. **Full step-by-step: [`docs/claude-chat-import.md`](claude-chat-import.md).** | `--source claude-chat-export` · `format = "claude-chat-export"` — point at the folder of `conversations-*.zip`; `--source claude-chat` · `format = "claude-chat"` — point at the folder of `claude-export*.json`. A folder, not a file: the files are removed once read (the app keeps them in `knowledge/claude-chat-export` and `knowledge/claude-chat`; one shared folder works too). A file in which a message's parent is missing, a message has no uuid, two messages share one, or parents form a cycle is rejected as a whole ([the reasons](claude-chat-import.md#when-a-file-is-rejected)) |
| **Hermes** | Your own assistant's session export — one `session_export_*.jsonl` with **one JSON session per line** (`{"session": …, "messages": […]}`). | `--source hermes` · `format = "hermes"` — point at the folder of `session_export*.jsonl` (a folder, not a file: the file is removed once read). Spine **deletes each file once it is in the SSOT** (a rejected file stays), so an entry that points at the original folder loses its files there. A file with a line Spine cannot read as a session (a truncated export, a session or kept message without an id) is rejected as a whole |

Each row is either a one-off `python -m spine ingest <path> --source <name>` or a `[[knowledge]]` block in `spine.toml` with that `format` (drop the data under `knowledge/<source>/`). A relative `path` in `spine.toml` lies below the config file's directory, and `~` is expanded (`~/.claude/projects`); a one-off path is relative to the current folder.

A file that cannot be read or parsed (not UTF-8, say, or an export of an unexpected shape) is rejected with its reason (`REJECTED <file>: <reason>`): nothing of it is imported, the other files are, and `ingest`/`run` end with rc 2. A folder that cannot be listed is rejected the same way; so is every file whose folder cannot be searched and, for claude-code's recursive search, every folder below it that cannot be listed. `--strict` stops at the first rejection instead and names the file.

## Keeping the raw files

Spine deletes an upload once it is in the SSOT, and Claude Code deletes its own transcripts after
~30 days: what a normalizer drops or misreads is gone then. With an `[archive]` table in
`spine.toml` (in the app the card **Rohdaten**, see [The settings](app.md#the-settings)), Spine
keeps every raw file it reads, each packed on its own with xz, on `spine ingest` and `spine run`:

```toml
[archive]
path = "knowledge/archive"   # relative to the folder of spine.toml, like db
level = 6                    # xz preset 0-9 (default 6)
```

- **Uploads** (every format but Claude Code): each file is packed to
  `<archive>/<format>/<sha12>-<name>.xz` (`<sha12>`: the first 12 hex characters of its SHA-256)
  right before it is removed, also when all its chats were in already; the same content is kept
  once, whatever its name. A rejected file stays where it is and is not archived. When packing
  fails, the upload is not removed either: `NOT ARCHIVED <file>: <reason>`, rc 2, and the next run
  archives it again.
- **Claude Code** (read in place): after the entries, the section `--- archive ---` mirrors the
  **whole** folder of each entry — subagent files, tool results and images too, not only what the
  normalizer reads — to `<archive>/claude-code/<project folder>/….xz`, with a line
  `[i/n] <path> -> archived` per file written. Only a changed file (by its modification time) is
  looked at again: a session that grew replaces its archived version, a file rewritten otherwise
  keeps the old one as `<name>.<YYYYMMDDTHHMMSS>.xz` (its modification time, UTC), and a file
  deleted at the source stays. A one-off `spine ingest <folder> --source claude-code` mirrors that
  folder too; a single `.jsonl` given to it is not mirrored. The first run packs everything: a
  large `~/.claude/projects` (1.6 GB, say) takes a few minutes, later runs only what changed.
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
`claude-export*.json`, `session_export*.jsonl`, `*.md`), and passes over any other file without
a word. Or give the file itself to a one-off `spine ingest <file> --source <format>`, which reads
it whatever its name. A mirrored Claude Code main file `<name>.xz` unpacks to its own name; a
dated version `<name>.<YYYYMMDDTHHMMSS>.xz` unpacks to `<name>.<YYYYMMDDTHHMMSS>`: rename it back
to `<name>` (the `.jsonl`) before it is read in again, or give it to a one-off
`spine ingest <file> --source claude-code`.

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
