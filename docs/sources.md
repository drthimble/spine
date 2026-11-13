# Getting the data to import

| Source | Where to get it | Import as |
|---|---|---|
| **Perplexity** | Export **per chat** — each conversation saves as one Markdown file. Collect them in a folder. Exports carry **no native timestamp**, so pass `--ingested-at YYYY-MM-DD` to backdate them (it sets both `ingested_at` and `ts`). | `--source perplexity` · `format = "perplexity"` — point at the folder of `*.md` |
| **ChatGPT** | Settings → **Data controls → Export data**; the emailed zip contains a single `conversations.json` with *all* chats. | `--source chatgpt` · `format = "chatgpt"` — point at the folder holding `conversations.json` |
| **Claude Code** | Session logs live in `~/.claude/projects/<encoded-path>/<session-id>.jsonl`. ⚠️ Claude Code **deletes them after ~30 days** (a desktop update has wiped history before) — import promptly; this importer doubles as a backup. | `--source claude-code` · `format = "claude-code"` — point at one project folder or the whole `~/.claude/projects` |
| **Claude (web)** | Paste [`tools/claude_chat_export.js`](../tools/claude_chat_export.js) into the DevTools console on a logged-in **claude.ai** tab → it calls the internal API and downloads one `claude-export.json` (all chats, full branch tree). ⚠️ It paces deliberately (the API is rate-limited) — let it finish. No admin/full-export needed. **Full step-by-step: [`docs/claude-chat-import.md`](claude-chat-import.md).** | `--source claude-chat` · `format = "claude-chat"` — point at the folder holding `claude-export.json` |
| **Hermes** | Your own assistant's session export — one `session_export_*.jsonl` with **one JSON session per line** (`{"session": …, "messages": […]}`). | `--source hermes` · `format = "hermes"` — point at the file, or a folder of `session_export*.jsonl` |

Each row is either a one-off `python -m spine ingest <path> --source <name>` or a `[[knowledge]]` block in `spine.toml` with that `format` (drop the data under `knowledge/<source>/`).

A file that cannot be read or parsed (not UTF-8, say, or an export of an unexpected shape) is rejected with its reason (`REJECTED <path>: <reason>`): nothing of it is imported, the other files are, and `ingest`/`run` end with rc 2.
