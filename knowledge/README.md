# knowledge/

Local data folder. **Only this README is tracked — everything else here is gitignored**
(see `.gitignore`: `knowledge/*` + `!knowledge/README.md`). Never commit chats/content.

Drop import sources here, one subfolder per source (`knowledge/<format>/`, such as
`knowledge/chatgpt/` or `knowledge/claude-chat/`), and point `spine.toml`'s `[[knowledge]]`
entries at them. Which files each source takes and where to get them: [docs/sources.md](../docs/sources.md).

The default SQLite SSOT also lives here as `knowledge/spine.db` (gitignored, never committed).
