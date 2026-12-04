# Several wikis

Part of [the wiki](wiki.md); connecting a forge is in [A forge](wiki-forges.md).

Spine writes as many wikis as you give it sink tables with `provider = "wiki"`. Every wiki
takes the same keys and switches; what sets one apart is whether it is the home wiki.

## The home wiki

The **home wiki** is your own: the home of your chats' summaries, rendered there from the
enrichment, and the place where you correct them. It is the only wiki that renders chat files;
every other wiki, and every summary bank (a Hindsight sink with `content = "summary"`, see
[sinks.md](sinks.md)), copies them from the home wiki's working copy.

- **Which one.** With two or more wiki sinks exactly one has `home = true` (else a config error:
  `wiki sinks 'home', 'team_ada': set home = true on exactly one (the home wiki, the home of the
  summaries)`). A single wiki sink is the home wiki without it, and `home = false` on it is an
  error. The home wiki the app sets up is local, without a forge and without pages
  (`spine wiki init --pages no`: `pages = false` in its `_meta/wiki.toml`); spine does not require that, so a single wiki on a forge with pages
  is the home wiki too (set `home = true` on it, or the app, once there is `[enrich]`, adds a
  home wiki of its own).
- **Own repo, own branch.** Every wiki needs a repo of its own, since the sync cursor and the
  retry list are keyed by the repo's path, and a forge branch of its own: the same `web_url` with
  the same `branch` twice is a config error (so is one connection named by two wiki sinks); the
  same forge repo on another branch is fine.
- **Coverage.** What is not in the home wiki, no other wiki can get. So when the home wiki has a
  `tags` filter, every other wiki and every summary bank needs one within it, and
  `include_untagged` only if the home wiki has it too; else it is a config error
  (`[sinks.team_ada]: tags medai not in the home wiki 'home' (tags ai, homelab)`). A home
  wiki without a filter takes every tag.
- **Copied chat files.** Another wiki renders no chat file: it copies the chat's file from the
  home wiki's working copy, your edits and its line ends included, under the chat's own name.
  The `topics` line of the copy is its own: the raw labels of the chat's enrichment (all of
  them: a chat with several tags brings also its labels outside this wiki's `tags`, as in any
  wiki with a filter), kept through this wiki's own splits, so a topic that two wikis split
  differently stays split as each did it. `spine wiki relabel --sink team_ada` gives the copies
  the labels of their current enrichment (files of other authors have no enrichment here and are
  skipped). Before every run it checks the home wiki's repo; a missing one skips it
  (`sink 'team_ada': the home wiki 'home': wiki repo … does not exist (run spine wiki init)`,
  rc 2).
- **Waiting for the home wiki.** A chat that passes another wiki's `tags` filter is delivered to
  it only once the home wiki has the chat's file for the chat as it is now (readable, with the
  chat's current content fingerprint). Until then it waits on that wiki's retry list
  (`deferred`); see [Chats that wait for the home wiki](#chats-that-wait-for-the-home-wiki). A
  chat the filter routes elsewhere never waits.
- **Always like the home wiki.** At the end of every run of another wiki (also one whose pages
  this instance does not build, and in `spine wiki regen` and `relabel`), it makes its copies equal
  to the home wiki's files, without a new approval and without an LLM call: every chat file
  whose chat the home wiki has a file of with the same content fingerprint gets that file's text,
  with its own `topics` line (its `author` line stays the home wiki's: a copy is the chat file of the person whose chat it is). So a summary you
  correct in the home wiki reaches the other wiki on its next run (`chats_synced` on the
  `finish:` line, `… synced chats` in the commit message), and a change a colleague makes to such
  a copy is overwritten. The limits: a chat that changed keeps its old copy until the run
  delivers the chat again (with `approval = "manual"`, after you approve it again); a file is
  never created or removed this way; a file whose `author` differs from the one the copy would
  get is someone else's and left alone; a file that cannot be read, on either side, is skipped.
- **Order.** `spine sync` and `spine run` run the home wiki before every other sink, whatever
  the order in `spine.toml`; the rest keeps that order. So the other wikis find this run's chat
  files. `spine sync --sink team_ada` alone neither runs nor pulls the home wiki: it reads the
  home wiki's working copy as its last run left it.
- **Commands.** `spine wiki edit` writes into the home wiki only; `spine wiki init` sets up the
  home wiki unless `--sink` names another; `spine wiki regen` and `relabel` take the one wiki
  that maintains pages, whether it is the home wiki or not. `spine delete` removes a chat's file
  from every wiki and never reads the home wiki, so `spine delete --sink <another wiki>` works
  without it. The approval commands and `spine reject` on another wiki build it as `sync` does
  and so need the home wiki's repo, although `reject` only removes.

## Chats that wait for the home wiki

A run of another wiki that delivers nothing while chats wait for the home wiki prints
``WARNING: <n> conversation(s) wait for the home wiki (no chat file there for their current
state): run `spine sync` with the home wiki first.`` Running the home wiki first helps when it has
not seen the chat as it is now. It does not help when

- the home wiki's file of the chat cannot be read: fix it (the home wiki's `review.md` lists it,
  if the home wiki maintains pages);
- the home wiki has `approval = "manual"` and the chat is not approved for it, or changed since:
  approve it there first. A chat the home wiki does not get, no other wiki gets either; it waits
  in every other wiki whose tags it is in, and the warning comes back on every run that delivers
  nothing there. Rejecting it at home does not end the wait: the chat then waits in the other
  wikis for good; nor does rejecting it for another wiki, because the wait comes before that
  wiki's approval;
- the home wiki's pull failed (a conflict): resolve it by hand (see
  [Pulling before every run](wiki-forges.md#pulling-before-every-run)).

While a chat waits for the home wiki, `spine approvals` does not list it; `spine approvals --sink
team_ada --show <id>` names the reason (`(not in the home wiki yet: <id>: no chat file in the
home wiki yet)`, or that the file cannot be read or is of an older state of the chat), and
`spine approve` takes it all the same and marks it `(not in the home wiki yet)`; the first sync
after the home wiki has the file delivers it.

## A shared wiki

A wiki you share with colleagues lives on a forge; every member's instance gives it a connection
and a sink of its own, with the same `web_url` and `branch`, and copies its chat files
from that member's own home wiki. Yours, beside your home wiki and your wiki with pages on your
forge:

```toml
author = "Ada Example"                   # top level: your name, the `author` of your pages and commits
author_email = "ada@example.org"         # optional: the email of your commits
instance = "laptop"                      # this instance's name: its facts file _facts/laptop.json

[wikis.wiki]
web_url    = "https://git.example/ada/wiki"
forge      = "forgejo"
token_file = "secrets/wiki-wiki-token"

[wikis.team_ada]
web_url    = "https://git.example/team/wiki"
forge      = "forgejo"
token_file = ".team-token"
branch     = "main"

[sinks.home]
provider       = "wiki"
repo           = "wikis/home"
home           = true                    # the home wiki: your own, on this computer

[sinks.wiki]                             # your pages, on your forge
provider   = "wiki"
wiki       = "wiki"
repo       = "wikis/wiki"

[sinks.team_ada]
provider       = "wiki"
wiki           = "team_ada"
repo           = "~/team-wiki"          # your clone of the shared repo
tags           = ["homelab", "ai"]      # only the chats of these tags
approval       = "manual"               # only the chats you approve for it
```

`spine wiki init --sink home --pages no` sets up the home wiki without pages; `spine wiki init
--sink team_ada` clones the shared wiki and, as long as it has none, writes its `_meta/wiki.toml`
with you as its maintainer (`--accepts LIST` says what it takes, default `chats`; `--pages
yes|no` whether it has topic pages): your instance writes the pages. A wiki sink needs the
top-level `author` (no colon, no control characters, no surrounding spaces); `with_author` is
for Hindsight sinks only and an error on a wiki sink.

A colleague runs a spine of their own (their own SSOT, enrichment and approvals) and sets:

- **Nothing for the pages**: the wiki's `_meta/wiki.toml` names one maintainer, the instance
  that builds its pages, here yours (`spine check` tells them `pages built by Ada Example`).
  Every other writes and publishes its chat files only, and the maintaining instance folds them
  into the pages on its next run. Handing the wiki over is the maintainer's
  `spine wiki settings --sink team_ada --maintainer <name>`.
- **Their own token**, of their own account on the forge, or a token the team shares.
- **Their own `author`** (and `author_email`, optional): every commit spine makes in a wiki (a
  run's, `spine wiki edit`'s, the keep commit before a rewrite, a delete's, a merge of the
  forge's branch, a restore's) names it as the commit's git author, the email as the author's
  email (else git's own). Both are self-declared, never checked. With a token the team shares,
  the forge shows the token's owner as the pusher, while the commits still name the person.
  The committer stays the machine's git identity.
- **Their own `author` in the chat files**: every chat file says whose it is, `author:
  "spine:<name>"` with `<name>` the `author` of the instance that wrote it, and the end-of-run
  sync of your copies leaves their files alone. Changing the name leaves the files there already
  as they are until their chat grows; another wiki's old copies then count as someone else's and
  follow no correction until then. A file whose `author` is a plain name (or has none) is a
  human page: spine never writes, moves or deletes it. An adopted chat file counts through its
  `tags` as a page of that person (`_meta/review.md` lists only a page without `author`, under
  "Without author").
- **Their own `accepts` and `agents` choice is not theirs**: both are settings of the wiki, in
  `_meta/wiki.toml`, which only the maintainer changes (`spine wiki settings --sink team_ada
  --accepts chats,facts --agents yes`). A wiki whose `accepts` lacks `chats` takes no chat files
  (a NOTE says so); turning them back on needs `spine sync --replay`.
- **An `instance` of their own**: in a wiki that accepts facts each instance writes its facts
  into `_facts/<instance>.json`, with its `author` inside. One name per instance, the author may
  be the same: your laptop and your Mac mini share `author` but not `instance`. Two instances
  under one name would write over each other's file; Spine cannot check this, since one
  instance does not see the other's configuration.

If the shared wiki is a colleague's only wiki, it is their home wiki: their chat files are
rendered there, not copied. Two instances that publish to one branch at once are what the retry
of a push is for (see [Publishing](wiki-forges.md#publishing)). Spine resolves a merge
conflict in its generated files only, never in a chat file: when the same chat file changed in
your working copy and on the forge (say the maintaining instance split a topic and rewrote the
labels of your copy while your run rewrote that copy), the wiki is skipped, or its publish
fails, run after run, until someone resolves the conflict by hand (see
[Pulling before every run](wiki-forges.md#pulling-before-every-run)).

## The tags a wiki brings along: `_meta/tags.txt`

A wiki may carry its own tag list, `_meta/tags.txt` at the top of its repo, in the format of
`tags.txt` (see [enrichment.md](enrichment.md)): one tag per line as a lowercase slug,
optionally `: hint`; blank lines and `#` lines are skipped. It is optional and kept by hand, like
`topics.toml`: whoever sets up a team wiki creates it with the team's tags and commits it.
Spine never writes it, never commits it and never resolves a merge conflict in it, and the app
never writes it either, so nobody's private list ends up in a shared wiki.

**The effective tag list** is your own list (`[enrich] tags`) merged with the
`_meta/tags.txt` of every wiki sink, the home wiki included, in the order of `spine.toml`,
built anew on every read and stored nowhere:

- Your own list comes first, in its order, then each wiki's; a tag stands once, where it first
  occurs.
- A tag's hints come from every list that gives it one, in the same order, each once, joined
  with `; `: your `homelab: servers, network` and the team's `homelab: company servers, VPN`
  give the model `- homelab: servers, network; company servers, VPN`. Which wiki a hint came from
  is not shown to the model; the app shows tags the lists describe differently (see
  [app-settings.md](app-settings.md#processing)).
- It is the tag list everywhere one counts: `$tags` in the prompt, the check of the model's
  answer, the vocabulary, the check of every `tags` filter, and the tag boxes of the app's sink
  forms.

So whoever joins a team wiki files their chats under the team's tags from the next run on,
without keeping them in their own `tags.txt`. Your own `tags.txt` is still required; a
colleague whose only wiki is the team wiki writes the team's list into it. Tags mean the same in
every list: there is no mapping of your `homelab` onto the team's `infra`. Each wiki is read
from its working copy as its last run left it: a change the team makes counts once a run has
pulled it. A new tag applies to chats enriched from then on; chats enriched before keep their
tags until `spine enrich --all` and `spine sync --replay --sink NAME`.

**A filter does not grow by itself.** A `tags` filter is your consent to what you share: a tag
the team adds reaches the team wiki from your instance only once you add it to that wiki's
`tags`. Only the list of possible tags grows by itself.

What goes wrong, and what it does:

- **No `_meta/tags.txt`**, or one with no tag: the wiki adds no tags, silently.
- **A wiki without its working copy** (the home wiki too): it adds no tags, with
  `WARNING: … sink 'team_ada': no working copy (run spine wiki init); its tags are left out`,
  rc 2.
- **Your own list, or the home wiki's `_meta/tags.txt`, cannot be read or is invalid**: an
  error. The enrichment stops before anything is read in or sent, and every sink with a `tags`
  filter reports it and is skipped (rc 2); the other sinks run.
- **Another wiki's `_meta/tags.txt` cannot be read or is invalid** (a colleague's typo): only
  that wiki's tags are left out, with a warning; the rest goes on and the command ends with
  rc 2. A sync pulls the fix. Chats enriched meanwhile lack that wiki's tags until they are
  enriched again.
- **A `_meta/tags.txt` that is a symbolic link**, or lies in one or outside the working copy, is
  never read and counts as a file that cannot be read (see
  [The end of a run](wiki-files.md#the-end-of-a-run)).

These warnings come from `spine enrich` and `--enrich`, and from `sync`, `approvals`, `approve`
and `reject` only when a sink they run has a `tags` filter; `spine check` names the effective list
on its `tags` line.

**A filter naming a tag in no list** (say the team removed `kunden` from its `_meta/tags.txt`
while your `tags` still names it) is a warning, not an error:
`WARNING: sink 'team_ada': tags filter names tag(s) in no tag list: kunden`, rc 2. The sink runs
and filters as written, so a team that changes its list stops no member's sink. Take the tag
out of the filter to end the warning.
