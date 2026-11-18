# Sinks and routing

## Area routing into separate banks

With `[enrich]` configured (see [Enrichment](enrichment.md)), a delivery carries the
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

A `tags` filter names areas of the effective area list, `[enrich] areas` merged with the
`_meta/areas.txt` of every wiki (see
[The areas a wiki brings along](wiki.md#the-areas-a-wiki-brings-along-_metaareastxt); the keys
stay `tags` and `include_untagged`, because the areas arrive as Hindsight tags);
`include_untagged = true` also takes the chats whose enrichment has no area. A sink with a filter
**defers** a conversation until its enrichment is current, because the sync cursor advances
unconditionally and an enrichment appends no events — routing by stale or missing areas would
mis-route a conversation for good. A filter therefore needs `[enrich]`: without it, `sync`
prints `sink '<name>': needs areas from the enrichment but no [enrich] is configured (non-LLM
mode)`, skips that sink (rc 2) and still runs the others. The same holds for an area list that
cannot be read or is invalid (your own, or the home wiki's `_meta/areas.txt`): only the sinks
with a filter report it; the others still run, and a Hindsight sink among them still waits for
the enrichment. A filter that names an area in no list
(a typo, or an area a team took out of its wiki's list) is only a warning: `sync` prints
`WARNING: sink '<name>': tags filter names area(s) in no area list: medical`, records it in the
run log (under `warnings` and as the sink's `stale_tags`) and ends with rc 2, but the sink runs and filters as written.
When a sink it syncs has a filter, `sync` first warns about every wiki whose areas are left out
of the list (its working copy missing, or another wiki's file unreadable or invalid; rc 2).
Each sink keeps its own cursor, keyed by
`(provider, namespace)`, the namespace being its bank (for a wiki, its repo's resolved path) — so
give every sink a distinct bank (two sinks sharing a bank share a cursor, and `sync` warns; when
one of them has `approval = "manual"` or `content = "summary"` it is a config error; two wikis on
one repo are a config error too). `sync`/`run` hit every sink by default, in the order of
`spine.toml` but the home wiki first (see [Several wikis](wiki.md#several-wikis)); `--sink NAME`
targets one. With more than one sink defined, the override flags (`--bank`, `--tags`, …) require
`--sink NAME`, since they patch a single sink. `run` checks every error of this choice of sinks
before it reads anything in: an unknown `--sink`, a `--sink` without any `[[sink]]`, an override
flag without `--sink` among several sinks, or `--provider` next to a `[[sink]]` (below) ends it
there (`run: unknown --sink 'nope'; defined: main`, rc 2).
Every `[[sink]]` names its `provider`. When `spine.toml` is loaded, it checks which keys that
provider takes (`[[sink]] 'main': not taken by provider 'hindsight': repo; valid: …`, rc 2) and
that `base_url` and `bank` are non-empty strings, the `base_url` an address
`http(s)://host[:port][/path]` without a user or password (`[[sink]] 'main': base_url must not
hold a user or password (an address http(s)://host[:port][/path])`; the message never repeats
the URL; `[enrich] base_url` and `--base-url` likewise). A Hindsight or radar sink's key never stands in
`spine.toml`, so the file can be passed on (say, to a colleague who helps) without it:
`api_key_file` names the file that holds it (relative to the config file's directory, e.g.
`secrets/main.key`), `api_key_env` instead the environment variable; each a non-empty string,
not both. The key is read when the sink is built; a source that is missing, empty or unreadable,
or that holds more than one word, is that sink's error and names the source, never the key
(`sink 'main': the api_key file '/…/secrets/main.key' cannot be read (No such file or
directory)`, rc 2). `--api-key` replaces it (the file is then not read). `--provider` is for a
sync from flags alone; next to a `[[sink]]` it is an error, even when it repeats the configured
provider (`sync: --provider applies only without a [[sink]] in spine.toml (every [[sink]] names
its provider)`, rc 2). The other override flags still patch the sink they target; one its provider
does not take is an error (`sink 'wiki': provider 'wiki' does not take --bank`, rc 2).

If nothing is enriched yet, sync defers everything and warns ``<n> conversation(s) wait for a
current enrichment and none were pushed — run `spine enrich` (or `run --enrich`).`` (it is not
treated as a failure). A chat that grows after it was delivered waits again until it is
re-enriched; then the grown chat goes out with its new areas. A changed area list (or `language`,
or model, or a prompt file) re-enriches nothing by itself: run `spine enrich --all`, then
`spine sync --replay --sink NAME` — a new enrichment of an *unchanged* chat appends no events, so
an incremental sync does not pick it up. Delivering a chat twice is harmless (the sink replaces it on its `document_id`).
Adding a filtered sink never retracts already-pushed conversations (the sink is cleanup-only);
point it at a fresh bank — or `sync --replay` to rebuild — for clean routing.

## Sharing chats with a team bank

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

`with_author = true` needs the top-level `author` and works with `provider = "hindsight"` and
`provider = "wiki"` only (anywhere else it is a config error, rc 2). On Hindsight it replaces
only the document's `context`, the transcript stays `User:`/`Assistant:`; a wiki sets the line
`author: "<author>"` in the front matter of every chat file it writes. Sinks without
`with_author` ignore `author`. Instead of the transcripts, a team bank can get each chat's
summary from your own wiki: `content = "summary"`, see
[What a Hindsight sink gets](#what-a-hindsight-sink-gets-content).

The workflow:

```bash
python -m spine sync                                    # team: unapproved=2, "… await approval: spine approvals --sink team"
python -m spine approvals --sink team                   # document_id  source  last_ts  n_events  status  title  (enrichment title)
python -m spine approvals --sink team --show perplexity:3f2a…   # exactly what the bank would get
python -m spine approve perplexity:3f2a… --sink team    # approve one or more chats
python -m spine sync                                    # delivers them
```

- `approvals` lists the chats waiting for a decision (status `new`, or `changed`), newest first,
  and ends with `<n> open for team`. A chat's line ends in its own title, as in `spine docs` (the
  one it has where it was made, e.g. in claude.ai or Claude Code), and, when it has an enrichment (current or not), that
  enrichment's title in parentheses. `--match TEXT` searches both titles and the `document_id`
  (any case), `--source NAME` keeps one source; `--all` adds the decided chats (`approved`,
  `rejected`). A chat a `tags` filter routes elsewhere, or one still waiting for its enrichment,
  is not listed.
- `--show DOCUMENT_ID` prints what the sink would get, one block per branch: the document id,
  `context` (with the author; `(none)` when the sink gets none), `timestamp`, `tags` (the chat's
  areas; `(none)` without any, `(waiting for the enrichment)` while its enrichment is not
  current) and the transcript. With `content = "summary"` it is the one summary document (see
  below).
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
  its documents are removed from **this sink only** (`rejected <id>: removed from team`) — in a
  Hindsight bank its branch documents and its summary document, whatever `content` the bank has
  (see below); the SSOT and the other sinks keep it. The removal runs on every reject, also for a
  chat that was never delivered (documents the bank does not have count as done, and so does a
  bank Hindsight has not created yet). If it fails —
  Hindsight refuses while it is still extracting an async upload of the chat — reject prints
  `removal failed: <reason>` and rc 2; the chat stays rejected, so no sync delivers it, and
  running the same `reject` again retries the removal. A sink that cannot delete reports
  `cannot delete; a delivered copy stays`. A rejected chat that changes later is asked about
  again (`changed`). The team bank's Knowledge Pages and Mental Models keep what they took from
  the chat until their next update — the same limit as for deleting (see "What deletion does
  not reach" under [Deleting a chat](deleting.md)).
- `spine delete` removes a chat from the SSOT and from every sink, the team bank included, and
  drops its approvals (see [Deleting a chat](deleting.md)).
- A `sync` that was already running when `reject` (or `delete`) ran can still finish its upload
  afterwards, which puts the chat back into the team bank. If a sync was running, run `reject`
  (or `delete`) again after it finished; later syncs never deliver a rejected chat.

`approvals`, `approve` and `reject` take `--sink NAME` (required) and no sink flags; a sink with
`approval = "auto"` is an error (rc 2). For a sink with a `tags` filter they first print the
area list's warnings as `sync` does (`WARNING: …`: a wiki whose areas are left out, areas of the
filter in no list), do their work all the same and end with rc 2. `approve` and `reject` write a
run record (the sink and the chats; for `reject` also the chats whose removal failed), `approvals`
does not.
The approvals live in the SSOT file next to the sync cursors and are **not part of
`spine export`**: after a rebuild from a dump (`import` into a fresh database) nothing reaches the
team bank until you approve it again.

## Your own wiki

A `[[sink]]` with `provider = "wiki"` writes one Markdown file per chat into a local git repo,
maps the chats' topic labels onto topics, writes one page per topic through the `[enrich]` LLM
(an index and a review view included), commits once per run and gives `spine enrich` its topic
vocabulary; with a forge (Forgejo or GitLab) it pulls before every run and publishes after it,
pushed or as a pull request (on GitLab a merge request). It needs `[enrich]` and takes `repo`
instead of `base_url` and `bank`; `approval = "manual"` and `with_author = true` work for it as
for a Hindsight sink. There may be several wiki sinks: one is your own, the home wiki
(`home = true`), local on your computer without a forge and without pages (the
[app](app.md#starting) sets it up), and every other one — your wiki with pages on a forge, a
wiki you share with colleagues — copies its chat files from it (see
[Several wikis](wiki.md#several-wikis)). See [The wiki](wiki.md).

## What a Hindsight sink gets: `content`

`content` at a Hindsight `[[sink]]` sets what the bank gets of a chat:

- **`chat`** (the default): one transcript per branch, as above.
- **`summary`**: one document per chat, with the id `<chat id>#summary`. Its content is the chat
  file of the home wiki, the local one on your computer, without the front matter (see
  [Several wikis](wiki.md#several-wikis)): the summary you read and correct there, with LF line
  ends and trimmed. Its `context` is
  `Summary of a conversation between Ada Example ("User") and an AI assistant: <title>` (the
  top-level `author`, with `with_author = true`; without it, `between a user and an AI
  assistant`). Its `timestamp` is the chat's newest turn and its tags are the chat's areas, as
  for `chat`.

```toml
[[sink]]
name        = "team"
provider    = "hindsight"
base_url    = "http://HOST:PORT"
bank        = "team"
content     = "summary"       # one document per chat: the home wiki's summary
approval    = "manual"        # you approve exactly the text the bank gets
with_author = true
```

Why `summary` suits a team bank: the bank gets decisions and facts with less of a conversation's
noise, and you approve exactly the text it gets. But it loses most of the explanatory knowledge
(the why and how of a long chat), and Hindsight's own advice is to retain the richest form there
is, so your own bank keeps `chat`. The trial behind this is in
[the research note](superpowers/specs/2026-11-14-hindsight-summary-recherche.md).

- **When `spine.toml` is loaded**, these are config errors (rc 2): a summary sink without a wiki
  sink (`[[sink]] 'team': content = "summary" needs a wiki sink (its summaries are the chat files
  of the home wiki)`); one that shares its bank with another sink (`… same provider and bank as
  'main'; a sink with content = "summary" needs a bank of its own`); `async_sources` on it (`…
  async_sources is not used with content = "summary" (a summary is sent synchronously)`); and
  areas outside the home wiki's: when the home wiki has a `tags` filter, the summary sink needs
  one within it, as another wiki does (`… the home wiki 'home' takes only the areas ai, homelab;
  give this sink a tags filter within them`).
- **Errors of the run.** Without `[enrich]` (the non-LLM mode), `sync` skips it with
  `sink 'team': needs summary from the enrichment but no [enrich] is configured (non-LLM mode)`,
  rc 2, and still runs the other sinks; so it does when the home wiki's repo is missing
  (`sink 'team': the home wiki 'home': wiki repo … does not exist (run spine wiki init)`).
- **Waiting for the home wiki.** A chat goes out only once the home wiki has its file for the
  chat as it is now. Until then it waits on the sink's retry list (`deferred`), with a warning
  when the run sent nothing, as in another wiki (see
  [Chats that wait for the home wiki](wiki.md#chats-that-wait-for-the-home-wiki)). `spine sync`
  and `spine run` run the home wiki first, so one run writes the file and sends it.
- **Corrections.** At the end of every run, the sink replaces the document of every delivered
  chat whose chat file in the home wiki changed (a correction by hand), without a new approval,
  as another wiki does: ` synced=<n>` at the end of its summary line counts those chats. A chat
  that grew and is not approved again keeps its old document. When the bank's documents cannot
  be listed, the sink ends with `FINISH FAILED: cannot sync from the home wiki: <reason>`, rc 2;
  this run's deliveries stay.
- **`spine delete`** and **`spine reject <id> --sink team`** remove the chat's summary document
  and every transcript of the chat the bank still holds from `chat`. It works the other way
  round too: a `chat` sink removes a chat's summary document along with its transcripts.
- **`spine approvals --sink team --show <id>`** prints exactly that document, or what the chat
  waits for (`(waiting for the enrichment: …)`, `(waiting for the home wiki: <id>: no chat file
  in the home wiki yet)`); `spine approve` marks a chat that waits for the home wiki
  `(waits for the home wiki)`.
- **Switching an existing bank** from `chat` to `summary` keeps its transcripts and adds a
  summary only for the chats that change afterwards: the bank's cursor is past the others. Use
  a new bank; its cursor starts at 0. Either way round, deleting or rejecting a chat removes
  both its transcripts and its summary document from the bank.
- **Two instances, one bank.** Two instances that hold the same chats (one person with two
  copies of an SSOT), each with a summary sink on the same bank, would send their own version
  over the other's on every run. The rule of a bank of its own cannot see that: one instance
  does not see the other's configuration. A colleague's chats have other ids and are left alone.

## Checking the setup: `spine check`

`spine check` tells whether the configuration works and what it reaches, before a run finds
out. It changes nothing: it opens the database read-only (a missing one is not created; the
database file itself stays byte-identical, though SQLite's read-only open of a database in WAL
mode may create its `-shm` and `-wal` side files), only lists the sources (a single file is
opened for reading), builds the sinks without the enrichment store, sends each service at most
one GET (each bounded by a timeout), and the LLM endpoint after its GET a few tiny test
questions (see below), reads a wiki's origin from git's configuration (no fetch, no commit, no
push), and writes no run record.

```bash
spine check                      # everything
spine check --ssot --sources     # the database and the [[knowledge]] entries
spine check --enrich             # the area list and [enrich]
spine check --sink main --sink team
```

`--db PATH` and `--config PATH` work as for every command. It prints one line per check,
`<status>  <subject>: <detail>`, each as soon as its check ends (a service that does not answer
takes up to its timeout), then `all checks passed` or `<n> problem(s)`:

```text
ok    db: 1520 chats
ok    source claude-code /Users/ada/.claude/projects: 312 files
fail  source perplexity knowledge/perplexity: missing
ok    areas: 7 areas (own 5, wiki 'wiki' 2)
ok    [enrich]: reachable; model qwen3 listed; answers directly
warn  sink 'team': bank team does not exist yet (the first delivery creates it)
ok    sink 'wiki': main is protected: changes go as pull requests
ok    sink 'notes': no token: pushes go with your own git credentials (not checked)
1 problem(s)
```

- **`db`**: the number of chats, `not created yet; the first run creates it`, or why the file
  cannot be used.
- **`source <format> <path>`**: the path as written, read below the config file's directory (as
  `spine ingest` reads it): `1 file` (opened once), or the files its format's search pattern finds in the folder;
  `missing`, or why it cannot be read (`cannot be read (Permission denied)`).
- **`areas`** (before `[enrich]`, only with `[enrich]`; part of `--enrich`): the effective area
  list, as `<n> areas (own <n>, wiki '<name>' <n>, …)`: its count, then that of your own list
  and of each wiki whose `_meta/areas.txt` brings areas, its list's count (see
  [The areas a wiki brings along](wiki.md#the-areas-a-wiki-brings-along-_metaareastxt)). A wiki
  left out of it and a `tags` filter naming areas in no list make it a `warn`, each after `; `
  (the sink still runs); your own list, or the home wiki's file, that cannot be read or is
  invalid is a `fail`.
- **`[enrich]`**: the area list, the prompts, the list of ways to turn thinking off, the key's
  source and the LLM endpoint (`GET <base_url>/models`), the first failure ending it; `skip`
  without `[enrich]`. Then a test question tells whether the model thinks first and, if so,
  which setting turns it off (`answers directly`, `thinks first; turn it off with [enrich]
  extra_body = {…}`, …; a line `thinking-setting: {…}` for the app follows a recommended
  setting): see [Enrichment](enrichment.md), "Thinking models".
- **`sink '<name>'`**: the sink built as a sync builds it (its key or token read, a wiki's repo
  there, for a sink that copies from the home wiki also the home wiki's repo), then a Hindsight
  bank's document listing (`warn` while the bank does not exist yet), a wiki's forge (origin is
  the repository `web_url` names; then, by the forge's answer for the token on `branch`:
  `can push to <branch>`; `<branch> is protected: changes go as pull requests`; a token that
  may not push to a branch that is not protected fails, `the token cannot push to <branch>`.
  Both forges answer 404 for a branch that does not exist yet, and for any branch of a
  repository that does not exist or that the token cannot see (on GitLab a missing project's
  404 is confirmed on gitlab.com, one the token cannot see answers 404 by GitLab's
  documentation), so on both the repository is asked then: one the forge does not show fails,
  `the forge shows no repository you/wiki to this token (HTTP 404: it does not exist, or the token has no access) (check the token in token_env SPINE_WIKI_TOKEN)`.
  With `mode = "pr_only"` the branch's rights do not matter, but spine pushes its branch
  `spine/<name>` into the repository, so the token must be allowed to push there:
  `changes go as pull requests (mode pr_only)`, else
  `the token cannot push to you/wiki: it needs write access to this repository (check the token in …)`.
  Without a token git pushes with your own credentials, which the forge's API cannot see (to
  it you are an anonymous user, who may push nowhere and sees no private repository):
  `no token: pushes go with your own git credentials (not checked)`. A wiki without a forge is
  `local repo`. The radar has no check (`skip`).
- **A forge wiki whose repo is not there yet** (before `spine wiki init`) fails, since a run
  fails without it, but asks the forge already: the repository, then the branch by name
  unless the repository is empty (and only when the branch is missing the list of branches).
  While all is in place cloning is the next step:
  `wiki repo <repo> does not exist (run spine wiki init); the forge is ready: you/wiki has branch 'main', the token can push`
  (`you/wiki empty` for an empty repository; in `mode = "pr_only"`
  `…, the token can push, changes go as pull requests (mode pr_only)`; without a token the
  right to push is not asked: `…, no token: pushes go with your own git credentials (not checked)`).
  On GitLab the first push into an empty project may still be refused for a Developer
  (gitlab.com protects the initial branch; the API does not show it), see
  [A forge](wiki.md#a-forge-forgejo-gitlab).
  A problem that would make `spine wiki init` fail as well is the line alone, without
  `(run spine wiki init)`: the forge shows no repository to the token (as above), the token
  cannot push to it (also in `mode = "pr_only"`), the repository has commits but not `branch`
  (its branches named, as `spine wiki init` names them), a refused token (the forge's error
  with the same hint), any other error of the forge, or a token that cannot be read. Without
  a token, a repository the forge does not show to an anonymous user may still be yours (git
  clones with your own credentials):
  `wiki repo <repo> does not exist (run spine wiki init); the forge was not checked: it shows no repository you/wiki without a token (git uses your own credentials)`.
  Whether the token may push is its user's permission on the repository, as the forge reports
  it; the API does not show a token's scopes, so a token whose scope is read-only can still
  look like one that can push.

`warn` (fine, but worth a note) and `skip` (nothing to check) are no problems: rc 0. Any `fail`
ends it with rc 2. No line holds a key or a token: a message names a secret's source
(`api_key_env SPINE_KEY is not set`), never its value.
