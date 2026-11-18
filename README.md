# Knowledge Pipeline

A **local-first, event-sourced knowledge pipeline**. It captures conversations into an
append-only **system of record (SSOT)** and projects them into pluggable memory "brains"
(currently [Hindsight](https://github.com/vectorize-io/hindsight)) that an agent recalls from —
**read-only**. Only the pipeline ever writes to a brain, so every brain is a *rebuildable
projection* of the log. A second kind of sink feeds the user's own chat turns to a news radar
(a separate project, `POST /intake`), which proposes new questions from them; a third writes
the user's own [wiki](docs/wiki.md), one Markdown file per enriched chat in a local git repo,
with its topics and one page per topic that an LLM writes from the chats' summaries, and any
number of other wikis (one shared with colleagues on a Forgejo or GitLab forge, say) that copy
their chat files from it. A [local app](docs/app.md) runs all of it from the browser.

> **Status:** V1 (ingest, lineage, the Hindsight and radar sinks) runs in production. V2 — the
> LLM enrichment, the wiki and several wikis on a forge, and the local app — is built; its design
> record is [the V2 design](docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md)
> (German).

## Why

Two goals drive the design (see [`docs/superpowers/specs/2026-06-03-knowledge-pipeline-design.md`](docs/superpowers/specs/2026-06-03-knowledge-pipeline-design.md)):

- **Cross-tool memory** — recall knowledge discussed *anywhere*, in any tool.
- **Experimentation platform** — compare memory systems ("brains") without lock-in. Because
  the SSOT is the truth and brains are projections, you can rebuild or A/B brains by *replaying*
  the log — nothing is lost.

## Architecture at a glance

```
  source files            ┌──────────────── the Spine (this repo) ────────────────┐
 (Perplexity .md, …)      │                                                       │
        │                 │   Normalizer      Ingest engine     append-only SSOT  │
        └──────────────────▶  (per-format)  ─▶ (validate +    ─▶  SQLite, events  │
                          │   detect/parse     parent_key →       (immutable)     │
                          │                    prev_id)              │            │
                          │                              EventLog.read(offset)    │
                          │                                          │            │
                          │   Sink engine (generic)  ◀───────────────┘            │
                          │   cursor → branches → render → Sink.upsert            │
                          └───────────────────┬───────────────────────────────────┘
                                              │ (one document per conversation branch)
                                              ▼
                                   memory brain (Hindsight)
                                              │ read-only recall
                                              ▼
                                     agent (e.g. Hermes)
```

**Ingest and the sync into Hindsight and the radar are deterministic and LLM-free** — the LLM
work there (fact extraction, recall) lives inside the brain. The Spine itself uses an LLM in two
optional places: the [enrichment](docs/enrichment.md), a separate run that gives each chat its
title, areas, topics and summary (the areas route chats into banks), and the
[wiki](docs/wiki.md), whose sink writes the topic pages through the same LLM.

## Components

`spine/` is the core (standard library only): `schema.py` and `log.py` (the event and the
append-only SSOT), `ingest.py` with one normalizer per source in `normalizer/`, the optional LLM
enrichment in `enrich/`, the sinks in `sink/` (Hindsight, radar, wiki) with the wiki itself in
`wiki/`, and `cli.py`, `config.py` and `wiring.py` for the commands. `spine_app/` is the local
app. The module map, one line per module, is in
[`docs/architecture.md`](docs/architecture.md#module-map).

Four extension seams: **normalizers** (a per-source `Normalizer`), **sinks** (a per-provider
`Sink`), **LLM providers** (a `ChatClient` for the enrichment and the wiki's pages) and
**forges** (a `Forge` for a wiki's remote). See [`docs/extending.md`](docs/extending.md).

## Key properties

- **Event-sourcing.** The append-only `events` table is the system of record; brains are
  projections rebuilt by replay.
- **Every-fork-wins lineage.** Events form a per-conversation *tree* via `prev_id`; identity is
  `sha256(source, document_id, role, content, prev_id)` (a chain). Edits/forks are preserved as
  branches, never silently overwritten. (Details: [`docs/architecture.md`](docs/architecture.md).)
- **Idempotent.** Re-ingesting the same export is a no-op; growth appends; a re-sync replaces
  the brain document for that conversation (relies on the brain's replace-on-`document_id`,
  verified for Hindsight — see [`spike/RESULTS.md`](spike/RESULTS.md)).
- **stdlib-only runtime.** No third-party runtime dependencies (`sqlite3`, `hashlib`, `json`,
  `urllib`, …). `pytest` is the only dev dependency of the core; the tests of the local app
  also need its extra (Flask, waitress and tomlkit): `uv run --extra app --with pytest python -m
  pytest -q` runs the whole suite, while `python -m pytest -q` without the extra skips them.

## Quickstart

```bash
# (run from the repo root — the `spine/` package sits there, so `python -m spine` just works)
# (after `pip install`, `spine …` is equivalent to `python -m spine …`; `python -m spine` still works)
# The SSOT defaults to knowledge/spine.db (gitignored; below spine.toml's folder when there is
# one); pass --db to override.
python -m spine ingest knowledge/perplexity --source perplexity   # file or dir
python -m spine stats                                  # event counts + the last run
python -m spine backup spine-copy.db                   # the backup: the whole SSOT file, every table
python -m spine restore spine-copy.db                  # preview; --yes replaces the SSOT with the backup
python -m spine export dump.jsonl                      # repair and moving, not a backup: no approvals, enrichments, sink cursors
python -m spine import dump.jsonl --db knowledge/fresh.db   # load such a dump into a fresh DB

# project the SSOT into a memory brain (replace-upserts one doc per conversation branch):
python -m spine sync --provider hindsight --bank knowledge \
    --base-url http://HOST:PORT --api-key "$TOKEN"            # incremental (from cursor)
python -m spine sync --provider hindsight --bank knowledge \
    --base-url http://HOST:PORT --api-key "$TOKEN" --replay   # rebuild from offset 0

# Or: configure once in spine.toml (copy spine.toml.example), then:
python -m spine ingest          # ingest every [[knowledge]] entry
python -m spine sync            # project into every configured [[sink]] (--sink NAME for one)
python -m spine run             # both: ingest-all, then sync
python -m spine run --enrich    # ingest-all, enrich, then sync (needs [enrich], see docs/enrichment.md)
python -m spine check           # check the config and what it reaches, read-only (see docs/sinks.md)
python -m spine wiki init          # a wiki's repo: git init, or clone its forge (see docs/wiki.md)
python -m spine wiki regen TOPIC   # rebuild a wiki topic page through the LLM (see docs/wiki.md)
```

`spine.toml` is auto-read from the cwd (override with `--config PATH`); explicit flags win over it.
Every relative path in it (`db`, `[[knowledge]]` paths, the files of `[[sink]]`, `[enrich]` and
`[archive]`) is taken below its own folder, with `~` expanded, so it reads the same from anywhere.
Every `[[sink]]` names its `provider`; the override flags (`--bank`, `--base-url`, `--api-key`,
`--timeout`, `--tags`, `--include-untagged`) win over its keys, and `--provider` is only for the
sync from flags alone above (no `[[sink]]` in `spine.toml`; Hindsight or the radar).
A key the parser does not know is a config error (rc 2) that names the valid keys — a typo like
`aproval`, or a key that TOML puts into the following table because it was written below that
table's header, never silently falls back to a default.

A database the command cannot use — a folder, a file SQLite cannot read, a read-only or a locked
one — ends it with one line, `cannot use the database <path>: <why>` (rc 2). `stats`, `docs`,
`export` and `backup` never create one: a missing database is `<command> failed: no database at
<path>` (rc 2). The first three only read it, read-only; `backup` copies it read-only and then
records its run in it. `import` reads and checks the whole dump before it opens (or creates) the
database.

Run the tests: `python -m pytest -q` (the core), or with the app's tests
`uv run --extra app --with pytest python -m pytest -q`.

## Local app

`spine-app` (the optional extra `app`: `pip install '.[app]'`, or from the repo root
`uv run --extra app spine-app`; colleagues install it from a zip) serves one instance on
`127.0.0.1` and opens it in the browser, in English or German: an overview, **Update now**
(`spine run` in batches, with live output), the **Approvals**, the **Chats** (view, correct a
summary, delete) and the settings, which set up `spine.toml` through forms checked by the core:
the sources with uploads (also a guided flow for claude.ai's official export), the raw-file
archive (**Raw data**), the areas, the language model, the author, wikis on Forgejo or GitLab,
Hindsight banks, and **Backup** (backup and restore of the SSOT). It never writes the data
itself: what changes something runs the CLI as a child process; the CLI itself stays English.
See [`docs/app.md`](docs/app.md).

## Documentation map

- [`docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md`](docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md) — the V2 design (German), the design record of the enrichment, the wiki, several wikis and the local app (the code cites its sections).
- [`docs/sources.md`](docs/sources.md) — where to get each source's export and how to import it.
- [`docs/claude-chat-import.md`](docs/claude-chat-import.md) — step-by-step: claude.ai web chats, by the official export or the browser console, and importing them.
- [`docs/enrichment.md`](docs/enrichment.md) — the optional LLM enrichment: the area list, `[enrich]`, the prompts, `spine enrich`, when an enrichment is current, the non-LLM mode.
- [`docs/wiki.md`](docs/wiki.md) — the wiki sink (`provider = "wiki"`), your own wiki and any other: the repo and its chat files, `topics.toml` and the topic model, `review.md`, the thresholds, correcting a summary (`spine wiki edit`), the topic pages (how they are written, corrected and split), `spine wiki regen` / `relabel`, deleting, a forge (`spine wiki init`, pull, push and its retry, pull requests, edit links), `approval` and `maintain_pages`, several wikis (the home wiki, the copies in the others, what a colleague sets), reading it through the knowledge-proxy, the vocabulary for the enrichment, the templates and prompts.
- [`docs/sinks.md`](docs/sinks.md) — area routing into separate banks (`[[sink]]` tables with a `tags` filter), sharing chats with a team bank (`approval = "manual"`, `spine approvals` / `approve` / `reject`), sending a bank the home wiki's summaries instead of the transcripts (`content = "summary"`), and checking the setup read-only (`spine check`).
- [`docs/deleting.md`](docs/deleting.md) — `spine delete`: removing whole chats from the SSOT and every sink, and what it does not reach.
- [`docs/app.md`](docs/app.md) — the local app `spine-app`: installing (with the extra or from the zip) and building the zip, the instance folder, the overview, its languages (English, German) and the switcher, the settings (the forms for `spine.toml`, uploads, the claude.ai export, raw data, secrets, backup), "Update now", the approvals, the chats, quitting and a second start, its protection on `127.0.0.1`, its log.
- [`docs/architecture.md`](docs/architecture.md) — the module map, the lineage model, the ingest, enrich and sink paths, the run log, the message codes, invariants & gotchas.
- [`docs/extending.md`](docs/extending.md) — how to add a new **normalizer**, **sink**, **LLM provider** or **forge**, a coded message of the core or a text of the app.
- [`docs/superpowers/specs/`](docs/superpowers/specs/) — design specs (German), V1 and V2.
- [`docs/superpowers/plans/`](docs/superpowers/plans/) — implementation plans.
- [`docs/superpowers/reviews/`](docs/superpowers/reviews/) — code reviews (German).
- [`spike/RESULTS.md`](spike/RESULTS.md) — Phase-0 spike findings + the live Hindsight verifications (incl. replace-mode + API drift notes).
