# The wiki

The wiki sink writes your chats into a git repo as Markdown: one chat file per chat, made from
its [enrichment](enrichment.md) (title, summary, the user's questions, decisions, state changes,
rejected options, open questions), and, in a wiki that maintains pages, the chats' topic labels
mapped onto topics, one page per topic that the LLM writes as a summary of the chats' summaries, an entry page, an index and a review view, all in one commit
per run, in the [language](wiki-pages.md#languages) you choose for it. With a
[forge](wiki-forges.md#a-forge-forgejo-gitlab-github) it pulls the forge's branch before every run and publishes after
it, pushed straight to the branch. Besides the sync cursor and the retry list in the SSOT, which are
keyed by the repo's path, and, for a wiki with `approval = "manual"`, its approvals (kept in the
SSOT by sink name), the repo is the wiki's whole state.

A wiki needs `[enrich]`: the chat files are made from the enrichments and the pages are written
by its LLM; in return the wikis give the enrichment its topic vocabulary. Spine writes any number
of wikis; exactly one of them is the [home wiki](wiki-sharing.md#the-home-wiki), where the summaries are made
and corrected, and every other wiki copies its chat files from it.

Every key and its default: [`spine.toml.example`](../spine.toml.example).

This page sets a wiki up and covers its switches, deleting and the run log. The rest has
files of its own: [the wiki's files](wiki-files.md) (the repo, chat files, topics, the
vocabulary), [topic pages and languages](wiki-pages.md), [several wikis](wiki-sharing.md)
(the home wiki, a shared wiki, tags) and [a forge](wiki-forges.md) (Forgejo, GitLab,
Thalamus).

- [Setting it up](#setting-it-up) · [`spine wiki init`](#spine-wiki-init)
- [The repo](wiki-files.md#the-repo): [pages and their authors](wiki-files.md#pages-and-their-authors), chat files, [`spine wiki edit`](wiki-files.md#correcting-a-summary-spine-wiki-edit),
  the end of a run
- [Topics](wiki-files.md#topics) and [topic pages](wiki-pages.md#topic-pages) · [Languages](wiki-pages.md#languages)
- [The vocabulary for the enrichment](wiki-files.md#the-vocabulary-for-the-enrichment)
- [Several wikis](wiki-sharing.md#several-wikis): [the home wiki](wiki-sharing.md#the-home-wiki), a shared wiki, the tags a
  wiki brings along
- [Approval and the wiki's settings](#approval-and-the-wikis-settings)
- [A forge (Forgejo, GitLab, GitHub)](wiki-forges.md#a-forge-forgejo-gitlab-github)
- [Deleting a chat](#deleting-a-chat) · [The run log](#the-run-log) ·
  [Reading the wiki through Thalamus](wiki-forges.md#reading-the-wiki-through-thalamus)

## Setting it up

The [local app](app.md) sets up a home wiki by itself once `spine.toml` has `[enrich]`: when no
wiki sink has `home = true`, it adds this sink, and it makes the repo with
`spine wiki init --sink home --pages no` (chat files only: no topic pages):

```toml
[sinks.home]
provider       = "wiki"
repo           = "wikis/home"    # relative paths are anchored to the config file's directory
home           = true
```

Without the app, write the sink yourself and run `spine wiki init` (it also writes the wiki's
[settings](#approval-and-the-wikis-settings), `_meta/wiki.toml`). Then:

```bash
spine enrich                    # the chat files are made from the enrichments
spine sync --sink home
```

A wiki with topic pages, local or on a forge, is then usually a further wiki sink (see
[Several wikis](wiki-sharing.md#several-wikis) and [A forge](wiki-forges.md#a-forge-forgejo-gitlab-github)).

- `repo` is required, and must be the top of a git work tree. A folder inside another repo (the
  pipeline's checkout, a dotfiles repo in your home) is refused, because the commit would land in
  that repo: `sync` reports `sink 'wiki': wiki repo … is not the top of a git work tree (it lies
  inside …)`, skips the wiki (rc 2) and still runs the other sinks. A repo that does not exist is
  skipped the same way, with `(run spine wiki init)`.
- A key the wiki does not take (`bank`, say) is an error when `spine.toml` is loaded, and so is a
  wiki key on another provider.
- Without `[enrich]`, `sync` skips the wiki: `sink 'wiki': needs the enrichment but no [enrich]
  is configured (non-LLM mode)`, rc 2. With it, a chat gets its file
  once its enrichment is current.
- A template or prompt that cannot be read or is invalid, and, for a wiki that maintains pages,
  an LLM key that cannot be read, skip the wiki before anything is written (rc 2); the other
  sinks still run.
- The sync cursor is keyed by the repo's path: another `repo` starts from the first chat.

During a run, `sync` prints a line for every page the LLM folds or rebuilds and every split
check (`page homelab/caddy: fold (2 chats)`, `page homelab/caddy: split check (40 chats)`).
After the summary line come a `PAGE FAILED <topic>: <reason>` line for every page that failed,
then the wiki's counts:

```text
  finish: chats_new=3 chats_rewritten=1 chats_unchanged=0 chats=212 unreadable=0 topics=18 candidates=140 pages=18 pages_new=1 pages_folded=4 pages_rebuilt=0 pages_deleted=0 pages_failed=0 splits=0 page_calls=6 page_repairs=0 page_input_tokens=41210 page_output_tokens=9876 committed=True
```

- `chats_*` are this run's chat files (written, rewritten, left as they were); a wiki that copies
  from the home wiki adds `chats_synced` (see [The home wiki](wiki-sharing.md#the-home-wiki)). `chats` are the
  readable chat files in the repo, `unreadable` the others, `topics` the promoted and dormant
  topics, `candidates` the rest.
- `pages` are the topic pages after the run; `pages_new`, `pages_folded` and `pages_rebuilt` the
  pages written in it, `pages_deleted` those of topics that lost their page, `pages_failed` those
  that failed, `splits` the pages split into subpages.
- `page_calls`, `page_input_tokens` and `page_output_tokens` are what the pages cost (repair
  rounds included; the tokens are 0 when the endpoint reports no usage). Many `page_repairs` say
  the page prompt asks for something the model gets wrong.
- With a forge, `pushed` and `push_retries` say how the run was published (see
  [Publishing](wiki-forges.md#publishing)).
- A wiki that accepts facts adds `facts_shared` (the entries of your `_facts/<author>.json`) and,
  on the maintainer's instance, the counts of the facts run as `facts_<key>` (see
  [Facts](facts.md#the-run-log)).

A wiki whose pages this instance does not build shows only the chat counts, `committed` and what
publishing did. A page that failed makes the run end with rc 2; the next run tries it again.

### `spine wiki init`

```bash
spine wiki init                 # the home wiki
spine wiki init --sink team     # another wiki
```

sets up a wiki's `repo` and needs no `[enrich]`. Missing parent folders are made, and
`core.autocrlf` is `false` in the new repo, so no checkout rewrites line endings. A wiki without
`_meta/wiki.toml` then gets one, committed alone (`spine: wiki settings`) and published: you
(spine.toml's `author`) its maintainer, `accepts` as `--accepts LIST` says (comma-separated,
`chats` and `facts`; default `chats`), `pages` as `--pages yes|no` says (default `yes`),
`agents = false`: `wiki init: wrote _meta/wiki.toml (maintainer 'You', pages yes)`. Both options
count only for a new file: a settings file that is there (on a clone set up before, after
pulling the forge's branch) stays as it is and counts; change it with `spine wiki settings`. A
value they do not take is refused before anything is cloned (`wiki init: _meta/wiki.toml:
accepts: …`, rc 2). A wiki that takes only facts is set up with `--accepts facts` (see
[Facts](facts.md#setting-it-up)). Every wiki has a maintainer, a wiki without a Spine sink (such
as the agents' wiki, whose file is written by hand) included.

- **Without a forge** it runs `git init` there: `wiki init: created a git repository in
  /home/you/wiki`. Where git finds no identity for commits (no `user.email`, a host without a
  domain), the repo gets its own, `user.name = spine` and `user.email = spine@localhost`.
- **With a forge** it clones its connection's `web_url` + `.git` and puts the clone on `branch`: the forge's branch is checked out, an empty repository's clone is pointed at
  it before the first commit. The token reaches git only in its environment, never the remote
  URL, `.git/config` or a message: `wiki init: cloned https://git.example/you/wiki into
  /home/you/wiki`. A repository with commits but without `branch` is refused with its branches
  named and the ways out (set `branch` to one of them, create it in the forge, or use an empty
  repository). A clone the forge refuses, or a repository it does not show, says so and names
  where the token comes from, with git's last line behind it.
- A `repo` that is set up already (the top of a git work tree; with a forge, one whose `origin`
  is exactly `web_url` + `.git`) is left as it is: `wiki init: /home/you/wiki is already set up`.
  Anything else there stays untouched and is an error (rc 2): `… exists but is not a git
  repository`, or `… exists but is not a clone of you/wiki (its origin must be
  https://git.example/you/wiki.git)`.

Cloning by hand works too, with your own git credentials: `git clone
https://git.example/you/wiki.git`, the connection's `web_url` + `.git`, exactly. That is the https
address Forgejo's and GitLab's Clone buttons give; the bare address redirects on GitLab, and
spine's fetch and push follow no redirect.

A command that writes into a wiki whose `repo` does not exist says `wiki repo … does not exist
(run spine wiki init)`, and so does `spine check` (see [sinks.md](sinks.md)), also on the line of
a sink that copies from such a home wiki. For a wiki with a forge whose repo is not there yet,
`spine check` asks the forge whether the token sees the repository and may push to it, and
whether the repository is empty or has `branch`; once it is there, whether `origin` is
`web_url` + `.git` and the token may push to `branch` (spine pushes straight to it).

## Approval and the wiki's settings

Two switches of every wiki, the home wiki as well as any other:

- **`approval = "manual"`** puts the approval gate in front of the wiki, as in front of any sink
  (see [sinks.md](sinks.md)): `sync` writes only the chats approved for it.
  `spine approvals --sink wiki` lists the chats waiting, `--show <id>` prints the chat file the
  wiki would get (for another wiki, the copy of the home wiki's file with this wiki's `topics`
  line), `spine approve <id> --sink wiki` lets the next sync write it, and
  `spine reject <id> --sink wiki` keeps it out and removes its file (see
  [Deleting a chat](#deleting-a-chat)). A chat whose enrichment is not current yet shows
  `(not summarized yet: …)`: approve after `spine enrich`, or you approve a summary
  nobody has seen.
- **The wiki's settings**, `_meta/wiki.toml` in the wiki itself (not in `spine.toml`):
  `maintainer` (who builds the topic pages and changes the settings), `accepts` (`chats`,
  `facts`), `pages` and `agents`. `spine wiki init` writes them; `spine wiki settings --sink
  NAME` shows them and, with `--maintainer`, `--accepts chats,facts`, `--pages yes|no` or
  `--agents yes|no`, changes, commits (`spine: wiki settings`) and publishes them, for the
  maintainer only (anyone else gets `only the maintainer '…' changes the settings of this
  wiki`). A wiki without the file does not run: `sink 'wiki': <repo>: no _meta/wiki.toml; run
  `spine wiki init``. This instance builds the pages exactly when `pages = true` and the
  maintainer is spine.toml's `author`; otherwise it writes, commits and publishes the chat
  files only, with no topic pages, no `mapping.toml`, `README.md`, `INDEX.md`, year lists,
  `review.md` or schema files, and no LLM call, and `spine wiki regen` and `relabel` refuse it
  (`this instance does not build the pages of this wiki …`). A rewritten chat file still keeps
  the labels a split gave it, from the state the maintaining instance committed. It still needs
  `[enrich]`: the chat files are the enrichment's summaries. The maintainer must be valid
  (not empty, no surrounding spaces, no `:`, not `spine`, no control characters); a wiki
  without a valid file does not run and no agent writes into it. A wiki whose `accepts` lacks
  `chats` writes no chat file, and a run that left chats out says so once (`NOTE: this wiki
  does not accept chats …`). Those chats count as delivered: once `chats` is back in `accepts`,
  only `spine sync --replay` writes their files. `spine check` names a missing or invalid
  settings file, and who builds the pages when it is another instance (`pages built by
  <maintainer>`) or nobody (`no topic pages (pages = false)`).
  With a forge a run follows the settings as its pull leaves them: what a change made
  elsewhere (on the forge, by another instance) turns off (`pages`, a kind in `accepts`, you as
  maintainer) holds for the run that pulls it; what it turns on starts with the next run. A
  settings file the pull leaves unusable stops the run (`sink 'wiki': _meta/wiki.toml: …`).
  Turning `pages` off removes nothing: the files Spine wrote while it was on (`README.md`,
  `INDEX.md`, `SCHEMA.md`, `wiki-schema.toml`, the topic pages, and `mapping.toml`,
  `paths.toml`, `candidates.md`, `review.md` and `pages/` below `_meta/`) stay as they are and
  are yours from then on. Remove the ones you do not want, by hand; keep `wiki-schema.toml` if
  Thalamus reads the wiki.

## Deleting a chat

`spine delete` (see [deleting.md](deleting.md)) removes the chat's file from every wiki, under
any of its names and in any year folder, and commits `spine: delete <n> chat file(s)`. The pages
wait for the next run, which rebuilds every page that had the chat as a source
(`source removed`). If a file under one of the chat's names cannot be read, the deletion fails
before anything is removed: fix or delete that file by hand, then re-run. If the commit fails
after the file was removed, the next sync commits the removal.

Before it deletes, `spine delete` checks each wiki's repo and, with a forge, reads the token;
with `--yes` it then pulls the forge's branch. A wiki that fails there stops the command before
it touches the SSOT or any sink; the preview names it as `wiki (cannot be reached: <reason>)`.
The removal is then published like a run, pushed to the branch. It also takes the chat's
facts out of your `_facts/<author>.json`. A publish that fails reports the wiki as failed, with
the file removed and committed; a re-run publishes it, also with nothing left to remove.

`spine reject` on a manual wiki removes the chat file the same way, from that wiki only, after a
pull; a pull that fails decides nothing. A publish that fails there prints
`rejected <id>: removed, but publish failed: …` (rc 2); running the same `reject` again publishes
the removal.

## The run log

Every wiki command writes one row into the run log (see
[architecture.md](architecture.md#run-log)), its details under `wiki`:

| Command | `wiki` holds |
|---|---|
| `spine wiki init` | `action: "init"`, `sink`, `result`: `cloned`, `created` or `present`, `settings`: `written` or `present` |
| `spine wiki settings` | `action: "settings"`, `sink`, `result`: `shown`, `written` or `unchanged` |
| `spine wiki regen` | `action: "regen"`, `sink`, and `finish` (the counts of the `finish:` line, with `page_failures` and what publishing did) or `finish_error` |
| `spine wiki relabel` | `action: "relabel"`, `sink`, and `finish` (as for `regen`, plus `relabeled`, `relabel_unchanged`, `relabel_skipped`) or `finish_error` |
| `spine wiki rewrite` | `action: "rewrite"`, `sink` (the home wiki), `since` (as given, or `null`), and `finish` (as for `regen`, plus `rewrite_skipped` and `rewrite_failures`) or `finish_error` |
| `spine wiki edit` | `action: "edit"`, `sink` (the home wiki), `document_id`, `result`: `written` or `unchanged` |

A wiki command that stops before it starts its work (a missing wiki, no `[enrich]`, a failed
pull, an invalid topic) records only the run's `error`. In `sync` and `run` a wiki is one entry
under `sinks.<name>`: the sync's counts, its failed chats and warnings, the `finish` dict as
above (with a forge also `pushed`, `push_retries` or `publish_error`) or `finish_error`, and,
with a filter naming a tag in no list, `stale_tags`.
A wiki that could not run at all (a missing repo, a failed pull) has only its `error` there.

## Not yet

Several instances that maintain the pages of one wiki (today exactly one builds them: the
maintainer in [`_meta/wiki.toml`](#approval-and-the-wikis-settings); the retry of a push is a safety net; it
computes no page again), regenerating pages as a check, and compacting a page's history.
