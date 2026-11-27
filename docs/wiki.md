# The wiki

The wiki sink writes your chats into a git repo as Markdown: one chat file per chat, made from
its [enrichment](enrichment.md) (title, summary, decisions, facts), and, in a wiki that maintains
pages, the chats' topic labels mapped onto topics, one page per topic that the LLM writes as a
summary of the chats' summaries, an entry page, an index and a review view, all in one commit
per run, in the [language](#languages) you choose for it. With a
[forge](#a-forge-forgejo-gitlab) it pulls the forge's branch before every run and publishes after
it, pushed or as a pull request. Besides the sync cursor and the retry list in the SSOT, which are
keyed by the repo's path, and, for a wiki with `approval = "manual"`, its approvals (kept in the
SSOT by sink name), the repo is the wiki's whole state.

A wiki needs `[enrich]`: the chat files are made from the enrichments and the pages are written
by its LLM; in return the wikis give the enrichment its topic vocabulary. Spine writes any number
of wikis; exactly one of them is the [home wiki](#the-home-wiki), where the summaries are made
and corrected, and every other wiki copies its chat files from it.

Every key and its default: [`spine.toml.example`](../spine.toml.example).

- [Setting it up](#setting-it-up) · [`spine wiki init`](#spine-wiki-init)
- [The repo](#the-repo): chat files, [`spine wiki edit`](#correcting-a-summary-spine-wiki-edit),
  the end of a run
- [Topics](#topics) and [topic pages](#topic-pages) · [Languages](#languages)
- [The vocabulary for the enrichment](#the-vocabulary-for-the-enrichment)
- [Several wikis](#several-wikis): [the home wiki](#the-home-wiki), a shared wiki, the tags a
  wiki brings along
- [Approval and `maintain_pages`](#approval-and-maintain_pages)
- [A forge (Forgejo, GitLab)](#a-forge-forgejo-gitlab)
- [Deleting a chat](#deleting-a-chat) · [The run log](#the-run-log) ·
  [Reading the wiki through Thalamus](#reading-the-wiki-through-thalamus)

## Setting it up

The [local app](app.md) sets up a home wiki by itself once `spine.toml` has `[enrich]`: when no
wiki sink has `home = true`, it adds this sink, and it makes the repo with `spine wiki init`:

```toml
[sinks.home]
provider       = "wiki"
repo           = "wikis/home"    # relative paths are anchored to the config file's directory
home           = true
maintain_pages = false          # chat files only: no topic pages
```

Without the app, write the sink yourself and run `spine wiki init` (or `git init` the
folder). Then:

```bash
spine enrich                    # the chat files are made from the enrichments
spine sync --sink home
```

A wiki with topic pages, local or on a forge, is then usually a further wiki sink (see
[Several wikis](#several-wikis) and [A forge](#a-forge-forgejo-gitlab)).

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
  from the home wiki adds `chats_synced` (see [The home wiki](#the-home-wiki)). `chats` are the
  readable chat files in the repo, `unreadable` the others, `topics` the promoted and dormant
  topics, `candidates` the rest.
- `pages` are the topic pages after the run; `pages_new`, `pages_folded` and `pages_rebuilt` the
  pages written in it, `pages_deleted` those of topics that lost their page, `pages_failed` those
  that failed, `splits` the pages split into subpages.
- `page_calls`, `page_input_tokens` and `page_output_tokens` are what the pages cost (repair
  rounds included; the tokens are 0 when the endpoint reports no usage). Many `page_repairs` say
  the page prompt asks for something the model gets wrong.
- With a forge, `pushed`, `pull_request`, `fallback` and `push_retries` say how the run was
  published (see [Publishing](#publishing-mode-and-the-fallback)).

A wiki with `maintain_pages = false` shows only the chat counts, `committed` and what publishing
did. A page that failed makes the run end with rc 2; the next run tries it again.

### `spine wiki init`

```bash
spine wiki init                 # the home wiki
spine wiki init --sink team     # another wiki
```

sets up a wiki's `repo` and needs no `[enrich]`. Missing parent folders are made, and
`core.autocrlf` is `false` in the new repo, so no checkout rewrites line endings.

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
`web_url` + `.git` and the token may push to `branch` (or the branch is protected).

## The repo

```text
<repo>/
├── README.md               # the entry page, generated
├── INDEX.md                # the full index, generated
├── SCHEMA.md               # the wiki's conventions, generated
├── wiki-schema.toml        # page types for Thalamus' wiki check, generated
├── _meta/
│   ├── topics.toml         # by hand; always wins
│   ├── tags.txt            # by hand, optional: the tags this wiki brings along
│   ├── mapping.toml        # where every other label went, generated
│   ├── review.md           # the review view, generated
│   └── pages/<topic>.json  # the content and the sources of each generated page
├── pages/<tag>/<topic>[/<subtopic>…].md   # one generated page per topic
├── notes/…                 # by hand, never touched
└── chats/<year>/
    ├── README.md           # the chats of the year, generated
    └── <source>-<8 chars>.md
```

A wiki with `maintain_pages = false` writes only the chat files; the rest of this layout, if
any, comes from the instance that maintains its pages.

### Chat files

A chat file is named by the year of the chat's oldest turn (so the path stays when the chat
grows), its source and the first 8 characters of its id after the `:`. If another chat's file
already lies under that name, the chat takes 12 characters, then its whole id
(`claude-chat-2a216988.md`, `claude-chat-2a2169880519.md`, then the whole id); spine looks for a
chat's file under all three names, in this order.

Its front matter, one `key: <JSON>` line per key (valid YAML), holds `type`, `chat_id`, `source`,
`title`, `chat_date`, `updated` (the date of the chat's last message, which Thalamus shows as the
page's date), `content_fingerprint`, `tags`, `topics` (the enrichment's raw labels, the primary
ones first) and, where a wiki sets one, `author` (see [A shared wiki](#a-shared-wiki)).
The body is the chat template filled in
(see [Your own templates and prompts](#your-own-templates-and-prompts)); in another wiki than the
home wiki the whole file is a copy of the home wiki's (see [The home wiki](#the-home-wiki)).

**A chat file is written once and rewritten only when the chat itself changes** (its content
fingerprint) or when you ask for it ([`spine wiki rewrite`](#spine-wiki-rewrite)), so your edits
stay, also through `spine enrich --all`, a new `ENRICH_VERSION` or `sync --replay`; another
wiki's copies follow the home wiki's file instead, so correct a summary
in the home wiki. An edit made with [`spine wiki edit`](#correcting-a-summary-spine-wiki-edit)
(the app's field on a chat's page uses it) is committed at once; one made in an editor goes into
the next spine commit. When the chat has grown and a run is about to rewrite a file that holds an
edit git does not have yet, it first commits that file on its own (`spine: keep <file> as it was
before rewriting it`), so the edit stays in the history; if that commit fails, the chat fails and
its file is left as it is. With a forge the run's [pull](#pulling-before-every-run) has already
committed such edits at its start (`spine: changes from an unfinished run`), so this commit shows
up mainly in wikis without a forge. Its `topics` line changes in two cases only: a
[split](#splitting-a-page) moves the chat to a subtopic, and
[`spine wiki relabel`](#spine-wiki-regen-and-spine-wiki-relabel) gives it the labels of its
current enrichment; a rewritten file keeps the labels a split gave it. To give every chat file
of the home wiki the text of its current enrichment, run
[`spine wiki rewrite`](#spine-wiki-rewrite): it takes the same way, so the old texts stay in the
history, and ticks and splits stay too.

**Ticked hard facts keep their tick and note when the file is rewritten.** The model writes the
grown chat's summary anew from the old one (see
[The previous summary](enrichment.md#the-previous-summary)); the ticks spine puts back itself,
without an LLM. A hard fact of the new file whose topic, key and value are those of a fact ticked
in the old file (`- [x]` or `- [X]`) is ticked again, whatever its kind, scope, status and origin
say now, and gets that line's note: everything behind the parenthesis that closes the fact, as
you wrote it; the first ticked line of the fact counts. A fact whose value changed loses tick and
note, and so does one whose topic or key the model wrote another way. A note on a line of its own
is not carried over, and a chat template that indents `$hard_facts` gets no ticks back: only a
line that starts with `- [ ] ` is ticked. The old file stays in the history (above). Only the
home wiki does this; another wiki's copy is the home wiki's file, ticks and all. With
`approval = "manual"` the file shown for approval (`spine approvals --show`, the app's
**Preview**) is the one rendered, every fact `- [ ]`: the ticks come back when it is written.

A file under one of a chat's names whose front matter cannot be read, or a chat whose three names
are all taken by other chats, fails that chat loudly (`FAILED <document_id>: …`, rc 2); nothing is
overwritten, and the next sync tries again. A chat file whose front matter you broke is listed
under "Unreadable chat files" in `review.md` and does not count until you fix or delete it; a page
that has it among its sources keeps them and waits ("Pages behind").

### Correcting a summary: `spine wiki edit`

Summaries are corrected in the home wiki: every other wiki and every summary bank copies the
corrected file at the end of its next run (see [The home wiki](#the-home-wiki)).

```bash
spine wiki edit perplexity:bfaa5514… --file corrected.md
spine wiki edit perplexity:bfaa5514… --file - < corrected.md
```

replaces the body of the chat's file in the home wiki's working copy with the text of `--file`
(UTF-8 whatever the locale, a byte order mark dropped; `-` reads stdin). The front matter stays
byte for byte, the line ends of the file stay (CRLF stays CRLF), and the file is written
atomically. It prints `wiki edit: <file> written`, or `unchanged` when the file has that body
already. The file is committed at once, on its own (`spine: edit chats/<year>/<file>.md`), also
when it was `unchanged` but git does not hold it yet (an earlier commit failed); a file git holds
as it is makes no commit. Whatever else you staged or changed stays out of that commit, and a run
that rewrites the file for a grown chat soon after cannot overwrite an edit git does not hold.
It needs no `[enrich]` and
pulls and pushes nothing: the next run publishes the commit (with a forge), and the next run of
the wiki that maintains pages rebuilds the chat's pages (see
[Correcting a page](#correcting-a-page)). Any editor on `<home repo>/chats/<year>/<file>.md` does
the same, except that its edit waits uncommitted for the next run's commit.

`--fingerprint FP` writes only when the file's `content_fingerprint` is `FP`, so a form that
stayed open while a run wrote the summary anew for a grown chat cannot put the old text under the
new front matter (`the chat changed since; its summary was written anew, reload it`).

It ends with rc 2 and writes nothing when there is no home wiki, its repo is missing or not the
top of a git work tree of its own (a plain folder inside another repo would get the commit), a
wiki folder or file is in another letter case (`'Chats' differs from 'chats' only in case; rename
it`: git would commit nothing of it), the chat is unknown or deleted, the home wiki has no
readable file of the chat as it is now (it waits for its enrichment or the next run),
`--fingerprint` differs, `--file` cannot be read or is no UTF-8, the body is empty, or the write
fails. It ends with rc 2 too when the file is saved but git refuses the commit (no committer
identity, a hook): `wiki edit: <file> saved, but not committed (the next run commits it): <git's
message>`; the edit stays in the working copy, and the next run commits it.

### The end of a run

Every run of a wiki that maintains pages ends with `finish`: it reads `topics.toml`,
`mapping.toml` and every chat file, maps the labels onto topics, writes the pages (see
[Topic pages](#topic-pages)), then `mapping.toml`, `README.md`, `INDEX.md`, the year lists,
`review.md`, `SCHEMA.md` and `wiki-schema.toml`, commits them with the chat files and, with a
forge, publishes the commit. Spine writes a file atomically and only when its content changes,
and commits only when something changed; a run with nothing new makes no LLM call. If `finish`
fails, `sync` prints `FINISH FAILED: <reason>` and ends with rc 2; a broken `topics.toml` or
`mapping.toml` stops it before it writes anything. What that run left uncommitted is committed by
the next one.

- **What spine commits:** `chats/**/*.md`, `pages/**/*.md`, `_meta/pages/**/*.json`,
  `README.md`, `INDEX.md`, `SCHEMA.md`, `wiki-schema.toml`, `_meta/mapping.toml` and
  `_meta/review.md`. Never `topics.toml`, `tags.txt` or `notes/`, even when you staged them
  (commit those yourself), and no other file. These names are case-sensitive for git: a folder
  or file among them in another letter case (`Chats/`), which a case-insensitive file system
  (macOS) fills with spine's files, stops the commit: `FINISH FAILED: 'Chats' differs from
  'chats' only in case; rename it`.
- **`SCHEMA.md` and `wiki-schema.toml`** are written on every run from the shipped ones in
  `spine/wiki/templates/`, so edits to them are lost. `SCHEMA.md` tells a reader (a person or an
  agent) the wiki's conventions; `wiki-schema.toml` tells Thalamus how to read and
  check the wiki:
  - the page types `chat` (`chats/*/*.md`, with the front matter of a chat file: `type`,
    `chat_id`, `source`, `chat_date`, `updated`, `content_fingerprint`, `tags`, `topics`) and `topic`
    (`pages/**/*.md`);
  - `skip_rules = ["PLACEHOLDER"]` for `chat`: a chat file sums up a chat, which may well
    mention template markers (`TODO`, `<name>`, `YYYY-MM-DD`), so Thalamus' warning about
    leftover markers is off for chat files;
  - `anchors`, the rule by which Thalamus builds heading anchors when it checks links:
    `"gitlab"` for a wiki whose connection names `forge = "gitlab"`, else `"forgejo"` (a local
    wiki too), the same rule spine builds its own links with;
  - `managed_by = "spine"`: Thalamus knows the wiki as one spine writes and refuses to write
    into it;
  - `ignore`: `_meta/**`, `SCHEMA.md` and `notes/**` are not checked. `README.md` and `INDEX.md`
    are checked as index pages (no front matter needed).
- **Spine follows no symbolic link in the repo.** A wiki may be shared, and a link committed to
  it could point at a file of your machine, say a token, whose content would reach the model, a
  message or a pushed file. A file spine reads or writes there that is a symbolic link, lies in a
  linked folder or outside the repo is never opened, written or removed; it counts as a file that
  cannot be read, with the reason `it is a symbolic link or lies outside the working copy` and
  nothing of its content. A linked `topics.toml` stops `finish` as a broken one does, a linked
  chat file is listed in `review.md` and its chat fails, and a generated file that would land in
  a link fails the run. Replace the link with a plain file and run again.

## Topics

A topic is a path `tag/topic[/subtopic…]` below a tag of the tag list, such as
`homelab/reverse-proxy`; the path is its id, and it may be of any depth. The enrichment names
new topics with at most three segments and goes deeper only for a topic of the vocabulary (see
[enrichment.md](enrichment.md)); a split makes deeper ones. Each label of a chat file goes to a
topic by the first rule that fits:

1. it is an id or an alias in `topics.toml`;
2. `mapping.toml` pins it (a label stays where it was placed once);
3. it is a known topic;
4. its path without the tag is that of exactly one known topic (so `ai/hindsight` lands at an
   existing `homelab/hindsight` instead of opening a second topic);
5. a subtopic goes below the topic its parent label (the label without its last segment) went
   to, at any depth (`ai/hindsight/tags` becomes `homelab/hindsight/tags`);
6. else it is a new candidate.

Labels are compared normalised (lowercase, kebab-case). Where the path without the tag fits
several topics, nothing is guessed: the label stays a candidate of its own, and the topics show
up in `review.md` under "Same path in several tags". A subtopic's chats count for every topic
above it too.

A candidate is **promoted** to a topic at `promote_chats` chats spread over at least
`promote_days` days, and a topic whose last chat lies more than `dormant_days` days back is
**dormant** (it keeps its page and stays in the index). These and the other thresholds are keys
of the wiki's sink; their defaults are in [`spine.toml.example`](../spine.toml.example).

### `_meta/topics.toml`

Your corrections, and they always win. Each table is a topic; `aliases` are the labels (or old
ids) that mean it:

```toml
[topics."homelab/reverse-proxy"]
aliases = ["homelab/caddy", "homelab/nginx-proxy"]

[topics."ai/knowledge-pipeline"]            # a table without keys: a canonical topic

[topics."homelab/hindsight"]
see_also = ["ai/knowledge-pipeline", "notes/hindsight-setup.md"]   # see "Correcting a page"
```

Aliases are the one kind of correction; with them you

- **override**: a raw label goes to a topic: add it as an alias of that topic;
- **rename**: give the topic its new id and keep the old id as an alias; its labels, its
  subtopics at any depth and the entries of `mapping.toml` follow;
- **merge**: make the other topic's id (and its aliases) aliases of the one that stays, and
  delete the other table;
- **split**: add single raw labels as aliases of the new topic.

A `topics.toml` with invalid TOML, an unknown key, an id or alias that is no topic path, a label
that names two topics, or a subtopic with an alias anywhere above it is invalid, and so is one
(or a `mapping.toml`) that cannot be read: the wiki run ends with `FINISH FAILED: <file>:
<reason>`, and the enrichment stops or warns (see
[The vocabulary for the enrichment](#the-vocabulary-for-the-enrichment)).

### Generated: `mapping.toml`, `README.md`, `INDEX.md` and the year lists

`_meta/mapping.toml` lists `"label" = "topic"` for every label of the chat files that
`topics.toml` does not cover, rewritten on every run with each label's topic as it is now.

- **`README.md`** is the entry page, what a forge shows first: a head line with the date of the
  newest chat, the number of chats and of topic pages, links to `INDEX.md` and `chats/`; under
  "recently added" the topics with a page by their newest chat, newest first, each with that
  chat's date, at most `recent_limit` of them (a key of the wiki's sink, default 10); then
  per tag one line with its topics of the top level that have a page, linked by their titles. A
  topic without a page shows only in `INDEX.md`.
- **`INDEX.md`** is the full index: the counts, per tag the tree of its topics and dormant
  topics with their chats and dates (a topic with a page linked by the page's title and
  description), then the candidates with at least `vocabulary_chats` chats and, folded, the
  others.
- **`chats/<year>/README.md`** lists every chat of the year, newest first. A year list lies only
  in a year folder (four digits); a `README.md` in any other folder below `chats/` is yours.

So every page is linked from `INDEX.md` and every chat file from its year list. The three are in
the wiki's language (see [Languages](#languages)). `README.md` and `INDEX.md` at the top of the
repo belong to spine: every run writes them anew, also over one you put there (git's history
keeps it). Do not edit the generated files; correct in `topics.toml`.

### `_meta/review.md`

A dated view of the wiki as it is now, rebuilt on every run; nothing needs to be ticked off. Each
section shows at most `review_limit` lines, except "Unreadable chat files" and "Page problems",
which show all:

- **Promoted**: topics that became topics, on the day they did;
- **Mapped by path without tag**: labels placed by rule 4;
- **Same path in several tags**: merge them in `topics.toml` if they mean one thing;
- **Merge?**: two promoted topics, neither above the other, sharing at least
  `merge_min_shared` chats and at least `merge_overlap` of the smaller one's chats;
- **New candidates (2+ chats)**: candidates by the day they reached `vocabulary_chats` chats
  (the heading names the number);
- **Dormant**: topics without a chat for more than `dormant_days` days;
- **Unreadable chat files**: every one, with the reason;
- **Pages written**: every generated page by the day it was last built from scratch, with the
  reason (`new`, `source removed`, `changed chat`, `late chat`, `command`, `split`,
  `invalid data`; see [When a page is written](#when-a-page-is-written));
- **Split**: the pages split, and into which subtopics;
- **Large pages**: pages larger than `split_tokens`, and when a split was last checked;
- **Pages behind**: pages that do not yet hold all their chats (a page that failed, or one
  waiting for a chat file that cannot be read);
- **Page problems**: page data that cannot be read, a `see_also` entry that leads
  nowhere, a chat file under a name that is no chat file.

With a forge, review.md links the forge: every unreadable chat file to the forge's editor (✎),
every page under "Pages written" to its history, always on `branch` (with `pr_only` a page that
exists only in an open pull request is not found there until the merge).

## Topic pages

Every promoted topic (active or dormant) of a wiki that maintains pages has a page,
`pages/<topic>.md`, at any depth. A page is a summary of the summaries: the chats of a topic
overlap so much that nobody wants to read each one. Its content is written by the LLM in the
wiki's [language](#languages) and lies as JSON in
`_meta/pages/<topic>.json`, together with its sources (each chat with a fingerprint of its chat
file's body), when and why the page was last built from scratch, and the state of splitting it.
Spine renders the Markdown page from that JSON on every run, so the mechanical parts are always
current: the related topics, the subpages, the contents line and the sources.

The page's headings come from the page template of the wiki's language pack. A page shows, in
this order (the headings of the shipped `en` pack): the title; an overview; the number of chats
and their dates; **Related**: the parent topic, the `see_also` entries, then up to
`related_limit` topics with a page that share at least `related_min_shared` chats; **Contents**,
the contents line; **Current state**; the sections the LLM chooses for the topic; **Subtopics**,
one sentence and a link per subpage; **Decisions**, **Rejected**, **History** (newest first);
**Sources**, every chat of the page, newest first. A fixed section
without content shows `—`. Every statement cites its chats: the LLM writes a marker such as
`[2026/hermes-c80d2500]` (the chat file's path without `chats/` and `.md`), and spine turns the
markers into links named by the chat's date. A link is made only to what exists after the run.

The front matter of a page holds `type: "topic"`, `topic_id`, `title`, `description`, `tags`
(a list with the page's tag, as in a chat file), `parent`, `status` (`active` or `dormant`),
`updated` (the date of the newest source), `synthesized: true`, `sources` (the number of chats),
`sources_since_regen`, `regenerated` and `regen_reason`.

The heading anchors of the contents line follow the wiki's forge: GitLab keeps every `-` ("Fragen
& Antworten" → `#fragen--antworten`), as gitlab.com does; Forgejo, and a wiki without a forge,
join the words by one `-` (`#fragen-antworten`). An older self-hosted GitLab may join runs of `-`
into one, so a link to a heading with `&` or " - " may then jump nowhere.

### When a page is written

The chats that flow into a page are those whose labels lead to its topic, or to a subtopic
without a page of its own. They are folded onto the page in date order, in batches of at most
`page_batch_tokens` (estimated as characters divided by `[enrich] chars_per_token`): one LLM call
per batch gets the page as it is (empty for a new page) and the next chat files (their body,
your edits included) and returns the whole new page. Each run, per page, the first case that
fits:

- `spine wiki regen` names it (`command`), a split rebuilt it (`split`), or its page JSON cannot
  be read (`invalid data`, listed under "Page problems"): rebuilt from all its chats;
- the page is new: built from all its chats (`new`);
- a source's chat file cannot be read: no call; the page keeps its content and sources, and its
  new chats wait until you fix the file;
- a source is gone (the chat was deleted, relabelled or moved by a split): rebuilt from all
  (`source removed`);
- a source's body changed (an edit, or the chat grew): rebuilt from all (`changed chat`); its
  front matter (labels, `author`) does not count;
- a new chat lies before the newest source: rebuilt from all (`late chat`);
- new chats after the newest source: folded onto the page;
- else the page is left as it is, without a call.

After every batch the page's JSON is written with the chats folded so far, so a run that stops
halfway goes on from there next time; no source is folded twice. An answer that is no valid page
(invalid JSON, a missing field, a marker that cites no chat of the page) gets one repair round.
If that fails too, or the call fails, or the output is cut off at `[enrich] max_output_tokens`,
the page fails: `PAGE FAILED <topic>: <reason>`, its page file stays as it was, the other pages go
on, the run ends with rc 2, and the next run tries it again. Before it is written, every page is
checked (its front matter, one H1, every heading of the template once, every link inside the
repo leads to a file or a heading); a page that fails the check fails the same way.

A topic that is no longer promoted (its chats moved elsewhere) loses its page and its JSON on the
next run (`pages_deleted`).

### Correcting a page

**Correct at the source**: edit the summary in the home wiki's chat file
([`spine wiki edit`](#correcting-a-summary-spine-wiki-edit) or any editor). The edited body is a
changed source, so the next run of the wiki that maintains the pages rebuilds every page the chat
is on (`changed chat`), one LLM pass per page; no `spine wiki regen` is needed. A wiki that copies
from the home wiki takes the correction in before its page step, so the pages are rebuilt in the
same run. A change to `_meta/topics.toml` reaches a page with `spine wiki regen <topic>`.

**Hand edits to a generated page are lost on the next run**: spine renders it anew every time.
Your own pages belong in `notes/`, which spine never touches; link them from a topic page with
`see_also`. `pages/` is spine's alone: a file you put there is overwritten (or removed with its
topic's page), and in a merge conflict spine's side of a page wins.

`see_also` entries in `topics.toml` join the related topics (**Related**) after the parent: an
entry ending in `.md` is a file relative to the repo (`notes/hindsight-setup.md`), any other a
topic with a page (an alias works). An entry that leads nowhere is left out and listed under
"Page problems".

### Splitting a page

When a page's content grows larger than `split_tokens`, one LLM call proposes subtopics: it gets
the page's overview, the existing subtopics and every chat of the page (its title and the first
`split_excerpt_chars` characters of its chat file's body), and groups the chats under new slugs.
**This one call carries every chat of the page**, so a very large page means one large request;
`split_excerpt_chars` makes it smaller. A group whose topic would not be promoted is dropped,
unless its topic has a page already; so is one that `topics.toml` sends elsewhere. In the chat
files of the groups kept, the labels that name the page's topic become `<topic>/<slug>` (the
`topics` line only; the enrichment in the SSOT keeps the original labels). The page and its new
subpages are rebuilt in the same run, and a subpage that grows too large is split in turn.

A page is checked once per run at most; if nothing was split, the next try waits until the page
has grown by `promote_chats` chats ("Large pages" in `review.md` shows it meanwhile). A page whose
fold failed in the run (say, cut off at `[enrich] max_output_tokens`) is checked too, on its
content as stored; if it is split, the rebuild after the split takes the place of the failed
fold. Keep `split_tokens` at about a third of
`max_output_tokens`: the LLM answers with the whole page as JSON, which takes more tokens than
its text. A failed split call is a failure of the page (`PAGE FAILED`).

`topics.toml` always wins: an alias moves a split label wherever you want it. To undo a split,
make the subtopic an alias of the page's topic:

```toml
[topics."ai/hermes-agent"]
aliases = ["ai/hermes-agent/skills"]
```

Its chats flow back into the page, the subpage and its JSON are deleted, and no later split
moves a label that `topics.toml` makes an alias of the page's topic. The same alias, set before a
split, blocks that subtopic.

### `spine wiki regen` and `spine wiki relabel`

```bash
spine wiki regen homelab/caddy        # rebuild these pages from all their chats
spine wiki regen --all                # rebuild every generated page
spine wiki relabel                    # the labels of the current enrichment, then a run
```

Both need a wiki that maintains pages and `[enrich]`. Without `--sink` they take the one wiki
with `maintain_pages = true`, whether it is the home wiki or not; with none or several they stop
and say so (several: `name one with --sink`), rc 2. The wiki is checked as in `sync` (the repo,
the token and the forge, the templates, the prompts, the LLM key) before the first call;
with a forge, its branch is pulled first. Then they finish a wiki run as `sync` does (a wiki that
copies from the home wiki first takes in its corrections), with the same `PAGE FAILED`,
`finish:`, `NOTE` and `PUBLISH FAILED` lines and rc 2 when a page or publishing failed. A broken
wiki (an invalid `topics.toml`, a file that cannot be read) ends with `FINISH FAILED: <reason>`,
rc 2.

- **`regen TOPIC …`** rebuilds the pages of the topics named (written like a label; an alias
  works) from all their chats; `--all` rebuilds every generated page. Name topics or pass
  `--all`, not both. A topic without a page is an error before any call:
  `wiki regen: 'ai/x' has no page (only promoted topics have one)`.
- **`relabel`** gives every chat file the labels of its stored enrichment, where that enrichment
  is current for the file (the same content fingerprint and the current `ENRICH_VERSION`); the
  others are skipped. Only the `topics` line changes, and the labels a split gave the file are
  kept. It prints `relabel: relabeled=… unchanged=… skipped=…` first. Use it after
  `spine enrich --all` with a new vocabulary or prompt.

**What it costs:** a rebuild sends every chat of the page again, in batches of
`page_batch_tokens`, plus the page as it grows. `regen --all` does that for every page, about as
many input tokens as all chat files together (more where a chat is on several pages), and a
relabel that moves many chats rebuilds every page that lost or gained one. The `finish:` line
shows what a run cost.

### `spine wiki rewrite`

```bash
spine wiki rewrite                                   # every chat file of the home wiki
spine wiki rewrite --since 2026-11-24T10:00:00+00:00 # only chats enriched at or after then
```

writes every chat file of the home wiki anew from its current enrichment, for instance after
`spine enrich --all` with a new model, prompt, language or chat template (which on their own
rewrite no file). It takes the way a grown chat's file takes: a file that holds an edit git does
not have yet is committed first (`spine: keep <file> as it was before rewriting it`), ticked hard
facts keep their tick and note, the labels a split gave the file stay, and a file whose new text
equals the old one is not written. So every old text stays in the history, and the app lists it
on the chat's page under **Earlier versions**.

It is always the home wiki (no `--sink`), whether it maintains pages or not, and needs
`[enrich]`; with a forge its branch is pulled first, as for `regen`. A chat file is skipped when
its chat's enrichment is not current for it (another content fingerprint or an older
`ENRICH_VERSION`), when the chat has grown since the file was written (its next run writes it,
after its approval with `approval = "manual"`), when the chat is deleted or on the delete list,
when the file lies under none of the chat's names (moved by hand), and, with `--since`, when the
enrichment was made before that time. `--since` takes an ISO 8601 time with a time zone; one
without (or one that cannot be read) is an error, rc 2, before anything is written. With it, a
chat whose new summary failed keeps its file, a correction by hand included.

**Without `--since`, a correction is replaced:** a summary you corrected after the chat's last
enrichment gets that enrichment's text again; your text stays among the chat's earlier versions,
from where you can put it back.

It prints `--- rewrite ---`, a line per chat file (`[1/40] <chat_id> -> rewritten`, `unchanged`,
`skipped` or `FAILED: <reason>`), then `rewrite: rewritten=… unchanged=… skipped=… failed=…`,
and finishes the run as `sync` does (pages, one commit, publish), with the same lines. A chat that
failed (e.g. its file could not be read, its old text not committed, the `topics.toml` is
broken) leaves its file as it is and the others go on; the run ends
with rc 2. Writing the chat files costs no LLM call; what costs is the page step, which rebuilds
the pages whose chats changed (see above).

### Your own templates and prompts

The chat template (`chat.md`) and the page template (`page.md`) come from a
[language pack](#languages): to change one, make an [own pack](#languages) (copy a shipped
pack's folder to `languages/<id>/`, or use the id of a shipped one to replace it) and edit its
file. The prompt that writes a page (`spine/wiki/prompts/page.md`) and the prompt that proposes
a split (`spine/wiki/prompts/split.md`) are files: to change one, copy it, edit it and set
`page_prompt` or `split_prompt` at the wiki's sink (relative to the config file's directory).
A file that cannot be read or is invalid skips the wiki before anything is written (rc 2).

- **The chat template** belongs to the home wiki; every other wiki copies its chat files. The
  home wiki takes the `chat.md` of the pack of `[enrich] language`, the language of the
  summaries. Placeholders: `$summary`
  (required), `$title`, `$source`, `$chat_date`, `$decisions`, `$state_changes`, `$rejected`,
  `$open_questions` and `$hard_facts`. Each hard fact is a task-list line with its topic and key
  in bold, ``- [ ] **<topic> <key>**: `<value>` (<kind>; <scope>; <status>; <origin>)``, which
  Thalamus reads as a fact (key and value; a `*` in the key is written as `&#42;`, which
  Markdown shows as `*`, so it cannot end the bold text early): whoever corrects the summary
  ticks the facts that hold and are worth looking up, and may add a note behind a line; a grown
  chat's file written anew keeps both (only for `$hard_facts` at the start of a line, not indented: see
  [Chat files](#chat-files)). A new template applies to the chat files written from then on.
- **The page template's** placeholders are `$title`, `$overview`, `$chat_count`, `$first`,
  `$last`, `$related`, `$contents`, `$state`, `$sections`, `$subtopics`, `$decisions`,
  `$rejected`, `$history` and `$sources`; `$overview`, `$state`, `$sections` and `$sources` are
  required. Its `## ` headings are the fixed sections every page has once; keep placeholders out
  of those lines. Before any LLM call spine renders an empty page with it and checks it as it
  checks every page (`sink 'wiki': the page template is invalid: <file>: expected exactly one
  H1, found 0`). A wiki takes the `page.md` of its own language's pack. A new template applies
  to every page on the next run.
- **A prompt** may use `$language`, the `llm_language` of the wiki's pack (the page prompt must).
  A new prompt applies to the pages written from then on (`spine wiki regen --all` rewrites all
  of them).
- In every one of these files, `$$` is a literal `$`, and the front matter is written by spine,
  not the template.

`README.md`, `INDEX.md` and the year lists, too, take their templates from the wiki's pack. A
wiki with `maintain_pages = false` refuses the prompts, the page thresholds,
`review_limit` and `recent_limit` (`… not used with maintain_pages = false`): nothing would use
them. Its `language` (which must still name a pack) and the other thresholds of the topic model
are taken: the enrichment reads them.

## Languages

A wiki writes in the language of a **language pack**, and so does the enrichment. Spine ships two,
`de` (German, the default) and `en` (English), in `spine/wiki/lang/<id>/`. A pack holds what
people read in a wiki: the chat and page templates, the templates of `README.md`, `INDEX.md` and
the year lists, and the words, counts and dates spine fills into them. What tools and agents
read stays English in every language: `_meta/` (`review.md` too), `SCHEMA.md`,
`wiki-schema.toml`, the front matter, file names and topic slugs.

**Which pack applies where:**

- `[enrich] language` (default `de`) is the language of the summaries: the enrichment's prose
  (its prompt gets the pack's `llm_language` as `$language`) and the chat files of the home wiki
  (the pack's `chat.md`). It is one language per instance. Chat files are never translated:
  every other wiki copies them from the home wiki, so a wiki shared with colleagues may hold chat
  files in several languages.
- A wiki's `language` (default: `[enrich] language`) is the language of its topic pages (their
  headings from the pack's `page.md`, their text through `$language` in the page and split
  prompts), its `README.md`, `INDEX.md` and year lists. Two wikis of one instance may have
  different languages.

Both keys take a pack's id (`language = "en"`). An id no pack has is a config error that names
the ones there are: `[sinks.wiki]: language 'fr' is no language pack; available: de, en`.

**A pack** is a folder `<id>/` (its id: `a-z` first, then `a-z`, `0-9` and `-`) with six files:
`pack.toml`, `chat.md`, `page.md`, `readme.md`, `index.md` and `year.md`. `pack.toml`, here that
of `de`:

```toml
name = "Deutsch"                # the name in the app's choice, in its own language
llm_language = "German"         # the language as the LLM reads it: $language of the prompts
date = "{day}.{month}.{year}"   # each of {day}, {month}, {year} once
none = "keine"                  # stands in for an empty list or a date without chats
dormant = "ruht"                # after a dormant topic in INDEX.md

[count]                         # one: at exactly 1, other: else; each with {count}
chats = { one = "{count} Chat", other = "{count} Chats" }
topics = { one = "{count} Thema", other = "{count} Themen" }
pages = { one = "{count} Themenseite", other = "{count} Themenseiten" }
```

Every key is required, every text non-empty, and no other key is allowed. `chat.md` and `page.md`
are the chat and page templates (see
[Your own templates and prompts](#your-own-templates-and-prompts)). The other three are filled in
on every run; spine renders the lists and puts each in as a whole:

- `readme.md`, for `README.md`: `$wiki` (the name of the wiki's sink), `$latest` (the date
  of the newest chat), `$chats` and `$pages` (counted, as "372 Chats"), `$recent` (the list of
  recently added topics) and `$tags` (required: per tag a `## <tag>` heading and its line of
  topics). The links to `INDEX.md` and `chats/` are part of the template.
- `index.md`, for `INDEX.md`: `$latest`, `$chats`, `$topics` and `$pages` (counted),
  `$tree` (required: per tag a `## <tag>` heading and its tree of topics),
  `$vocabulary_chats` (the number), `$candidates` (the candidates with that many chats or more,
  each with its count), `$fewer_count` and `$fewer` (the number and the list of the others).
- `year.md`, for `chats/<year>/README.md`: `$year` and `$list` (required: the chats of the year,
  newest first).

As in every template, `$$` is a literal `$`; an unknown placeholder or a missing required one
makes the pack broken.

**Your own packs** lie in a folder `languages/` next to `spine.toml`, one folder `<id>/` per pack
(hidden folders are skipped). An own pack with the id of a shipped one replaces it, so
`languages/de/` with your own words or layout is the German of your instance; to start one, copy
a shipped pack's folder. A pack is checked whole when it is read and never half used. A broken
pack that is chosen (by `[enrich]` or a wiki, also by default) is a config error with the
reason (`[enrich]: language pack 'de' cannot be used: readme.md is missing`); one that is not
chosen disturbs nothing, and the [app](app.md) leaves it out of its choices and names it with the
reason.
The configuration part of a backup carries the files of the own packs `spine.toml` chooses
(see [app.md](app.md)); an own pack that nothing chooses is not in it.

**When a change applies:**

- **The language of the summaries** applies to new chats and chats that grow. Existing summaries
  stay as they are: the language is not part of a current enrichment, and a chat file is
  rewritten only when its chat changes. Redoing every summary (`spine enrich --all`, then
  [`spine wiki rewrite`](#spine-wiki-rewrite), or the app's **Redo every summary**) makes them
  anew.
- **A wiki's language**: `README.md`, `INDEX.md` and the year lists are written on every run and
  change with the next one, and so do the headings of every page, which come from the template.
  The text of a page changes when the page is next rebuilt (see
  [When a page is written](#when-a-page-is-written)); until then a page has headings in the new
  language and text in the old one. `spine wiki regen --all` rebuilds every page at once (see
  [What it costs](#spine-wiki-regen-and-spine-wiki-relabel)).
- **A wiki with `maintain_pages = false`** writes no pages, index or year lists: its language
  does nothing there.

## The vocabulary for the enrichment

When `spine enrich` (or `--enrich`) starts, it reads the working copy of every wiki sink
(`topics.toml`, `mapping.toml` and the chat files) and computes each wiki's vocabulary with that
wiki's thresholds: every topic of its `topics.toml` with its aliases, and every topic with at
least its `vocabulary_chats` chats. The vocabularies of all wikis are merged into one, every topic
once, with the aliases any wiki gives it, so your chats land on topics that colleagues brought
into a shared wiki or fixed in its `topics.toml`. Topics whose tag is in no tag list are left
out. The enrichment shows the model this list through `$topics` and marks a topic of a result
`known` when its raw label is an id or an alias in it (see [enrichment.md](enrichment.md)).
Without a wiki sink there is no vocabulary (`(none yet)`).

What the last wiki runs wrote is what the next `spine enrich` sees; an edit to a `topics.toml`
counts from the next `spine enrich` on. With a forge, that is the working copy as the last run
pulled it: `spine run --enrich` enriches before its sync pulls. A grown vocabulary makes no
enrichment stale: `spine enrich --all` re-enriches, but the chat files of unchanged chats keep
their labels until `spine wiki relabel`.

A home wiki whose repo is missing or not the top of a git work tree, or whose `topics.toml` or
`mapping.toml` is invalid or cannot be read, stops `spine enrich` and `--enrich` with rc 2 before
anything is read in or sent to the LLM (`enrich: sink 'home': …`). Another wiki that cannot be
read for one of these reasons, say a colleague's typo in the shared wiki's `topics.toml`, only
loses its vocabulary: `WARNING: enrich: sink 'team_ada': <reason>; enriching without its
topics`. The enrichment goes on with the other wikis, reading in and the sync go on too, and the
command ends with rc 2. With a forge, the sync pulls the fix.

## Several wikis

Spine writes as many wikis as you give it sink tables with `provider = "wiki"`. Every wiki
takes the same keys and switches; what sets one apart is whether it is the home wiki.

### The home wiki

The **home wiki** is your own: the home of your chats' summaries, rendered there from the
enrichment, and the place where you correct them. It is the only wiki that renders chat files;
every other wiki, and every summary bank (a Hindsight sink with `content = "summary"`, see
[sinks.md](sinks.md)), copies them from the home wiki's working copy.

- **Which one.** With two or more wiki sinks exactly one has `home = true` (else a config error:
  `wiki sinks 'home', 'team_ada': set home = true on exactly one (the home wiki, the home of the
  summaries)`). A single wiki sink is the home wiki without it, and `home = false` on it is an
  error. The home wiki the app sets up is local, without a forge and without pages
  (`maintain_pages = false`); spine does not require that, so a single wiki on a forge with pages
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
- **Always like the home wiki.** At the end of every run of another wiki (also with
  `maintain_pages = false`, and in `spine wiki regen` and `relabel`), it makes its copies equal
  to the home wiki's files, without a new approval and without an LLM call: every chat file
  whose chat the home wiki has a file of with the same content fingerprint gets that file's text,
  with its own `topics` line (and its own `author` line, with `with_author`). So a summary you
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

### Chats that wait for the home wiki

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
  [Pulling before every run](#pulling-before-every-run)).

While a chat waits for the home wiki, `spine approvals` does not list it; `spine approvals --sink
team_ada --show <id>` names the reason (`(not in the home wiki yet: <id>: no chat file in the
home wiki yet)`, or that the file cannot be read or is of an older state of the chat), and
`spine approve` takes it all the same and marks it `(not in the home wiki yet)`; the first sync
after the home wiki has the file delivers it.

### A shared wiki

A wiki you share with colleagues lives on a forge; every member's instance gives it a connection
and a sink of its own, with the same `web_url` and `branch`, and copies its chat files
from that member's own home wiki. Yours, beside your home wiki and your wiki with pages on your
forge:

```toml
author = "Ada Example"                   # top level: your name, for with_author and commits
author_email = "ada@example.org"         # optional: the email of your commits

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
maintain_pages = false

[sinks.wiki]                             # your pages, on your forge
provider   = "wiki"
wiki       = "wiki"
repo       = "wikis/wiki"

[sinks.team_ada]                         # with your name in it: it names the branch spine/team_ada
provider       = "wiki"
wiki           = "team_ada"
repo           = "~/team-wiki"          # your clone of the shared repo
tags           = ["homelab", "ai"]      # only the chats of these tags
approval       = "manual"               # only the chats you approve for it
with_author    = true                   # author: "Ada Example" in every chat file it writes
maintain_pages = true                   # your instance writes the pages
```

A colleague runs a spine of their own (their own SSOT, enrichment and approvals) and sets:

- **`maintain_pages = false`**: one instance maintains the pages of a wiki, here yours. Every
  other writes and publishes its chat files only, and the maintaining instance folds them into
  the pages on its next run.
- **Their own token**, of their own account on the forge, or a token the team shares.
- **Their own `author`** (and `author_email`, optional): every commit spine makes in a wiki (a
  run's, `spine wiki edit`'s, the keep commit before a rewrite, a delete's, a merge of the
  forge's branch, a restore's) names it as the commit's git author, the email as the author's
  email (else git's own). Both are self-declared, never checked. With a token the team shares,
  the forge shows the token's owner as the pusher, while the commits still name the person.
  The committer stays the machine's git identity.
- **`with_author = true`**: every chat file says whose it is (its `author`), and the
  end-of-run sync of your copies leaves their files alone. With `with_author = true` a wiki sets
  `author: "<author>"` in every chat file it writes; without it, a copy keeps the home wiki's
  `author` line, or none. Turning `with_author` on, or changing the name, leaves the files there
  already as they are until their chat grows; another wiki's old copies then count as someone
  else's and follow no correction until then.
- **A sink name of their own** (`team_bob`). The name names the branch `spine/<name>` that
  `mode = "pr_only"` and the fallback push to with `--force`: two instances under the same name
  would overwrite each other's pull request. Spine cannot check this, since one instance does not
  see the other's configuration.

If the shared wiki is a colleague's only wiki, it is their home wiki: their chat files are
rendered there, not copied. Two instances that publish to one branch at once are what the retry
of a push is for (see [Publishing](#publishing-mode-and-the-fallback)). Spine resolves a merge
conflict in its generated files only, never in a chat file: when the same chat file changed in
your working copy and on the forge (say the maintaining instance split a topic and rewrote the
labels of your copy while your run rewrote that copy), the wiki is skipped, or its publish
fails, run after run, until someone resolves the conflict by hand (see
[Pulling before every run](#pulling-before-every-run)).

### The tags a wiki brings along: `_meta/tags.txt`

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
  [app.md](app.md)).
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
  [The end of a run](#the-end-of-a-run)).

These warnings come from `spine enrich` and `--enrich`, and from `sync`, `approvals`, `approve`
and `reject` only when a sink they run has a `tags` filter; `spine check` names the effective list
on its `tags` line.

**A filter naming a tag in no list** (say the team removed `kunden` from its `_meta/tags.txt`
while your `tags` still names it) is a warning, not an error:
`WARNING: sink 'team_ada': tags filter names tag(s) in no tag list: kunden`, rc 2. The sink runs
and filters as written, so a team that changes its list stops no member's sink. Take the tag
out of the filter to end the warning.

## Approval and `maintain_pages`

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
- **`maintain_pages`** (default `true`). With `false`, another instance maintains the pages: this
  one writes, commits and publishes the chat files only, with no topic pages, no `mapping.toml`,
  `README.md`, `INDEX.md`, year lists, `review.md` or schema files, and no LLM call.
  `spine wiki regen` and `relabel` refuse it (`this wiki does not maintain pages
  (maintain_pages = false)`). A rewritten chat file still keeps the labels a split gave it, from
  the state the maintaining instance committed. It still needs `[enrich]`: the chat files are the
  enrichment's summaries. The keys only pages use are refused then (see
  [Your own templates and prompts](#your-own-templates-and-prompts)).

## A forge (Forgejo, GitLab)

With a forge the wiki lives in a repo there too: before every run spine brings the forge's
branch in (a merge), and after it publishes its commit, pushed to the branch or as a pull
request. What changes on the forge (a merged pull request, your notes) comes in with the next
run; a summary, though, is corrected in the home wiki. Two forges are known:
`forge = "forgejo"` and `forge = "gitlab"` (gitlab.com or self-hosted). On GitLab a pull request
is a **merge request**; this page says pull request for both.

### Connecting a forge

1. Create the repo on the forge (private, if your summaries are) and a token for spine that may
   read and write it.
   - Forgejo: an access token with the permission "repository: read and write".
   - GitLab: a project or personal access token with the role Developer and the scopes `api` and
     `write_repository` (`read_api` is not enough: opening a merge request needs `api`). To push
     straight into a protected `main` the token needs Maintainer; gitlab.com protects `main`
     against Developers by default, so with a Developer token the run's changes go as a merge
     request (the [fallback](#publishing-mode-and-the-fallback)). The first push into an empty
     project needs a Maintainer on gitlab.com: use a Maintainer token for the first run, or let
     a Maintainer push the repo's first commit after a run committed it. `spine check` cannot
     see that protection beforehand, and it reports an instance admin who is no member of the
     project as unable to push (the run itself pushes all the same).
2. Give the wiki a connection and name it in its sink:

   ```toml
   [wikis.wiki]
   web_url    = "https://git.example/you/wiki"   # the repo's page: no ".git", no "/" at the end
   forge      = "forgejo"
   token_file = ".forgejo-token"                  # or token_env = "SPINE_WIKI_TOKEN"
   # branch   = "main"                            # the branch spine pulls, publishes and links

   [sinks.wiki]
   provider   = "wiki"
   wiki       = "wiki"
   repo       = "~/wiki"
   # mode     = "direct_write"                    # or "pr_only", see "Publishing"
   ```

3. Let spine clone the repo into `repo`: `spine wiki init --sink wiki` (see
   [`spine wiki init`](#spine-wiki-init)).

The keys of the connection `[wikis.<name>]` (Thalamus reads the same table):

- `forge` and `web_url` are required. `web_url` is the repository's page, without
  credentials, `.git` or a `/` at the end, and the connection's one address: git clones, fetches
  and pushes `web_url` + `.git` (over https, or http), the pages link to it, and the forge's API
  address comes from it. Forgejo:
  `http(s)://host/owner/repo`; GitLab: `http(s)://host/group[/subgroup…]/project`, subgroups at
  any depth. A GitLab installed under a sub-path of its host cannot be told from a subgroup and is
  not supported.
- `token_env` names an environment variable, `token_file` a file (relative to the config file's
  directory), that holds the token; one of them, not both. Without either, git uses its own
  credentials (a credential helper) and the forge's API none. A token that cannot
  be read skips the wiki with a message naming its source, never the token (rc 2); the other
  sinks still run.
- `branch` (default `main`) is the forge's branch spine pulls, publishes to and links. The repo
  must be on it: a fresh clone of an empty repo (or a `git init`) is pointed at it before the
  first commit; another branch or a detached HEAD skips the wiki.
- `description` (optional) is read by Thalamus; spine leaves it alone.

The sink names its connection with `wiki = "<name>"` and keeps what it does with it:

- `mode` (default `direct_write`) says how spine publishes, `push_attempts` (default 3) bounds
  the pushes of one publish; see [Publishing](#publishing-mode-and-the-fallback). The sink's name
  names spine's own branch `spine/<name>`.
- `mode` and `push_attempts` without a connection are a config error, and so is
  `mode = "pr_only"` without a token.
- The repo's remote `origin` must be exactly `web_url` + `.git`, and so must every URL origin
  pushes to: no other form of it counts (not without `.git`, not ssh, not another host name).
  Another URL skips the wiki before anything is fetched or pushed.

The token goes to git only in the environment of its commands, as an HTTP header (git's
credential helper is off then), and to the forge's API as a header; never into a URL, a command
line, `.git/config`, a message or the run log. git sends it to the host of `origin`, which is
`web_url`'s. A forge that refuses it (401, 403) gives git's or the API's message
with `(check the token in token_env SPINE_WIKI_TOKEN)` (or the token file) at the end, and
without a token `(no token configured: set token_env or token_file)`. git never asks for
anything (no prompt), and a forge that stops answering fails the command after a minute below
1000 bytes a second.

### Pulling before every run

Every command that writes into the wiki (`sync`, `run`, `spine wiki regen`, `relabel` and
`rewrite`, `spine delete --yes` and `spine reject`) first **pulls**: it checks the repo, its
remote `origin` and that it is on `branch`; commits what an aborted run left in spine's paths
(`spine: changes from an unfinished run`); fetches origin and merges `origin/<branch>`: a
fast-forward when spine has no commit of its own, else a merge commit. Not a rebase: after
spine's pull request was squash-merged a rebase would fail, while a merge recognises the same
changes on both sides. A pull that fails skips the wiki before anything is written or pushed
(`sink 'wiki': <reason>`, rc 2); `sync` and `run` still run the other sinks.

**A conflict** in spine's generated files alone resolves itself: spine takes its own side of
`README.md`, `INDEX.md`, the year lists, `_meta/mapping.toml`, `_meta/review.md`, every file
below `pages/` and `_meta/pages/`, `SCHEMA.md` and `wiki-schema.toml`, and commits the merge.
This happens when the forge squash-merged an older state of spine's pull request, so merge
spine's pull requests with "Create merge commit" rather than squash.

Any other conflict (the same lines changed here and on the forge in a chat file,
`_meta/topics.toml` or `notes/`) needs you. The merge is aborted and the tree left as it was:
`sink 'wiki': merging origin/main failed (conflict in chats/2026/….md); resolve it in
/home/you/wiki by hand`. Resolve it in the repo (`git merge origin/main`, fix the files,
`git commit`), then run spine again: it publishes the merge. A merge left unfinished is refused
the same way (`… has an unfinished merge …; resolve it by hand`).

### Publishing: `mode` and the fallback

After every run spine publishes `HEAD`, also when the run made no commit, so a run publishes what
an earlier one could not. Whether there is something to publish is decided by the content: when
the tree of `HEAD` is that of the forge's branch (say, after you squash-merged spine's pull
request), nothing is pushed and no pull request opened.

- **`mode = "direct_write"`** pushes to `branch` (`pushed=main` on the `finish:` line). When the
  forge refuses the push and its API says the branch is protected and the token may not push to
  it, the same state goes out as a pull request (the **fallback**): `pull_request=<url>
  fallback=True` and `NOTE: push to main refused (protected branch); opened pull request <url>`
  (`updated` when that pull request was open already). Every other refused push is an error.
- **`mode = "pr_only"`** never pushes to `branch`. It pushes to spine's own branch
  `spine/<name>`, with `--force` (the branch is spine's alone), and opens a pull request from
  there into `branch`, or updates the open one: `pull_request=<url>`.

A pull request closed without a merge is opened anew by the next run, as long as there is
something to publish. Switching from `pr_only` to `direct_write`, or lifting the protection of
`branch` after a fallback, leaves spine's pull request open: close it by hand; its changes reach
`branch` with the next push.

**When another push came first** (another instance writes the same wiki): with `direct_write`,
git refuses a push to `branch` once the forge's branch has moved on since spine fetched it.
Spine then fetches, merges as it does before every run (a conflict in its generated files alone
resolves itself) and pushes again, `push_attempts` pushes in all. No page is computed again: what
came in by the merge goes into the pages on the next run. The `finish:` line shows
`push_retries=<n>` after a retry. Any other conflict in that merge, and a last push that is still
refused (`… (origin/main kept moving: 3 attempts)`), fail the publish. Only this refusal is
tried again, never one by the forge itself (a hook, or a protected branch, which goes to the
fallback); two pushes at the very same moment are such a refusal by the forge and fail the
publish too.

A publish that fails (the forge out of reach, a refused push, a failed API call) prints
`PUBLISH FAILED: <reason>` after the `finish:` line, and the run ends with rc 2. Its counts and
its commit stay, and the next run publishes what this one could not.

### Good to know

- **A local wiki with a history of its own** cannot be pulled into a forge repo (git's
  `refusing to merge unrelated histories`). Start from a clone of the forge's repo, or push the
  local wiki to an empty forge repo first, with your own credentials.
- **`pr_only` against an empty forge repo** needs `branch` on the forge first: a pull request
  needs something to go into. Push a first commit there, or start with `direct_write`.
- **A staged `topics.toml`** can block a merge that is no fast-forward: commit or unstage it.
- **A forge URL that redirects** (http to https, a renamed repo) fails with git's `The requested
  URL returned error: 301` (or 302): spine never follows a redirect with the token. Use the URL
  the forge redirects to as `web_url` (and its `.git` form as the remote `origin`).
- **Your own git configuration** scoped to the URL (`http.<url>.extraHeader`,
  `http.<url>.followRedirects`) overrides spine's settings for that remote.
- **Proxies** in the environment (`HTTPS_PROXY`, …) are honoured, by git and by the API calls.
  Use an `https://` `web_url`, so the token never goes to a proxy in clear.
- **`CERTIFICATE_VERIFY_FAILED`** on every https call with the python.org Python on macOS: it
  ships without CA certificates. Run its `Install Certificates.command`, or point
  `SSL_CERT_FILE` at a CA bundle.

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
The removal is then published like a run (as a pull request titled
`spine: delete chat files`, shown on the wiki's line as `wiki: deleted (pull request: <url>)`).
A publish that fails reports the wiki as failed, with the file removed and committed; a re-run
publishes it, also with nothing left to remove.

`spine reject` on a manual wiki removes the chat file the same way, from that wiki only, after a
pull; a pull that fails decides nothing. A publish that fails there prints
`rejected <id>: removed, but publish failed: …` (rc 2); running the same `reject` again publishes
the removal.

## The run log

Every wiki command writes one row into the run log (see
[architecture.md](architecture.md#run-log)), its details under `wiki`:

| Command | `wiki` holds |
|---|---|
| `spine wiki init` | `action: "init"`, `sink`, `result`: `cloned`, `created` or `present` |
| `spine wiki regen` | `action: "regen"`, `sink`, and `finish` (the counts of the `finish:` line, with `page_failures` and what publishing did) or `finish_error` |
| `spine wiki relabel` | `action: "relabel"`, `sink`, and `finish` (as for `regen`, plus `relabeled`, `relabel_unchanged`, `relabel_skipped`) or `finish_error` |
| `spine wiki rewrite` | `action: "rewrite"`, `sink` (the home wiki), `since` (as given, or `null`), and `finish` (as for `regen`, plus `rewrite_skipped` and `rewrite_failures`) or `finish_error` |
| `spine wiki edit` | `action: "edit"`, `sink` (the home wiki), `document_id`, `result`: `written` or `unchanged` |

A wiki command that stops before it starts its work (a missing wiki, no `[enrich]`, a failed
pull, an invalid topic) records only the run's `error`. In `sync` and `run` a wiki is one entry
under `sinks.<name>`: the sync's counts, its failed chats and warnings, the `finish` dict as
above (with a forge also `pushed`, `pull_request`, `fallback`, `updated`, `push_retries` or
`publish_error`) or `finish_error`, and, with a filter naming a tag in no list, `stale_tags`.
A wiki that could not run at all (a missing repo, a failed pull) has only its `error` there.

## Reading the wiki through Thalamus

Agents read the wiki through Thalamus; spine itself never does. Give the wiki a forge
(or push the repo to one yourself). Thalamus reads the same connection `[wikis.<name>]` as spine:
it includes `spine.toml` (each wiki there becomes a read-only source) or names the connection
from a source of its own (`wiki = "<name>"`), as Thalamus' own documentation describes; a private
repo needs the connection's token. Thalamus leaves `_meta/` (spine's bookkeeping) out of search
by default, as every path segment that starts with `_`; `SCHEMA.md` stays searchable, since
agents need the conventions. Spine is the wiki's only writer.
`thalamus validate <clone>` checks the wiki against its `wiki-schema.toml`, which leaves out
`_meta/`, `SCHEMA.md` and `notes/`, takes `README.md` and `INDEX.md` as index pages and builds
heading anchors by the rule its `anchors` names (GitLab's for a wiki on GitLab).

## Not yet

Several instances that maintain the pages of one wiki (the retry of a push is a safety net; it
computes no page again), regenerating pages as a check, and compacting a page's history.
