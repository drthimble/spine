# Sinks

A sink is one table `[sinks.<name>]` in `spine.toml`, its name the table's key. Its `provider`
is `hindsight` (a Hindsight memory bank), `radar` (experimental, see
[The radar](#the-radar-experimental)) or `wiki` (a git wiki, see [The wiki](wiki.md); a wiki that
accepts facts gets proposals for its pages, see [Facts](facts.md)). Every key, with its default,
is in [`spine.toml.example`](../spine.toml.example); how one sync works is in
[architecture.md](architecture.md#sink-path).

Where a Hindsight server or a wiki's forge repository is stands in a **connection**, a table of
its own that the sink names: `[hindsight.<name>]` (its `url` and token) for a Hindsight sink's
`hindsight = "<name>"`, `[wikis.<name>]` (its `web_url`, `forge`, `branch` and token)
for a wiki's `wiki = "<name>"`. Thalamus reads the same tables, so one `spine.toml`
tells both where things are. Several sinks may name one connection (two banks on one server), and
a connection no sink names is fine. The radar keeps its address in its sink.

```toml
[hindsight.server]
url        = "http://hindsight.example:8989"
token_file = "secrets/hindsight.key"

[sinks.main]
provider  = "hindsight"
hindsight = "server"
bank      = "knowledge"
```

A name, of a sink or a connection, is a lowercase letter, then up to 39 lowercase letters, digits
or `_`.

```bash
spine sync                         # every sink: the home wiki first, then spine.toml's order
spine sync --sink team             # this sink only
spine sync --sink team --replay    # this sink, from the start of the log
spine run                          # ingest, then the same sync (takes --sink and --replay too)
```

Without a sink both refuse, and so does an unknown `--sink`; `run` checks that before it
reads anything in. Each sink runs on its own: one that fails is reported (rc 2), the others still
run.

When `spine.toml` is loaded, every sink and connection is checked: a key its table does not
take, a name outside the rule, a Hindsight sink without `hindsight` and `bank`, a radar without
`base_url` and `bank`, a `hindsight` or `wiki` that names no connection, and a server address
(`url`, a radar's `base_url`) that is no `http(s)://host[:port][/path]` address or holds a user
or password are config errors (rc 2). A key never stands in `spine.toml`, so the file can be
passed on without it: a connection's `token_file` (a radar's `api_key_file`) names a file that
holds it (relative to the config file's folder), `token_env` (`api_key_env`) an environment
variable, not both. A key that cannot be read is that sink's error when it is built; the message
names the source, never the key.

Each sink keeps its own sync cursor and retry list, keyed by its provider and its target, not by
its name: a Hindsight sink's connection and bank (`<connection>/<bank>`, so a bank of the same
name on another server keeps a cursor of its own), a radar's bank, a wiki's
repo. So give every
sink a bank of its own. Two sinks on the same bank (for Hindsight: the same server address,
whichever connection names it and however it is spelled: scheme and host in any case, with or
without the default port and a trailing slash) make `sync` warn: on one connection they share a
cursor and the second gets nothing, through two connections a chat both take goes into the bank
twice. When one of them has `approval = "manual"` or `content = "summary"`, it is a config
error. Renaming a connection starts its sinks' cursors over: their next sync sends every chat
again, and Hindsight extracts each one again (time and language model tokens).

## Routing by tag

With `[enrich]` configured (see [Enrichment](enrichment.md)), a delivery carries the chat's tags
as its tags, which Hindsight stores as document tags. A sink that uses or needs the enrichment
waits until the chat's enrichment is current; a Hindsight sink always does, so a new chat is not
sent first without tags and right after with them. A waiting chat stays on the sink's retry
list and is checked again on every sync. Without `[enrich]` (the **non-LLM mode**) nothing waits:
Hindsight and the radar get every chat at once, without tags.

The tags let one SSOT feed several banks. A `tags` filter on a sink takes only the chats in
those tags; a sync fans out to every sink, each getting the chats it matches:

```toml
[sinks.med]
provider  = "hindsight"
hindsight = "server"
bank      = "med"
tags      = ["medai"]     # only chats in the tag medai

[sinks.all]
provider  = "hindsight"
hindsight = "server"
bank      = "all"         # no filter: every chat, medai included
```

- A filter names tags of the effective tag list: `[enrich] tags` merged with the
  `_meta/tags.txt` of every wiki (see
  [The tags a wiki brings along](wiki-sharing.md#the-tags-a-wiki-brings-along-_metatagstxt)).
  `include_untagged = true` also takes the chats whose enrichment has no tag.
- A filtered sink waits for a current enrichment, since routing by stale or missing tags would
  route a chat wrongly for good (the [reason](architecture.md#preconditions--the-non-llm-mode)).
  So a filter needs `[enrich]`: without it, `sync` skips that sink with a message (rc 2) and runs
  the others. A tag list that cannot be read or is invalid fails every filtered sink the same
  way.
- A filter that names a tag in no list (a typo, or a tag a team took out of its wiki's
  list) is a warning: `sync` prints `WARNING: sink '<name>': tags filter names tag(s) in no
  tag list: …`, records it in the run log and ends with rc 2, but the sink runs and filters as
  written. With a filtered sink, `sync` also warns about every wiki whose tags are left out of
  the list.
- If nothing is enriched yet, a sync defers every chat and warns that they wait for a current
  enrichment: run `spine enrich` (or `spine run --enrich`).
- A chat that grows waits again until it is enriched again, then goes out with its new tags.
  A changed tag list re-enriches nothing by itself: run `spine enrich --all`, then
  `spine sync --replay --sink NAME`, since a new enrichment of an unchanged chat appends no
  events and an incremental sync does not pick it up. The home wiki keeps a chat file whose
  chat did not change, whatever its enrichment says: run `spine wiki rewrite` before the replay,
  so the chat files, and with them every summary bank (`content = "summary"`), get the new
  summaries.
- A sync never takes back what a bank already got: a filter added to an existing bank leaves the
  chats delivered before. For clean routing use a fresh bank (or empty the bank, then
  `--replay`).

## Sharing chats with a team bank

A sink with `approval = "manual"` gets only the chats you approved for exactly this sink:
for a Hindsight bank you share with others. Every other sink keeps `approval = "auto"` (the
default) and gets everything.

```toml
author = "Ada Example"        # top level: your name, as the author of this instance's chats

[sinks.team]
provider    = "hindsight"
hindsight   = "server"
bank        = "team"
approval    = "manual"        # only approved chats reach this bank
with_author = true            # context: Conversation between Ada Example ("User") and an AI assistant: <title>
```

`with_author = true` needs the top-level `author` and is taken by Hindsight sinks only (on a wiki
sink it is an error: a wiki's chat files always carry the author as `spine:<name>`). A wiki's commits name `author` (and `author_email`) as their git
author ([A shared wiki](wiki-sharing.md#a-shared-wiki)).
On Hindsight it changes only the document's `context`; the transcript keeps `User:` and
`Assistant:`. A wiki writes the author into each chat file's front matter (see
[A shared wiki](wiki-sharing.md#a-shared-wiki)). Instead of transcripts a team bank can get each chat's
summary: see [`content`](#what-a-hindsight-sink-gets-content) below.

```bash
spine sync                                   # team: unapproved=2, "… await approval: spine approvals --sink team"
spine approvals --sink team                  # document_id  source  last_ts  n_events  status  title  (enrichment title)
spine approvals --sink team --show perplexity:3f2a…   # exactly what the bank would get
spine approve perplexity:3f2a… --sink team   # approve one or more chats
spine sync                                   # delivers them
```

- `approvals` lists the chats waiting for a decision (status `new`, or `changed`), newest first,
  each with its own title and, when it has an enrichment, that enrichment's title in
  parentheses. `--match TEXT` searches both titles and the `document_id`, `--source NAME` keeps
  one source, `--all` adds the decided chats (`approved`, `rejected`). A chat the `tags` filter
  routes elsewhere, or one still waiting for its enrichment, is not listed.
- `--show ID` prints what the sink would get: per branch the document id, `context`,
  `timestamp`, `tags` and the transcript (with `content = "summary"` the one summary document).
  `context` reads `(none)` when the sink sends none; `tags` reads `(none)` for a chat without
  tags and `(not summarized yet)` while its enrichment is not current.
- `approve` approves the chat as it is at that moment, so `--show` right before is the check of
  what you share. It sends nothing: the next `sync` delivers it. A chat still waiting for its
  enrichment is approved all the same and marked `(not summarized yet)`; the first sync
  after its enrichment is current delivers it, unless its tags then miss the sink's filter. One
  id that is unknown, deleted or excluded by the filter approves nothing (rc 2).
- A chat that grows or forks after its approval (a continued Claude Code session, say) is asked
  about again (`changed`); the version delivered before stays in the bank until you approve the
  chat again (which replaces it) or reject it.
- `spine reject ID… --sink team` marks the chat `rejected` first, then removes its documents from
  this sink only (`rejected <id>: removed from team`); the SSOT and the other sinks keep it. The
  removal runs on every reject, also for a chat never delivered: documents the bank does not
  have count as done, and so does a bank Hindsight has not created yet. If it fails (for example while
  Hindsight still extracts an async upload of the chat), reject prints `removal failed: <reason>`
  and ends with rc 2; the chat stays rejected, and running the same `reject` again retries the
  removal. A sink that cannot delete (the radar) keeps its copy and says so. A rejected chat that
  changes later is asked about again.
- `spine delete` removes a chat from the SSOT and from every sink, the team bank included, and
  drops its approvals ([Deleting a chat](deleting.md)). Neither reaches what Hindsight's
  Knowledge Pages and Mental Models took from the chat before (see deleting.md, "What deletion
  does not reach").
- A `sync` that was already running when `reject` (or `delete`) ran can still finish its upload
  afterwards, which puts the chat back into the bank. If a sync was running, run `reject` (or `delete`) again once it finished; later
  syncs never deliver a rejected chat.

`approvals`, `approve` and `reject` need `--sink NAME`, a sink with `approval = "manual"` (else
rc 2). For a sink with a `tags` filter they print the tag list's warnings as `sync` does and end
with rc 2. `approve` and `reject` write a run record, `approvals` does not. The approvals live in
the SSOT file and are **not part of `spine export`**: after an `import` into a fresh database
nothing reaches the team bank until you approve it again.

## What a Hindsight sink gets: `content`

`content` on a Hindsight sink sets what its bank gets of a chat:

- **`chat`** (the default): one transcript per branch.
- **`summary`**: one document per chat, with the id `<chat id>#summary`. Its text is the chat
  file of the [home wiki](wiki-sharing.md#the-home-wiki) without its front matter: the summary you read
  and correct there. Its `context` is `Summary of a conversation between Ada Example ("User") and
  an AI assistant: <title>` (with `with_author`; else `between a user and an AI assistant`), its
  timestamp the chat's newest turn, its tags the chat's tags.

```toml
[sinks.team]
provider    = "hindsight"
hindsight   = "server"
bank        = "team"
content     = "summary"       # one document per chat: the home wiki's summary
approval    = "manual"        # you approve exactly the text the bank gets
with_author = true
```

Why `summary` suits a team bank: the bank gets decisions and facts with less of a chat's noise,
and you approve exactly the text it gets. It loses most of the explanatory knowledge (the why and
how of a long chat), so your own bank keeps `chat`. The trial behind this is in
[the research note](superpowers/specs/2026-11-14-hindsight-summary-recherche.md) (German).

- **Config errors** when `spine.toml` is loaded: a summary sink without a wiki sink, one that
  shares its bank with another sink, and one without a `tags` filter within the home wiki's when
  the home wiki has a filter.
- **Errors of a run:** without `[enrich]`, and when the home wiki's repo is missing, `sync` skips
  the summary sink (rc 2) and runs the others.
- **Waiting for the home wiki.** A chat goes out only once the home wiki has its chat file for
  the chat as it is now; until then it waits on the sink's retry list, as in another wiki (see
  [Chats that wait for the home wiki](wiki-sharing.md#chats-that-wait-for-the-home-wiki)). `sync` runs
  the home wiki first, so one run writes the file and sends it. `approvals --show` names what the
  chat waits for, and `approve` marks such a chat `(not in the home wiki yet)`.
- **Corrections.** At the end of every run the sink sends again every delivered chat whose chat
  file in the home wiki changed (a correction by hand), without a new approval; ` synced=<n>` at
  the end of its summary line counts them. Each one prints a line
  `[i/n] <document_id> -> <items> items sent again` when Hindsight has answered (`i` of the `n`
  chats compared; a chat left alone prints none), so a pass that sends many again, after a
  change to every chat file, shows how far it is. A chat that grew and is not approved again keeps its
  old document. When the bank's documents cannot be listed, the sink ends with
  `FINISH FAILED: cannot sync from the home wiki: <reason>` (rc 2); this run's deliveries stay.
  The comparison takes the text as Hindsight stores it: Hindsight drops control characters (all
  below U+0020 but tab, line feed and carriage return, and DEL), so a summary that quotes one is
  not sent again on every run.
- **`async_sources`** works as on a chat sink: the chats of those sources go out last, and
  Hindsight extracts them in the background. While it does, the bank's listing still shows the
  summary's old hash, so the correction pass leaves alone every document with an open (pending
  or processing) operation and compares it in the next run after Hindsight has finished. It
  lists the open operations first, then the documents; when the operations cannot be listed, the
  run ends with `FINISH FAILED: cannot sync from the home wiki: cannot list open operations: …`
  as above. Deleting and rejecting wait for open operations as for a chat sink.
- **Deleting and rejecting** a chat remove both its summary document and every transcript the
  bank holds, whatever `content` the sink has now.
- **Switching an existing bank** from `chat` to `summary` keeps its transcripts and adds a
  summary only for the chats that change afterwards (the bank's cursor is past the others). Use
  a new bank, whose cursor starts at 0.
- **Two instances, one bank.** Two instances that hold the same chats (two copies of one SSOT),
  each with a summary sink on the same bank, would overwrite each other's version on every run;
  neither can see the other's configuration. Another member's chats have other ids and are left
  alone.

## A bank that must exist first: `create_bank`

Hindsight creates a missing bank on the first delivery, with its default settings: no missions,
no entity labels, no directives, no mental models. The facts it extracts then follow those
defaults, and setting the bank up afterwards does not change what is extracted already. To set a
bank up first (for example by importing its template into Hindsight), give its sink
`create_bank = false`:

```toml
[sinks.full]
provider    = "hindsight"
hindsight   = "server"
bank        = "spine_full"
create_bank = false           # deliver only into a bank that exists
```

- **While the bank is missing**, `sync` and `run` skip this sink before they send anything:
  `sink 'full': bank spine_full does not exist (create_bank = false): create it in Hindsight
  first, e.g. import its template` (rc 2). The other sinks run. The sink's cursor stays, so once
  the bank exists the next sync delivers everything, without `--replay`.
- **`spine check`** says `fail` for such a sink while its bank is missing; for a sink that may
  create its bank (the default), the missing bank is a `warn` that names the default settings.
- **Deleting and rejecting** a chat need no bank: a bank that does not exist holds nothing.
- In the app it is the box **Do not create the bank** on the bank's form (settings, page
  Sinks, card Hindsight).

## The radar (experimental)

The radar sink may change or be removed in any release without notice. It sends each branch's
own turns (role `user`, attachments left out) to `POST <base_url>/intake`; the radar skips a turn it already stores, so
sending again is harmless. `bank` only names the sync cursor. A radar sink cannot delete, so
`spine delete` and `spine reject` leave its copy, and `spine check` does not reach it (`skip`).

## Wikis

A sink with `provider = "wiki"` writes one Markdown file per chat into a git repo and, where it
maintains pages, one page per topic through the `[enrich]` LLM; on a forge (Forgejo, GitLab or
GitHub, its connection `wiki = "<name>"`) it pulls before every run and publishes after it. It
needs `[enrich]` and takes `repo` instead of a server and `bank`; `approval = "manual"` works as
for a Hindsight sink. A wiki sink needs the top-level `author`; `with_author` is an error there.
Who builds the topic pages is a setting in the wiki's `_meta/wiki.toml` (see
[The wiki](wiki.md#approval-and-the-wikis-settings)). Every wiki has that file with a valid
maintainer; a wiki without it does not run. With several wikis one is the
[home wiki](wiki-sharing.md#the-home-wiki), which every other wiki and every summary bank copies
from. See [The wiki](wiki.md).

### Facts

A wiki whose `_meta/wiki.toml` has `facts` in `accepts` takes the confirmed hard facts of the
chats it gets: every instance writes its author's facts into `_facts/<author>.json`, and the
maintainer's instance routes them to the wiki's human pages and asks the `[enrich]` LLM per page
for exact edits, kept as proposals the maintainer confirms or rejects. The wiki sink takes
`max_chat_age_days` (default 30) for it. See [Facts](facts.md).

## Checking the setup: `spine check`

`spine check` tells whether the configuration works and what it reaches, before a run finds out.
It changes nothing: it opens the database read-only (a missing one is not created, the file
itself is not altered; beside it SQLite may leave the `-shm` and an empty `-wal` side files of
its WAL mode), only lists
the sources, sends each service read-only requests (each bounded by a timeout; the LLM endpoint
also a few tiny test questions), reads a wiki's `origin` from git's configuration (no fetch, no
commit, no push) and writes no run record.

```bash
spine check                      # everything
spine check --ssot --sources     # the database and the [[sources]] entries
spine check --enrich             # the tag list and [enrich]
spine check --sink main --sink team
```

It prints one line per check as soon as that check ends, `<status>  <subject>: <detail>`, then
`all checks passed` or `<n> problem(s)`:

```text
ok    db: 1520 chats
ok    source claude-code /Users/ada/.claude/projects: 312 files
fail  source perplexity knowledge/perplexity: missing
ok    tags: 7 tags (own 5, wiki 'wiki' 2)
ok    [enrich]: reachable; model qwen3 listed; answers directly
warn  sink 'team': bank team does not exist yet: the first delivery creates it with Hindsight's default settings (no missions, entity labels or directives); import its template first, or set create_bank = false
ok    sink 'wiki': can push to main
ok    sink 'notes': no token: pushes go with your own git credentials, whose push rights cannot be checked without a token
1 problem(s)
```

- **`db`**: the number of chats, `not created yet; the first run creates it`, or why the file
  cannot be used.
- **`source <format> <path>`**: the path as written, read as `spine ingest` reads it: `1 file`,
  or the number of files its format finds in the folder; `missing`, or why it cannot be read.
- **`tags`** (only with `[enrich]`): the size of the effective tag list, then of your own list
  and of each wiki's `_meta/tags.txt`. A wiki left out of it and a `tags` filter naming a tag
  in no list make it a `warn`; your own list or the home wiki's file that cannot be read or is
  invalid, a `fail`.
- **`[enrich]`**: the tag list, the prompts, the list of ways to turn thinking off, the key's
  source and the endpoint (`GET <base_url>/models`), the first failure ending it; `skip` without
  `[enrich]`. Then a test question tells whether the model thinks first and what turns that off:
  see [Thinking models](enrichment.md#thinking-models).
- **`sink '<name>'`**: the sink built as a sync builds it (its key or token read, a wiki's repo
  there, and the home wiki's repo for a sink that copies from it), then a Hindsight bank's
  document listing (while the bank does not exist yet `warn`, or `fail` with
  [`create_bank = false`](#a-bank-that-must-exist-first-create_bank)) or a wiki's forge: whether
  `origin` is exactly its connection's `web_url` + `.git` and whether the token may push to
  `branch` (`can push to main`). Spine pushes straight to it, so a token that cannot push there
  fails, protected or not (`main is protected and the token cannot push to it (spine pushes
  straight to main: give the token push rights there)`). GitHub does not say whether a branch
  protection takes the push (one without a required pull request does), so a protected branch
  there is a `warn` (`main is protected: spine cannot tell if this token may push; a rejected
  push will say so …`); only for an admin does spine read whether the rule leaves admins out
  (`ok`) or not (`fail`). Without a token git pushes with your own credentials, which the
  forge's API cannot see (`ok` with `no token: …`; a protected branch is a `warn`). A wiki
  without a forge is `local repo`; the radar is `skip`. Then a wiki's `_meta/wiki.toml`:
  missing or invalid fails (the wiki does not run); `pages built by <maintainer>` or `no topic
  pages (pages = false)` when this instance does not build its pages.
- **A wiki with a forge whose repo is not cloned yet** fails, since a run fails without it, but
  asks the forge already whether it shows the repository, whether the token may push to it, and
  whether the repository is empty or has `branch`. While all that is in place, cloning is the
  next step: `wiki repo <repo> does not exist (run spine wiki init); the forge is ready: …`. The
  forge reports the user's permission on the repository, not the token's scopes, so a read-only
  token can look like one that can push. See [A forge](wiki-forges.md#a-forge-forgejo-gitlab-github).

`warn` (fine, but worth a note) and `skip` (nothing to check) are no problems: rc 0. Any `fail`
ends it with rc 2. No line holds a key or a token: a message names a secret's source
(`api_key_env SPINE_KEY is not set`), never its value.
