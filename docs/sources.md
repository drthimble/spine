# Getting the data to import

| Source | Where to get it | Import as |
|---|---|---|
| **Perplexity** | Export **per chat** — each conversation saves as one Markdown file. Collect them in a folder. Exports carry **no native timestamp**, so pass `--ingested-at YYYY-MM-DD` to backdate them (it sets both `ingested_at` and `ts`). | `--source perplexity` · `format = "perplexity"` — point at the folder of `*.md`. Spine **deletes each file once it is in the SSOT** (a rejected file stays), so an entry that points at the original folder loses its files there |
| **ChatGPT** | Settings → **Data controls → Export data**; the emailed zip contains a single `conversations.json` with *all* chats. | `--source chatgpt` · `format = "chatgpt"` — point at the folder holding `conversations.json`. Spine **deletes each file once it is in the SSOT** (a rejected file stays), so an entry that points at the original folder loses its files there |
| **Claude Code** | Session logs live in `~/.claude/projects/<encoded-path>/<session-id>.jsonl`. ⚠️ Claude Code **deletes them after ~30 days** (a desktop update has wiped history before) — import promptly; this importer doubles as a backup. | `--source claude-code` · `format = "claude-code"` — point at one project folder or the whole `~/.claude/projects` |
| **Claude (web)** | Two ways, freely switchable (both import as source `claude-chat`, so a chat that comes both ways is not doubled). **Export** (simple, no attachments): request a data export at claude.ai and download its `conversations-*.zip` parts — in the app a guided flow ([the local app](app.md)). Export "all": that is the verified choice, the other time ranges are untested (a range that cuts off a chat's earlier messages makes the file fail with the missing-parent message — then export "all"); overlapping exports are harmless. **Console** (with text attachments): paste the console script (in the app: card **Quellen**, at the source, **Skript zum Kopieren**; in the package [`spine_app/web/static/claude_chat_export.js`](../spine_app/web/static/claude_chat_export.js)) into the DevTools console on a logged-in **claude.ai** tab; it downloads `claude-export-<date>.json` with the chats changed since its last run. ⚠️ It paces deliberately (the API is rate-limited) — let it finish. Both formats **delete each file once it is in the SSOT** (a rejected file stays); to rebuild, request a new export or run the snippet after `window.CLAUDE_EXPORT_FULL = true`. **Full step-by-step: [`docs/claude-chat-import.md`](claude-chat-import.md).** | `--source claude-chat-export` · `format = "claude-chat-export"` — point at the folder of `conversations-*.zip`; `--source claude-chat` · `format = "claude-chat"` — point at the folder of `claude-export*.json`. A folder, not a file: the files are removed once read (the app keeps them in `knowledge/claude-chat-export` and `knowledge/claude-chat`; one shared folder works too) |
| **Hermes** | Your own assistant's session export — one `session_export_*.jsonl` with **one JSON session per line** (`{"session": …, "messages": […]}`). | `--source hermes` · `format = "hermes"` — point at the folder of `session_export*.jsonl` (a folder, not a file: the file is removed once read). Spine **deletes each file once it is in the SSOT** (a rejected file stays), so an entry that points at the original folder loses its files there |

Each row is either a one-off `python -m spine ingest <path> --source <name>` or a `[[knowledge]]` block in `spine.toml` with that `format` (drop the data under `knowledge/<source>/`).

A file that cannot be read or parsed (not UTF-8, say, or an export of an unexpected shape) is rejected with its reason (`REJECTED <file>: <reason>`): nothing of it is imported, the other files are, and `ingest`/`run` end with rc 2. A folder that cannot be listed is rejected the same way; so is every file whose folder cannot be searched and, for claude-code's recursive search, every folder below it that cannot be listed. `--strict` stops at the first rejection instead and names the file.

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
