# Knowledge Pipeline

**Spine** collects your chats with AI tools (ChatGPT, claude.ai, Claude Code, Perplexity, Hermes,
OpenWebUI) into one append-only SQLite log, the **SSOT**, and passes them on to **sinks**:
[Hindsight](https://github.com/vectorize-io/hindsight) memory banks that an agent recalls from,
a news radar (a separate project) that proposes questions from your own turns, and git
[wikis](docs/wiki.md): your home wiki, one on a Forgejo or GitLab forge, one shared with colleagues.
An optional LLM [enrichment](docs/enrichment.md) gives every chat a title, tags, topics and a
summary; the tags route chats to sinks, and the wikis are built from the summaries.

The **local app** `spine-app` runs all of it from the browser, in English or German: it sets up
`spine.toml` through forms, runs updates, and shows the approvals and the chats.
See [the app](docs/app.md).

- **Why.** One memory across every tool, and memory systems to compare and switch: the same
  log replays into any number of sinks, so a new one starts with everything.
- **The log is the truth.** It is append-only; a bank is a projection of it that a replay
  rebuilds. A forked chat keeps every branch. Ingesting the same export twice adds nothing.
- **Where an LLM runs.** Ingest, and the sync into Hindsight and the radar, call none (Hindsight
  extracts with its own). The enrichment calls one per chat, and a wiki that maintains topic
  pages writes them through the same LLM when it syncs.
- **The core is standard library only** (Python 3.14 or later; a wiki also needs git). The app
  needs Flask, waitress and tomlkit (the extra `app`).

## Install

**For colleagues: the zip.** `python3 tools/build_app_zip.py` (needs `uv`) builds
`dist/spine-app-<version>.zip`: the wheel, `install.sh` for macOS, `install.cmd` with
`install.ps1` for Windows, and a README for the person who installs it. Unzipped, `sh install.sh`
(macOS) or a double-click on `install.cmd` (Windows) installs or updates the app with `uv` and
adds a shortcut; `--uninstall` (`-Uninstall` on Windows) removes it. The data stay in the
instance folder (macOS `~/Library/Application Support/spine`, Windows `%LOCALAPPDATA%\spine`).

**For development: `uv`** from the repository root. `uv run spine …` runs the CLI,
`uv run --extra app spine-app` the app, and
`uv run --extra app --with pytest pytest -q` the whole test suite (without `--extra app` the
app's tests are skipped).

## Quick start

```bash
cp spine.toml.example spine.toml   # then set your folders and sinks in it
uv run spine check                 # read-only: config, database, sources, sinks
uv run spine run                   # ingest every source, sync every sink
uv run --extra app spine-app       # or the same from the browser
```

For the enrichment, `cp tags.txt.example tags.txt`, uncomment and fill in `[enrich]` in
`spine.toml`, and run `uv run spine run --enrich`. `spine.toml.example` lists every key, with
its default where it has one. Every command reads `./spine.toml` or
the file `--config` names; `--db` overrides the database.

## Commands

| Command | What it does |
|---|---|
| `ingest [PATH --source FORMAT [--name NAME]]` | read every `[[sources]]` folder (an OpenWebUI source fetches its chats first), or one path, into the SSOT |
| `enrich [ID…]` | enrich the chats whose enrichment is missing or stale (needs `[enrich]`) |
| `sync [--sink NAME] [--replay]` | pass the SSOT on to every sink, or one; `--replay` from the start |
| `run [--enrich]` | `ingest`, optionally `enrich`, then `sync` |
| `check` | check the configuration and what it reaches, read-only |
| `stats`, `docs` | counts and the last run; the list of chats |
| `approvals`, `approve`, `reject` | decide which chats reach a sink with `approval = "manual"` |
| `delete ID…` | delete whole chats from the SSOT and every sink ([deleting](docs/deleting.md)) |
| `wiki init` / `regen` / `relabel` / `rewrite` / `edit` | set up a wiki's repo, rebuild topic pages, relabel or rewrite chat files, correct a summary |
| `backup FILE`, `restore FILE` | a zip of the SSOT, the home wiki and the config (never a key); restore chosen parts of one ([backup](docs/app.md#data--instance)) |
| `export FILE`, `import FILE` | the events and the delete list as JSONL, for repair and moving (not a backup) |

`spine <command> --help` gives the flags.

## Documentation

- [docs/sources.md](docs/sources.md): where each export comes from and how to import it;
  [docs/claude-chat-import.md](docs/claude-chat-import.md): claude.ai step by step.
- [docs/enrichment.md](docs/enrichment.md): the LLM enrichment, the tag list, the prompts.
- [docs/sinks.md](docs/sinks.md): Hindsight banks, routing by tag, manual approval, summary
  banks, `spine check`.
- [docs/wiki.md](docs/wiki.md): the wikis, the home wiki, topics and pages, forges.
- [docs/deleting.md](docs/deleting.md): deleting chats.
- [docs/app.md](docs/app.md): the local app.
- [docs/architecture.md](docs/architecture.md): how it fits together, the glossary, the
  invariants.
- [docs/extending.md](docs/extending.md): adding a normalizer, a sink, an LLM provider or a
  forge (the four extension points), a coded message or an app text.
- [docs/superpowers/](docs/superpowers/): the design specs, plans and reviews (German).
