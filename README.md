# Knowledge Pipeline

A **local-first, event-sourced knowledge pipeline**. It captures conversations into an
append-only **system of record (SSOT)** and projects them into pluggable memory "brains"
(currently [Hindsight](https://github.com/vectorize-io/hindsight); Honcho planned) that an
agent recalls from — **read-only**. Only the pipeline ever writes to a brain, so every brain
is a *rebuildable projection* of the log. A second kind of sink feeds the user's own chat turns
to the news radar (`~/PycharmProjects/radar`, `POST /intake`), which proposes new questions
from them.

> **Status:** Phase 0 (Hindsight spike), Phase 1 (Spine), and Phase 2 (lineage model +
> HindsightSink) are complete and verified. Live project status & next steps:
> [`docs/STATE.md`](docs/STATE.md).

## Why

Two goals drive the design (see [`docs/specs/2026-06-03-knowledge-pipeline-design.md`](docs/specs/2026-06-03-knowledge-pipeline-design.md)):

- **Cross-tool memory** — recall knowledge discussed *anywhere*, in any tool.
- **Experimentation platform** — compare memory systems ("brains") without lock-in. Because
  the SSOT is the truth and brains are projections, you can rebuild or A/B brains by *replaying*
  the log — nothing is lost.

## Architecture at a glance

```
  source files            ┌─────────────── the Spine (this repo) ───────────────┐
 (Perplexity .md, …)      │                                                       │
        │                 │   Normalizer      Ingest engine     append-only SSOT  │
        └──────────────────▶  (per-format)  ─▶ (validate +    ─▶  SQLite, events  │
                          │   detect/parse     thread prev_id)    (immutable)      │
                          │                                          │            │
                          │                              EventLog.read(offset)     │
                          │                                          │            │
                          │   Sink engine (generic)  ◀───────────────┘            │
                          │   cursor → branches → render → Sink.upsert            │
                          └───────────────────┬───────────────────────────────────┘
                                              │ (one document per conversation branch)
                                              ▼
                              memory brain (Hindsight | Honcho…)
                                              │ read-only recall
                                              ▼
                                     agent (e.g. Hermes)
```

The **ingest and sync paths are deterministic and LLM-free** — the LLM work (fact extraction,
recall) lives inside the brains. The Spine normalizes, stores, and moves data; its one LLM step is
the optional [enrichment](#enrichment-optional), a separate run whose areas route chats into banks.

## Components

| Module | Responsibility |
|---|---|
| `spine/schema.py` | Canonical `Event`/`RawEvent`; content-hash identity (a `prev_id` **hash-chain**); `document_id` anchor; NFC normalization; `finalize`, `validate_event`. |
| `spine/log.py` | `EventLog` — append-only SQLite SSOT. `append` (idempotent; skips chats on the delete list), `read(from_offset)`, `events_for_document`, `document_overview` (one line per chat for `spine docs`), `stats`; delete list `mark_deleted` / `deleted_documents` / `purge_document`. WAL + immutability triggers (DELETE only for listed chats). |
| `spine/runlog.py` | `RunLog` — one row per `ingest` / `sync` / `run` / `enrich` / `delete` invocation in the SSOT file (`runs`: start, end, rc, per-stage and per-sink counts as JSON), so status is readable without the CLI output; `spine stats` prints the last run. |
| `spine/delete.py` | `delete_document` — removes one whole chat: delete list → every sink with a `delete` hook → purge events → drop its enrichment → drop its approvals; returns a `DeleteReport` with one status per sink. Re-running resumes a failed deletion. |
| `spine/approvals.py` | Per-sink chat approvals for sinks with `approval = "manual"`: `ApprovalStore` (mutable `approvals` table in the SSOT file, never in `events`, not exported) and `ApprovalGate` (a chat's status for one sink: `new`, `approved`, `rejected`, or `changed` once its content differs from the one decided on). |
| `spine/normalizer/` | `base.py` = `Normalizer` Protocol; `perplexity.py` / `chatgpt.py` / `claude_code.py` / `claude_chat.py` / `hermes.py` = the per-source impls; `__init__.py` = `NORMALIZERS` registry. |
| `spine/ingest.py` | Generic ingest engine: drives a normalizer, threads `prev_id` per file, per-file atomicity, idempotent append. |
| `spine/export.py` | JSONL export + import (round-trip restore — the only way to correct events under append-only). A dump starts with one `{"kind": "deleted", "document_id", "branch_ids", "deleted_at"}` record per chat on the delete list, then the events by offset; event lines have no `kind` key, so a V1 dump (events only) imports unchanged. Import recomputes and checks every event id and skips events of listed chats. |
| `spine/sink/` | Project the SSOT into a brain. `base.py` = `Sink` Protocol + `SinkDocument` + `FakeSink`; `runner.py` = generic `SinkRunner` engine (`gate`: deleted → deferred → excluded → unapproved → deliver); `cursor.py`/`branches.py` = generic helpers; `render.py` = `render_branch` + `author_context` (the `context` of a `with_author` sink); `preconditions.py` = `Precondition` Protocol + `EnrichmentCurrent` (what a conversation needs before a sink may receive it: a current enrichment, whose areas a delivery carries as its tags); providers: `hindsight.py` (Hindsight bank, one transcript per branch; with an `author` it names them in the `context`) and `radar.py` (news radar `/intake`, the user's own turns of each branch, no attachments); `__init__.py` = `SINK_BUILDERS` registry + `AUTHOR_PROVIDERS` (the providers that take `with_author`). |
| `spine/enrich/` | Optional LLM enrichment, one call per chat. `areas.py` = the area list (`load_areas`); `schema.py` = `ENRICH_VERSION`, `ENRICHMENT_PARTS`, the hand-written `validate_result` and the structured-output `response_format`; `llm.py` = `ChatClient` Protocol + `OpenAIChatClient` + `FakeChatClient` + `LLM_PROVIDERS` registry; `enricher.py` = `Enricher` (the branch with the newest turn, the prompt files via `load_prompt`, one repair round, split and merge of long chats); `prompts/` = the shipped default prompts; `store.py` = `EnrichStore` (the mutable `enrichments` table, never in `events`, not exported) + `is_current`; `runner.py` = `EnrichRunner` (missing or stale chats only, newest first). |
| `spine/cli.py` | `ingest` / `export` / `import` / `stats` / `sync` / `run` / `enrich` / `docs` / `delete` / `approvals` / `approve` / `reject` (and `--enrich` on `run`/`ingest`/`import`). |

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
  `urllib`, …). `pytest` is the only dev dependency.

## Quickstart

```bash
# (run from the repo root — the `spine/` package sits there, so `python -m spine` just works)
# (after `pip install`, `spine …` is equivalent to `python -m spine …`; `python -m spine` still works)
# The SSOT defaults to knowledge/spine.db (gitignored); pass --db to override.
python -m spine ingest knowledge/perplexity --source perplexity   # file or dir
python -m spine stats                                  # event counts + the last run
python -m spine export dump.jsonl                      # faithful raw dump (delete list + all branches)
python -m spine import dump.jsonl --db knowledge/fresh.db   # round-trip restore into a new DB

# project the SSOT into a memory brain (replace-upserts one doc per conversation branch):
python -m spine sync --provider hindsight --bank knowledge \
    --base-url http://HOST:PORT --api-key "$TOKEN"            # incremental (from cursor)
python -m spine sync --provider hindsight --bank knowledge \
    --base-url http://HOST:PORT --api-key "$TOKEN" --replay   # rebuild from offset 0

# Or: configure once in spine.toml (copy spine.toml.example), then:
python -m spine ingest          # ingest every [[knowledge]] entry
python -m spine sync            # project into every configured [[sink]] (--sink NAME for one)
python -m spine run             # both: ingest-all, then sync
python -m spine run --enrich    # ingest-all, enrich, then sync (needs [enrich], see below)
```

`spine.toml` is auto-read from the cwd (override with `--config PATH`); explicit flags win over it.
A key the parser does not know is a config error (rc 2) that names the valid keys — a typo like
`aproval`, or a key that TOML puts into the following table because it was written below that
table's header, never silently falls back to a default.

### Enrichment (optional)

One LLM call per chat — the whole chat, on the branch with the newest turn, one model — yields
its title, `areas`, `topics`, a `summary` (prose, 150–400 words, chronological), the decisions,
state changes, rejected options, open questions and hard facts. JSON keys and slugs stay English;
all prose is in `[enrich] language`. The result is stored per chat in the `enrichments` table of
the SSOT file, never in `events`.

1. **The area list.** Copy `areas.txt.example` to `areas.txt`: one area per line, a lowercase
   slug (`a-z`, `0-9`, `-`), optionally with a steering hint after a colon
   (`homelab: servers, network, self-hosting`); blank lines and `#` lines are skipped. The areas
   are the fixed top level, around 8–12 broad domains. A chat may get several areas or none, and
   each topic is a path `area/topic[/subtopic]` below one of them.
2. **`[enrich]` in `spine.toml`** (see `spine.toml.example`): `base_url`, `model` and `areas` are
   required; `provider` (default `openai`: any OpenAI-compatible `/chat/completions`, such as a
   LiteLLM proxy, vLLM or Ollama), `api_key`, `language` (default `German`), `max_input_tokens`,
   `chars_per_token` (default `3.0`), `max_output_tokens`, `timeout`, `extra_body`, `prompt` and
   `merge_prompt` are optional. There are no CLI flags for it.
3. **The prompts (optional).** The system prompts are files: `prompt` for each chat (or each part
   of a split chat), `merge_prompt` for merging the parts. Without the keys the shipped defaults
   `spine/enrich/prompts/enrich.md` and `merge.md` are used. To adapt one — another LLM, or other
   emphases in the summary such as which customer was affected — copy the default next to
   `spine.toml` (say as `enrich-prompt.md`), edit it and set `prompt = "enrich-prompt.md"` (or
   `merge_prompt`; relative to the config file's directory), then run `spine enrich --all` and
   `spine sync --replay --sink NAME`.
   Placeholders: `$areas` (required: the model must see the area list) and `$language`
   (optional), `$$` for a literal `$`; braces need no escaping, so JSON examples can stand as
   they are. Any other placeholder, or a `$` that starts none, is an error (rc 2 before the first
   LLM call). The result fields stay fixed; steer through the prompt what goes into them.
4. **Run it:**

```bash
python -m spine enrich                        # every chat whose enrichment is missing or stale, newest first
python -m spine enrich --limit 40             # at most 40 chats to the LLM; the rest waits for the next run
python -m spine enrich --since 2026-07-10     # only chats whose last turn is on or after that day
python -m spine enrich perplexity:3f2a… claude-code:9b1c…   # only these chats
python -m spine enrich --all                  # re-enrich every chat, current or not (narrow it with ids or --since)
python -m spine run --enrich                  # ingest -> enrich -> sync (also: ingest --enrich, import --enrich)
```

An enrichment is **current** when it was made from the chat as it is now (its content
fingerprint) with the current code version (`ENRICH_VERSION`: schema, message layout, branch
choice, validation). `spine enrich` skips a current chat without an LLM call, so re-running it is
cheap; a chat that grows becomes stale and is enriched again. A **different model does not make
an enrichment stale**, and neither does a change to `language`, to the area list or to a prompt
file: after changing any of them, run `spine enrich --all` (narrowed with `--since` or ids, if
you like), then `spine sync --replay --sink NAME` to bring the new areas to each sink — a new
enrichment of an unchanged chat appends no events, so an incremental sync does not pick it up.
If a chat fails during `spine enrich --all`, it keeps its previous result, and that still counts
as current: enrich the ids from the `FAILED` lines again with `--all`.

Each chat sent to the LLM prints `[i/n] <document_id> -> enriched parts=… repairs=… in=… out=… s=…`
(after repair rounds followed by `; repaired: ` and every error that triggered one, joined by
` | `) or `-> FAILED: <reason>` (a current chat prints nothing), then the totals
`total=… enriched=… skipped=… failed=… left=… split=… repaired=… input_tokens=… output_tokens=… seconds=…`
(`left`: stale chats past `--limit`). A call whose connection dropped (e.g. `Connection reset by
peer`) is sent once more right away; an HTTP error or a timeout is not retried. An answer that
does not match the schema gets one repair round with the error; a chat that still fails — or
whose answer was cut off at `max_output_tokens` — is listed as `FAILED <document_id>: <reason>`,
nothing is stored for it, the others go on, the next run retries it, and the command ends with
rc 2. A chat above
`max_input_tokens` (estimated as characters / `chars_per_token`) is split at turn boundaries, one
call per part plus one call that merges the parts. `run --enrich` still syncs when single chats
failed (they wait there) and then ends with rc 2. `spine enrich` checks `[enrich]`, the provider,
the area list, both prompt files, `--since`, `--limit` and every id before the first LLM call;
`--enrich` checks the first four before anything is read in. A problem is a message and rc 2,
and nothing is enriched (or read in). `enrich` writes a run record like `ingest` and `sync`: the
counts, the tokens and the failed chats. `import --enrich` enriches as well, but `import` is not
a recorded command and writes no run record.

With `[enrich]` configured, a sink that uses or needs the enrichment waits until a chat's
enrichment is current: a Hindsight sink always does (the chat's areas become its Hindsight tags),
and so does any sink with a `tags` filter (see the next section). **Non-LLM mode**: without
`[enrich]` nothing is enriched (`spine enrich` and `--enrich` stop with `no [enrich] in
spine.toml (non-LLM mode)`, rc 2), nothing waits, Hindsight and the radar get each conversation
at once without tags, and a sink with a `tags` filter is a config error.

The enrichments are derived state, rebuilt by re-enriching, and **not part of `spine export`**:
after an `import` into a fresh database, run `spine enrich` (or `import --enrich`) again.

### Area routing into separate banks

With `[enrich]` configured (see [Enrichment](#enrichment-optional)), a delivery carries the
chat's areas (from the area list, e.g. `ai`, `homelab`, `medai`) as its tags — Hindsight stores
them as document tags — and a sink waits until the chat's enrichment is *current* whenever it
uses or needs the enrichment: a Hindsight sink always does (it uses the areas), so a new chat is
not sent first without areas and again right after with them. A waiting chat stays on the sink's
retry list and is checked again on every sync. Without `[enrich]` (the **non-LLM mode**) nothing
waits: Hindsight and the radar receive each conversation at once, without tags — also where an
enrichment is still stored.

The areas also let one SSOT feed several banks. Declare several `[[sink]]` tables — each with its
own `bank` and `tags` filter — and a single `sync`/`run` **fans out** to all of them, projecting
each conversation into the sink(s) it matches:

    [[sink]]
    name = "med"
    provider = "hindsight"
    base_url = "http://HOST:PORT"
    bank = "med"
    tags = ["medai"]          # only conversations in the medai area

    [[sink]]
    name = "all"
    provider = "hindsight"
    base_url = "http://HOST:PORT"
    bank = "all"              # no filter -> full catch-all (incl. medai)

A `tags` filter names areas of the `[enrich]` area list (the keys stay `tags` and
`include_untagged`, because the areas arrive as Hindsight tags); `include_untagged = true` also
takes the chats whose enrichment has no area. A sink with a filter **defers** a conversation until
its enrichment is current, because the sync cursor advances unconditionally and an enrichment
appends no events — routing by stale or missing areas would mis-route a conversation for good. A
filter therefore needs `[enrich]`: without it, `sync` prints `sink '<name>': needs areas from the
enrichment but no [enrich] is configured (non-LLM mode)`, skips that sink (rc 2) and still runs the
others. The same holds for a filter that names an area the list does not have (`sink '<name>':
tags filter names unknown area(s): Medical; areas: ai, homelab, …`) and for an area list that
cannot be read or is invalid: only the sinks with a filter report it; the others still run, and a
Hindsight sink among them still waits for the enrichment. Each sink keeps its own cursor, keyed by
`(provider, bank)` — so give every sink a distinct bank (two sinks sharing a bank share a cursor,
and `sync` warns; when one of them has `approval = "manual"` it is a config error). `sync`/`run`
hit every sink by default; `--sink NAME` targets one. With more than one sink defined, the
override flags (`--bank`, `--tags`, …) require `--sink NAME`, since they patch a single sink.

If nothing is enriched yet, sync defers everything and warns ``<n> conversation(s) wait for a
current enrichment and none were pushed — run `spine enrich` (or `run --enrich`).`` (it is not
treated as a failure). A chat that grows after it was delivered waits again until it is
re-enriched; then the grown chat goes out with its new areas. A changed area list (or `language`,
or model, or a prompt file) re-enriches nothing by itself: run `spine enrich --all`, then
`spine sync --replay --sink NAME` — a new enrichment of an *unchanged* chat appends no events, so
an incremental sync does not pick it up. Delivering a chat twice is harmless (the sink replaces it on its `document_id`).
Adding a filtered sink never retracts already-pushed conversations (the sink is cleanup-only);
point it at a fresh bank — or `sync --replay` to rebuild — for clean routing.

### Deleting a chat

A rare special case, not an everyday tool: `spine delete` removes one **whole** chat — every
branch of it — from the SSOT and from every configured `[[sink]]` that can delete. Find the
chat's `document_id` with `spine docs` first:

```bash
python -m spine docs --match "export"          # document_id  source  last_ts  n_events  title
python -m spine delete perplexity:3f2a…        # preview: title, events, branches, sinks (rc 2)
python -m spine delete perplexity:3f2a… --yes  # delete; prints one status per sink
```

`spine docs` lists every chat, newest activity first; `--match TEXT` searches the title and the
`document_id` (any case), `--source NAME` keeps one source. `spine delete` reads its sinks from
the `[[sink]]` tables in `spine.toml` only (it takes no sink flags and refuses to run without a
`[[sink]]`); `--sink NAME` limits it to one of them, and afterwards names the other sinks that
could delete but were not touched (`not touched: … — re-run without --sink to delete there too`).

With `--yes`, in this order:

1. The chat goes on the **delete list**, together with the ids of all its branch documents.
   From then on ingest skips it, even when a later export brings it back grown, and sync never
   delivers it again.
2. Every sink with a `delete` hook removes those branch documents (Hindsight does; status
   `deleted`). A sink without one, like the radar, is reported as `unsupported`.
3. The chat's events are removed from the SSOT, then its enrichment and its approvals for every
   sink.

If a sink fails (`failed: <reason>`, rc 2), simply run the same command again: the chat is
already on the delete list, so the stored branch ids are reused even though the events are gone,
and documents a sink no longer has count as done.

What deletion does **not** reach (accepted limits):

- Hindsight's Knowledge Pages and Mental Models keep the information until they are next
  refreshed.
- git history and backups (older `spine export` dumps, copies of `spine.db`) keep what they
  already hold.
- The raw source exports (`knowledge/<source>/…`, `~/.claude/projects`) still contain the chat;
  only the delete list keeps it out of the SSOT.

### Sharing chats with a team bank

A `[[sink]]` with `approval = "manual"` receives only the chats you approved for exactly this
sink — for a Hindsight bank you share with others. Every other sink keeps `approval = "auto"`
(the default) and receives everything as before.

```toml
author = "Ada Example"        # top level: your name, as the author of this instance's chats

[[sink]]
name        = "team"
provider    = "hindsight"
base_url    = "http://HOST:PORT"
bank        = "team"
approval    = "manual"        # only approved chats reach this bank
with_author = true            # context: Conversation between Ada Example ("User") and an AI assistant: <title>
```

`with_author = true` needs the top-level `author` and works with `provider = "hindsight"` only
(anywhere else it is an error, rc 2); it replaces only the document's `context`, the transcript
stays `User:`/`Assistant:`. Sinks without `with_author` ignore `author`.

The workflow:

```bash
python -m spine sync                                    # team: unapproved=2, "… await approval: spine approvals --sink team"
python -m spine approvals --sink team                   # document_id  source  last_ts  n_events  status  title
python -m spine approvals --sink team --show perplexity:3f2a…   # exactly what the bank would get
python -m spine approve perplexity:3f2a… --sink team    # approve one or more chats
python -m spine sync                                    # delivers them
```

- `approvals` lists the chats waiting for a decision (status `new`, or `changed`), newest first,
  and ends with `<n> open for team`. `--match TEXT` and `--source NAME` filter as in `spine docs`;
  `--all` adds the decided chats (`approved`, `rejected`). A chat a `tags` filter routes
  elsewhere, or one still waiting for its enrichment, is not listed.
- `--show DOCUMENT_ID` prints what the sink would get, one block per branch: the document id,
  `context` (with the author), `timestamp`, `tags` (the chat's areas; `(none)` without any,
  `(waiting for the enrichment)` while its enrichment is not current) and the transcript.
- `approve` approves the chat **as it is at that moment**, so `--show` right before is the check
  of what you share. It sends nothing itself: it puts the chat on the sink's retry list, and the
  next `sync` delivers it. A chat whose enrichment is not current yet gets `(waits for its
  enrichment)` on its line: the first sync after it is current delivers it — unless its areas
  then miss the sink's `tags` filter — and the closing `next sync delivers <n> chat(s)` counts
  only the others. If one id is unknown, deleted, or excluded by the sink's
  `tags` filter (it would never be delivered), nothing is approved (rc 2).
- A chat that grows or forks after its approval (a continued Claude Code session, say) is asked
  again: it reads `changed`, its new turns do not reach the bank, and the version delivered
  before stays there until you approve the chat again (which replaces it) or reject it.
- `spine reject DOCUMENT_ID… --sink team` withdraws a chat: it is marked `rejected` first, then
  its branch documents are removed from **this sink only** (`rejected <id>: removed from team`);
  the SSOT and the other sinks keep it. The removal runs on every reject, also for a chat that was
  never delivered (documents the bank does not have count as done). If it fails — Hindsight
  refuses while it is still extracting an async upload of the chat — reject prints
  `removal failed: <reason>` and rc 2; the chat stays rejected, so no sync delivers it, and
  running the same `reject` again retries the removal. A sink that cannot delete reports
  `cannot delete; a delivered copy stays`. A rejected chat that changes later is asked about
  again (`changed`). The team bank's Knowledge Pages and Mental Models keep what they took from
  the chat until their next update — the same limit as for deleting (see "What deletion does
  not reach" under [Deleting a chat](#deleting-a-chat)).
- `spine delete` removes a chat from the SSOT and from every sink, the team bank included, and
  drops its approvals (see [Deleting a chat](#deleting-a-chat)).
- A `sync` that was already running when `reject` (or `delete`) ran can still finish its upload
  afterwards, which puts the chat back into the team bank. If a sync was running, run `reject`
  (or `delete`) again after it finished; later syncs never deliver a rejected chat.

`approvals`, `approve` and `reject` take `--sink NAME` (required) and no sink flags; a sink with
`approval = "auto"` is an error (rc 2). They write no run record. The approvals live in the SSOT
file next to the sync cursors and are **not part of `spine export`**: after a rebuild from a dump
(`import` into a fresh database) nothing reaches the team bank until you approve it again.

### Getting the data to import

| Source | Where to get it | Import as |
|---|---|---|
| **Perplexity** | Export **per chat** — each conversation saves as one Markdown file. Collect them in a folder. Exports carry **no native timestamp**, so pass `--ingested-at YYYY-MM-DD` to backdate them (it sets both `ingested_at` and `ts`). | `--source perplexity` · `format = "perplexity"` — point at the folder of `*.md` |
| **ChatGPT** | Settings → **Data controls → Export data**; the emailed zip contains a single `conversations.json` with *all* chats. | `--source chatgpt` · `format = "chatgpt"` — point at the folder holding `conversations.json` |
| **Claude Code** | Session logs live in `~/.claude/projects/<encoded-path>/<session-id>.jsonl`. ⚠️ Claude Code **deletes them after ~30 days** (a desktop update has wiped history before) — import promptly; this importer doubles as a backup. | `--source claude-code` · `format = "claude-code"` — point at one project folder or the whole `~/.claude/projects` |
| **Claude (web)** | Paste [`tools/claude_chat_export.js`](tools/claude_chat_export.js) into the DevTools console on a logged-in **claude.ai** tab → it calls the internal API and downloads one `claude-export.json` (all chats, full branch tree). ⚠️ It paces deliberately (the API is rate-limited) — let it finish. No admin/full-export needed. **Full step-by-step: [`docs/claude-chat-import.md`](docs/claude-chat-import.md).** | `--source claude-chat` · `format = "claude-chat"` — point at the folder holding `claude-export.json` |
| **Hermes** | Your own assistant's session export — one `session_export_*.jsonl` with **one JSON session per line** (`{"session": …, "messages": […]}`). | `--source hermes` · `format = "hermes"` — point at the file, or a folder of `session_export*.jsonl` |

Each row is either a one-off `python -m spine ingest <path> --source <name>` or a `[[knowledge]]` block in `spine.toml` with that `format` (drop the data under `knowledge/<source>/`).

Run the tests: `python -m pytest -q`.

## Documentation map

- [`docs/STATE.md`](docs/STATE.md) — live project status, environment, next steps (the session anchor).
- [`docs/architecture.md`](docs/architecture.md) — the lineage model, the two pipelines, how components communicate, invariants & gotchas.
- [`docs/extending.md`](docs/extending.md) — how to add a new **normalizer**, **sink** or **LLM provider**.
- [`docs/claude-chat-import.md`](docs/claude-chat-import.md) — step-by-step: export claude.ai web chats (browser console) and import them.
- [`docs/specs/`](docs/specs/) — design specs (German): architecture, Phase-1 spine, Phase-2 lineage+sink, read-only gateway.
- [`docs/plans/`](docs/plans/) — executed implementation plans (TDD).
- [`spike/RESULTS.md`](spike/RESULTS.md) — Phase-0 spike findings + the live Hindsight verifications (incl. replace-mode + API drift notes).
