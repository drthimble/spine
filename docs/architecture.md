# Architecture

How Spine's parts fit together, the words it uses, and the invariants that keep it correct. This
describes the system as built; the reasons behind it are in the design specs in
[`superpowers/specs/`](superpowers/specs/) (German). Every `spine.toml` key is in
[`spine.toml.example`](../spine.toml.example).

## The big picture

```
 export files ─▶ Normalizer ─▶ ingest ─▶ SSOT (SQLite: append-only events + state tables)
                                               │                 ▲
                                               │                 │ enrichments
                                               │          enrich ─▶ ChatClient ─▶ LLM
                                               ▼
                 sink runner (one per sink: cursor, gate, render) ─────▶ Sink
                                                                          ├─ Hindsight bank
                                                                          ├─ radar (experimental)
                                                                          └─ wiki (git) ─▶ Forge
```

Three engines each drive a pluggable implementation, chosen by name from a registry; with the
LLM client, which has one implementation and no registry, these are the four extension points
([extending.md](extending.md)):

| Engine | Drives | Registry | Seam |
|---|---|---|---|
| `spine/ingest.py` | a **normalizer** per source format | `NORMALIZERS` | `normalizer.base.Normalizer` |
| `spine/sink/runner.py` | a **sink** per provider (`hindsight`, `radar`, `wiki`) | `SINK_BUILDERS` | `sink.base.Sink` |
| `spine/enrich/runner.py` | an **LLM client** | (one: `OpenAIChatClient`) | `enrich.llm.ChatClient` |
| `spine/wiki/publish.py` | a **forge** for a wiki's remote | `FORGES` | `wiki.forge.Forge` |

Ingest, the enrichment and the sinks share no state: they meet only in the SSOT file. Ingest
appends events; the enrichment reads them and writes one enrichment per chat; each sink reads
the events at its own pace through its cursor, and the enrichments through its preconditions.
The local app reads the SSOT read-only and runs the `spine` CLI for everything that changes
data.

The modules import without a cycle: `schema.py`, `log.py`, `branches.py` and `template.py` load
none of `enrich/`, `wiki/` and `sink/`, and `enrich/` and `wiki/` never load `sink/`
(`tests/test_imports.py`).

## Module map

**The SSOT** (`spine/`, one SQLite file)
- `schema.py`: the `Event`, its chained content-hash id, validation.
- `log.py`: `EventLog`, the append-only `events` table and the delete list. The commands that
  only read it or copy it (`stats`, `docs`, `export`, `backup`) never create a database.
- `enrich/store.py` (enrichments), `approvals.py` (approvals per sink), `sink/cursor.py` (sync
  cursors and retry lists), `runlog.py` (the run log): the mutable state beside the events.

**Commands**
- `cli.py`: the `spine` commands. `config.py`: `spine.toml` into a `Config`. `wiring.py`: from
  the config to built sinks, their gates and the LLM client.
- `check.py` (`spine check`), `approval_view.py` (what `spine approvals` and the app show),
  `delete.py`, `backup_run.py` (backup, restore: the zip of `backup_zip.py` with the parts of
  `backup.py`, the SSOT file, `backup_wiki.py`, the home wiki, and `backup_config.py`, the
  config), `export.py` (export, import), `archive.py` (the raw-file archive).

**Ingest**: `ingest.py`; `normalizer/`, one module per format, with `base.py` (the
`Normalizer` protocol and the tree helpers) and `NORMALIZERS` in `__init__.py`; `branches.py`, a
chat's branches and how a turn is labelled, for the sinks and the enrichment.

**Enrichment** (`enrich/`): `runner.py`, `enricher.py` (one chat), `llm.py` (the client),
`schema.py` (the answer's schema and check, `ENRICH_VERSION`), `tags.py` (tag lists),
`vocabulary.py` (known topics), `thinking.py` (`spine check --enrich`), `prompts/`.

**Sinks** (`sink/`): `__init__.py` (`SINK_BUILDERS`: a provider's name to its builder),
`runner.py` (the sync loop and its gate), `render.py`, `preconditions.py`, `base.py` (the `Sink`
protocol), `hindsight.py`, `radar.py`, `wiki.py`.

**The wiki** (`wiki/`, behind `sink/wiki.py`): chat files (`chatfile.py`), a chat file's earlier
versions (`versions.py`), topics and the topic model (`topics.py`, `state.py`), topic pages
(`plan.py`, `pages.py`, `synth.py`, `pagefile.py`), the corrections that settle a contradiction
(`corrections.py`), the pages of people and agents and the link
checks (`sources.py`, `records.py`), the path of each topic page (`paths.py`), `README.md`, `INDEX.md`, the year lists and
`review.md` (`report.py`), the language packs (`language.py`, the shipped ones in `lang/`), the
the authors of a page and who owns a file (`authors.py`), the wiki's settings, `_meta/wiki.toml`
(`settings.py`), the repo and git (`repo.py`, `git.py`, `init.py`), the forge (`remote.py`, `publish.py`, `forge.py`,
`anchors.py`), `templates/`, `prompts/`.

**Facts** (`facts/`, behind `sink/wiki.py` in a wiki that accepts facts; see [Facts](facts.md)):
an author's facts file `_facts/<author>.json` (`shared.py`), the basket and the proposals in the SSOT
(`store.py`), the candidates of an enrichment (`candidates.py`), the maintainer's run over the
basket (`run.py`), the page index of the human pages and exact edits (`edits.py`), the routing by
tags and the page calls (`llm.py`), confirming and rejecting a proposal (`decide.py`, for
`spine facts`), `prompts/`.

**The companion apps** as the core uses them: `colliculus.py` (the user's answers, `colli
corrections`), `programs.py` (where a companion's program is).

**Shared helpers**: `messages.py` (the coded messages), `template.py`, `fsio.py`,
`errtext.py`, `request.py` and `probe.py` (HTTP), `secret.py` (keys and tokens).

**The local app** (`spine_app/`, the extra `app`; see [app.md](app.md))
- `launcher.py`: `spine-app`; one app per instance, served by waitress on `127.0.0.1`.
- `instance.py`: the instance folder (its `spine.toml`, `spine.db`, secrets, logs); `running.py`:
  finding and quitting an app that already runs. Both are the same files in Thalamus and
  Colliculus; `names.py` holds what is Spine's own in them. `ssot_copies.py`: clears away what a
  download or restore that ended early left.
- `queries/`: reading the SSOT, the run log and the wiki's working copy, read-only.
- `actions.py`: the jobs, each a sequence of `spine` commands run as child processes, one job at
  a time.
- `config_edit.py`: writes `spine.toml` only after `load_config` accepted the result, keeping
  its comments; `toml_file.py`: how such a file is changed and replaced, the same file in Thalamus
  and Colliculus. `app_table.py`: the `[app]` table. `home_wiki.py`: sets up the home wiki.
  `thinking.py`: applies what `spine check --enrich` found. `release_check.py`: asks GitHub for a
  newer Dr.Thimble, at most once a day.
- The [update of Dr.Thimble](update.md): `backup_list.py` (what of this instance must be saved,
  `spine-app --backup-list`), `update_prepare.py` (checks, downloads and unpacks while Spine still
  runs, then starts the helper), `update_helper.py` (runs detached: quits the apps, installs,
  checks, brings the former version back) and `update_data.py` (the backup and the restore). The
  last two are copied beside the download and into each backup, so they import only the standard
  library and nothing of Spine, which the update replaces.
- `web/`: the Flask pages (one module per page, `settings/` for the four settings pages), the
  guards of a web app on `127.0.0.1` (`security.py`), the run panel (`run_panel.py`), the card and
  the page of an update (`release.py`; the page is also the `RESTORE.html` of its backup), the
  request's language (`language.py`).
- `i18n/`: the texts, `en.toml` (the reference) and `de.toml`.

## Glossary

- **SSOT**: the SQLite file (`db`). Its record is the append-only `events` table and the delete
  list; enrichments, approvals, sync cursors, retry lists, the run log and the state of
  fetched chats (`fetched_chats`) are mutable state beside it.
- **Event**: one turn of a chat. **Chat** (conversation): the events of one `document_id`, a
  tree linked by `prev_id`.
- **Branch**: one root-to-leaf path of a chat; the **trunk** is the branch that keeps the plain
  `document_id`, every other one gets a **fork doc id** (see
  [Branches](#branches--the-fork-doc-id)).
- **Format** and **source**: a format is a normalizer (`[[sources]] format`); the source is
  what its events record. `claude-chat-export`, an older name of the format `claude-chat`, records
  the source `claude-chat`. The
  **source name** is the name of a `[[sources]]` entry (its `name`, else its format), which its
  events carry as `source_name` in their meta; sinks compare the source, never the name.
- **Sink**: one `[sinks.<name>]`; its **provider** is `hindsight`, `radar` or `wiki`.
  A **bank** is a Hindsight memory bank (for the radar, `bank` only names the cursor).
- **Connection**: where a Hindsight server (`[hindsight.<name>]`) or a wiki's forge repository
  (`[wikis.<name>]`) is, named by a sink (`hindsight = …`, `wiki = …`). `load_config` copies a
  connection's values into the fields of each sink that names it, so the rest of the core sees
  sinks only; Thalamus reads the same tables.
- **Cursor**: how far a sink has read the log, kept per provider and namespace: a Hindsight
  sink's connection and bank (`<connection>/<bank>`), a radar's bank, a wiki's repo. **Retry
  list**: the chats a sink looks at again on its next sync (failed, waiting, approved).
- **Replay**: a sync from the start of the log (`--replay`).
- **Enrichment**: the LLM's result for one chat: title, tags, topics, summary, the user's
  questions, decisions and facts. It is **current** when made from the chat as it is now with the
  current `ENRICH_VERSION`. **Non-LLM mode**: no `[enrich]`.
- **Tag**: a broad domain from the **tag list** (`tags.txt`, merged with the wikis' own
  lists). A sink's `tags` filter names tags. **Topic**: a path below a tag
  (`ai/hermes`); a wiki writes one **topic page** per topic it has promoted.
- **Approval**: a decision per sink and chat, for a sink with `approval = "manual"`.
- **Home wiki**: the wiki every other wiki and summary bank copies from; see
  [The home wiki](wiki-sharing.md#the-home-wiki).
- **Page model**: every page of a wiki says in its `author` line whose it is: a name, a human
  page; `spine:<name>`, a chat file; `spine`, a topic page; `agent:<client>`, an agent's page.
  Spine writes only its own and never moves a page (see
  [Pages and their authors](wiki-files.md#pages-and-their-authors)): it finds its topic pages by
  their head, `_meta/paths.toml` remembers where they lie, and human and agent pages feed the
  topic pages of their tags. Every wiki has a maintainer in `_meta/wiki.toml`, who builds the
  topic pages.
- **Chat file**: a wiki's Markdown file of one chat, its summary (`author: "spine:<name>"`).
- **Summary sink**: a Hindsight sink with `content = "summary"`; its bank gets the home wiki's
  chat files instead of the transcripts.
- **Forge**: the server of a wiki's remote repository (Forgejo, GitLab or GitHub).
- **Delete list**: the chats deleted with `spine delete`; ingest never appends them again.
- **Instance**: one `spine.toml` with its folder; the app keeps its database, secrets and logs
  there.
- **Coded message**: a message of the core with a stable code, which the app shows in its own
  language (see [Message codes](#message-codes)).

## The canonical event & the lineage model

Every turn is an `Event` (`schema.py`):

```
id, source, document_id, prev_id, role, content, ts, ts_source, ingested_at, meta, schema_version
```

- **`id` is a content hash, and a chain**: `sha256(json([source, document_id, role, content,
  prev_id]))`. `prev_id` is in the hash on purpose: the same text after a different ancestry
  gets a different id, so two branches that both end in "Thanks!" never collapse into one node.
  Do not reduce the id to the content. `ts`, `ingested_at` and `meta` are not in the hash, so
  ingesting the same turn again is a no-op.
- **A chat is a tree, not a line.** Its root has `prev_id` null; a fork is a parent with two or
  more children. Storage keeps every branch; nothing is collapsed to the latest.
- **`document_id` anchors the chat** and is the normalizer's job: stable across exports of the
  same chat, distinct between chats.
- **Normalization is NFC only**, for the content and the anchor. Case, spacing and punctuation
  carry meaning; stripping markup is the parser's job, in the normalizer.

## Ingest path

`spine ingest` (and `spine run`) take each `[[sources]]` entry, a folder or a file, in order:

0. An entry with a `url` (OpenWebUI) first fetches its exports into its folder, as a file of
   its own that the steps below read like an upload; a failed fetch is one rejection, and the
   folder is still read ([sources.md](sources.md#openwebui-upload-or-fetch)).
1. Each file's text (a normalizer may read it itself, as the official claude.ai export reads the
   `conversations.json` in its zip) goes through the normalizer's `detect` and `parse`, which
   yields raw events, parents first, each with a file-local `key` and `parent_key`.
2. The engine turns `parent_key` into `prev_id`, computes the chained id, normalizes and
   validates. A duplicate `key`, an unknown `parent_key` or a child of another chat rejects the
   file. A file is all or nothing: every event is built and checked before any is appended.
3. Appending ignores an id that is already there.
4. A format that consumes its files (every format but claude-code) deletes each file once its
   events are in, also when all of them were known; a rejected file stays. With `[archive]`, the
   file is packed into the archive first and stays when that fails.

**A broken file is rejected, not fatal**: `REJECTED <file>: <reason>`, nothing of it reaches the
SSOT, the other files go on, and the command ends with rc 2 after its other steps. `--strict`
stops at the first rejection; `--error-log FILE` appends each one to FILE. A file in a folder
that the format does not recognize is skipped. A database the command cannot use (locked,
read-only, no SQLite file) ends it with rc 2.

**Forks come for free.** Within a file, two turns with the same `parent_key` are two children.
Across files, content-addressed ids do it: a grown export recomputes the same ids for the turns
it shares and appends only the new ones; a forked export shares the prefix and its divergent
turn gets a new id under the same parent.

## Enrich path (optional)

`spine enrich`, or `--enrich` on `ingest`, `import` and `run` (after the intake; for `run`
before the sync). Without `[enrich]` it stops with rc 2 before anything else. The configuration,
the tag list and the prompts are checked before any request.

1. The candidates: the given ids, else every chat, newest activity first; deleted chats drop
   out, `--since` and `--skip` narrow them, `--limit` caps the calls (the rest waits).
2. A chat whose enrichment is current is skipped unless `--all`. The model, the tag list, the
   language and the prompts are not part of "current": after changing one, redo every summary
   with the app's **Redo every summary** ([app-settings.md](app-settings.md#processing)) or with
   `spine enrich --all`, `spine wiki rewrite --since <T>` (T: the time before the enrich run) and
   `spine sync` ([enrichment.md](enrichment.md#running-it)).
3. The chat's newest branch, labelled as the sinks render it, goes to the LLM in one request with
   a strict output schema built from the tag list. The system prompt is the prompt file with
   the tag list, the language and the known topics (the vocabulary of the wikis) filled in. The
   answer is checked by hand; an invalid one gets exactly one repair round, an answer cut off at
   `max_output_tokens` fails. A chat above `max_input_tokens` (estimated from its characters) is
   split at turn boundaries: one call per part, one call that merges them.
4. The result is stored in the `enrichments` table, one row per chat, with what it was made from
   and what it cost. A failed chat stores nothing and is tried again next time; the command ends
   with rc 2.

The **effective tag list** is `[enrich] tags` merged with the `_meta/tags.txt` of every wiki
sink, in the order of `spine.toml`, read anew each time. A missing working copy, the home wiki's
too, is a warning and adds nothing; a working copy without the file adds nothing. The own list,
or the home wiki's file, that cannot be read or is invalid is an error; another wiki's is a
warning, and that wiki is left out. The **vocabulary** comes from the wikis' working copies in
the same way, except that a home wiki whose working copy is missing or whose topics cannot be
read stops the enrichment (`run spine wiki init`); another wiki is left out with a warning.

An enrichment appends no events: a new enrichment of an unchanged chat reaches a sink only by
replay.

## Sink path

The sink runner drives one sink. The provider implements `upsert(doc)` and may add hooks:
`render_chat` (its own items for a chat: another shape per branch, or one per chat),
`delivered` and `outdated` (a correction pass), `finish` (once per run), `pull` (before a command
writes into it) and `delete` (deleting and rejecting only). One sync:

1. Read the cursor of the sink's provider and namespace (`<connection>/<bank>`, a radar's bank,
   a wiki's repo) and note the log's head **first**.
2. Collect the chats touched by events after the cursor, plus the sink's retry list; drop the
   chats on the delete list. Chats of the sink's `async_sources` come last.
3. Per chat, read its events, then ask the **gate**. The first answer that applies wins:
   - *deleted*: on the delete list meanwhile; nothing is sent.
   - *deferred*: a precondition is not ready (below); the chat goes on the retry list.
   - *excluded*: its tags miss the sink's `tags` filter.
   - *deferred* again, for a precondition checked past the filter (another wiki or a summary
     sink waiting for the home wiki's file of the chat).
   - *unapproved*: `approval = "manual"` and no approval matches the chat as it is now.
   - *deliver*: one item per branch (or what the sink's own `render_chat` gives) goes to
     `upsert`, carrying the chat's tags. On failure the chat goes
     on the retry list; on success it leaves it.

   The events are read before the checks on purpose: turns ingested meanwhile were not checked
   and go out with a later sync.
4. Advance the cursor to the head, **always**: failures are tracked per chat, so one bad chat
   never holds back the others.
5. A sink with `delivered` (a summary sink) sends again every chat whose copy in the bank differs
   from what it would render now, so a corrected summary reaches the bank without a new event or
   approval. With `async_sources`, a document Hindsight is still extracting (an open operation)
   waits for the next run: its listed hash may be the old one.
6. A sink with `finish` runs it once, after the cursor; a failure there is reported (rc 2) and
   caught up on the next run.

A replay sets the cursor to 0 and syncs. **Replay and incremental sync reach the same state.**

**Fan-out.** `spine sync` and `spine run` sync every sink: the home wiki first, then in the order
of `spine.toml`, each on its own, so one sink's failure does not stop the others. `--sink NAME`
syncs one. Without a sink they refuse. Two sinks share one cursor and retry list only on the
same provider and namespace (for Hindsight: the same connection and bank); two connections to one
Hindsight server keep a cursor each, and both deliver into the bank. `sync` warns in both cases
(it compares the server address spelled one way: `bank_of` in `spine/config.py`), and
`load_config` refuses either when one of the two has `approval = "manual"` or
`content = "summary"`.

**The wiki** (`sink/wiki.py` over `wiki/`; see [the wiki](wiki.md)) writes one chat file per
chat into a git repo. The home wiki renders it from the chat's enrichment; every other wiki
copies the home wiki's file of the chat and, at the end of each run, brings its copies up to the
home wiki's corrections. A chat file is written when it is missing or the chat changed, so hand
edits stay. Where this instance builds the wiki's pages (the wiki's `_meta/wiki.toml`: `pages`
and its `maintainer`), `finish` takes over the user's answers from Colliculus as corrections (with
`[app] colliculus`), maps the chats' topic labels onto topics, writes the
topic pages (a list of links without an LLM where only people's pages flow in, else through
the LLM, one call per page and run), then the index and `_meta/review.md`, and commits once. With a
forge, every command that writes into the wiki pulls its branch first (a merge, never a rebase)
and publishes after: a push to the branch, retried when the branch moved on; there is no pull
request. In a wiki that accepts facts, `finish` first writes the author's facts file and, on the
maintainer's instance, runs the basket (see [Facts](facts.md)). A publish that fails is reported and
caught up on the next run. Every git command gets the token only through its environment, as a
header, never in a URL or git's configuration files, and never prompts.

### Preconditions & the non-LLM mode

A sink type says how it depends on the enrichment (one call makes all of it: tags, topics,
summary): `enrichment = "required"`, it cannot work without it, or `"used"`, it uses it when it
exists. Hindsight uses it (the tags); the wiki and a summary sink require it; the radar names
none. A `tags` filter makes a sink require it.

- Required but no `[enrich]`: a config error for that sink. `sync` prints and records it, skips
  the sink with rc 2, and runs the others.
- Required or used, with `[enrich]`: a chat waits until its enrichment is current. A sink that
  only uses a part waits too, so a new chat is not sent first without tags and right after with
  them.
- A filter needs the effective tag list; when that cannot be read, every sink with a filter
  fails with it. A filter that names a tag in no list is only a warning (rc 2): the sink runs
  and filters as written.
- Otherwise a sink gets every chat at once.

Why wait: the cursor always advances and an enrichment appends no events, so a chat sent before
its enrichment is current would never be looked at again, and a filtered sink would route it
wrongly for good. A waiting chat stays on the retry list; a run that only deferred chats says
what they wait for. A chat that grows waits for its new enrichment and goes out again; the sink
replaces it by `document_id`.

**Non-LLM mode** (no `[enrich]`): nothing is enriched, nothing waits, Hindsight and the radar get
every chat at once without tags, and the wiki or a sink with `tags` is the config error above.

### Manual approval

A sink with `approval = "manual"` delivers a chat only when its approval for that sink matches
the chat as it is now (its content fingerprint). A chat that grows or forks afterwards waits for
a new approval; what was delivered before stays in the bank. A rejected chat is never delivered,
and a replay delivers only what is approved now. The approval is the gate's last check, so
"unapproved" means "would be delivered once approved".

An approval appends no events, so `spine approve` also puts the chat on the sink's retry list,
and the next sync delivers it. `spine approvals --sink NAME` lists the waiting chats and
`--show ID` prints what the sink would get, built by the same gate as the sync, read-only.
`spine approve` refuses a chat the filter excludes and approves a deferred one, which the first
sync after its enrichment delivers. `spine reject` records the rejection before it removes the
chat from the sink, so a failed removal is never followed by a delivery; running it again
retries the removal.

### Branches & the fork-doc-id

`enumerate_branches` (`branches.py`) returns one branch per leaf, each with a **growth-stable**
id:

- At each fork the first-seen child (earliest offset) keeps the base `document_id`: the trunk.
- Every other branch gets `<document_id>#<first 16 hex of sha256 of its divergent lineage ids>`.
- The id is stable as the chat grows and unique per branch, and never stored: it is recomputed
  from the tree.

An **attachment leaf** (an event with meta `attachment` and no child) does not become a branch:
every branch shows the attachment leaves after the turn they hang under, those without a parent
first. So a chat reads prompt, attachment, answer, and adding or removing an attachment changes
no branch id.

A branch becomes a provider-neutral document (transcript, `document_id`, title, timestamp). The
radar renders its own: the branch's user turns without attachments, each with its event id. A
Hindsight sink with `with_author` names the author in the document's context. A summary sink
sends one document per chat, `<chat id>#summary`, holding the home wiki's chat file; deleting or
rejecting a chat removes its branch documents and its summary document, whatever `content` the
sink has now.

## Run log

Every `ingest`, `import`, `sync`, `run`, `enrich`, `delete`, `wiki`, `approve` and `reject`
writes one row into the `runs` table: command, start, end, rc, and a JSON object with the
summary of each stage that ran (per sink under `sinks`), the error of a command that stopped
early, and its warnings. `run` is one row. A row without an end is a run still going or one that
was killed. `backup` (with the part `db`) and `restore` record their own row once done
(`restore` into the restored database, or the one there). A config error is not recorded.
`spine stats` shows the last run; `spine export` leaves the run log out. The app reads it to
follow its jobs.

## Message codes

The core speaks English and stays so: scripts and tests read its output. The messages the app
shows as its own, in English or German, are **coded** (`messages.py`): a stable dotted code
(`config.unknown_forge`, `restore.not_sqlite`) with its English text and named parameters. Such a
message prints as its English text, as any other line. With `SPINE_MESSAGES=json` in the
environment (the app sets it for every child), the core also prints, right before that line, a
line `spine-message: ` followed by the code and parameters as JSON. A parameter (a path, an OS
error) stays as it is in either language.

Coded are every config error, the refusals the app shows above a form (editing a summary,
deleting, backup and restore, the database), the tag lists' warnings and errors, the hints of
the run panel and the questions of the previews of `spine delete` and `spine restore`. The rest
stays plain English until the app needs it. The app takes the JSON lines out of the output it
shows and shows a code's text from its catalogs, which must hold every code in both languages
(`tests/test_app_i18n.py`). Every path from a code to the line that prints it has an end-to-end
CLI test with `SPINE_MESSAGES=json`. How to add one:
[Adding a coded message](extending.md#adding-a-coded-message).

## Invariants & gotchas (read before changing things)

- **No symbolic link in a wiki working copy is followed.** A shared wiki may hold a committed link
  to a local secret. Every read, write and removal of a file a person may edit there goes
  through `wiki/repo.py`'s guard: a link, a file in a linked folder or one outside the working
  copy is refused unread, so its content reaches no message, prompt or push. A new reader of a
  wiki file must use it too.
- **`prev_id` is in the content hash.** It keeps forks apart (above).
- **Brains must replace on `document_id`.** Each re-sync sends a chat again under a stable
  `fork_doc_id` and relies on the brain *replacing* that document, not appending. Verified live
  for Hindsight (2026-06): a document retained again under the same `document_id` is updated in
  place (still one document, `created_at` < `updated_at`), and its `original_text` and `recall`
  show only the new text, with no append and no duplicate. A provider without replace semantics
  needs a different strategy (delete then write, or a full rebuild). The radar gets the same
  guarantee per turn: it skips an `id` it already stores.
- **Prefix duplication is intentional.** Each branch document holds the whole shared prefix, so
  its facts are extracted once per sibling branch. Forks are rare; accepted.
- **One sync at a time.** The head is noted before reading and the cursor advances to it;
  turns ingested during a sync go out with the next one, but two concurrent syncs of one sink
  are unsupported.
- **A failed upsert is isolated.** It waits on the retry list and is retried in full every run
  until it succeeds. With `async_sources`, success means *accepted for background extraction*,
  not *extracted*: a failure in Hindsight's extraction is not seen here.
- **Every table at once.** Every connection that writes the SSOT creates all its tables
  (`spine/tables.py`), whichever store opens it; a read-only one leaves the file as it is and
  reads a table the file lacks (an old file no writer of this version has opened) as empty.
- **`offset` is `INTEGER PRIMARY KEY AUTOINCREMENT`**: never reused, so a cursor can never be
  undercut by a re-appended event.
- **The log is append-only in the database**: a trigger refuses every UPDATE, and a DELETE
  passes only for a chat on the delete list. Deleting is per whole chat (no chain crosses a
  chat), and a listed chat is never appended again. `spine delete` deletes from every sink that
  can delete first and purges the events only when all of them succeeded; until then the chat
  stays listed, skipped everywhere, and a re-run finishes it ([deleting](deleting.md)). A single
  turn is never edited or deleted. To correct a chat ingested wrongly (say, before a normalizer
  fix): `spine export`, drop that chat's lines from the dump, `spine import` the rest into a fresh
  database (the delete list comes along), and ingest the chat's files again (with `[archive]`
  they are in the archive, [sources.md](sources.md)). The enrichments, approvals and cursors do
  not come along: every chat is enriched again, and every sink gets everything anew. Rebuilding
  from the source exports instead would lose the delete list and every Claude Code session whose
  log is gone.
- **The backup is `spine backup`, not `spine export`.** A dump holds the events and the delete
  list only, no enrichments, approvals, cursors or run log; `import` checks every line (it
  recomputes each id) before it writes anything. `spine backup FILE [--only db,wiki,config]`
  writes one zip of the parts chosen (all there are without `--only`), its stamp `backup.json`
  first: `db`, the whole SSOT file, copied consistently while others use it; `wiki`, the home
  wiki's files that git sees, as they are on disk, without `.git`; `config`, `spine.toml` and the
  files it names below its folder, never one in a wiki's folder. A key, another wiki, a home wiki
  with a forge and the archive are never in it. A part that is not there (no home wiki, say) is
  left out with a line; a key or the database in a part, or a link in the home wiki, stops the
  backup (rc 2) before anything is written. `spine restore FILE [--only …]` checks every part
  chosen and previews; with `--yes` it restores them in the order config, db, wiki, so a
  restored config names where the database and the home wiki go. It keeps each replaced config
  file as `<name>.before-restore` and the SSOT as `<db>.before-restore`; the home wiki commits
  uncommitted changes first (`State before restore`), then the restored files as `Restore from
  backup <created>`, into a new repo when the working copy is missing (which purges a chat from
  its history, [deleting](deleting.md#purging-a-chat-from-the-home-wikis-history)). It trusts
  the zip, guarding against accidents only: it refuses a file that is no backup zip or has an
  entry outside its part (an absolute path, a `..`, a `.git`), writes every file of `config`
  below the config's folder and none through a link, and refuses an SSOT file that fails the
  integrity check, has no events, is a V1 SSOT or is the database itself. It catches up the
  delete list: a chat deleted since the backup comes back neither into the SSOT nor as a file
  into the home wiki; the home wiki without the database is refused when the current database
  is there but cannot be read (no delete list to restore against). With `--yes` it ignores
  SIGINT, SIGTERM and SIGHUP while it restores (it takes seconds): neither Ctrl-C, a SIGTERM nor
  closing the terminal ends it halfway; only a kill (SIGKILL, a power cut) can. A part
  that fails after others leaves those restored (rc 2, the line names them). What was ingested
  since the backup is missing until an ingest reads its files again, where they still exist;
  the sinks get the difference again.
