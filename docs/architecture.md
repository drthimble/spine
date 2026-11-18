# Architecture

How the Spine's components fit together and the invariants that keep it correct. For the *why*
behind decisions, see the design specs in [`superpowers/specs/`](superpowers/specs/); this doc
describes the system **as built**.

## The big picture

```
Normalizer ─▶ RawEvent ─▶ [ingest: parent_key → prev_id + finalize + validate] ─▶ Event ─▶ EventLog.append
                                                                                                │
                                                                                (append-only SQLite SSOT)
                                                                                                │
                                                        EventLog.read(from_offset) / events_for_document
                                                                                                │
SinkRunner ─▶ enumerate_branches ─▶ render_branch ─▶ Sink.upsert ─▶ memory brain  ◀─────────────┤
   ▲ cursor (per provider + namespace)  (or Sink.render)                                        │
   ▲ areas + current? (preconditions, areas_of)                                                 │
   └── enrichments table ◀── EnrichRunner ─▶ Enricher ─▶ ChatClient ─▶ LLM                      │
                                    ▲  (optional: `spine enrich`, `--enrich`)                   │
                                    └───────────────────────────────────────────────────────────┘
```

Three engines, each driving a pluggable per-X implementation:

| Engine | Drives | Registry | Seam (Protocol) |
|---|---|---|---|
| `ingest.py` | a **Normalizer** (per source format) | `NORMALIZERS` | `normalizer.base.Normalizer` |
| `sink/runner.py` (`SinkRunner`) | a **Sink** (per memory provider) | `SINK_BUILDERS` | `sink.base.Sink` |
| `enrich/runner.py` (`EnrichRunner`) | an **LLM** via a `ChatClient` (per API) | `LLM_PROVIDERS` | `enrich.llm.ChatClient` |

The engines communicate **only** through the SSOT file. They share no state: ingest writes
events; the optional enrich run reads them and writes one enrichment per chat into the
`enrichments` table; each sink reads the events at its own pace via an offset cursor, and the
enrichments through its preconditions and the areas a delivery carries. Multiple sinks can read
the same log independently.

The modules import without a cycle: `schema.py`, `log.py`, `branches.py` and `template.py` import
none of `enrich/`, `wiki/` and `sink/`, and `enrich/` and `wiki/` never load `sink/`
(`tests/test_imports.py`).

## Module map

One line per module; the sections below say how they work together.

**The SSOT and its stores** (one SQLite file)
- `schema.py` — `Event`/`RawEvent`, the chained content-hash `id`, `finalize`, `validate_event`
  (the hash formula and the tables are fixed).
- `log.py` — `EventLog`: the append-only `events` table, the delete list, `connect` (WAL).
- `runlog.py` — `RunLog`: one row per recorded command ([Run log](#run-log)).
- `approvals.py` — `ApprovalStore` and `ApprovalGate`, per-sink approvals ([Manual approval](#manual-approval)).
- `enrich/store.py` — `EnrichStore`: the `enrichments` table.

**Commands**
- `cli.py` — the `spine` commands (argparse), their output and their run-log rows.
- `config.py` — `load_config`: `spine.toml` into `Config` (`KnowledgeEntry`, `SinkConfig`,
  `EnrichConfig`, `ArchiveConfig`), every relative path below the config's folder.
- `wiring.py` — from config and flags to sinks: `select_sinks`, `sink_for` (a wiki's repo and
  forge checked) and `prepared_sink_for` (also its templates, prompts and LLM client),
  `gate_for` (the preconditions and the `Gate`), `runner_for`; the LLM client.
- `check.py` — `spine check`, read-only. `approval_view.py` — what `spine approvals` shows (CLI
  and app). `delete.py` — `spine delete`. `backup.py` — `spine backup` / `restore`. `export.py`
  — `spine export` / `import` (events and delete list only).
- `archive.py` — `Archive`: the raw files packed with xz before an upload is removed.

**Ingest**
- `ingest.py` — `ingest_path` (one entry), `IngestRun` (all entries, then the archive mirror),
  `build_events` (`parent_key` → `prev_id`).
- `normalizer/` — `base.py` (the `Normalizer` Protocol, `walk_tree`, `nearest_anchor`, …), one
  module per format, `NORMALIZERS` in `__init__.py`.
- `branches.py` — a chat's root→leaf branches (`fork_doc_id`) and `label_turn`, read by sinks
  and enrichment.

**Enrichment** (`enrich/`, optional) — `runner.py` (`EnrichRunner`), `enricher.py` (one call per
chat), `llm.py` (`ChatClient`, `LLM_PROVIDERS`, `ask_json`), `schema.py` (`ENRICH_VERSION`, the
answer's check), `areas.py` (the area lists and the effective one: `area_list`, `stale_tags`),
`vocabulary.py`, `thinking.py`, `prompts/`.

**Sinks** (`sink/`) — `runner.py` (`SinkRunner`, `Gate` → `Verdict`), `cursor.py`, `render.py`,
`preconditions.py`, `base.py` (the `Sink` Protocol), `__init__.py` (`SINK_BUILDERS`,
`ResolvedSink`, `DELETING_PROVIDERS`); providers `hindsight.py`, `radar.py`, `wiki.py`.

**The wiki** (`wiki/`, driven by `sink/wiki.py`) — `chatfile.py` (chat files), `topics.py` and
`state.py` (topics, mapping, topic model, vocabulary), `plan.py`, `pages.py` (`PageSetup`, the
page step), `synth.py` (the LLM calls), `pagefile.py`, `report.py` (index, year lists,
`review.md`), `repo.py` (check, write, commit), `git.py` (every git command, `auth_env`),
`remote.py` (fetch, merge, push), `publish.py` (`Publisher`), `init.py` (`spine wiki init`),
`forge.py` (`Forge`, `FORGES`: Forgejo, GitLab), `anchors.py`.

**Shared helpers** — `template.py` (`load_template`), `fsio.py` (`umask`, `replace_atomically`),
`errtext.py` (`exc_text`, `os_reason`, `typed_text`), `messages.py` (the coded messages:
`CODES`, `CodedError`, `say`, see [Message codes](#message-codes)), `request.py`
(`bearer_request`, the adapters' HTTP), `probe.py` (the adapters' `probe()`), `secret.py` (keys and
tokens from an environment variable or a file).

**The local app** (`spine_app/`, the extra `app`) — a Flask app on `127.0.0.1`: it reads the
SSOT read-only, edits `spine.toml` through its settings forms and runs the `spine` CLI as a
child process for everything that changes data; see [app.md](app.md). Its texts are in
catalogs, `spine_app/i18n/en.toml` (the reference) and `de.toml`, read by `spine_app/i18n`;
`spine_app/web/language.py` picks a request's language and gives its `t()` (see
[Language](app.md#language) and [Adding a UI text](extending.md#adding-a-ui-text)).

## The canonical event & the lineage model

Every unit of content is an `Event` (`schema.py`):

```
id, source, document_id, prev_id, role, content, ts, ts_source, ingested_at, meta, schema_version
```

- **`id` = content-hash, and it's a *chain*:**
  `sha256(json([source, document_id, role, content, prev_id]))`.
  `prev_id` is **inside the hash on purpose.** This is the every-fork-wins correctness
  guarantee: the *same* content after a *different* ancestry gets a *different* id, so two
  branches that happen to converge on identical text (e.g. both end "Thanks!") never collapse
  into one node. **Do not "simplify" the id back to content-only** — it silently corrupts the
  tree. (`ts`/`ingested_at`/`meta` are *not* in the hash → re-ingesting the same turn is idempotent.)
- **A conversation is a tree, not a line.** Events of one `document_id` form a tree linked by
  `prev_id` (root = the turn with `prev_id IS NULL`). A *fork* is simply a parent with ≥2
  children. There is **no latest-wins collapse in storage** — every branch is kept.
- **`document_id` is the conversation anchor** and is the **normalizer's responsibility** (see
  [extending.md](extending.md)). It must be stable across re-exports of the *same* conversation
  but distinct across different ones.
- **Normalization is minimal: NFC only.** Content and the `document_id` anchor are
  Unicode-NFC-normalized and nothing else — no casefold, no whitespace/punctuation stripping.
  Case, spacing and operators are meaning-bearing (esp. in German). Decoration/markup stripping
  is a *parser* concern (it happens in the normalizer), not a global text filter.

## Ingest path

`ingest.py` is the generic engine: `ingest_path` takes one `[[knowledge]]` entry (a file or a
folder), `IngestRun` the entries of one `spine ingest` or `spine run` in order, then mirrors the
Claude Code folders into the archive; the CLI only checks the flags and prints. For each entry:

1. For each file: its text is what the normalizer's optional `read(path) -> str` returns, when it
   has one (the official claude.ai export: the `conversations.json` inside the zip), else the
   file read as UTF-8. `Normalizer.detect()` gates the format, then `Normalizer.parse()` yields
   `RawEvent`s, parents before children: the content fields plus two file-local handles, `key`
   (unique within the file) and `parent_key` (the `key` of the turn before, `None` for the
   first turn of a chat) — no identity. A file may hold several chats, one `document_id` each.
2. **`build_events` turns `parent_key` into `prev_id`**: the `id` of the event with that
   `key`, `None` for a first turn. A duplicate `key`, a `parent_key` not seen before it, or a
   child whose `document_id` differs from its parent's raises a `NormalizationError`, which
   rejects the file (see below). `finalize(raw, prev_id, ingested_at)` computes the chained
   `id` and NFC-normalizes content; `validate_event` checks the canonical fields. `key` and
   `parent_key` are not stored.
3. **Per-file atomicity:** all of a file's events are built + validated before any are appended.
4. `EventLog.append` uses `INSERT OR IGNORE` on the unique `id`.
5. **Consumed files:** a normalizer with the optional `consume = True` (every format but
   claude-code sets it) has the engine delete each file once its events are appended, also when all
   of them were known already or dropped as deleted chats, so the next run does not read it
   again. A rejected file stays, and so does every file when the append raises. A file that
   cannot be deleted is no rejection (its events are in): the CLI prints
   `NOT REMOVED <file>: <reason>` as a warning. With `[archive]` on, a consumed file is packed
   into the archive first and deleted only after that; when archiving fails it stays
   (`NOT ARCHIVED <file>: <reason>`, rc 2), see
   [Keeping the raw files](sources.md#keeping-the-raw-files).

**A broken file is rejected, not fatal.** A file that cannot be read or parsed — any exception
from reading it, `detect`, `parse` or `build_events` — is rejected: `REJECTED <file>: <reason>`
(a `NormalizationError`'s text, else `<ExceptionType>: <message>`), nothing of it reaches the
SSOT, and the other files and `[[knowledge]]` entries go on. A folder that cannot be listed is
rejected the same way, with the reason `cannot read <folder>: <OSError>`; so is every file whose
folder cannot be searched and, for claude-code's recursive search, every folder below it that
cannot be listed; an empty folder is no rejection. `ingest` and `run` then finish their other
steps (`--enrich`, the sync) and end with rc 2, so cron notices. `--error-log FILE` also appends
each rejection to FILE (`<file>\t<reason>`); one that cannot be written stops the command like a
strict abort. `--strict` stops at the first rejection instead and prints
`strict abort [<source> <entry>]: <file>: <reason>`, where `<entry>` is the path of the
`[[knowledge]]` entry (or of `spine ingest <path>`) and `<file>` the rejected file or folder;
`--error-log` gets nothing from a strict abort. In a directory scan, a file the normalizer does
not recognize is skipped (`n_skipped`), not rejected. A database error while appending is not
caught here: it propagates. One the command cannot use (a plain `DatabaseError` or
`OperationalError`: locked, read-only, not a database, disk I/O) ends it with `cannot use the
database <db>: <error>` (rc 2); a broken constraint (`IntegrityError`) is a bug and ends it with
rc 1 and a traceback.

**Forks emerge for free.** Within a file they come from `parent_key`: two turns with the same
`parent_key` are two children of one parent — the ChatGPT and Claude-chat exports carry each
chat's whole tree (a Claude Code record with more than one event forks too, see
[sources.md](sources.md#what-a-claude-code-session-becomes)). Across files they fall out of
content-addressed dedup, and no file "declares" one. Re-ingesting a grown export: its shared
prefix turns recompute *identical* ids (same content + same chain + same `document_id`) →
deduped; only new tail turns are appended. A *fork* export shares the prefix but diverges; the
divergent turn has the same `prev_id` as its sibling but different content → a new id → a
second child of that parent.

## Enrich path (optional)

`spine enrich` — or `--enrich` on `ingest`/`import`/`run`, after the intake and, for `run`,
before the sync — drives `EnrichRunner` (`enrich/runner.py`); without `[enrich]` (the non-LLM
mode) it stops with rc 2 before anything else. The CLI first checks `[enrich]`, its provider
(`wiring.llm_client`, against `LLM_PROVIDERS`), the area list and both prompt files
(`load_prompt`), and for `spine enrich` also `--since`, `--limit` and every id; a problem is a
message and rc 2, and no request is sent. The area list is the **effective** one
(`area_list` → `read_effective_areas` → `merge_area_lists`, all in `enrich/areas.py`): `[enrich] areas` merged with the `_meta/areas.txt` of every wiki sink, in
the order of `spine.toml`, read anew each time and stored nowhere. A wiki whose working copy is
missing, or another wiki whose file cannot be read or is invalid, is left out with a warning
(rc 2); the own list or the home wiki's file failing is the error. A wiki's file that is (or
whose `_meta` is) a symbolic link, or that resolves outside the working copy, counts as
unreadable and is never opened (`wiki/repo.py` `refuse_linked`, see the invariant below): a link
committed to a shared wiki must not carry a local file such as a token into the prompt or any
message.

1. Candidates: the given ids in order (each once), else every chat of the log, newest activity
   first. Deleted chats drop out; `--since` drops the chats whose last turn is older.
2. A chat whose stored enrichment is **current** — made from its content as it is now (the
   `content_fingerprint` of its event ids) with the current `ENRICH_VERSION` (what the code
   decides: schema, message layout, branch choice, validation) — is skipped without a call,
   unless `--all` (`force`). The model, the area list and the prompt files are not part of it:
   after changing any of them (or `language`), run `spine enrich --all`, then
   `spine sync --replay --sink NAME` (see the end of this section). A chat that fails in that run
   keeps its previous enrichment, which still counts as current; enrich its id again with `--all`.
   `--limit` caps the chats sent to the LLM; the stale chats after it count as `left`. `--skip`
   leaves chats out of the candidates (the app: chats that failed in an earlier portion).
3. `Enricher.enrich` (`enrich/enricher.py`) takes the branch with the newest turn and sends the
   whole chat, its turns labelled by `label_turn`, as the sinks render them, in one request
   through the `ChatClient`, with a strict structured-output schema built from the area list. The
   system message is the prompt file (`[enrich] prompt`, default `enrich/prompts/enrich.md`) with
   `$areas`, `$language` and `$topics` (the topic vocabulary, `enrich/vocabulary.py`, narrowed
   to the area list) filled in (`string.Template`); the merge call below uses `merge_prompt`
   (default `enrich/prompts/merge.md`). The part hint and the repair message stay in code. The
   answer is validated by hand (`enrich/schema.py`): unknown keys are dropped, `known` is set
   from the vocabulary, recalled hard facts are dropped; a wrong type, an unknown area, a
   topic outside the list or a record whose `topic` is not one of the chat's topics is
   invalid and gets exactly one repair round with the error (`enrich/llm.py` `ask_json`; the
   wiki's page and split calls use the same round); `finish_reason = "length"` fails at once. A
   chat above `max_input_tokens` (characters / `chars_per_token`, default 3; no tokenizer) is
   split at turn boundaries — a turn larger than a part is cut — with one call per part and one
   call that merges the partial results.
4. The validated result is stored in the `enrichments` table (`EnrichStore`: one mutable row per
   chat in the SSOT file, never in `events`, not exported), with what it was made from (content
   fingerprint, `ENRICH_VERSION`, model) and what it cost (parts, tokens, seconds). A failed chat
   stores nothing and is retried by the next run; the others go on, and the command ends with
   rc 2 (`run --enrich` still syncs first).

An enrichment appends no events. A grown chat is touched by its new events anyway; a new
enrichment of an unchanged chat reaches a sink only by replay (see below).

## Sink path

`SinkRunner.sync()` (`sink/runner.py`) is the generic engine; the provider only implements
`Sink.upsert(doc)` (and, optionally, `Sink.render(branch, tags)`,
`Sink.render_chat(document_id, events, tags)`, `Sink.delivered()` with
`Sink.outdated(doc, content_hash)`, `Sink.finish()` and `Sink.delete(document_ids)` — the last
one only for deleting a chat, never during sync):

1. `from_offset = cursor.get(provider, namespace)`; capture `head = log.max_offset()`
   **first**. The cursor is kept per `(provider, namespace)`, not per `[[sink]]` name: the CLI
   passes the provider as `SinkRunner(provider=…)`.
2. `touched_since(from_offset)` → the number of new events and their **touched**
   `document_id`s (one query; the events themselves are not read here), **unioned** with the
   per-`(provider, namespace)` *pending list*, the **retry list** (`cursor.pending_*`, the table
   `sink_failures`): failed, deferred and approved-again chats, so they are looked at again. A
   chat on the delete list is dropped here (and from the retry list) — it is never delivered,
   even while its events still exist. Sources listed in `[[sink]].async_sources` are ordered
   **last** (a synchronous upsert must not contend with another source's background
   extraction).
3. For each conversation, read its events (`events_for_document`) **first**, then
   the runner's `Gate` decides (`gate.verdict(document_id)`; `spine/sink/runner.py`, built by
   `wiring.gate_for`). It returns a `Verdict`: its `kind` (below), the `tags`
   a delivery carries and, for a deferred chat, `waiting` — the names of the preconditions not
   ready at the stage it stops at, each asked once. The first check that applies wins, in this
   order:
   - *deleted* — on the delete list: dropped in step 2, or listed since by a concurrent
     `spine delete` — pushed nothing, dropped from the retry list;
   - *deferred* — one of the sink's **preconditions** is not ready (see below): put it on the
     retry list, count it in `n_deferred`, push nothing;
   - *excluded* — its areas miss the `[[sink]]` `tags` filter: `n_excluded`, dropped from the
     retry list;
   - *deferred* — one of the gate's **delivery preconditions** is not ready: as above, but
     checked past the filter, so a chat the filter routes elsewhere never waits for them on the
     retry list (`HomeWikiCurrent` of another wiki or a summary sink: the home wiki has the
     chat's file for its current state);
   - *unapproved* — the sink has `approval = "manual"` and no approval matches the chat's current
     content (see below): `n_unapproved`, dropped from the retry list;
   - else *deliver*: the events read first → `enumerate_branches` → for each branch
     `render_branch` (a `SinkDocument`) — or, if the sink has its own `render`,
     `sink.render(branch, tags)` — and each item goes to `Sink.upsert(item, async_=…)`
     (`render_items(sink, document_id, events, tags)`, which the preview uses too). A sink with
     `render_chat` takes the whole chat instead: `sink.render_chat(document_id, events, tags)`
     (winning over `render`) returns the items for `upsert` — the wiki: one chat file per chat;
     a summary sink: one summary document per chat.
     On failure (of a render or an upsert), add the id to the retry list; on success (incl.
     zero-branch), remove it.

   The `tags` a delivery carries are the chat's **areas**: past the preconditions, the gate reads
   them with its `areas_of`. The CLI passes `EnrichStore.areas` (the areas of the
   chat's stored enrichment) when `[enrich]` is configured, and no `areas_of` without it, so the
   non-LLM mode delivers without tags even where an enrichment is still stored.

   The read comes before the checks on purpose: the log is append-only, so the events read are
   a prefix of what the checks saw. Turns ingested meanwhile by another process were not
   checked (approval, current enrichment) and are delivered only after a later sync has checked
   them.
4. Advance `cursor.set(provider, namespace, head)` **unconditionally** — failures are tracked
   per-document (step 3), so one bad conversation never wedges the read window or re-sends the
   healthy ones.
5. If the sink has `delivered()` (a summary sink), the **correction pass**
   (`SinkRunner._sync_delivered`), after the cursor: `delivered()` lists what the provider
   holds, `{chat id: content hash}` (a summary sink: the bank's `#summary` documents). Every
   chat of it, in sorted order, that this run has not handled already, that has events in this
   SSOT (another instance's documents in a shared bank do not) and that `gate` would deliver
   (current, within the filter, approved: a chat grown since its approval is never sent from
   here) is rendered as in step 3, and each item for which `sink.outdated(item, hash)` holds
   is upserted again, synchronously. So a correction in the home wiki's chat file reaches the
   bank, although the chat appended no event and no approval is asked again.
   `SyncSummary.n_synced` counts the chats sent again (`spine sync`: ` synced=<n>` at the end
   of the summary line; `None`, and not printed, for every other sink). A chat that fails
   counts as failed and goes on the retry list, as in step 3. A listing that fails, with any
   exception (a network error too), ends the pass in `SyncSummary.finish_error` as
   `cannot sync from the home wiki: <reason>` (`FINISH FAILED`, rc 2). The warning about
   deferred chats ("… none were pushed") comes only when nothing was delivered nor sent again.
6. If the sink has `finish()`, call it once — after the cursor, so a failing `finish` re-sends
   nothing. Its exception lands in `SyncSummary.finish_error` (`spine sync`: `FINISH FAILED`,
   rc 2); the sink catches up on its next run. A dict it returns (the wiki's counts) lands in
   `SyncSummary.finish`: `spine sync` prints it after the summary line as
   `  finish: key=value …`, and the run log keeps it as the sink's `finish`. A `page_failures`
   list in it (the wiki's) is printed as one `  PAGE FAILED <entry>` line each, before the
   `finish:` line and left out of it, and makes the run end with rc 2; so does a
   `publish_error` (the wiki's publish failed), printed as `  PUBLISH FAILED: <error>` after it.
   Of the other publish values, `updated` is not printed, and a fallback adds a `NOTE` line.

`replay()` = set the cursor to 0 and `sync()` → rebuild a fresh/empty brain from scratch.
**Replay and incremental sync converge to the same end state** (verified) — that's the
event-sourcing payoff.

**Fan-out.** A config declares one or more named `[[sink]]` tables; `sync`/`run` run the loop
above once per sink (declaration order, but the home wiki first; isolated — one sink's failure
doesn't abort the rest), each with its own `(provider, namespace)` cursor and its own `tags`
filter (area routing). Two sinks on the same provider and namespace (a bank) share that cursor
and retry list: `sync` warns, and `load_config` rejects it when one of them has
`approval = "manual"` (the other would consume its approvals). `--sink NAME` narrows to one;
the field/routing override flags (`--bank`, `--tags`, …) require it once more than one sink is
defined. With no `[[sink]]` at all, a single sink is built straight from the flags.

**The wiki sink** (`sink/wiki.py`, a thin adapter over the `wiki/` package; see
[The wiki](wiki.md)) writes one Markdown file per chat into a local git repo and one page per
topic. It `requires` `summary` and `topics`, so it waits for a current enrichment and is a config
error in the non-LLM mode. There may be several wiki sinks (see
[Several wikis](wiki.md#several-wikis)): `config.home_wiki` names the home wiki (`home = true`,
or the only wiki sink), and `load_config` checks them across the sinks (`_check_wikis`: a repo
and a forge branch of its own each, exactly one home wiki among several, no `chat_template` on
another wiki, the areas of another wiki within the home wiki's). A summary sink (a Hindsight
sink with `content = "summary"`, `config.is_summary_sink`) needs a wiki sink and lies within the
home wiki's areas (`_check_wikis` too), takes no `async_sources` (`_parse_sink`) and needs a bank
of its own (the bank check in `load_config`). The home wiki's `render_chat` renders the chat
file from the chat's stored enrichment; another wiki's (`WikiSink.home`, the home wiki's working
copy) copies the home wiki's file of the chat instead (`_copy`: its text, the `topics` line of
this wiki's labels from the enrichment, this wiki's `author` if it has one), and its runner gets
`HomeWikiCurrent` as a delivery precondition. A wiki with `with_author` sets the `author` line
in every chat file it writes. Its `upsert` writes the file only when it is missing or the chat's
content fingerprint changed (hand edits stay; the labels a split gave the file are kept). Its
`finish` — in another wiki after making its copies equal to the home wiki's files of the same
content fingerprint (`_sync_from_home`: never a new file, never one of another `author`, no
LLM) — reads `_meta/topics.toml`, `_meta/mapping.toml` and every chat file back and maps the
raw labels onto topics (`wiki/topics.py`). Then comes **the page step** (`wiki/pages.py`): per
promoted topic, `wiki/plan.py` decides from the page's JSON (`_meta/pages/<topic>.json`:
content and sources) whether to fold the new chats onto the page, rebuild it from all of them,
or keep it;
`wiki/synth.py` makes the LLM calls, with the enrichment's repair round (`enrich/llm.py`
`ask_json`): `PageWriter` folds chats in batches of `page_batch_tokens`, the page saved after
each batch; `Splitter` proposes subtopics for a page larger than `split_tokens`, whose chat files
then get the new labels. Every page is rendered from its JSON and the topic model through the
page template and checked (`wiki/pagefile.py`) before it is written. A page
that fails stays as it was and is reported in `page_failures`. Last, `finish` writes
`mapping.toml`, the index `README.md`, the year lists, `_meta/review.md` (`wiki/report.py`),
`SCHEMA.md` and `wiki-schema.toml`, and commits the paths spine writes once (`wiki/repo.py`, git
through `wiki/git.py`); it returns the run's counts. `regenerate(topics)` (`spine wiki regen`)
and `relabel()` (`spine wiki relabel`) end with the same `finish`; `delete` removes a chat's
file. Its cursor namespace is the repo's resolved path.

With a **forge** (see [A forge](wiki.md#a-forge-forgejo-gitlab)) the repo is a clone of the
forge's repo, and the sink publishes through a `Publisher` (`wiki/publish.py`), which the wiki
builder builds only for a wiki with a forge; `WikiSink.pull()` and `publish()` pass through to it
(`"local"` and `{}` without one). Its `pull()` commits what an aborted run left, checks that
`origin` is the repository `web_url` names (its whole path, not the host), fetches and merges
`origin/<branch>` (never a rebase; a conflict in spine's generated files alone, own pages never,
takes spine's side), and `finish` and `delete` publish their commit through its `publish()`:
`mode = "direct_write"` pushes to the branch; a push git refuses because the branch moved on
since the fetch (`remote.behind`: `! [rejected] … (fetch first)` or `(non-fast-forward)`, never
`[remote rejected]`) is fetched, merged as in `pull()` and pushed again, `push_attempts` pushes
in all, without computing a page again (the detail `push_retries`); when the forge refuses the
push on a branch its API reports protected, it falls back to a pull request. `mode = "pr_only"`
pushes to spine's own branch `spine/<name>` and opens a pull request, or updates the open one.
Nothing is published when the tree of `HEAD` is the branch's. Every git command of a wiki, the
local ones and the commit too, runs through `wiki/git.py` with `auth_env` (one failure message,
`git <command> failed: <git's message>`): the token only as an `http.extraHeader` in the
environment, no prompt, no redirect, a low-speed limit (a stalled forge fails the command; a
stall in the TLS handshake only at curl's connect timeout of 300 seconds), English messages; a message that says the forge refused
the token (`remote.auth_refused`: 401, 403, git's words for a refused login) names the token's
source. `wiki/forge.py` is the adapter: the `Forge` protocol (edit and history links, a branch's
rights, pull requests, the repository's path `full_name`, the anchor rule `slug`), the registry
`FORGES` (`[[sink]] forge` names the entry; `forgejo` = `ForgejoForge`, `gitlab` =
`GitLabForge`, both over urllib on the shared base `_RestForge`), each class's static
`parse_web_url` (its address form, which config checks `web_url` by) and `read_token`; the
rules of heading anchors per forge are `wiki/anchors.py`. A publish that fails is the detail
`publish_error`, never an exception, so the run's counts stay; the next run publishes.
`review.md` links the forge's editor and history on the configured branch; the pages link
no editor.
With `maintain_pages = false` the wiki has no page setup (`WikiSink(pages=None)`): `finish`
commits and publishes the chat files only (no state read, no page, no derived file, no LLM).

`spine.toml` has checked a wiki's keys when it is loaded (`repo` required, only the wiki's
keys; `load_config` fills in the effective value of a switch it leaves out: `maintain_pages`
from `DEFAULT_MAINTAIN_PAGES = True` of `config.py` for every wiki, and for a wiki with a forge
the branch, mode and push attempts from `DEFAULT_BRANCH = "main"`, `DEFAULT_MODE =
"direct_write"` and `DEFAULT_PUSH_ATTEMPTS = 3` of `wiki/forge.py`). The CLI resolves a wiki
`[[sink]]` and,
before building it (`wiring._prepare_wiki`), checks that `repo` is the
top of a git work tree (never a folder inside another repo), reads the token and builds the
forge (`wiring._prepare_wiki_forge`, which `spine delete` runs alone), checks for another wiki
that the home wiki's repo is the top of a git work tree too (deleting never reads the home wiki,
so this check is not in `_prepare_wiki_forge`), checks that the chat template (the home wiki's
only) and, with `maintain_pages`, the page template and the page and split prompts are valid,
and builds the LLM client from `[enrich]` (`wiring.llm_client`, which checks its provider as
the enrichment does and calls `wiring.build_llm_client`) — a failing check skips
only that sink (rc 2). `_prepare_wiki` returns what it read and built as keyword arguments (the
forge, its token and the token's source for the `Publisher`; the chat template, the
enrichment lookup and, with `maintain_pages`, the frozen `wiki/pages.py` `PageSetup` for the
`WikiSink`: the page writer and splitter over the client, the page template, `page_rules`, the
token estimate, the forge's anchor rule and the progress line), which the builder takes beside
the resolved sink (`ResolvedSink`; `_prepare_wiki_forge` returns the forge's alone, so a wiki
built to delete or check reads no template or prompt and has no page setup).
`sync` and `run` sort the home wiki before every other sink. Every command that writes
into the wiki (`sync` and `run` before the runner, `spine wiki regen`/`relabel`, `spine delete`
before `delete_document`, `spine reject`) calls the sink's `pull()` hook first (`wiring.pull`,
every sink that has one: the wiki); a failing pull skips the wiki the same way, and stops
`delete` and `reject` before they change anything.
The working copies give the enrichment its topic vocabulary: when `spine enrich` starts,
`cli._enrich_setup` computes the vocabulary of every wiki sink with `wiki.state.load_vocabulary`
(each with its own thresholds) and merges them with `enrich.vocabulary.merge_vocabularies` (every
topic once, the aliases joined); a home wiki that cannot be read stops it, naming the sink,
another wiki only loses its vocabulary, with a warning and rc 2 (`enrich/` knows no wiki repo).

### Preconditions & the non-LLM mode

A sink type declares which parts of the enrichment it depends on, as optional class attributes
(read with `getattr`, default empty): `requires` — it cannot work without them — and `uses` — it
uses them when they exist. The parts are `ENRICHMENT_PARTS` (`enrich/schema.py`): `"areas"`,
`"topics"` and `"summary"`, all from the same LLM call per chat. `HindsightSink.uses =
{"areas"}` (it attaches them as Hindsight tags), `WikiSink.requires = {"summary", "topics"}`
(its chat files are made from them), `HindsightSummarySink.requires = {"summary"}` (it sends the
home wiki's chat files, made from the summary; it uses the areas like `HindsightSink`), the radar
declares nothing.

`wiring.preconditions_for` turns that into the list of `Precondition`s (`sink/preconditions.py`)
the runner checks per conversation:

- needed = the sink's `requires`, plus `"areas"` when the sink has a `tags` filter; used = its
  `uses`. Available are all of `ENRICHMENT_PARTS` when `[enrich]` is configured, none without it.
- Needed but not available → a config error for that sink: `sync` prints it, records it as the
  sink's `{"error": …}` in the run log, skips the sink with rc 2 and runs the others. Without
  `[enrich]` it reads `sink '<name>': needs areas from the enrichment but no [enrich] is
  configured (non-LLM mode)`; with `[enrich]`, a part the enrichment does not have (a typo in
  `requires`) reads `sink '<name>': needs <parts>, which the enrichment does not provide`.
- A `tags` filter needs the effective area list. `sync` reads it once (`enrich/areas.py` `area_list`); if
  it cannot be read or is invalid, every sink with a filter gets that as its error — printed,
  recorded, skipped, rc 2. A filter naming an area in no list (`stale_tags`) is only a
  warning (`  WARNING: sink '<name>': tags filter names area(s) in no area list: …`, recorded in
  the run's `warnings` and as the sink's `stale_tags`, rc 2): the sink runs and filters as written. The list matters only for
  a filter: a sink that just uses areas runs without it, and the list's own warnings (a wiki
  left out) are printed only when a sink synced has a filter. `run --enrich` prints them once,
  at its start, with the enrichment's checks (`_enrich_setup`); its sync phase does not repeat
  them (`_cmd_sync(area_warnings_shown=True)`). `approvals`, `approve` and `reject` print both
  kinds as a `WARNING` first, for a sink with a filter only (`_area_warnings`), and end with rc 2.
- Needed or used, and available → `EnrichmentCurrent(log, enrich_store)`: ready once the
  conversation's stored enrichment is *current* — made from its content as it is now (the
  `content_fingerprint` of its event ids) with the current `ENRICH_VERSION` (schema, message
  layout, branch choice, validation; a different model or prompt file does not matter), an
  enrichment without any area included. A sink that only *uses* a part waits too, so a new chat
  is not sent first without areas and right after with them.
- Otherwise → no preconditions; the sink receives every conversation at once.

Why wait instead of pushing: the cursor advances unconditionally and an enrichment appends no
events, so a conversation pushed before its enrichment is current is never revisited by an
incremental sync — a filtered sink would mis-route it for good. A deferred conversation waits on
the retry list (`sink_failures`, shared with failed upserts) and is re-checked every run; a run
that deferred conversations and pushed nothing warns once per thing they wait for
(the verdict's `waiting`; the warning's text is the precondition's `waiting`): to run
`spine enrich` (or `run --enrich`) for the enrichment, to sync the home wiki first for the home
wiki.
A chat that grows after delivery is touched by its new events, waits until it is re-enriched and
then goes out again, grown and with its new areas. A changed area list (or `language`, or model,
or a prompt file) re-enriches nothing by itself: it takes `spine enrich --all`, and the new
enrichment of an unchanged chat appends no events and touches nothing, so it reaches a sink only
with `spine sync --replay --sink NAME`; delivering a chat twice is harmless, since the sink
replaces on `document_id`.

**Non-LLM mode** = no `[enrich]`: nothing is enriched (`spine enrich` and `--enrich` say so,
rc 2), no sink waits, Hindsight and the radar get each conversation at once (without tags), and a
sink that needs a part of the enrichment — the wiki, any sink with a `tags` filter — is the
config error above.

### Manual approval

A `[[sink]]` with `approval = "manual"` (default `"auto"`) gets an `ApprovalGate`
(`approvals.py`, keyed by the `[[sink]]` name) as the last stage of `gate`: a chat reaches that
sink only when its approval for exactly this sink matches the chat's current content (the
`content_fingerprint` of its event ids). A chat that grows or forks after its approval reads
`changed` and waits for a new approval; the version delivered before stays in the bank. A
rejected chat is never delivered, also not from the retry list, and `replay` delivers only the
chats approved now. Because the approval is checked last, *unapproved* means exactly "would be
delivered once approved". `sync` prints `unapproved=<n>` and, when there are any,
`<n> conversation(s) await approval: spine approvals --sink <name>`; the run log counts
`n_unapproved`. A sink with `approval = "auto"` never looks at approvals.

An approval appends no events, so an incremental sync would never revisit the chat. Approving it
therefore also puts it on the sink's retry list (`SinkRunner.enqueue`, the `(provider, namespace)`
key the sync loop reads), and the next sync delivers it — the same list deferred conversations
wait on.

The CLI builds the sink and its `Gate` exactly as `sync` does (`wiring.gate_for`) and reads the
gate's verdicts:
`spine approvals --sink <name>` lists the *unapproved* chats whose status is `new` or `changed`
(`--all` adds the *deliver* and the rejected ones), and `--show` prints `render_items` — what
`upsert` would get; for a *deferred* chat its tags line reads `(waiting for the enrichment)`
(the chat of a sink with a `home`, another wiki or a summary sink, that waits for the home wiki:
`(waiting for the home wiki: <reason>)`; one that waits for its enrichment:
`(waiting for the enrichment: <id>: <its state>)`, read from the gate's `EnrichmentCurrent`).
The list and the preview live in `spine/approval_view.py`, which the local app reads as well,
with the gate the sink runner decides with (`wiring.gate_for`: no cursor, nothing on the network)
and read-only: no table, cursor or retry list entry is written, so it reads while a run writes,
and it refuses a sink where the CLI does.
The app's page of a chat also shows its summary to correct: the body and content fingerprint
of the home wiki's chat file of the chat as it is now (`spine_app/queries/chats.py`, read
without building a sink); `spine wiki edit --fingerprint` writes the correction.
`spine approve` refuses an *excluded* chat (it would never be delivered) and writes nothing unless
every id is valid; it approves a *deferred* one too, marks it with what it waits for
(the verdict's `waiting`: `(waits for its enrichment)` or `(waits for the home wiki)`) and
leaves it out of `next sync delivers <n> chat(s)`: the first sync after its enrichment is current
delivers it, unless its areas then miss the sink's `tags` filter. `spine reject` stores
`rejected` **before** it calls the sink's `delete` with the chat's branch ids, so a removal that
fails can never be followed by a delivery; it removes on every call, so a re-run retries without
any record of what the bank holds. `approve` and `reject` write a run record (see
[Run log](#run-log)); `approvals` does not.

### Branches & the fork-doc-id

The core module `spine/branches.py` holds `enumerate_branches` and `label_turn` (one turn as the
transcript shows it, for the sinks and the enrichment alike).
`enumerate_branches(events)` walks the tree and returns one `Branch` (root→leaf path) per leaf,
each with a **growth-stable** `fork_doc_id`:

- The **first-seen** child at each fork point (earliest by offset) keeps the base `document_id`
  — the *trunk*.
- Every other branch gets `f"{document_id}#{sha256(concat of its divergent lineage-ids)[:16]}"`.
- It's **stable across growth** (appending a leaf doesn't change a branch's divergence set) and
  **unique per branch**, and it is **never stored** — recomputed on the fly from `prev_id`
  structure (derived state has no place in the immutable log).

An **attachment leaf** — an event with meta `attachment` and no child — is folded instead of
becoming a branch of its own. The branches and their `fork_doc_id`s come from the tree without
the attachment leaves; then, in every branch, each turn is followed by the attachment leaves
under it, and the attachment leaves without a parent (`prev_id` None) open every branch, all in
offset order. So a chat reads prompt → attachment → answer, and adding or removing an attachment
leaf changes no `fork_doc_id`. A chat that holds only attachment leaves is one branch with the
base `document_id`. An attachment with a child, or whose parent is not among the chat's events,
stays an ordinary turn.

`render_branch` turns a branch into a provider-neutral `SinkDocument` (role-labeled transcript +
`document_id` + optional title/timestamp). The provider's `upsert` writes it. A sink that needs
another shape renders the branch itself: `RadarSink.render` returns the branch's user turns
without attachments (`id` = the Event's content hash, `content`, `ts`) for the news radar's
`/intake`. `HindsightSink.render` returns `render_branch`'s document; for a `[[sink]]` with
`with_author = true` it only replaces the `context` with `author_context(author, title)`
(`Conversation between <author> ("User") and an AI assistant: <title>`), the transcript stays
`User:`/`Assistant:`. A wiki with `with_author = true` sets the line `author: "<author>"` in
the front matter of every chat file it writes. `with_author` on another provider (the radar)
is a config error: only Hindsight and the wiki take the key.

A summary sink (`HindsightSummarySink`, a Hindsight `[[sink]]` with `content = "summary"`)
renders the whole chat instead (`render_chat`): one `SinkDocument` per chat, with `document_id`
`<chat id>#summary` (`SUMMARY_SUFFIX`; like a branch id, the part before the first `#` is the
chat), `content` the home wiki's chat file of the chat as it is now (`home_chat_file`) without its
front matter (`chat_file_body`: CRLF made LF, trimmed, one `\n` at the end), `timestamp` the
chat's newest turn and `tags` its areas. Its `context` is `summary_context(author, title)`:
`Summary of a conversation between <author> ("User") and an AI assistant: <title>` (with
`with_author`; else `between a user and an AI assistant`; without a title, nothing after
`assistant`), so the bank's extraction knows that it reads a summary and who "User" is. Like
another wiki, it waits for the home wiki's file of the chat as it is now: `wiring.gate_for`
gives every built sink with a `home` `HomeWikiCurrent` (`sink/preconditions.py`) as a delivery
precondition. Its `delete` is `HindsightSink.delete`, the same in both modes: the given branch
ids, then the summary document of each of their chats (each id once), so a bank switched between
`chat` and `summary` keeps nothing of a deleted or rejected chat. Before it deletes, it lists the
bank's pending and processing operations and refuses while one would write one of those
documents back; a bank Hindsight has not created yet has none. Only Hindsight's own 404 for that,
`{"detail": "Bank '<bank>' not found"}`, means "no bank yet" in both listings (documents and
operations); any other 404 (a wrong `base_url`: FastAPI's `{"detail": "Not Found"}`) is an
error. `delivered()` lists the bank's summary documents as `{chat id: content_hash}` (paged
`GET …/documents`; a bank Hindsight has not created yet holds nothing), and
`outdated(doc, content_hash)` tells whether the bank's copy differs from a rendered document:
the same SHA-256 means no, else `GET …/documents/<id>` compares its `original_text` with the
content, both normalised the same way. The runner calls both in its correction pass at the end of
every sync (step 5 of the sink path).

## Run log

Every `ingest`, `import`, `sync`, `run`, `enrich`, `delete`, `wiki`, `approve` and `reject`
invocation writes one row into the `runs` table of the SSOT file (`runlog.py`, `RunLog`;
mutable like the cursors, never in `events`): command, start, end, rc and a JSON `details`
object with one key per stage that ran. Each stage records its whole summary (`ingest`, the
`IngestSummary` of the TOTAL line, after a strict abort only of the `[[knowledge]]` entries
before the aborted one; `enrich`, the `EnrichSummary`; their `rejected`/`failed` as
`[path or document_id, reason]` pairs); under `sinks`, per `[[sink]]` name, a sink's entry is its
`SyncSummary`, with `finish` what its finish hook returned (e.g. the wiki's counts, else null) —
a sink that could not be resolved, or whose preconditions cannot be met, gets only
`{"error": <message>}`. The other stages: `delete` (`{"chats": [{"document_id", "purged",
"sinks": {<name>: <status>}, "pending": [<names>]}]}`, one entry per chat; `pending` are the
deleting sinks that failed or were not touched; a preview without `--yes` records
`{"document_ids", "preview": true}`), `wiki` (the `action` and the `sink`; `regen` and
`relabel` with the `finish` dict or the `finish_error`, `init` with its `result` (`cloned`,
`created` or `present`), `edit` with the `document_id` and its `result` (`written` or
`unchanged`)), `import` (`{"path", "events", "deleted"}`: the dump and its counts), `approve`
(`{"sink", "document_ids"}`), `reject` (`{"sink", "document_ids", "failed"}`, `failed` the chats
whose removal failed). `import` starts its row only once its dump is read and checked, so a bad
dump (or a bad `--enrich`) creates no database and leaves no row. A command that
stops early (bad flags or sink config, strict abort, an `--error-log` that cannot be written,
unknown chat, no `[enrich]`) records the message the CLI printed as a top-level `error`; one
that goes on after a warning (another wiki than the home wiki whose vocabulary cannot be read)
records the warnings it printed as a top-level `warnings` list and ends with rc 2; one that
cannot use its database (not SQLite, a folder, read-only, locked: a plain `DatabaseError` or
`OperationalError`) records rc 2 and the line the CLI prints,
`cannot use the database <db>: <why>`, as its `error`, as long as the run log can still be
written (one that cannot be opened gets no row); one that raises anything else, a database bug
such as a broken constraint or a closed connection too, records `"<ExceptionType>: <message>"`
and rc 1. `cli.main` writes the row around the command, so `run` (which syncs internally) is
one entry; a row without an end is a run still going on or one that was killed. A config error
is not recorded (the DB path may come from the config). `spine stats` prints the last run of any
command, a
delete preview (rc 2 by design) marked `(preview)`; `export` does not dump the run log (it is
operational state, like the cursors). `backup` and `restore` are not among those commands: each
writes its own row once it is done, `backup` into the database after the copy is made (so the
copy holds no unfinished run), `restore` into the new database (`{"restore": {"from", "chats",
"events", "deleted_again"}}`).

## Message codes

The core speaks English, in the terminal and in its errors, and stays so: scripts and tests read
its output, which never depends on a language. Some of its messages the app shows as its own,
in English or German, and must recognise without reading English text; those are **coded**
(`messages.py`):

- `CODES` maps a short, stable, dotted code (`wiki.edit.changed`, `config.unknown_forge`,
  `restore.not_sqlite`) to its English text with named placeholders (`{path}`; `{name!r}` only
  where the core's text shows a value as its repr, so the text stays byte for byte as it was). A
  `Message(code, params)` is a code with its parameters, each a str; `.text` is the English text.
- A coded message is printed or raised as that text, as before: `emit(message)` prints it, and a
  `CodedError(code, **params)` raises it, its `str()` the text and `.message` the code with the
  parameters (`ConfigError`, `RestoreRefused`, `V1Database`, `UnknownDocument` are such errors).
  The terminal sees no change.
- With `SPINE_MESSAGES=json` in the environment (the app sets it for every child process) the
  core prints one more line right before the line of each coded message: `MESSAGE_LINE`
  (`spine-message: `) and `{"code": …, "params": {…}}` as compact JSON, nothing else. `parse_line`
  reads it back. It is a line of its own like the `THINKING_LINE` of `spine check --enrich`
  (`enrich/thinking.py`), which stays as it is; any other value of the variable, or none, prints
  nothing more.
- A message often reaches its line inside a longer one (`sink 'x': <the message>`, `config
  error: <…>`, a failed chat's `[i/n] … -> FAILED: <…>`). The text that carries it is then a
  `CodedText`, a str that holds its messages: `coded(text, *sources)` makes one of the messages
  its sources hold (a `Message`, a `CodedText`, a `CodedError` with the exceptions it was raised
  `from`), and `say(line)` prints the JSON line of each before the line itself. `str()`, an
  f-string or a method of str gives a plain str, and the code is lost silently (the text is the
  same). So **every path from a code to the line that prints it has one end-to-end CLI test with
  `SPINE_MESSAGES=json`** that finds the JSON line right before that line
  (`tests/cli_helpers.py` `assert_said`).
- A reason within a message (`os_reason`, a TOML error, why an area list or an inner config
  error is refused) is a parameter and stays English in either language: the app translates the
  sentence around it.

Coded are the messages the app read by their English text before (its run panel's hints:
`wiki.no_working_copy`, `sink.home.no_working_copy`, `areas.sink.no_copy`, `enrich.answer_cut`,
`check.thinking.*`; the last line of the previews of `spine delete` and `spine restore`,
`delete.ask` and `restore.ask`; the area lists' warnings and errors, `areas.*`), the refusals the
app shows above a form (`wiki.edit.*`, `delete.*`, `restore.*`, `backup.*`, `database.*`,
`chat.*`, `chat_file.*`, `sink.home.*`) and every `ConfigError` (`config.*`). Everything else
stays plain English until the app needs it; the run's section and counter lines (`--- enrich
---`, `[i/n] …`) are read by their shape, and `spine check`'s results show only as raw lines.

The app (`spine_app/actions.py`) takes the JSON lines out of a child's output into the job's
`messages` (or, for a command it waits for, `run_spine`'s), never into the shown output or the
log file. It looks a run panel's hint up by code (`RUN_HINTS` in `spine_app/web/run_panel.py`),
knows a preview by its ask (`DELETE_ASK in messages`), and shows a message as the catalog text
`core.<code>` in the page's language (`core_text` in `spine_app/web/language.py`, which also
leaves out the place the core names first, `sink 'x': `, `config error: `, `restore failed: `,
…, as the page says that itself; any other text shows as it is). A code cannot ship without its
texts: the catalog tests (`tests/test_app_i18n.py`) want `core.<code>` for every code in both
catalogs, with no placeholder the code's text lacks. How to add one:
[Adding a coded message](extending.md#adding-a-coded-message).

## Invariants & gotchas (read before changing things)

- **No symbolic link in a wiki working copy is followed.** Team wikis are shared: a colleague
  can commit `_meta/topics.toml -> ../../secrets/token`. Every read of a file a person may edit
  in a working copy (`_meta/areas.txt`, `topics.toml`, `mapping.toml`, chat files, pages,
  `_meta/pages/*.json`) goes through `wiki/repo.py` `refuse_linked` (or `read_wiki_file`), and so
  does every write (`write_file` takes the working copy) and every removal of a file spine finds
  there. A file that is a link, lies in a linked folder or resolves outside the working copy
  raises `LinkedFileError`, an `OSError` whose message is fixed (`LINKED_FILE`), unread: its
  content reaches no message, no LLM prompt, no pushed file, and nothing is written or removed in
  a link's target. A new reader of a wiki file must use it too.

- **`prev_id` is in the content hash** — see above. Load-bearing for fork preservation.
- **Brains must replace on `document_id`.** Each re-sync re-emits a conversation under a stable
  `fork_doc_id` and relies on the brain *replacing* that document (not appending). Verified live
  for Hindsight (2026-06): a document retained again under the same `document_id` is updated in
  place (still one document, `created_at` < `updated_at`), and its `original_text` and `recall`
  show only the new text, with no append and no duplicate. A provider without replace semantics
  needs a different strategy (delete-then-write, or full rebuild). The radar gets the same
  guarantee per turn: it skips an `id` it already stores, so a grown conversation's turns and
  the turns branches share are stored once.
- **Prefix duplication is intentional.** Each branch document includes the full shared prefix,
  so prefix facts are extracted once *per sibling branch*. Accepted tradeoff (forks are rare);
  not a bug.
- **`sync` is single-process / race-free only as a single process.** `head` is captured before
  reading and the cursor advances to it; concurrent ingest during a sync is recovered on the
  next sync, but concurrent *syncs* are unsupported without revisiting the cursor advance.
- **A failed upsert is isolated, not fatal.** The cursor advances every run; failures go on a
  small per-`(provider, namespace)` retry list (`sink_failures`) and are re-attempted in full
  each run until they succeed (then dropped). A persistently-failing conversation retries only
  *itself* — it can't hold back the cursor and force healthy conversations to be re-sent. Caveat:
  with `async_=true` a 200 means *accepted for background extraction*, not *extracted* — so this
  isolates submission failures, not background-extraction failures.
- **`offset` is `INTEGER PRIMARY KEY AUTOINCREMENT`** — strictly monotonic, never reused, so a
  sink cursor's high-water-mark can never be undercut by a re-appended event (a freed offset below
  the cursor would otherwise be silently skipped).
- **The log is append-only at the DB level**: a trigger rejects every UPDATE, and DELETE passes
  only for a chat that is on the delete list (`deleted_documents`, next to `events`) first.
  Deletion is per whole chat — `prev_id` chains never cross a chat, so no other chain breaks — and
  a listed chat is never appended again, even when a later export brings it back grown (ingest
  counts those events as `n_deleted`). `spine delete <id…>` (`delete.py`) checks every chat id
  first, pulls each wiki once, then deletes chat by chat in a fixed order — list the chat with
  the ids of all its branch documents, delete those in every sink with a `delete` hook, and only
  once every configured sink that can delete has deleted it in this run, purge the events and
  drop the chat's enrichment and its approvals. After a failed sink, or a `--sink` run that left
  a deleting sink out, the chat stays on the delete list **with its events** (ingest, sync, the
  enrichment and the approvals skip it all the same) and the run ends with rc 2 and
  `re-run to finish: <ids>`; running it again deletes from every sink once more (a document a
  sink no longer has counts as done; the stored branch ids are reused) and then purges. An
  instance without a `[[sink]]` deletes only with `--ssot-only`, which a `[[sink]]` refuses.
  A single turn is never edited or deleted (that would break the chains). To correct a chat that
  was ingested wrongly (say, before a normalizer fix): `spine export` the SSOT; drop every line of
  that chat from the dump (its `document_id`, e.g.
  `grep -v '"document_id": "<id>"' dump.jsonl > fixed.jsonl`) — import checks each line on its own,
  and no chain crosses a chat; `spine import` the result into a fresh database, which brings the
  delete list and every other chat along; then ingest that chat's source files again with the fixed
  normalizer — with `[archive]` on, they are in the raw-file archive even after the upload was
  removed or Claude Code deleted the session (how to unpack one and read it in again:
  [Keeping the raw files](sources.md#keeping-the-raw-files)). What does not come along: the
  enrichments of all chats (run `spine enrich`, which sends every chat to the LLM again), the
  approvals and the sync cursors, so every sink gets everything anew — a sink that waits for the
  enrichment once each chat is enriched again, and an `approval = "manual"` sink only what is
  approved again; documents a sink got from the wrong version stay there until replaced or
  deleted. Rebuilding from the source exports instead would lose the delete list and every Claude
  Code session whose log is gone.
- **The backup is `spine backup`, not `spine export`.** `export`/`import` are for repair and
  moving (above, and a V1 SSOT); a dump has no approvals, enrichments, sink cursors or run log.
  It starts with one `{"kind": "deleted", "document_id", "branch_ids", "deleted_at"}` record per
  chat on the delete list, then the events by offset (event lines have no `kind`, so a V1 dump
  of events only imports unchanged). `import` checks the whole dump before it writes anything:
  it recomputes every event id and rejects the dump when one differs (an edited event), naming
  the line.
  `spine backup <file>` (`backup.py`) copies the whole SSOT file, every table, with SQLite's
  backup API (a consistent copy while another process reads or writes), into a temp file that
  replaces `<file>` once it is complete, in rollback-journal mode so it is one file without a
  `-wal`. `spine restore <file>` shows a preview (rc 2); with `--yes` it replaces the SSOT. It
  refuses (nothing touched) a file that is no SQLite database (a JSONL dump), fails
  `PRAGMA integrity_check`, has no `events` table, is a V1 SSOT or is the database itself. The
  backup is copied with the backup API into `<db>.restore-tmp` (in steps of 1024 pages, unlike
  `spine backup`, whose live database would restart a copy in steps whenever it is written);
  there the **delete list is caught up**: every chat on the current delete list is listed with
  its current `branch_ids` and
  `deleted_at`, and if the current database has none of its events left, its events, enrichment
  and approvals are removed from the copy, as `spine delete` does but without the sinks (they
  have deleted it already). A deletion still incomplete (events left, a sink not done) stays
  incomplete. So a restore never brings back a chat deleted since the backup — unless the current
  database is missing or unreadable (no SQLite database, malformed): then the delete list is not
  known, the preview says so, and those chats must be deleted again by hand. A current database
  that is in use or cannot be opened (locked, busy) is not unreadable: the restore is refused
  (try again). The current database (checkpointed if readable) is then moved to
  `<db>.before-restore` (an earlier one is replaced), its `-wal`, `-shm` and `-journal`
  with it, so none of them is applied to the restored file, and the copy becomes `<db>`; a
  failure in the middle moves the old database back (if even that fails, the error names both
  files and the copy is kept). With `--yes`, SIGTERM (the app's **Cancel** on POSIX; Windows
  terminates at once) raises `KeyboardInterrupt` while the database is replaced, so that cleanup
  and rollback run (`restore cancelled`, rc 130); during the copy it is handled after the step it
  arrives in, well within the app's 10 s before SIGKILL. One that arrives once the copy has become
  `<db>` comes too late, and so does any later one (ignored for the rest of the command): the
  restore is done and ends as a success. What a restore that was killed all the same (SIGKILL, a
  power cut) left beside the database, its copy `<db>.restore-tmp` and the copy's temp files,
  holds chats deleted since; the next restore and each start of the app remove it
  (`remove_restore_leftovers`). A copy so removed while a restore still runs fails that restore
  (`restore.copy_removed`) rather than letting it swap in the empty database its catch-up would
  create; a database
  removed from outside before it is moved aside fails it too, and an earlier
  `<db>.before-restore` is never moved in for it. The run is recorded in the new
  database afterwards (`record_restore`); a record that cannot be written is a line after the
  success line, rc 0, since a retry would move the restored database onto the only copy of the
  old one (`spine backup` does the same: the copy is made). Afterwards what was ingested since the
  backup is missing until the next run ingests its source files again (where they still exist; the
  preview names these chats, which may stay in the sinks undeletable if they never come back, the
  deletions still incomplete, best finished first, and the sinks the backup knows but the config
  does not, a sign of another instance's backup); approvals since then are asked again; the
  sinks are ahead of the restored cursors, so the next sync delivers the difference again
  (replaced by `document_id`). A command running at the same time in another terminal is not
  prevented (single user).
- **`SyncSummary.n_conversations`** = conversations *processed* this run (new + retried
  failures); **`n_items`** = branch documents upserted (they differ when a conversation has
  forks, and a retried-only run has `n_new_events == 0` but `n_conversations > 0`).
