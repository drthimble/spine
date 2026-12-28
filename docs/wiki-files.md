# The wiki's files

What Spine writes into a [wiki](wiki.md)'s repo: its layout, the chat files, the end of a run,
the topics with `_meta/topics.toml`, the generated files and `_meta/review.md`, and the
vocabulary the wikis give the enrichment. Topic pages and language packs are in
[Topic pages and languages](wiki-pages.md).

## The repo

```text
<repo>/
├── README.md               # the entry page, generated
├── INDEX.md                # the full index, generated
├── SCHEMA.md               # the wiki's conventions, generated
├── wiki-schema.toml        # page kinds for Thalamus' wiki check, generated
├── _meta/
│   ├── wiki.toml           # the wiki's settings: maintainer, accepts, pages, agents
│   ├── topics.toml         # by hand; always wins
│   ├── tags.txt            # by hand, optional: the tags this wiki brings along
│   ├── mapping.toml        # where every other label went, generated
│   ├── paths.toml          # where each topic page lies, generated
│   ├── candidates.md       # the candidates with few chats, linked from INDEX.md, generated
│   ├── review.md           # the review view, generated
│   ├── set-aside.json      # what a dismissal must leave on a page, only where needed, generated
│   └── pages/<topic>.json  # the content and the sources of each generated page
├── <folder>/<topic>-<suffix>.md   # a generated topic page, in a free folder, found by its head
├── _templates/<name>.md    # by hand, optional: templates for human pages
├── _facts/<author>.json    # the facts each author shares, one file per author (accepts facts)
├── _corrections/<name>.md  # short notes that settle a contradiction, by hand or from Colliculus
├── <your pages>.md         # any path outside chats/ and the _ folders: by hand, never touched
└── chats/<year>/
    ├── README.md           # the chats of the year, generated
    └── <source>-<8 chars>.md
```

Only two folders are fixed: `chats/<year>/` and the `_` area (`_meta/`, `_templates/`,
`_facts/`, `_corrections/`); with the files `README.md`, `INDEX.md`, `SCHEMA.md` and `wiki-schema.toml` at the
root. Every other page lies in a folder as you need it, topic pages too (see
[Where a page lies](wiki-pages.md#topic-pages)). Every wiki has a `_meta/wiki.toml` with a valid
maintainer: without one no sink runs. A wiki whose pages this instance does not build (see its
`_meta/wiki.toml`) writes only the chat files (and your facts file); the rest of this layout,
if any, comes from the instance that maintains its pages. Spine rewrites `README.md` and
`INDEX.md` in every wiki with `pages = true`; a `README.md` whose head names a person as
`author` is that person's and stays. A wiki that takes no chats is listed by its folders
instead of its topics (see [below](#a-wiki-that-takes-no-chats)). `_facts/`
holds the facts files of a wiki that accepts facts, Spine's internals (see [Facts](facts.md)).

### Pages and their authors

Every page of a wiki says in the first line of its front matter, `author`, whose it is. The author
says what a page is.

| `author` | The page | Who writes it |
|---|---|---|
| a name (`Ada Example`) | a human page, at any path and in any form | a person; spine never writes it |
| `spine:<name>` | a chat file, in `chats/` | spine, from a chat of the person `<name>` |
| `spine` | a topic page, in a free folder | spine, from the topic's sources |
| `agent:<client>` | an agent's page | an agent, through Thalamus |

A page with no `author` is a human page too (listed under "Without author" in `_meta/review.md`).
**Spine writes, moves and deletes only files that are its own**, a chat file with `spine:<name>`
and a topic page with `spine`: also not when it resolves a merge conflict, and not in `spine
delete` or `spine reject` (they print the paths they kept). Spine never moves a topic page; a
person may. It finds a topic page by its head (`author: spine` and `topic_id`), and
`_meta/paths.toml` remembers the path of each topic.

To **adopt** a chat file or a topic page, put your name in its `author` line: from then on it is
yours, a human page without special rules, and spine leaves it alone. For an adopted topic page
Spine writes a **new topic page beside it** (new suffix), with the adopted page as a source; an
adopted chat file counts through its `tags` and no longer as a chat. Neither is a finding in
`review.md`. A page whose front matter cannot be read is not spine's either: it is listed under
"Unreadable front matter" and also gets a new topic page beside it. A **copy** of a topic page (a
second file with the same `topic_id`) is listed under "Copies", never touched. A chat file you
adopt in the home wiki goes to no other wiki and no summary bank: `spine sync` names the chat once
(`NOT PASSED ON`) instead of copying your text.

Human and agent pages are the sources of the topic pages of their `tags` (see
[Pages of people and agents](wiki-pages.md#pages-of-people-and-agents)): a tag is a topic, `/`
makes a finer one.

The rest of the front matter of a human page is up to you. Two keys mean something to the wiki
check (`wiki-schema.toml`): `stale_after` (a number of days, or `"never"`; default 365) after
which Thalamus reports the page as outdated, and `template`, the name of a file in
`_templates/<name>.md` that the page follows. Chat files are exempt from the freshness check.

### Chat files

A chat file is named by the year of the chat's oldest turn (so the path stays when the chat
grows), its source and the first 8 characters of its id after the `:`. If another chat's file
already lies under that name, the chat takes 12 characters, then its whole id
(`claude-chat-2a216988.md`, `claude-chat-2a2169880519.md`, then the whole id); spine looks for a
chat's file under all three names, in this order.

Its front matter, one `key: <JSON>` line per key (valid YAML), holds `author` (`spine:<name>`,
`<name>` being spine.toml's `author`; a copy in another wiki keeps the home wiki's `author` line), `chat_id`, `source`,
`title`, `chat_date`, `updated` (the date of the chat's last message, which Thalamus shows as the
page's date), `content_fingerprint`, `tags`, `topics` (the enrichment's raw labels, the primary
ones first).
The body is the chat template filled in
(see [Your own templates and prompts](wiki-pages.md#your-own-templates-and-prompts)); in another wiki than the
home wiki the whole file is a copy of the home wiki's (see [The home wiki](wiki-sharing.md#the-home-wiki)).

**A chat file is written once and rewritten only when the chat itself changes** (its content
fingerprint) or when you ask for it ([`spine wiki rewrite`](wiki-pages.md#spine-wiki-rewrite)), so your edits
stay, also through `spine enrich --all`, a new `ENRICH_VERSION` or `sync --replay`; another
wiki's copies follow the home wiki's file instead, so correct a summary
in the home wiki. An edit made with [`spine wiki edit`](#correcting-a-summary-spine-wiki-edit)
(the app's field on a chat's page uses it) is committed at once; one made in an editor goes into
the next spine commit. When the chat has grown and a run is about to rewrite a file that holds an
edit git does not have yet, it first commits that file on its own (`spine: keep <file> as it was
before rewriting it`), so the edit stays in the history; if that commit fails, the chat fails and
its file is left as it is. With a forge the run's [pull](wiki-forges.md#pulling-before-every-run) has already
committed such edits at its start (`spine: changes from an unfinished run`), so this commit shows
up mainly in wikis without a forge. Its `topics` line changes in two cases only: a
[split](wiki-pages.md#splitting-a-page) moves the chat to a subtopic, and
[`spine wiki relabel`](wiki-pages.md#spine-wiki-regen-and-spine-wiki-relabel) gives it the labels of its
current enrichment; a rewritten file keeps the labels a split gave it. To give every chat file
of the home wiki the text of its current enrichment, run
[`spine wiki rewrite`](wiki-pages.md#spine-wiki-rewrite): it takes the same way, so the old texts stay in the
history, and splits stay too.

**A chat file holds no hard facts.** The enrichment still extracts them (see
[Topics, known topics and hard facts](enrichment.md#topics-known-topics-and-hard-facts)), but they
go only to the facts files of the wikis that accept facts (see [Facts](facts.md)), never into a
chat file.

A file under one of a chat's names whose front matter cannot be read, or a chat whose three names
are all taken by other chats, fails that chat loudly (`FAILED <document_id>: …`, rc 2); nothing is
overwritten, and the next sync tries again. A chat file whose front matter you broke is listed
under "Unreadable chat files" in `review.md` and does not count until you fix or delete it; a page
that has it among its sources keeps them and waits ("Pages behind").

### Correcting a summary: `spine wiki edit`

Summaries are corrected in the home wiki: every other wiki and every summary bank copies the
corrected file at the end of its next run (see [The home wiki](wiki-sharing.md#the-home-wiki)).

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
[Correcting a page](wiki-pages.md#correcting-a-page)). Any editor on `<home repo>/chats/<year>/<file>.md` does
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
[Topic pages](wiki-pages.md#topic-pages)), then `mapping.toml`, `README.md`, `INDEX.md`, the year lists,
`candidates.md`, `review.md`, `SCHEMA.md` and `wiki-schema.toml`, commits them with the chat files and, with a
forge, publishes the commit. Spine writes a file atomically and only when its content changes,
and commits only when something changed; a run with nothing new makes no LLM call. If `finish`
fails, `sync` prints `FINISH FAILED: <reason>` and ends with rc 2; a broken `topics.toml` or
`mapping.toml` stops it before it writes anything. What that run left uncommitted is committed by
the next one.

- **What spine commits:** the chat files that are its own (`chats/**/*.md`, not an adopted one),
  its topic pages at their path from `_meta/paths.toml` (a file that is gone or its own, never
  an adopted page), `_meta/pages/**/*.json`, `_meta/paths.toml`, `_meta/set-aside.json`, `README.md`, `INDEX.md`, `SCHEMA.md`, `wiki-schema.toml`,
  `_meta/mapping.toml`,
  `_meta/candidates.md`, `_meta/review.md`, the author's facts file `_facts/<author>.json` and the
  [corrections](wiki-pages.md#corrections) it wrote or gave another topic;
  `_meta/wiki.toml` is committed alone by `spine wiki init` and
  `spine wiki settings`. Never `topics.toml`, `tags.txt`, `_templates/` or a human page, even when you staged them
  (commit those yourself), and no other file. These names are case-sensitive for git: a folder
  or file among them in another letter case (`Chats/`), which a case-insensitive file system
  (macOS) fills with spine's files, stops the commit: `FINISH FAILED: 'Chats' differs from
  'chats' only in case; rename it`.
- **`SCHEMA.md` and `wiki-schema.toml`** are written on every run from the shipped ones in
  `spine/wiki/templates/`, so edits to them are lost, all but the `ignore` line of
  `wiki-schema.toml`. `SCHEMA.md` tells a reader (a person or an
  agent) the wiki's conventions; `wiki-schema.toml` tells Thalamus how to read and
  check the wiki:
  - `[frontmatter]`: every page has an `author`; `stale_after` (days or `"never"`) and `template`
    are known keys;
  - the kinds `chat` (an `author` of `spine:<name>`, with the front matter of a chat file:
    `chat_id`, `source`, `chat_date`, `updated`, `content_fingerprint`, `tags`, `topics`) and
    `topic` (an `author` of `spine`, with `title`), taken from the author, not from a path;
  - `skip_rules = ["PLACEHOLDER", "FRESH"]` for `chat`: a chat file sums up a chat, which may
    well mention template markers (`TODO`, `<name>`, `YYYY-MM-DD`), so Thalamus' warning about
    leftover markers is off for chat files, and a chat file is never reported as outdated;
  - `anchors`, the rule by which Thalamus builds heading anchors when it checks links:
    `"gitlab"` for a wiki whose connection names `forge = "gitlab"`, else `"forgejo"` (a local
    wiki too), the same rule spine builds its own links with;
  - `ignore`: `_meta/**`, `_templates/**`, `_facts/**`, `_corrections/**` and `SCHEMA.md` are not
    checked (your pages are). `README.md` and `INDEX.md`
    are checked as index pages (no front matter needed). Spine reads `ignore` back, does not
    read the matching files as pages and keeps globs you added when it writes the file; it is
    the one line of the file you maintain.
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
see_also = ["ai/knowledge-pipeline", "how-to/hindsight-setup.md"]   # see "Correcting a page"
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
  newest chat (the newest page when there are no chats), the number of chats and of topic pages,
  links to `INDEX.md` and, if the wiki has chats, `chats/`; under
  "recently added" the topics with a page by their newest chat (or page), newest first, each with
  that date, at most `recent_limit` of them (a key of the wiki's sink, default 10); then
  per tag one line with its topics of the top level that have a page, linked by their titles,
  and below it the index pages people wrote: every `README.md` among the human pages of the
  tag's topics, nested by folder. A topic without a page shows only in `INDEX.md`.
- **`INDEX.md`** is the full index: the counts, per tag the tree of its topics and dormant
  topics with their chats and dates (a topic with a page linked by the page's title and
  description, then the date of its last rebuild and the chats not yet in it; below it the pages
  of people and agents tagged with it, by their folders as in a
  [list of links](wiki-pages.md#topic-pages), and for a topic without chats their count), the pages
  without a valid tag under "pages without a topic", then the
  candidates with at least `vocabulary_chats` chats and the number of the others, linked to
  `_meta/candidates.md`, which lists them.
- **`chats/<year>/README.md`** lists every chat of the year, newest first. A year list lies only
  in a year folder (four digits); a `README.md` in any other folder below `chats/` is yours.

#### A wiki that takes no chats

A wiki whose `accepts` has no `chats` holds the pages people write, in the folders they chose.
People do not pick folders at random, so there the folders are the outline, not the tags:

- **A `README.md` in every folder** with a page in it or below it: the pages that lie in the
  folder, by path, each with its `description`, then the folders, each linked to its own
  `README.md`. One walk through the folders, the same list everywhere, so the repository reads
  like the folders on a disk. The one at the top links `INDEX.md` and `SCHEMA.md` first. Spine
  knows its own by the head `author: "spine"` (the one at the top has no head). A `README.md` you wrote in a
  folder stays yours and is what the folder above links; the one at the top needs your name as
  `author` in its head to stay (see below). Spine's list of a folder without pages is removed.
- **`INDEX.md`** lists every page once, with its `description` and the date of its last review
  (`updated`): the pages at the top, then one section per folder there, a folder below it named
  and its pages indented. It is the page an AI starts from, so a `description` on a page pays
  off here.
- **No list of links.** A topic only people write has no topic page there; the `README.md` of
  its folder does that job. A topic an agent's page flows into still gets its summary.

Switching `accepts` swaps the two kinds of lists on the next run: Spine removes its folder
lists in a wiki that takes chats, and its lists of links in one that takes none.

So every page is linked from `INDEX.md` and every chat file from its year list. The three are in
the wiki's language (see [Languages](wiki-pages.md#languages)). `INDEX.md` at the top of the
repo belongs to spine: every run writes it anew, also over one you put there (git's history
keeps it). So does `README.md`, unless its head names a person as `author`: that one is
theirs and stays. Do not edit the generated files; correct in `topics.toml`.

### `_meta/review.md`

A dated view of the wiki as it is now, rebuilt on every run; nothing needs to be ticked off. Each
section shows at most `review_limit` lines, except "Unreadable chat files", "Unreadable front matter", "Copies", "Broken links",
"Without author" and "Page problems", which show all:

- **Promoted**: topics that became topics, on the day they did;
- **Mapped by path without tag**: labels placed by rule 4;
- **Same path in several tags**: merge them in `topics.toml` if they mean one thing;
- **Merge?**: two promoted topics, neither above the other, sharing at least
  `merge_min_shared` chats and at least `merge_overlap` of the smaller one's chats;
- **New candidates (2+ chats)**: candidates by the day they reached `vocabulary_chats` chats
  (the heading names the number);
- **Dormant**: topics without a chat for more than `dormant_days` days;
- **Unreadable chat files**: every one, with the reason;
- **Unreadable front matter**: pages whose head cannot be read, with the reason (Spine writes
  a topic page beside them);
- **Copies**: a second file of a topic page ("A copy of a topic page? Put your name in `author`
  to keep it.");
- **Broken links**: links in pages of people and agents to a file that is not there or outside
  the repo, with the page (Spine never repairs them);
- **Without author**: pages without an `author`, read as a person's;
- **Pages written**: every generated page by the day it was last built from scratch, with the
  reason (`new`, `source removed`, `changed chat`, `late chat`, `command`, `split`,
  `invalid data`; see [When a page is written](wiki-pages.md#when-a-page-is-written));
- **Split**: the pages split, and into which subtopics;
- **Large pages**: pages larger than `split_tokens`, and when a split was last checked;
- **Pages behind**: pages that do not yet hold all their chats (a page that failed, or one
  waiting for a chat file that cannot be read);
- **Page problems**: page data that cannot be read, a `see_also` entry that leads
  nowhere, a chat file under a name that is no chat file, a tag that is no topic path, `tags`
  that is no list, a correction that cannot be used, is dated ahead, has no `author`, whose topic
  has no page or that a page cites though git does not have it,
  and a `regen` on a topic that is a list of links.

With a forge, review.md links the forge: every unreadable chat file, unreadable page, copy and page without author to the forge's editor
(✎), a broken link's page too,
every page under "Pages written" to its history, always on `branch`.

## The vocabulary for the enrichment

When `spine enrich` (or `--enrich`) starts, it reads the working copy of every wiki sink
(`topics.toml`, `mapping.toml` and the chat files) and computes each wiki's vocabulary with that
wiki's thresholds: every topic of its `topics.toml` with its aliases, and every topic with at
least its `vocabulary_chats` chats. The vocabularies of all wikis are merged into one, every topic
once, with the aliases any wiki gives it, so your chats land on topics that other members brought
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
read for one of these reasons, say another member's typo in the shared wiki's `topics.toml`, only
loses its vocabulary: `WARNING: enrich: sink 'team_ada': <reason>; enriching without its
topics`. The enrichment goes on with the other wikis, reading in and the sync go on too, and the
command ends with rc 2. With a forge, the sync pulls the fix.
