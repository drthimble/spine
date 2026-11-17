# Knowledge Pipeline

A **local-first, event-sourced knowledge pipeline**. It captures conversations into an
append-only **system of record (SSOT)** and projects them into pluggable memory "brains"
(currently [Hindsight](https://github.com/vectorize-io/hindsight)) that an agent recalls from —
**read-only**. Only the pipeline ever writes to a brain, so every brain is a *rebuildable
projection* of the log. A second kind of sink feeds the user's own chat turns to the news radar
(`~/PycharmProjects/radar`, `POST /intake`), which proposes new questions from them; a third
writes the user's own [wiki](docs/wiki.md), one Markdown file per enriched chat in a local git
repo, with its topics and one page per topic that an LLM writes from the chats' summaries, and
any number of other wikis (one shared with colleagues, say) that copy their chat files from it.

> **Status:** V1 (ingest, lineage, the Hindsight and radar sinks) runs in production. V2 —
> enrichment, the wiki, several wikis, later a local app — is being built on the laptop against
> SSOT copies, following [the V2 design](docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md)
> (milestones in its §5.9).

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

The **ingest path and the sync into the brains are deterministic and LLM-free** — the LLM work
(fact extraction, recall) lives inside the brains. The Spine normalizes, stores, and moves data;
its LLM steps are the optional [enrichment](docs/enrichment.md), a separate run whose areas route
chats into banks, and the topic pages of the [wiki](docs/wiki.md), which its sink writes through
the same LLM.

## Components

| Module | Responsibility |
|---|---|
| `spine/schema.py` | Canonical `Event`/`RawEvent`; content-hash identity (a `prev_id` **hash-chain**); `document_id` anchor; NFC normalization; `finalize`, `validate_event`. |
| `spine/log.py` | `EventLog` — append-only SQLite SSOT. `append` (idempotent; skips chats on the delete list), `read(from_offset)`, `events_for_document`, `document_overview` (one line per chat for `spine docs`), `stats`; delete list `mark_deleted` / `deleted_documents` / `purge_document`. WAL + immutability triggers (DELETE only for listed chats). `connect` opens the SSOT file for every store (WAL, the store's tables; a database it cannot use leaves no connection open). |
| `spine/branches.py` | `Branch` + `enumerate_branches`: a chat's tree as root→leaf branches with a growth-stable `fork_doc_id`; `label_turn`: one turn as the transcript shows it, read by the sinks and the enrichment alike, under `ENRICH_VERSION`. |
| `spine/template.py` | `load_template` + `TemplateFileError`: reads a template or prompt file (UTF-8) and checks its `string.Template` placeholders; the enrichment's prompts and the wiki's prompts and templates load through it. |
| `spine/runlog.py` | `RunLog` — one row per `ingest` / `sync` / `run` / `enrich` / `delete` / `wiki` invocation and per finished `backup` / `restore` in the SSOT file (`runs`: start, end, rc, per-stage and per-sink summaries as JSON), so status is readable without the CLI output; `spine stats` prints the last run. |
| `spine/delete.py` | `delete_document` — removes one whole chat: delete list → every sink with a `delete` hook → once every sink that can delete has deleted it: purge events, drop its enrichment and its approvals; returns a `DeleteReport` with one status per sink and `purged`. Re-running finishes an incomplete deletion. |
| `spine/approvals.py` | Per-sink chat approvals for sinks with `approval = "manual"`: `ApprovalStore` (mutable `approvals` table in the SSOT file, never in `events`, not exported; `readonly` for readers: a file without the table reads as undecided) and `ApprovalGate` (a chat's status for one sink: `new`, `approved`, `rejected`, or `changed` once its content differs from the one decided on). |
| `spine/approval_view.py` | What `spine approvals` shows, shared by the CLI and the app: `list_chats` (the chats a manual sink waits to have decided, as `ApprovalChat`, the decided ones on request), `open_counts` (per manual sink the number of open chats, or why it cannot be counted), `preview` (what the sink would get for one chat), `editable` (for another wiki or a summary sink: the body and content fingerprint of the home wiki's chat file, the summary to correct before deciding, as `Editable`, else `None`; it reads the file without building the sink); `ApprovalError` / `SinkError` carry the CLI's messages. The others build the sink and gate the chats as `sync` does (`runner_for`, no cursor); with `readonly` the SSOT is only read, so the app reads while a CLI run writes. |
| `spine/normalizer/` | `base.py` = `Normalizer` Protocol; `perplexity.py` / `chatgpt.py` / `claude_code.py` / `claude_chat.py` / `hermes.py` = the per-source impls; `__init__.py` = `NORMALIZERS` registry. |
| `spine/ingest.py` | Generic ingest engine: drives a normalizer, translates `parent_key` into `prev_id` (`build_events`), per-file atomicity, idempotent append. |
| `spine/backup.py` | `spine backup` / `spine restore`, the backup of the SSOT: `backup_database` copies the whole file (every table) with SQLite's backup API into a temp file next to the output (`fsio.replace_atomically`), in rollback-journal mode so it is one file; `check_backup` refuses a file that is no SQLite database, fails `integrity_check`, has no `events` table, is a V1 SSOT or is the database itself; `restore_preview` / `restore_database` show and do the restore (the backup copied to `<db>.restore-tmp`, the current delete list caught up in it, the current database moved to `<db>.vor-wiederherstellung` with its `-wal`/`-shm`, the copy moved in); `record_restore` records the run in the new database. |
| `spine/export.py` | JSONL export + import, for repair and moving (a V1 SSOT, a chat ingested wrongly), not a backup: a dump has no approvals, enrichments, sink cursors or run log. A dump starts with one `{"kind": "deleted", "document_id", "branch_ids", "deleted_at"}` record per chat on the delete list, then the events by offset; event lines have no `kind` key, so a V1 dump (events only) imports unchanged. Import checks the whole dump before it writes anything: it recomputes every event id and rejects the dump if one differs (an edited event cannot be imported), names the line of the error, and skips events of listed chats. `export` refuses a database that does not exist instead of creating an empty one, and an output that is the database itself (also through a symlink), and writes the dump into a temp file next to the output file (through a symlink: next to the file it points to, which it replaces); an earlier dump is replaced only once the new one is complete and keeps its mode, a first one gets the umask's; a folder as the output is an error. |
| `spine/fsio.py` | The file writes the core shares: `umask` (the process umask, read without changing it) and `replace_atomically` (a file written through a temp file next to it and `os.replace`, with the mode of an earlier file or the umask's, also where `os.fchmod` is missing; through a symlink at the path for a file the user names, replacing the link with `follow_symlinks=False` for the wiki and the archive): the export, the backup, the wiki's files and the raw archive write through it. |
| `spine/request.py` | `bearer_request`: the urllib request the adapters send (Hindsight, radar, the LLM client, the probes), with an optional JSON body and the key as an unredirected bearer token. |
| `spine/errtext.py` | The text of an exception in a message: `exc_text` (its message, else its type's name), `os_reason` (an OSError's reason without the path, else `exc_text`) and `typed_text` (`<type>: <message>`). |
| `spine/sink/` | Project the SSOT into a brain. `base.py` = `Sink` Protocol + `SinkDocument` (the test double `FakeSink` lies in `tests/fakes.py`); `runner.py` = generic `SinkRunner` engine and its `Gate` (`verdict` → `Verdict`: deleted → deferred → excluded → deferred (delivery preconditions) → unapproved → deliver, with the tags a delivery carries and what a deferred chat waits for); `cursor.py` = the sync cursor; `render.py` = `render_branch` + `author_context` (the `context` of a `with_author` sink) + `summary_context` (the `context` of a summary document); `preconditions.py` = `Precondition` Protocol (`name`, `waiting` = sync's warning, `ready`) + `EnrichmentCurrent` (what a conversation needs before a sink may receive it: a current enrichment, whose areas a delivery carries as its tags) + `HomeWikiCurrent` (the home wiki has the chat's file for its current state: what a sink that takes the home wiki's chat files waits for); providers: `hindsight.py` (Hindsight bank, one transcript per branch; with an `author` it names them in the `context`; `HindsightSummarySink` for `content = "summary"`: one document per chat, `<chat id>#summary`, the body of the home wiki's chat file, waiting for it with `HomeWikiCurrent`; `delivered` lists the bank's summary documents with their hash, `outdated` tells whether one differs), `radar.py` (news radar `/intake`, the user's own turns of each branch, no attachments) and `wiki.py` (the own wiki: a thin adapter over `spine/wiki/`, one chat file per chat via `render_chat`, which another wiki copies from the home wiki; `finish` runs the page step and returns the counts of the run, in another wiki after making its copies equal to the home wiki's files (`_sync_from_home`); `regenerate`, `relabel`, `delete`; with a forge through its `Publisher` (`spine/wiki/publish.py`)); `__init__.py` = `SINK_BUILDERS` registry (each builder takes a `ResolvedSink`, the `[[sink]]` with the override flags, and the wiki's prepared keywords; a value left `None` keeps the sink constructor's default) + `DELETING_PROVIDERS` (the providers whose sink can delete; `spine delete --sink` names the untouched ones from it without building them). |
| `spine/wiki/` | A wiki in a local git repo (no database of its own), optionally on a forge: the own wiki (the home wiki), or another wiki that copies its chat files from it. `topics.py` = `_meta/topics.toml` (by hand, always wins) and `_meta/mapping.toml` (generated), the assignment of raw topic labels to topics, the topic model (promotion, dormant topics, merge suggestions, same path in several areas, `Rules` = the thresholds) and the vocabulary; `chatfile.py` = chat files (front matter, the chat template `templates/chat.md`, scan, `rewrite_topics`, `relabel_chats`, `home_chat_file` = the home wiki's file of a chat as it is now, `chat_file_body` = a file without its front matter, `body_fingerprint` = the hash of a body, which a topic page keeps per source so a corrected summary rebuilds it, `replace_body` = a file with a new body under its front matter, for `spine wiki edit`); `pagefile.py` = the topic pages (their JSON in `_meta/pages/`, rendering through `templates/page.md`, `validate_page`, the shipped `SCHEMA.md` and `wiki-schema.toml`); `plan.py` = what each page needs (fold, rebuild or keep, related topics, `see_also`, when to split; `PageRules` = the page thresholds); `synth.py` = the LLM calls through `enrich.llm.ask_json` (`PageWriter` folds chats onto a page in batches, `Splitter` proposes subtopics; prompts in `prompts/`); `pages.py` = the page step of a run; `report.py` = the index `README.md`, the year lists and `_meta/review.md`; `repo.py` = git through `subprocess` (`check_repo`: top of a work tree, `write_file`: atomic writes, `commit_all`: one commit per run); `remote.py` = fetch, merge and push with the forge token in git's environment only, `behind` (a push refused because origin moved on) and `auth_refused` (git's or the forge's report of a refused token); `init.py` = `spine wiki init` (clone the forge repository into the repo, on its branch, the token in git's environment only; or `git init` a wiki without a forge); `publish.py` = `Publisher` (pull before a run, publish after every commit: the push and its retry, the pull request and the fallback to it, the forge links); `forge.py` = the forge adapters (`Forge` Protocol, `FORGES` registry, `ForgejoForge` and `GitLabForge` on the shared base `_RestForge`: the address check `parse_web_url`, edit and history links, a branch's rights, pull requests — on GitLab merge requests); `anchors.py` = the heading anchors per forge (`slug` for Forgejo and a wiki without a forge, `gitlab_slug`); `state.py` = a working copy read back, and `load_vocabulary` for the enrichment. |
| `spine/enrich/` | Optional LLM enrichment, one call per chat. `areas.py` = the area list (`load_areas`) + `merge_area_lists` (the effective list: your own merged with every wiki's `_meta/areas.txt`, read by `wiring.read_effective_areas`); `schema.py` = `ENRICH_VERSION`, `ENRICHMENT_PARTS`, the hand-written `validate_result` and the structured-output `response_format`; `llm.py` = `ChatClient` Protocol + `OpenAIChatClient` + `LLM_PROVIDERS` registry + `ask_json` (one JSON call with one repair round, shared by the enrichment and the wiki's page and split calls) + `LLMTally` (what the calls cost); `enricher.py` = `Enricher` (the branch with the newest turn, the prompt files via `load_prompt`, one repair round, split and merge of long chats); `vocabulary.py` = `Vocabulary` (the known topics behind `$topics` and `known`) + `merge_vocabularies` (the vocabularies of every wiki as one); `prompts/` = the shipped default prompts; `store.py` = `EnrichStore` (the mutable `enrichments` table, never in `events`, not exported; `readonly` for readers) + `is_current`; `runner.py` = `EnrichRunner` (missing or stale chats only, newest first); `thinking.py` = the ways to turn a model's thinking off (`thinking_off.json`, `load_ways`) + `probe_thinking` (the test question of `spine check --enrich`). |
| `spine/cli.py` | `ingest` / `export` / `import` / `backup` / `restore` / `stats` / `sync` / `run` / `enrich` / `docs` / `delete` / `approvals` / `approve` / `reject` / `wiki init` / `wiki edit` / `wiki regen` / `wiki relabel` / `check` (and `--enrich` on `run`/`ingest`/`import`). |
| `spine/check.py` | `iter_checks` for `spine check`: the database (read-only), the sources, `[enrich]` (its `probe()`, then a test question: does the model think first, and what turns it off) and every sink (its `probe()`, a wiki's forge), one `CheckResult` (ok / warn / fail / skip) each; changes nothing. |
| `spine/wiring.py` | How the commands get their sinks from `spine.toml` and the flags: `select_sinks` (the `[[sink]]`s a command targets), `prepared_sink_for` = resolve (`ResolvedSink`: the `[[sink]]` with the override flags), prepare a wiki (repo, forge, templates, prompts, LLM client) or check a summary sink's home wiki repo, build; `sink_for` the same with only a wiki's repo and forge checked (for `delete` and `check`); `gate_for` adds the preconditions and the `Gate`, `runner_for` the `SinkRunner`; `add_sink_flags` gives `sync` and `run` the same sink flags; `keyed_enrich` checks `[enrich] provider` and reads its key, `llm_client` builds the LLM client from that (for a wiki and for the enrichment; `spine check --enrich` builds one per test question); `enrich_prompts` reads and checks the `[enrich]` prompts; `build_sink` / `build_llm_client` are the test seams. |

Three extension seams: **normalizers** (a per-source `Normalizer`), **sinks** (a per-provider
`Sink`) and **LLM providers** (a `ChatClient` for the enrichment). See
[`docs/extending.md`](docs/extending.md).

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
`uv run --extra app spine-app`) serves an overview of one instance on `127.0.0.1` and opens it
in the browser: the chats, the last run, the topics, the sources and the sinks. Its button
"Jetzt aktualisieren" runs `spine run --enrich --limit N` (or `run`, `ingest`) as a child
process in portions until nothing is left, with live output. `--config PATH` points it at an
existing `spine.toml`; without it the app creates an instance in your user folder. Its settings
page sets up `spine.toml` through forms (sources and uploads, the areas, the language model, the
author, wikis in Forgejo, Hindsight banks), each checked by the core, with a check button per
section; its page "Freigaben" approves or rejects the chats of sinks with `approval = "manual"`
(as `spine approve` / `reject`); everything else still goes through the CLI. See
[`docs/app.md`](docs/app.md).

## Documentation map

- [`docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md`](docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md) — the V2 design (German), the project's current plan: enrichment, the wiki, several wikis, later a local app; milestones in its §5.9.
- [`docs/sources.md`](docs/sources.md) — where to get each source's export and how to import it.
- [`docs/claude-chat-import.md`](docs/claude-chat-import.md) — step-by-step: export claude.ai web chats (browser console) and import them.
- [`docs/enrichment.md`](docs/enrichment.md) — the optional LLM enrichment: the area list, `[enrich]`, the prompts, `spine enrich`, when an enrichment is current, the non-LLM mode.
- [`docs/wiki.md`](docs/wiki.md) — the wiki sink (`provider = "wiki"`), your own wiki and any other: the repo and its chat files, `topics.toml` and the topic model, `review.md`, the thresholds, correcting a summary (`spine wiki edit`), the topic pages (how they are written, corrected and split), `spine wiki regen` / `relabel`, deleting, a forge (`spine wiki init`, pull, push and its retry, pull requests, edit links), `approval` and `maintain_pages`, several wikis (the home wiki, the copies in the others, what a colleague sets), reading it through the knowledge-proxy, the vocabulary for the enrichment, the templates and prompts.
- [`docs/sinks.md`](docs/sinks.md) — area routing into separate banks (`[[sink]]` tables with a `tags` filter), sharing chats with a team bank (`approval = "manual"`, `spine approvals` / `approve` / `reject`), sending a bank the home wiki's summaries instead of the transcripts (`content = "summary"`), and checking the setup read-only (`spine check`).
- [`docs/deleting.md`](docs/deleting.md) — `spine delete`: removing whole chats from the SSOT and every sink, and what it does not reach.
- [`docs/app.md`](docs/app.md) — the local app `spine-app`: installing it with the extra or from the zip (`install.sh`, `install.cmd`; update, uninstall) and building that zip, the instance folder, the overview, the settings (the forms for `spine.toml`, uploads, secrets, "Prüfen"), the approvals ("Freigaben"), "Jetzt aktualisieren" (portions, Anhalten, Abbrechen, its logs), quitting (Beenden, `spine-app --quit`) and a second start (the lock `app.lock`), its protection on `127.0.0.1`, its log.
- [`docs/architecture.md`](docs/architecture.md) — the lineage model, the two pipelines, how components communicate, invariants & gotchas.
- [`docs/extending.md`](docs/extending.md) — how to add a new **normalizer**, **sink**, **LLM provider** or **forge**.
- [`docs/superpowers/specs/`](docs/superpowers/specs/) — design specs (German), V1 and V2.
- [`docs/superpowers/plans/`](docs/superpowers/plans/) — implementation plans.
- [`docs/superpowers/reviews/`](docs/superpowers/reviews/) — code reviews (German).
- [`spike/RESULTS.md`](spike/RESULTS.md) — Phase-0 spike findings + the live Hindsight verifications (incl. replace-mode + API drift notes).
