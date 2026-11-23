# Getting the data to import

| Source | Where to get it | Format, and what to point at |
|---|---|---|
| **Perplexity** | Export **per chat**: each chat saves as one Markdown file. Collect them in a folder. The files carry **no timestamp**, so a one-off `spine ingest` can backdate them with `--ingested-at YYYY-MM-DD`. | `perplexity`: the folder of `*.md` |
| **ChatGPT** | Settings → **Data controls → Export data**; the emailed zip holds one `conversations.json` with *all* chats. A file in which a message's parent is missing (an incomplete export) or parents form a cycle is rejected as a whole. | `chatgpt`: the folder holding `conversations.json` |
| **Claude Code** | The session logs in `~/.claude/projects/<encoded-path>/<session-id>.jsonl`. Claude Code **deletes them after about 30 days**: import promptly; Spine then keeps them. | `claude-code`: one project folder or the whole `~/.claude/projects` |
| **claude.ai** | Two ways, freely switchable, both recording the source `claude-chat`, so a chat that comes both ways is not doubled: the **official export** (`conversations-*.zip`, no attachments; in the app a guided flow) and the **console script** (`claude-export-<date>.json`, with text attachments). Step by step: [claude-chat-import.md](claude-chat-import.md). | `claude-chat-export`: the folder of `conversations-*.zip`; `claude-chat`: the folder of `claude-export*.json` |
| **Hermes** | The official session export (`hermes sessions export --format jsonl`, see [the export job](#hermes-the-export-job)), named `session_export*.jsonl`: **one flat JSON session per line**. Spine reads the full history, compacted turns included, each turn once without its repeats; runtime messages (cron sessions, tool output, Hermes' own notices) are left out. A file with a line Spine cannot read as a session (a truncated export, a session without an id, a kept message without an id or `message_uid`) is rejected as a whole. | `hermes`: the folder of `session_export*.jsonl` |
| **Hermes, old format** | Your own assistant's session export from before the official one: `session_export*.jsonl`, **one JSON session per line**. A file with a line Spine cannot read as a session (a truncated export, a session or kept message without an id) is rejected as a whole. Neither Hermes format recognizes the other's files: in a folder such a file is skipped and stays, named on its own it is rejected. Both import as source `hermes`, so a session that comes both ways lands in the same chat. Where the two readers read a turn differently (steer envelopes, Hermes' runtime notices, compaction repeats), the chat branches from that turn on. | `hermes-legacy`: the folder of `session_export*.jsonl` |

Each row is either a one-off `spine ingest <path> --source <format>` or a `[[knowledge]]` entry
in `spine.toml` with that `format`. A relative `path` in `spine.toml` lies below the config
file's folder, and `~` is expanded (`~/.claude/projects`); a one-off path is relative to the
current folder.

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

## Keeping the raw files

The raw-file archive is for further development, not for everyday use. Spine deletes an upload
once it is in the SSOT, and Claude Code deletes its own transcripts after ~30 days: what a
normalizer drops or misreads is gone then. The archive keeps the originals, so that chats can be
imported again from them once importing has been improved. It grows with every import, and Spine
never cleans it up, not even when a chat is deleted. Most instances never need it, and it can
stay off. The archive is never part of a backup ([Backup](app.md#data--instance)).

With an `[archive]` table in `spine.toml` (in the app the card **Archive raw data**, see
[The settings](app.md#the-settings)), Spine keeps every raw file it reads, each packed on its own
with xz, on `spine ingest` and `spine run`:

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
