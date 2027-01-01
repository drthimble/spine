# <img src="spine_app/web/static/spine-day.svg" alt="" width="72" align="absmiddle"> Spine

**Spine turns your AI chat history into a memory you own.** It imports your chats from ChatGPT,
claude.ai, Claude Code, Perplexity, Hermes and OpenWebUI into one append-only SQLite log on your
computer. From there it feeds [Hindsight](https://github.com/hindsightai/hindsight) memory
banks, which your agents recall from, and git [wikis](docs/wiki.md) in Markdown that an LLM
writes from your chats.

Claude Code deletes its session logs after about 30 days; Spine keeps them.

The log is the **SSOT**, the banks and wikis are its **sinks**: your home wiki, one on a Forgejo,
GitLab or GitHub forge, one shared with others. An optional LLM
[enrichment](docs/enrichment.md) gives every chat a title, tags, topics and a summary; the tags
route chats to sinks, and the wikis are built from the summaries.

The **local app** `spine-app` runs all of it from the browser, in English or German: it sets up
`spine.toml` through forms, runs updates, and shows the approvals and the chats.
See [the app](docs/app.md).

[![A tour of Spine's app: approve a chat for a shared wiki, confirm an edit Spine proposes, and the topic page it writes](docs/images/spine-tour.gif)](docs/spine-tour.md)

Too fast? [The same tour, step by step](docs/spine-tour.md).

- **Why.** One memory across every tool, and memory systems to compare and switch: the same
  log replays into any number of sinks, so a new one starts with everything.
- **Where it came from.** Spine began as a test bench: several memory systems connected and
  tried side by side, always fed with the same set of chats. When a better LLM comes along, a
  memory breaks or you want to try other settings, you rebuild it from the same log; another
  memory system joins as a sink of its own ([extending](docs/extending.md)). Today Spine is
  above all the base of my digital long-term memory.
- **The log is the truth.** It is append-only; a bank is a projection of it that a replay
  rebuilds. A forked chat keeps every branch. Ingesting the same export twice adds nothing.
- **Where an LLM runs.** Ingest and the sync into Hindsight call none (Hindsight extracts
  with its own). The enrichment calls one per chat, and a wiki that maintains topic
  pages writes them through the same LLM when it syncs. In a wiki every page says in its `author`
  line whose it is (a person, a chat, a topic, an agent); Spine writes only its own files and
  never moves a page. Pages of people and agents join the topic pages through their tags.
- **Share what you choose.** Your memory stays yours, and your team gets what you approve: a wiki
  shared on a forge takes the summaries of the chats you release for it, each under its author's
  name, and topic pages made from everyone's. A summary you correct at home is corrected there as
  well ([a shared wiki](docs/wiki-sharing.md#a-shared-wiki)).
- **Facts (beta).** Spine can compare the hard facts of your chats (a port, a path, a date) with
  the wiki pages you wrote and propose exact edits; it writes none without your yes. Off unless
  a wiki accepts facts ([facts](docs/facts.md)).
- **The core is standard library only** (Python 3.14 or later; a wiki also needs git). The app
  needs Flask, waitress and tomlkit (the extra `app`).

## Spine, Thalamus, Colliculus and Dr.Thimble

[Spine](https://github.com/drthimble/spine) collects your chats with AI tools and writes them
into Hindsight banks and git wikis; [Thalamus](https://github.com/drthimble/thalamus) is the MCP
server that lets your agents read them, with a token and rights per agent;
[Colliculus](https://github.com/drthimble/colliculus) finds the questions in them that are worth
talking about, and your agent asks you; [Dr.Thimble](https://github.com/drthimble/drthimble)
installs all three together. Spine and Thalamus run on their own as well: Spine without Thalamus,
Thalamus alone (also in a container), Spine's core as a CLI without the app. Which wikis and banks
to set up:
[a recommended memory setup](https://github.com/drthimble/drthimble#a-recommended-memory-setup).

Thalamus includes Spine's `spine.toml` and reads the same connections (`[wikis.*]`,
`[hindsight.*]`), so one file sets up both. Colliculus reads the home wiki and the language model
from the same file. Spine's app can start both.

## What you need besides

These are programs of their own and not included. You run them yourself or use a hosted one, and
enter the address. Each is optional; an LLM is enough to start with.

| | For | Without it |
|---|---|---|
| **An LLM** (any OpenAI-compatible server) | Spine's summaries, tags and wikis | Spine still collects the chats and passes them on to Hindsight, without tags and wikis |
| **[Hindsight](https://github.com/hindsightai/hindsight)**, a memory server | the memory banks | you use the wikis alone |

The wikis also need git.

## Install

- **Users:** the Dr.Thimble zip. Its [README](https://github.com/drthimble/drthimble)
  says how to install, update and uninstall; the shortcut **Dr.Thimble** starts the app.
- **From PyPI:** `uv tool install "drthimble-spine[app]"` (PyPI's `spine` is another project).
- **From source:** with [uv](https://docs.astral.sh/uv/), pinned to the committed `uv.lock`:

  ```bash
  git clone https://github.com/drthimble/spine.git
  cd spine
  uv sync --locked --extra app
  ```

[docs/install.md](docs/install.md) has the details: the app and the command line, the tests,
Thalamus and Colliculus.

## Quick start

In the app, start on its settings page **Sources** and follow the pages:

[![A tour of Spine's settings: sources, tags and language model, wikis and Hindsight banks, backup](docs/images/spine-settings.gif)](docs/spine-settings.md)

Too fast? [The same tour, step by step](docs/spine-settings.md).

Every setting is explained in [the app's settings](docs/app-settings.md). From the command line
(drop `uv run` where Dr.Thimble installed the commands):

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
| `wiki init` / `settings` / `regen` / `relabel` / `rewrite` / `edit` | set up a wiki's repo and settings, show or change them (maintainer), rebuild topic pages, relabel or rewrite chat files, correct a summary |
| `backup FILE`, `restore FILE` | a zip of the SSOT, the home wiki and the config (never a key); restore chosen parts of one ([backup](docs/backup.md)) |
| `export FILE`, `import FILE` | the events and the delete list as JSONL, for repair and moving (not a backup) |

`spine <command> --help` gives the flags.

## Documentation

- [docs/install.md](docs/install.md): Dr.Thimble, from source with uv, the app and the command
  line.
- [docs/app.md](docs/app.md): the local app: installing, starting, language, quitting;
  [docs/app-daily-work.md](docs/app-daily-work.md): the overview, **Update now**, approvals and
  chats; [docs/app-settings.md](docs/app-settings.md): the settings;
  [docs/backup.md](docs/backup.md): backup and restore.
- [docs/sources.md](docs/sources.md): where each export comes from and how to import it;
  [docs/claude-chat-import.md](docs/claude-chat-import.md): claude.ai step by step.
- [docs/enrichment.md](docs/enrichment.md): the LLM enrichment, the tag list, the prompts.
- [docs/sinks.md](docs/sinks.md): Hindsight banks, routing by tag, manual approval, summary
  banks, `spine check`; [docs/facts.md](docs/facts.md): facts in a wiki that accepts them,
  proposals for its human pages (beta).
- [docs/wiki.md](docs/wiki.md): the wikis: setting one up, approval, deleting, the run log;
  [docs/wiki-files.md](docs/wiki-files.md): the repo, pages and their authors, chat files, topics;
  [docs/wiki-pages.md](docs/wiki-pages.md): topic pages, templates, languages;
  [docs/wiki-sharing.md](docs/wiki-sharing.md): several wikis, the home wiki, a shared wiki;
  [docs/wiki-forges.md](docs/wiki-forges.md): Forgejo, GitLab and GitHub, Thalamus.
- [docs/deleting.md](docs/deleting.md): deleting chats.
- [docs/architecture.md](docs/architecture.md): how it fits together, the glossary, the
  invariants.
- [docs/extending.md](docs/extending.md): adding a normalizer, a sink, an LLM client or a
  forge (the four extension points), a coded message, an app text or the app's look.
- [`spine.toml.example`](spine.toml.example): every key of the configuration, with its default.
- [docs/superpowers/](docs/superpowers/): the design specs, plans and reviews (German).

## Development

```bash
uv sync --locked --extra app
uv run --extra app pytest -q
uvx ruff check
```

The tests run on Linux and Windows on every push that changes code, and on macOS on the
maintainer's own Mac before every release.

`main` holds the releases, work happens on `develop`. What changed in each release is in
[CHANGELOG.md](CHANGELOG.md).

## About this project

Thalamus, Spine, Colliculus and Dr.Thimble are a private project by Dr. Thimo-Christian Göllnitz.
Most of the code was written by AI coding agents (Claude Code), steered, reviewed and tested by
me; the design documents behind that work are in `docs/superpowers/`, in German.
Support is best effort: issues are welcome, but there are no guarantees on response times, and I
do not take outside contributions for now. To report a security problem, see
[SECURITY.md](SECURITY.md). Licensed under the [Apache License 2.0](LICENSE).
