# knowledge/

Local data folder. **Only this README is tracked — everything else here is gitignored**
(see `.gitignore`: `knowledge/*` + `!knowledge/README.md`). Never commit chats/content.

Drop import sources into subfolders here and point `spine.toml`'s `[[knowledge]]`
entries at them (examples in dev, bulk-import data in prod):

- `knowledge/perplexity/` — Perplexity `*.md` exports
- `knowledge/chatgpt-export/` — a ChatGPT `conversations.json`
- `knowledge/claude-code/` — Claude Code session `*.jsonl` (or point an entry at `~/.claude/projects`)

The default SQLite SSOT also lives here as `knowledge/spine.db` (a rebuildable
projection — also gitignored). Re-ingest/replay rebuilds it; it is never committed.
