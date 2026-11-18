# The wiki

The wiki sink writes your own wiki into a local git repo: one Markdown file per chat (its
enrichment: title, summary, decisions, facts), the chats' topic labels mapped onto topics, one
page per topic that the LLM writes as a summary of the chats' summaries, an index and a review
view, and one commit per run. With a [forge](#a-forge-forgejo-gitlab) it pulls the forge's state
before every run and publishes after it, pushed or as a pull request. The repo is the wiki's whole
state; spine keeps no wiki state anywhere else. It needs the [enrichment](enrichment.md) — the
chat files are made from it, and its LLM writes the pages — and gives the enrichment its topic
vocabulary in return. Besides your own wiki, the home wiki, spine can write any number of other
wikis, a wiki you share with colleagues say; they copy their chat files from the home wiki (see
[Several wikis](#several-wikis)).

## Setting it up

The home wiki is local: a git repo on your computer, without a forge and without pages, holding
the chat files with their summaries, where you correct a summary before it is shared. The
[local app](app.md#starting) sets it up by itself once `spine.toml` has `[enrich]`:

```toml
[[sink]]
name           = "home"
provider       = "wiki"
repo           = "wikis/home"    # relative paths are anchored to the config file's directory
home           = true
maintain_pages = false          # chat files only: the pages are a further wiki's
# chat_template = "chat-template.md"   # optional, see "Your own chat template"
```

and `spine wiki init --sink home` makes `wikis/home` a git repo (its git `user.name` and
`user.email` author the commits, or a local identity of its own where git finds none; see
[`spine wiki init`](#spine-wiki-init)). Without the app, write
the `[[sink]]` and run the same command, or `git init` the folder yourself. A wiki on a forge,
with its topic pages, is a further wiki that copies its chat files from the home wiki (see
[Several wikis](#several-wikis) and [A forge](#a-forge-forgejo-gitlab)); `spine wiki init`
clones it. (Cloning by hand on GitLab, clone from the `.git` address, as GitLab's Clone button
gives it: a clone from the bare address leaves an origin that spine's fetch and push cannot use,
because GitLab redirects it and spine follows no redirect.)

```bash
python -m spine enrich          # the chat files are made from the enrichments
python -m spine sync --sink home
```

- `repo` is required: without it, loading `spine.toml` fails (`[[sink]] 'wiki': provider 'wiki'
  needs repo`, rc 2). It must be the top of a git work tree. A folder inside another repo (the
  pipeline's checkout, a dotfiles repo in your home) is refused — the commit would land in that
  repo: `sync` prints `sink 'wiki': wiki repo … is not the top of a git work tree (it lies inside
  …)`, skips the wiki (rc 2) and still runs the other sinks. The same for a repo that does not
  exist.
- The wiki takes `repo`, the templates and prompts (`chat_template`, `page_template`,
  `page_prompt`, `split_prompt`), the language of its pages (`language`), the thresholds, the
  forge keys (`forge`, `web_url`, `branch`, `mode`, `token_env`, `token_file`, `push_attempts`),
  the switches `approval`, `maintain_pages`, `home` and `with_author` and, like every sink, a
  `tags` filter. Any other key is an error when `spine.toml` is loaded (`[[sink]] 'wiki': not
  taken by provider 'wiki': bank; valid: …`), and so is a wiki key on another provider (`[[sink]]
  'main': not taken by provider 'hindsight': repo; valid: …`; `with_author` works for Hindsight
  too). `--base-url`, `--bank`, `--api-key` and `--timeout` at a wiki are an error of the sink
  (`sink 'wiki': provider 'wiki' does not take --bank`, rc 2). `approval` and `maintain_pages`
  are switches of every wiki, see [Approval and maintain_pages](#approval-and-maintain_pages);
  several wiki sinks, one of them the home wiki (`home`), see [Several wikis](#several-wikis).
- Without `[enrich]` (the non-LLM mode) `sync` skips the wiki with `sink 'wiki': needs summary,
  topics from the enrichment but no [enrich] is configured (non-LLM mode)`, rc 2. With it, a
  chat gets its file once its enrichment is current, like any sink that waits for the
  enrichment. The pages are written through the `[enrich]` LLM (`base_url`, `model`,
  `max_output_tokens`, …), in the wiki's `language` (default: `[enrich] language`); an unknown
  `[enrich] provider` skips the wiki (`sink 'wiki': unknown LLM provider …`, rc 2).
- A template or prompt file that cannot be read or is invalid skips the wiki before anything is
  written (`sink 'wiki': the page template … cannot be read (…)`,
  `sink 'wiki': the page prompt is invalid: …`), rc 2; the other sinks still run.
- The wiki's sync cursor is keyed by the repo's path: another `repo` starts from the first chat.

During the run, `sync` prints a line for every page the LLM folds or rebuilds and every split
check (`page homelab/caddy: fold (2 chats)`, `page homelab/caddy: split check (40 chats)`); a fold
in several batches is one line. After the summary line it prints a `PAGE FAILED <topic>:
<reason>` line for every page that failed, then the wiki's counts, which the run record keeps
under `sinks.<name>.finish` (with the failures as `page_failures`):

```text
  finish: chats_new=3 chats_rewritten=1 chats_unchanged=0 chats=212 unreadable=0 topics=18 candidates=140 pages=18 pages_new=1 pages_folded=4 pages_rebuilt=0 pages_deleted=0 pages_failed=0 splits=0 page_calls=6 page_repairs=0 page_input_tokens=41210 page_output_tokens=9876 committed=True
```

- `chats_*` are this run's chat files (written, rewritten, left as they were), `chats` the
  readable chat files in the repo, `topics` the promoted and dormant topics, `candidates` the
  rest. A wiki that copies from the home wiki also has `chats_synced`, after `chats_unchanged`:
  the copies it made equal to the home wiki's file at the end of the run; its commit message
  then reads `spine: 1 new, 0 rewritten, 2 synced chats; …`.
- `pages` are the topic pages after the run, `pages_new`, `pages_folded` and `pages_rebuilt` the
  pages written in it, `pages_deleted` the pages of topics that lost their page, `pages_failed`
  the pages that failed and `splits` the pages split into subpages.
- `page_calls`, `page_input_tokens` and `page_output_tokens` are what the pages cost (repair
  rounds included); `page_repairs` counts the repair rounds among the calls — many of them say
  the page prompt asks for something the model gets wrong; the token counts are 0 when the
  endpoint reports no usage.
- With a forge, `pushed`, `pull_request` and `fallback` say how the run was published, and
  `push_retries` how often a push was tried again after another one came first (see
  [Publishing](#publishing-mode-and-the-fallback)).

A page that failed makes the run end with rc 2; the next run tries it again.

## The repo

```text
<repo>/
├── README.md               # the index, generated
├── SCHEMA.md               # the wiki's conventions, generated
├── wiki-schema.toml        # page types for the knowledge-proxy's wiki check, generated
├── _meta/
│   ├── topics.toml         # by hand; always wins
│   ├── areas.txt           # by hand, optional: the areas this wiki brings along
│   ├── mapping.toml        # where every other label went, generated
│   ├── review.md           # the review view, generated
│   └── pages/<topic>.json  # the content and the sources of each generated page
├── pages/<area>/<topic>[/<subtopic>…].md   # one generated page per topic
├── notes/…                 # by hand, never touched
└── chats/<year>/
    ├── README.md           # the chats of the year, generated
    └── <source>-<8 chars>.md
```

A **chat file** is named by the year of the chat's oldest turn (so the path stays when the chat
grows), its source and the first 8 characters of its id after the `:`. If another chat's file
already lies under that name, the chat takes 12 characters, and if that name is taken too, its
whole id (`claude-chat-2a216988.md`, `claude-chat-2a2169880519.md`,
`claude-chat-2a21698805195c577c94d3598c245269.md`). Spine looks for a chat's file under all three
names, in this order, so a chat keeps the longer name it got even after the other file is gone.
Its front matter, written by spine as one `key: <JSON>` line per key (valid YAML), holds `type`,
`chat_id`, `source`, `title`, `chat_date`, `content_fingerprint`, `areas`, `topics` (the raw
labels of the enrichment, the primary ones first) and `author`: in a wiki with
`with_author = true` the top-level `author` of `spine.toml`, in a copy without it the home wiki's
line, if that has one (a string, else the file cannot be read); the body is the chat template
filled in. In another wiki than the home wiki, a chat file is a copy of the home wiki's (see
[Several wikis](#several-wikis)). If
the front matter under one of the names cannot be read, or other chats hold all three names, the
chat fails loudly (`FAILED <document_id>: <path> …`, rc 2), nothing is overwritten, and the next
sync tries it again. A file whose front matter you broke is listed under "Unreadable chat files"
in `review.md` and does not count; fix or delete it. Until then a page that has the chat among its
sources keeps them and is not rebuilt; its new chats wait ("Pages behind"). A `README.md` below
`chats/` is not a chat file.

**A chat file is written once and rewritten only when the chat itself changes** (its content
fingerprint), so your edits stay — also through `spine enrich --all`, a new `ENRICH_VERSION` or a
`sync --replay`; in another wiki than the home wiki, a copy follows the home wiki's file instead
(see "Always like the home wiki" under [Several wikis](#several-wikis)), so correct a summary
in the home wiki (`spine wiki edit` or any editor, see
[Correcting a summary](#correcting-a-summary-spine-wiki-edit)). Edits to chat files go into the
next spine commit. Its `topics` line changes in two cases only: a split moves the chat
to a subtopic (see "Splitting a page"), and `spine wiki relabel` gives it the labels of its
current enrichment. A rewritten chat file keeps
the labels a split gave it. To give every chat file the text of its current enrichment, delete
`chats/` and run `spine sync --replay --sink NAME`; **your edits to chat files are lost**, and so
is every split: the chats get the labels of their enrichment again, and the pages are rebuilt.

Every run ends with `finish`: it reads `topics.toml`, `mapping.toml` and every chat file, maps
the labels onto topics, writes the pages (see "Topic pages"), then `mapping.toml`, `README.md`,
the year lists, `review.md`, `SCHEMA.md` and `wiki-schema.toml`, commits them with the chat
files and, with a forge, publishes the commit. Spine writes every file atomically (a temp file
in the same folder, then a rename), so an aborted run leaves no half-written file, and only when
its content changes. Only
`chats/**/*.md`, `pages/**/*.md`, `_meta/pages/**/*.json`, `README.md`, `SCHEMA.md`,
`wiki-schema.toml`, `_meta/mapping.toml` and `_meta/review.md` are committed: never
`topics.toml` or `notes/`, even when you staged them (commit those yourself), and no other file
(a `.DS_Store`, an editor's swap file). These names are case-sensitive for git: a folder or file
among them in another letter case (`Chats/`, `readme.md`), which a case-insensitive file system
(macOS) fills with spine's files, stops the commit with `FINISH FAILED: 'Chats' differs from
'chats' only in case; rename it`. A run without changes makes no LLM call and no commit:
the generated files carry the dates of chats and pages, not today's. If `finish` fails, `sync`
prints `FINISH FAILED: <reason>` and ends with rc 2; a broken `topics.toml` or `mapping.toml`
stops it before it writes anything. What that run left uncommitted (its chat files) is committed
by the next run.

**Spine follows no symbolic link in the repo.** A wiki may be shared, and a link committed to it
could point at a file of your machine, say a token, whose content would reach the model, a
message or a pushed file. So a file spine reads or writes there (`_meta/topics.toml`,
`mapping.toml`, `areas.txt`, chat files, pages, `_meta/pages/*.json` and every generated file)
that is a symbolic link, lies in a linked folder or outside the repo is never opened, written or
removed; it counts as a file that cannot be read, with the fixed reason `it is a symbolic link or
lies outside the working copy` and nothing of its content: a linked `topics.toml` stops `finish`
as a broken one does, a linked chat file is listed in `review.md` under its link's path (a linked
folder once, by its own path) and its chat fails, a linked page is left alone, and a generated
file that would land in a link fails the run (`FINISH FAILED: chats/2019/README.md: it is a
symbolic link …`). Replace the link with a plain file (`git rm` it) and run again.

### Correcting a summary: `spine wiki edit`

```bash
spine wiki edit perplexity:bfaa5514… --file corrected.md
spine wiki edit perplexity:bfaa5514… --file - < corrected.md
```

replaces the body of the chat's file in the home wiki's working copy (the chat file is found under
its three names as above) with the text of `--file` (UTF-8 whatever the locale, a byte order mark
dropped; `-` reads stdin): everything after the front matter, which stays byte for byte,
`content_fingerprint`, `topics` and `author` included. The body is trimmed, written after one blank
line and with the line ends the file has (CRLF stays CRLF), and the file is written atomically. It
prints `wiki edit: <file> written`, or `unchanged` when the file has that body already (then it is
not written). Only the home wiki: every other wiki and a summary bank copy its file at the end of
their next run (its fingerprint did not change), with no new approval. The command needs no
`[enrich]`, pulls nothing and commits nothing: the change goes into the next run's commit like any
hand edit, and the next run of the wiki that maintains pages rebuilds the topic pages of the chat
(see "Correcting a page"). Any editor on `<home repo>/chats/<year>/<file>.md` does the same.

`--fingerprint FP` writes only when the file's `content_fingerprint` is `FP`: a form that stayed
open while a run wrote the summary anew for a grown chat cannot put the old text under the new
front matter.

It ends with rc 2 and writes nothing when there is no home wiki, the chat is unknown or deleted,
the home wiki has no file of the chat yet (it waits for its enrichment or the next run) or only
one of an older state of the chat (it grew; the next run writes it anew), that file cannot be
read, `--fingerprint` differs (`the chat changed since; its summary was written anew, reload
it`), `--file` cannot be read or is no UTF-8, the body is empty (whitespace only), or the write
fails.

## Topics

A topic is a path `area/topic[/subtopic]` below an area of the area list, such as
`homelab/reverse-proxy`; the path is its id. A path may be of any depth
(`homelab/reverse-proxy/tls/acme`), in chat files, `topics.toml` and `mapping.toml`; the
enrichment names new topics with at most three segments and goes deeper only for a topic of the
vocabulary (see [Enrichment](enrichment.md)), and a split makes deeper ones. Each label of a
chat file goes to a topic by the first rule that fits:

1. it is an id or an alias in `topics.toml`;
2. `mapping.toml` pins it (a label stays where it was placed once);
3. it is a known topic;
4. its path without the area is that of exactly one known topic (so `ai/hindsight` lands at an
   existing `homelab/hindsight` instead of opening a second topic);
5. a subtopic goes below the topic its parent label (the label without its last segment) went
   to, at any depth (`ai/hindsight/tags` becomes `homelab/hindsight/tags`, and
   `ai/hindsight/tags/x` follows it to `homelab/hindsight/tags/x`);
6. else it is a new candidate.

Labels are compared normalised (lowercase, kebab-case). Where the path without the area fits
several topics, nothing is guessed: the label stays a candidate of its own, and the topics show up
in `review.md` under "Same path in several areas". A subtopic's chats count for every topic above
it too (its parent, the parent's parent and so on); each of them exists as soon as a subtopic
needs it.

### `_meta/topics.toml`

Your corrections, and they always win. Each table is a topic; `aliases` are the labels (or old
ids) that mean it:

```toml
[topics."homelab/reverse-proxy"]
aliases = ["homelab/caddy", "homelab/nginx-proxy"]

[topics."ai/knowledge-pipeline"]            # a table without keys: a canonical topic

[topics."homelab/hindsight"]
see_also = ["ai/knowledge-pipeline", "notes/hindsight-setup.md"]   # see "Topic pages"
```

Aliases are the one kind of correction; with them you

- **override**: a raw label goes to a topic — add it as an alias of that topic;
- **rename**: give the topic its new id and keep the old id as an alias; its labels, its
  subtopics at any depth (`homelab/caddy/tls/acme` becomes `homelab/reverse-proxy/tls/acme`) and
  the entries of `mapping.toml` follow, and the old id disappears from the index and the
  vocabulary;
- **merge**: make the other topic's id (and its aliases) aliases of the one that stays, and
  delete the other table;
- **split**: add single raw labels as aliases of the new topic.

A `topics.toml` with invalid TOML, an unknown key, an id or alias that is no topic path, an alias
at two topics (or one that is another topic's id), two tables with the same id, or a subtopic
with an alias anywhere above it is invalid: the wiki run ends with
`FINISH FAILED: <file>: <reason>`, and `spine enrich` stops with
`enrich: sink '<name>': the wiki's topics are invalid: <file>: <reason>`, rc 2, before anything
is sent to the LLM (in another wiki than the home wiki it only warns and leaves out that wiki's
vocabulary, see [The vocabulary for the enrichment](#the-vocabulary-for-the-enrichment)). The
same holds for a `topics.toml` or `mapping.toml` that cannot be read (a missing permission, a
directory of that name): `<file>: cannot be read (<reason>)`.

### Generated: `mapping.toml`, `README.md` and the year lists

`_meta/mapping.toml` lists `"label" = "topic"` for every label of the chat files that
`topics.toml` does not cover, rewritten on every run with each label's topic as it is now (after
a rename, the new id). `README.md` is the index: a line with the counts, per area the tree of its
topics (promoted and dormant, each subtopic below its parent), a topic with a page linked by the
page's title and description, then the candidates with at least `vocabulary_chats` chats (2+
by default: from this many on a candidate goes into the enrichment's vocabulary; a topic of
`topics.toml` is in it with any count) and, folded, the candidates with fewer chats.
`chats/<year>/README.md` lists every chat of the year, newest first. So every file is linked
from a `README.md`. A year list lies only in a year folder (four digits): a
`README.md` in any other folder below `chats/` is yours. Do not edit the generated files;
correct in `topics.toml`.

### `_meta/review.md`

A dated view of the wiki as it is now, rebuilt on every run; nothing needs to be ticked off. Each
section shows at most `review_limit` lines, except "Unreadable chat files" and "Page problems",
which show all. Most sections list the newest entries first, each line with its date; "Merge?"
is sorted by the share of shared chats, "Large pages" by size, "Pages behind" by the chats
missing, "Unreadable chat files" by path, and their lines carry no date:

- **Promoted** — topics that became topics, on the day they did;
- **Mapped by path without area** — labels placed by rule 4 (another area, the same path);
- **Same path in several areas** — topics in different areas with the same rest of the path;
  merge them in `topics.toml` if they mean one thing;
- **Merge?** — two promoted topics, neither above the other, sharing at least
  `merge_min_shared` chats and at least `merge_overlap` of the smaller one's chats (a subtopic's
  chats count for its parent too, so a parent and its subtopic are never suggested);
- **New candidates (2+ chats)** — candidates by the day they reached `vocabulary_chats` chats
  (the second by default; the heading names the number);
- **Dormant** — topics without a chat for more than `dormant_days` days;
- **Unreadable chat files** — every one, with the reason (no cap);
- **Pages written** — every generated page by the day it was last built from scratch, with the
  reason (`new`, `source removed`, `changed chat`, `late chat`, `command`, `split`,
  `invalid data`);
- **Split** — the pages split, and into which subtopics;
- **Large pages** — pages larger than `split_tokens`, with their size and when a split was last
  checked;
- **Pages behind** — pages that do not yet hold all their chats (a page that failed, or one
  waiting for a chat file that cannot be read);
- **Page problems** — what the page step found: page data or an own page that cannot be read, a
  `see_also` entry that leads nowhere, a chat file under a name that is no chat file (no cap).

### Thresholds

Set at the wiki's `[[sink]]`; the defaults:

| Key | Default | Meaning |
|---|---|---|
| `promote_chats` | 3 | a candidate becomes a topic at this many chats (all topics below it included) … |
| `promote_days` | 14 | … spread over at least this many days |
| `dormant_days` | 182 | a topic whose last chat lies more days back is dormant (it stays in the index) |
| `vocabulary_chats` | 2 | a topic with at least this many chats goes into the vocabulary; the index and `review.md` name the candidates from this many chats on |
| `merge_overlap` | 0.6 | a merge is suggested from this share of shared chats (above 0, at most 1) … |
| `merge_min_shared` | 5 | … and only from this many shared chats |
| `review_limit` | 30 | lines per section of `review.md` |
| `page_batch_tokens` | 20000 | the chats folded onto a page in one LLM call, in tokens |
| `split_tokens` | 4000 | a page whose content is larger is split into subpages |
| `related_limit` | 5 | at most this many related topics on a page … |
| `related_min_shared` | 2 | … each sharing at least this many chats with it |
| `split_excerpt_chars` | 600 | the characters of each chat that the split call sees |

Tokens are estimated as characters divided by `[enrich] chars_per_token`. The page thresholds
are positive integers. Keep `split_tokens` well below `[enrich] max_output_tokens`, at about a
third of it: the LLM answers with the whole page as JSON, which takes more tokens than its text.
A page whose fold is still cut off at `max_output_tokens` is split on its content as stored, once
it is due (see "Splitting a page"); raising `max_output_tokens` helps too.

## Topic pages

Every promoted topic (status topic or dormant) has a page, `pages/<topic>.md`, at any depth. A
page is a summary of the summaries: the chats of a topic overlap so much that nobody wants to
read each one. Its content is written by the LLM, in the wiki's `language` (default:
`[enrich] language`), and lies as JSON in `_meta/pages/<topic>.json`, together with its sources
(each chat with a fingerprint of its chat file's body), when and why the page was last built
from scratch and the state of splitting it. Spine renders the Markdown page from that JSON and
the topics on every run, so the mechanical parts are always current: the related topics, the
subpages, the contents line and the sources.

A page (the shipped template `spine/wiki/templates/page.md` has German headings) shows, in this
order: the title; an overview whose length fits the topic; the number of chats and their dates;
**Hängt zusammen mit** (related to): the parent topic, the `see_also` entries of `topics.toml`,
then up to `related_limit` topics with a page that share at least `related_min_shared` chats
(ancestors and descendants left out); **Inhalt**, the contents; **Aktueller Stand** (the current
state); the sections the LLM chooses for the topic; **Unterthemen**, one sentence and a link per
subpage (a parent page only points to its subpages: its own text comes from its own chats and
those of subtopics without a page); **Entscheidungen**, **Verworfen**, **Verlauf** (decisions,
rejected options, the history, newest first); **Quellen**, every chat of the page, newest first.
The fixed sections are always there; without content they show `—`. Every statement cites its
chats: the LLM writes a marker such as `[2026/hermes-c80d2500]` (the chat file's path without
`chats/` and `.md`), and spine turns each run of markers into links named by the chat's date. A
link is made only to what exists after the run, so even the first run leaves no dead links.

The front matter of a page holds `type: "topic"`, `topic_id`, `title`, `description`, `area`,
`parent`, `status` (`active` or `dormant`), `updated` (the date of the newest source),
`synthesized: true`, `sources` (the number of chats), `sources_since_regen`, `regenerated` and
`regen_reason`.

### When a page is written

The chats that flow into a page are those whose labels lead to its topic, or to a subtopic
without a page of its own. They are folded onto the page in date order (ties by `chat_id`), in
batches of at most `page_batch_tokens`: one LLM call per batch gets the page as it is (as JSON,
empty for a new page) and the next chat files (their body, your edits included) and returns the
whole new page. Each run, per page, the first case that fits:

- the page is new (it has no JSON): built from all its chats (`new`);
- a source's chat file cannot be read: no call, the page keeps its content and sources, and its
  new chats wait until you fix the file (`spine wiki regen` and a split still rebuild it, from the
  chats that can be read);
- a source is gone (the chat was deleted, relabelled or moved by a split): rebuilt from all
  (`source removed`);
- a source changed (its text, an edit included, or the chat grew): rebuilt from all
  (`changed chat`); only the body of the chat file counts, its front matter (labels, `author`)
  does not;
- a new chat lies before the newest source: rebuilt from all (`late chat`);
- `spine wiki regen` names it: rebuilt from all (`command`); a split rebuilds it too (`split`),
  and so does page JSON that cannot be read (`invalid data`, listed under "Page problems");
- new chats after the newest source: folded onto the page;
- else the page is left as it is, without a call.

After every batch the page's JSON is written with the chats folded so far, so a run that stops
halfway (the LLM is gone, the process is killed) goes on from there next time, as a plain fold;
no source is folded twice. An answer that is no valid page (invalid JSON, a missing field, a
marker that cites no chat of the page) gets one repair round; if that fails too, or the call
fails, or the output is cut off at `[enrich] max_output_tokens`, the page fails: `PAGE FAILED
<topic>: <reason>`, its page file stays as it was (none, for a new page), the other pages go on,
the run ends with rc 2, and the next run tries it again. Before it is written, every page is
checked (its front matter, one H1, every heading of the template once, every link inside the
repo leads to a file or a heading); a page that fails the check fails the same way.

A topic that is no longer promoted (its chats moved elsewhere) loses its page: the next run
deletes its JSON and the generated page (`pages_deleted`).

### Correcting a page

**Correct at the source**: edit the summary in the home wiki's chat file (`spine wiki edit` or
any editor, see [Correcting a summary](#correcting-a-summary-spine-wiki-edit)). The next `sync` of
the instance that maintains the wiki's pages takes the correction in: the edited body is a changed
source, so every page the chat is on is rebuilt from all its chats (`changed chat`), one LLM pass
per page, and from then on it stays; no `spine wiki regen` is needed for it. Another wiki copies
the corrected file in its next run, before its page step, so the instance that maintains its
pages rebuilds them in the same run; a copy pushed by a colleague is taken in by the
maintainer's next run. A change to the topics in `_meta/topics.toml` reaches a page with
`spine wiki regen <topic>`.

**Hand edits to a generated page are lost on the next run**: spine renders it anew every time.
Your own pages belong in `notes/`, which spine never touches; link them from a topic page with
`see_also`. A page under `pages/` without `synthesized: true` in its front matter is yours as
well and never touched (a front matter that cannot be read counts as yours, too, and is listed
under "Page problems"; if spine wrote that page, its JSON stays, and once you fix the front matter
the page goes on from it without a call), but spine then writes no page for that topic: its chats
flow into the nearest generated page above it, and the index and the parent page still link
yours. `spine wiki regen` refuses such a topic.

`see_also` entries in `topics.toml` join "Hängt zusammen mit" after the parent: an entry ending
in `.md` is a file relative to the repo (`notes/hindsight-setup.md`), any other a topic with a
page (an alias works). An entry that leads nowhere is left out and listed under "Page problems".

### Splitting a page

When a page's content grows larger than `split_tokens`, one LLM call proposes subtopics: it gets
the page's overview, the existing subtopics and every chat of the page (its title and the first
`split_excerpt_chars` characters of its chat file), and groups the chats under new slugs. **This
one call carries every chat of the page**, so a very large page means one large request;
`split_excerpt_chars` makes it smaller. A group whose topic would not be promoted
(`promote_chats` chats over `promote_days` days, counting the chats the topic has already, if the
LLM reuses an existing subtopic) is dropped, unless its topic has a page already; so is one that
`topics.toml` sends elsewhere. In the chat files of the groups kept, the labels that name the
page's topic become `<topic>/<slug>` (the `topics` line only; the original labels stay in the
SSOT's enrichment). The page and its new subpages are then rebuilt in the same run. The depth is
open: a subpage that grows too large is split in turn.

A page is checked once per run at most; if nothing was split, the next try waits until the page
has grown by `promote_chats` chats ("Large pages" in `review.md` shows it meanwhile). A page whose
fold failed in the run (say, its answer was cut off at `[enrich] max_output_tokens`) is checked
too, on its content as stored; if it is split, the rebuild after the split takes the place of the
failed fold. A failed split call is a failure of the page (`PAGE FAILED`), tried again next run.

`topics.toml` always wins: an alias moves a split label wherever you want it. To undo a split,
make the subtopic an alias of the page's topic:

```toml
[topics."ai/hermes-agent"]
aliases = ["ai/hermes-agent/skills"]
```

Its chats flow back into the page, the subpage and its JSON are deleted, and no later split moves
a label that `topics.toml` makes an alias of the page's topic (the chat files keep the label
`ai/hermes-agent/skills`). The same alias, set before a split, blocks that subtopic: a group
whose slug it names is dropped.

### `spine wiki regen` and `spine wiki relabel`

```bash
python -m spine wiki regen homelab/caddy        # rebuild these pages from all their chats
python -m spine wiki regen --all                # rebuild every generated page
python -m spine wiki relabel                    # the labels of the current enrichment, then a run
```

Both need the wiki `[[sink]]` and `[enrich]`; without them they stop with
`wiki: no [[sink]] with provider 'wiki' in spine.toml` or
`wiki: needs [enrich] in spine.toml (the pages are written by the LLM)`, rc 2. `--sink NAME`
names any wiki; without it they take the one wiki that maintains pages (whether it is the home
wiki or not). If no wiki does, they stop with
`wiki: no wiki maintains pages (maintain_pages = false on every wiki)`; if several do, with
`wiki: several wikis maintain pages (wiki, team); name one with --sink` (in `spine.toml`'s
order), rc 2. A wiki named with `maintain_pages = false` has no pages to rebuild:
`wiki regen: this wiki does not maintain pages (maintain_pages = false)`, rc 2. The wiki is
checked as in `sync` (the repo, the token and the forge, the templates, the prompts, the LLM
provider) before the first call; with a forge, its branch is pulled first, as in `sync`. Then
they finish a wiki run as `sync` does: the pages that need it, the derived files and one commit,
published with a forge, with the same `PAGE FAILED`, `finish:`, `NOTE` and `PUBLISH FAILED`
lines and rc 2 when a page or publishing failed. A broken wiki (an invalid `topics.toml`, a file
that cannot be read) ends with `FINISH FAILED: <reason>`, rc 2. The run log records them as the
command `wiki`.

- **`regen TOPIC …`** rebuilds the pages of the topics named (written like a label; an alias in
  `topics.toml` works) from all their chats; `--all` rebuilds every generated page. Name topics
  or pass `--all`, not both. A topic without a page (unknown, or a candidate) is an error before
  any call: `wiki regen: 'ai/x' has no page (only promoted topics have one)`. So is a topic whose
  page is your own (no `synthesized: true`, or a front matter that cannot be read):
  `wiki regen: 'ai/x' has an own page (no synthesized: true); spine does not regenerate it`.
  `--all` rebuilds the generated pages only.
- **`relabel`** gives every chat file the labels of its stored enrichment, and only where that
  enrichment is current for the file (the same content fingerprint and the current
  `ENRICH_VERSION`); the others are skipped. Only the `topics` line changes, and the labels a
  split gave the file are kept. It prints `relabel: relabeled=… unchanged=… skipped=…` first.
  Use it after `spine enrich --all` with a new vocabulary or prompt.

**What it costs:** a rebuild sends every chat of the page again, in batches of
`page_batch_tokens`, plus the page as it grows. `regen --all` does that for every page — about
as many input tokens as all chat files together, more where a chat is on several pages — and a
relabel that moves many chats rebuilds every page that lost or gained one. The `finish:` line
shows what a run cost (`page_calls`, `page_repairs`, `page_input_tokens`, `page_output_tokens`).

### Your own page template and prompts

The page template (`spine/wiki/templates/page.md`), the prompt that writes a page
(`spine/wiki/prompts/page.md`) and the prompt that proposes a split
(`spine/wiki/prompts/split.md`) are files. To change one, copy it, edit it and set
`page_template`, `page_prompt` or `split_prompt` at the wiki's `[[sink]]` (relative to the config
file's directory).

- The template's placeholders are `$title`, `$overview`, `$chat_count`, `$first`, `$last`,
  `$related`, `$contents`, `$state`, `$sections`, `$subtopics`, `$decisions`, `$rejected`,
  `$history` and `$sources`; `$overview`, `$state`, `$sections` and `$sources` are required. Its
  `## ` headings are the fixed sections every page has once; keep placeholders out of those
  lines. The front matter is written by spine, not the template. Before any LLM call, spine
  renders an empty page with the template and checks it as it checks every page; one that fails
  skips the wiki (`sink 'wiki': the page template is invalid: <file>: expected exactly one H1,
  found 0`).
- A prompt may use `$language` (the page prompt must); write `$$` for a literal `$`.

A file that cannot be read or is invalid skips the wiki (rc 2), see "Setting it up". A new
template applies to every page on the next run; a new prompt to the pages written from then on
(`spine wiki regen --all` to rewrite all of them).

A wiki writes its pages in its `language` at its `[[sink]]` (`language = "English"`), else in
`[enrich] language`. The shipped templates have German headings, so a wiki in another language
sets its own `page_template` too. Only the instance that maintains the pages uses `language`
(with `maintain_pages = false` it is accepted and left alone, like the page template and the
prompts). The chat files stay in `[enrich] language`: they are the enrichment's summaries. A new
language applies to the pages written from then on (`spine wiki regen --all` to rewrite all of
them).

## The vocabulary for the enrichment

When `spine enrich` (or `--enrich`) starts, it reads the working copy of every wiki sink —
`topics.toml`, `mapping.toml` and the chat files — and computes each wiki's vocabulary with that
wiki's thresholds: every topic of its `topics.toml` with its aliases, and every topic with at
least its `vocabulary_chats` chats. The vocabularies of all wikis are merged into one: every
topic once, with the aliases any wiki gives it. So your chats land on topics that colleagues
brought into a shared wiki or fixed in its `topics.toml`. (Each wiki still maps the labels with
its own `topics.toml`; in the merged list an alias of one wiki may stand at two topics, or be
another wiki's topic.) Topics whose area is in no area list are left out (the effective list,
see [The areas a wiki brings along](#the-areas-a-wiki-brings-along-_metaareastxt)). The enrichment
shows the model this list through `$topics` and marks each topic of a result `known` when its
raw label is an id or an alias of it (see [Enrichment](enrichment.md)). So what the last wiki
runs wrote is what the next `spine enrich` sees; an edit to a `topics.toml` counts from the next
`spine enrich` on. With a forge, that is the working copy as the last run pulled it:
`spine run --enrich` enriches before its sync pulls. Without a wiki sink there is no vocabulary
(`(none yet)`).

A home wiki with a repo that is missing or not the top of a git work tree, an invalid
`topics.toml`, or a broken `_meta/mapping.toml` (which stops that wiki's `finish` too) stops
`spine enrich` and `--enrich` with rc 2 before anything is read in or sent to the LLM, the
message naming the sink (`enrich: sink 'wiki': …`; a wiki without `repo` is refused earlier,
when `spine.toml` is loaded). Another wiki that cannot be read for one of
these reasons — say a colleague's typo in the shared wiki's `topics.toml` — only loses its
vocabulary: ``WARNING: enrich: sink 'team-ada': <reason>; enriching without its topics``, the
enrichment goes on with the vocabularies of the other wikis, reading in and the sync go on too,
and the command ends with rc 2 (the run log keeps the warning under `warnings`). With a forge,
its sync pulls a colleague's fix, so the next run is whole again. A grown vocabulary makes no
enrichment stale: `spine enrich --all` re-enriches, but the chat files of unchanged chats keep
their labels until `spine wiki relabel`.

## Your own chat template

The body of a chat file comes from a template, `spine/wiki/templates/chat.md` by default (German
headings, for the default `language = "German"`). To change it, copy it, edit it and set
`chat_template` at the wiki's `[[sink]]` (relative to the config file's directory).
Placeholders: `$summary` (required), `$title`, `$source`, `$chat_date`, `$decisions`,
`$state_changes`, `$rejected`, `$open_questions` and `$hard_facts`; `$$` is a literal `$`. The
front matter is written by spine, not the template. A template that cannot be read or is invalid
skips the wiki in `sync` (`sink 'wiki': the chat template … cannot be read (…)` or `… is
invalid: …`, rc 2). A new template applies to the chat files written from then on; to rewrite all
of them, see above. The chat template belongs to the home wiki: every other wiki copies its chat
files (see [Several wikis](#several-wikis)).

## Deleting a chat

`spine delete` (see [Deleting a chat](deleting.md)) removes the chat's file from every wiki —
under any of its names, in any year folder — and commits `spine: delete <n> chat file(s)`. The
pages wait for the next run, which rebuilds every page that had the chat as a source
(`source removed`). If a file under one of the chat's names cannot be read, the deletion fails
(`failed: chats/…: cannot read its front matter; …`) before anything is removed: fix or delete
that file by hand, then re-run. If the commit fails after the file was removed, a re-run reports
the wiki as `deleted` (there is no file left), and the next sync commits the removal.

`spine delete` first checks each wiki's repo and, with a forge, reads the token and builds the
forge; with a forge and `--yes` it then pulls the forge's branch. With `--yes`, a repo that is
no git work tree, a missing token or a pull that fails (`sink 'wiki': …`, rc 2) stops the
command before it touches the SSOT or any sink; the preview names such a wiki as
`wiki (cannot be reached: <reason>)`. Deleting never reads the home wiki, so
`spine delete --sink <another wiki>` works without it. The removal is then published like a run
(titled `spine: delete chat files` as a pull request); a deletion that went out as a pull
request shows it on the wiki's line, `wiki: deleted (pull request: <url>)`. A publish that fails reports the wiki as
`failed: publish failed: …`, the file removed and committed; a re-run publishes it, also with
nothing left to remove. `spine reject` on a manual wiki removes the chat file the same way, from
that wiki only, after a pull; a pull that fails decides nothing. On another wiki than the home
wiki, `reject` (like `approvals` and `approve`) builds the wiki as `sync` does and so needs the
home wiki's repo (`sink 'team-ada': the home wiki 'wiki': …`, rc 2), although it only removes.
A publish that fails there prints `rejected <id>: removed, but publish failed: …` (rc 2);
running the same `reject` again publishes the removal.

## `SCHEMA.md`, `wiki-schema.toml` and the year lists

Spine writes two files on every run, byte for byte from the shipped ones in
`spine/wiki/templates/`, so edits to them are lost:

- `SCHEMA.md` tells a reader (a person or an agent) the wiki's conventions: the layout, the chat
  files, the topic pages, `topics.toml` and how sources are cited.
- `wiki-schema.toml` gives the knowledge-proxy's wiki check (`kp validate`) the page types
  `chat` (`chats/*/*.md`) and `topic` (`pages/**/*.md`), with the front matter each requires;
  `_meta/**`, `SCHEMA.md` and `notes/**` are not checked.

With the index and the year lists (`chats/<year>/README.md`), every chat file and page is linked
from a `README.md`.

## A forge (Forgejo, GitLab)

With a forge the wiki lives in a repo there too: before every run spine brings the forge's state
in (a merge), after it publishes its commit, pushed to the branch or as a pull request. What
changes on the forge (a merged pull request, your notes) comes in with the next run; a summary,
though, is corrected in the home wiki (see "Correcting a page"). Two forges are known: Forgejo
(and Gitea) and GitLab, on gitlab.com or self-hosted. On GitLab a pull request is a **merge
request**; this page says pull request for both.

### Setting it up

1. Create the repo on the forge (private, if your summaries are) and a token for spine that may
   read and write it.
   - Forgejo: Settings → Applications → Access tokens, with the permission "repository: read
     and write".
   - GitLab: a project access token or a personal access token with the role Developer and
     the scopes `api` and `write_repository`, the least that works (tried on gitlab.com):
     `read_api` is not enough, since opening a merge request needs `api`, with `direct_write`
     too when the branch is protected. To push straight into a protected `main` the token
     needs Maintainer. gitlab.com protects `main` against Developers by default, so with
     `direct_write` and a Developer token the run's changes go as a merge request (the
     [fallback](#publishing-mode-and-the-fallback)).
     The first push into an empty project needs a Maintainer: gitlab.com (by its default
     protection of the initial branch, set per group or instance) refuses it to a Developer
     ("You cannot push the initial commit because the default branch is protected …"), and
     there is no branch yet for a merge request. Use a token with the role Maintainer for the
     first run, or let a Maintainer push the wiki repo's first commit with their own credentials
     (`git -C ~/wiki push origin main`) after a run committed it; after that a Developer token is
     enough. `spine check` cannot see this protection: it says "can push" beforehand.
     The check of the right to push reads the token user's membership (`members/all`): an
     instance admin who is not a member of the project is reported as unable to push by
     `spine check` (the run itself is not affected: it pushes and only asks after a refused
     push).
2. Give the wiki `[[sink]]` the forge (below).
3. Let spine clone the repo into the wiki's `repo` (see [`spine wiki init`](#spine-wiki-init)):

   ```bash
   python -m spine wiki init
   ```

   Or clone it yourself, with your own git credentials, by the forge's own clone URL
   (`git clone https://git.example/you/wiki.git ~/wiki`); the clone is the wiki's `repo`. On
   GitLab clone from the `.git` address, as GitLab's Clone button gives it: a clone from the
   bare address leaves an origin that spine's fetch and push cannot use, because GitLab
   redirects it and spine follows no redirect.

The forge in the wiki's `[[sink]]`:

```toml
[[sink]]
name       = "wiki"
provider   = "wiki"
repo       = "~/wiki"
forge      = "forgejo"
web_url    = "https://git.example/you/wiki"   # the repo's address: no ".git", no "/" at the end
token_file = ".forgejo-token"                  # or token_env = "SPINE_WIKI_TOKEN"
# branch   = "main"                            # the branch spine pulls, publishes and links
# mode     = "direct_write"                    # or "pr_only", see "Publishing"
```

- `forge` names the type of forge: `forgejo` (Forgejo and Gitea) or `gitlab` (gitlab.com or
  self-hosted). `forge` and `web_url` go together; an unknown one is a config error that lists
  the known ones.
- `web_url` is the repository's address, without credentials, `.git` or a `/` at the end; the
  pages link to it. On Forgejo it is `http(s)://host/owner/repo`; on GitLab the project's
  `http(s)://host/group[/subgroup…]/project`, in subgroups at any depth
  (`https://gitlab.com/team/docs/wiki`). A GitLab installed under a sub-path of its host
  (`https://host/gitlab/group/project`) cannot be told from a subgroup and is not supported.
  Anything else is a config error that names the forge's address form, never the value:
  `[[sink]] 'wiki': web_url must be the project's address http(s)://host/group[/subgroup…]/project (no credentials, no '.git', no '/' at the end)`.
- The links of a page's contents line go to its headings' anchors, which spine builds by the
  wiki's forge (`spine/wiki/anchors.py`): GitLab keeps every `-` ("Fragen & Antworten" →
  `#fragen--antworten`), as gitlab.com does (checked 2026-11); an older self-hosted GitLab may
  join runs of `-` into one, so a contents-line link to a heading with `&` or " - " may then
  jump nowhere. Forgejo, and a wiki without a forge, join the words by one
  (`#fragen-antworten`).
- `token_env` names an environment variable, `token_file` a file (relative to the config file's
  directory), that holds the token; one of them, not both. Without either, git uses its own
  credentials (a credential helper, an ssh remote) and the forge's API none. A variable that is
  not set, a file that is missing, empty or cannot be read, or one that holds no token (one word
  of printable ASCII) skips the wiki with a message naming the source, never the token —
  `sink 'wiki': token_env SPINE_WIKI_TOKEN is not set`,
  `sink 'wiki': the token file '/home/you/.forgejo-token' cannot be read (No such file or
  directory)` — rc 2; the other sinks still run.
- `branch` (default `main`) is the forge's branch spine pulls, publishes to and links. The repo
  must be on it: a fresh clone of an empty repo (or a `git init`) is pointed at it before the
  first commit; another branch or a detached HEAD skips the wiki.
- `mode` (default `direct_write`) says how spine publishes, see below.
- `push_attempts` (default 3, a positive integer) bounds the pushes of one publish when another
  push came first, see [Publishing](#publishing-mode-and-the-fallback).
- The sink's `name` names spine's own branch `spine/<name>`, so with a forge it may hold
  letters, digits, `.`, `_` and `-` only.
- `branch`, `mode`, `token_env`, `token_file` and `push_attempts` without a forge are a config
  error (`… not used without forge and web_url`), and so is `mode = "pr_only"` without forge,
  web_url and a token.
- The repo's remote `origin` must be the repository `web_url` names: spine compares its whole
  path (owner and repo; on GitLab group, subgroups and project) in any case, with or without
  `.git`, in every form git takes (`https://…`, `ssh://…`, `git@host:owner/repo.git`), and the
  URLs origin pushes to as well. The host is not compared, so a clone over an internal name of
  the same forge is fine. Another repository skips the wiki before anything is fetched or
  pushed:
  `sink 'wiki': wiki repo /home/you/wiki: origin is other/wiki but web_url names you/wiki; clone the repository web_url names`.

The token goes to git only in the environment of its commands, as the header of an
`http.extraHeader` (git's credential helper is off then), and to the forge's API as a header;
never into a URL, a command line, `.git/config`, a message or the run log. git sends it to the
host of `origin`: use the forge's own clone URL there. A forge that refuses it (401, 403) gives
git's or the API's message with `(check the token in token_env SPINE_WIKI_TOKEN)` (or the token
file) at the end; without a token configured,
`(no token configured: set token_env or token_file)`. git never asks for anything: no prompt,
no askpass program, ssh in batch mode. Nor does it wait for ever: a forge that stops answering
fails the command like one out of reach — over http(s) after a minute below 1000 bytes a second
(a forge that stalls in the TLS handshake only after curl's connect timeout of 300 seconds, so
up to five minutes), over ssh after 15 seconds without a connection or a minute without an
answer.

### `spine wiki init`

```bash
python -m spine wiki init                 # the home wiki
python -m spine wiki init --sink team     # another wiki
```

sets up the wiki's `repo`. A wiki without a forge gets a fresh git repository there
(`git init`; missing parent folders are made, `core.autocrlf` is `false`):
`wiki init: created a git repository in /home/you/wiki`, rc 0. Where git cannot find an identity
for commits (no `user.email`, a host without a domain), the new repository gets its own,
`user.name = spine` and `user.email = spine@localhost`, so the wiki's commits work. A `repo`
that is the top of a git work tree already is left as it is (`wiki init: /home/you/wiki is
already set up`, rc 0);
anything else there (a plain folder, a file, a folder inside another work tree) stays untouched:
`sink 'wiki': wiki repo /home/you/wiki exists but is not a git repository`, rc 2.

A wiki with a forge: `spine wiki init`
clones the repository `web_url` names (from `<web_url>.git`: GitLab redirects the bare address
there, and spine never follows a redirect) into the wiki's `repo` and puts it on `branch`: the
forge's branch is checked out; an empty repository's clone is pointed at it before the first
commit. Missing parent folders are made, and `core.autocrlf` is `false` in the clone from the
start, so no checkout rewrites line endings. The token (`token_env` or `token_file`) goes to git
as everywhere else, in the environment only: never into the remote URL, `.git/config` or a
message. git clones into a temp folder `.<name>.init-<random>` beside `repo`, renamed once the
clone is on its branch; a failure removes the temp folder (parent folders it made for `repo` stay).
It needs no `[enrich]` and no `maintain_pages`, and is recorded in the run log as `wiki`
(`{"action": "init", "sink": …, "result": "cloned" | "created" | "present"}`).

- `wiki init: cloned https://git.example/you/wiki into /home/you/wiki`, rc 0.
- A `repo` that is a clone of the repository already (its origin as spine compares it, see
  above) is left as it is: `wiki init: /home/you/wiki is already set up`, rc 0.
- Anything else at `repo` (an empty folder, a clone of another repository, a work tree without
  origin, a file) stays untouched:
  `sink 'wiki': wiki repo /home/you/wiki exists but is not a clone of you/wiki`, rc 2.
- spine makes a new branch only in an empty repository. A repository with commits but without
  `branch` names its branches (sorted, the first ten, then `…`) and the ways out, rc 2:
  `sink 'wiki': the repository has commits but no branch 'main' (its branches: team, wiki); set branch to one of them, create 'main' in the forge, or use an empty repository`.
- A clone the forge refuses (401, 403, `Authentication failed`, `could not read Username`) says
  so and where the token comes from, with git's last line behind it, rc 2:
  `sink 'wiki': the forge refused access to you/wiki: the token is invalid or lacks read and write access to this repository (check the token in token_env SPINE_WIKI_TOKEN); git: fatal: unable to access 'https://git.example/you/wiki/': The requested URL returned error: 403`
  (or the token file, as above). Without a token it is
  `sink 'wiki': the forge refused anonymous access to you/wiki (no token configured: set token_env or token_file); git: …`.
- A repository the forge does not show (git's `repository '…' not found`, a forge's
  `Repository not found`), likewise:
  `sink 'wiki': the forge shows no repository you/wiki: it does not exist, or the token cannot see it (check the token in token_env SPINE_WIKI_TOKEN); git: fatal: repository 'https://git.example/you/wiki/' not found`.
- A token that cannot be read, or a clone that fails otherwise, is `sink 'wiki': <reason>`
  (`git clone failed: <git's message>` for the clone), rc 2.

A command that writes into a wiki whose `repo` does not exist says what to do:
`sink 'wiki': wiki repo /home/you/wiki does not exist (run spine wiki init)`; so does
`spine check`, also on the line of a sink that copies from such a home wiki. For a wiki with a
forge, on the wiki's own line `spine check` asks the forge already whether the clone and the first push would work:
whether it shows the repository to the token, whether the token may push to it, and whether
the repository is empty or has `branch` (see
[Checking the setup](sinks.md#checking-the-setup-spine-check)). It cannot see GitLab's
protection of the first push into an empty project (see the GitLab token under
[A forge](#a-forge-forgejo-gitlab)). A `repo` that is a link to nothing is not missing:
`spine wiki init` refuses it, and the other commands say `(git init or clone it first)`.

### Pulling before every run

Every command that writes into the wiki — `sync`, `run`, `spine wiki regen` and `relabel`,
`spine delete` and `spine reject` — first **pulls**: it checks the repo, its remote `origin` and
that it is on `branch`; commits what an aborted run left in spine's paths
(`spine: changes from an unfinished run`); fetches origin and merges `origin/<branch>` with
`git merge`: a fast-forward when spine has no commit of its own, else a merge commit. Not a
rebase: after spine's pull request was squash-merged a rebase would fail, while a merge
recognises the same changes on both sides. Then the command writes, commits and publishes. A
pull that fails skips the wiki before anything is written or pushed (`sink 'wiki': <reason>`,
rc 2); `sync` and `run` still run the other sinks.

**A conflict** in spine's generated files alone resolves itself: spine takes its own side of
`README.md`, the year lists `chats/<year>/README.md`, `_meta/mapping.toml`, `_meta/review.md`,
the pages it wrote (`synthesized: true` on both sides) and their page data (`_meta/pages/`),
`SCHEMA.md` and `wiki-schema.toml`, and commits the merge; a run that maintains the pages
rewrites them anyway. An own page is never resolved automatically, nor is one whose front matter
cannot be read.
This happens when the forge squash-merged an older state of spine's pull request (a later run
of spine's could not push). So merge spine's pull requests with "Create merge commit" rather
than squash: git then knows spine's commits, and nothing conflicts.

Any other conflict — the same lines changed here and in the forge in a chat file, say a summary
edited in both, in an own page, `_meta/topics.toml` or `notes/` — needs you. It aborts the merge
and leaves the tree as it was:
`sink 'wiki': merging origin/main failed (conflict in chats/2026/….md); resolve it in /home/you/wiki by hand`.
Resolve it in the repo (`git merge origin/main`, fix the files, `git commit`), then run spine
again: it publishes the merge. A merge left unfinished is
`wiki repo … has an unfinished merge (conflict in …); resolve it by hand`.

### Publishing: `mode` and the fallback

After every run spine publishes `HEAD`, also when the run made no commit: a run publishes what
an earlier one could not.

- **`mode = "direct_write"`** pushes to `branch`, unless there is nothing to publish (below):
  `pushed=main` on the `finish:` line. When the forge refuses the push, spine asks its API about
  the branch. If it is protected and the token may not push to it, the same state goes out as a
  pull request (the **fallback**, below): `pull_request=<url> fallback=True` on the `finish:`
  line, and
  `NOTE: push to main refused (protected branch); opened pull request <url>` (`updated` instead
  of `opened` when that pull request was open already). Every other refused push is an error.
- **`mode = "pr_only"`** never pushes to `branch` (it needs forge, web_url and a token). It
  pushes to spine's own branch `spine/<name>`, with `--force` (the branch is spine's alone: what
  someone else pushes there is overwritten), and opens a pull request from there into `branch`,
  or updates the open one: `pull_request=<url>` on the `finish:` line.

Whether there is something to publish is decided by the content, in both modes: when the tree of
`HEAD` is that of the forge's branch (say, after you squash-merged spine's pull request), nothing
is pushed and no pull request opened. A pull request closed without a merge is opened anew by the
next run, as long as there is something to publish. The run record keeps `pushed`,
`pull_request`, `fallback`, `updated` and `push_retries` under the sink's `finish`.

**When another push came first** (another instance writes the same wiki, see
[Several wikis](#several-wikis)): with `direct_write`, git refuses a push to `branch` once the
forge's branch has moved on since spine fetched it (`! [rejected] … (fetch first)` or
`(non-fast-forward)`). Spine then fetches, merges `origin/<branch>` as it does before every run
(a conflict in spine's generated files alone resolves itself) and pushes again, `push_attempts`
pushes in all (default 3, set at the wiki's `[[sink]]`). No page is computed again: what came in
by the merge goes into the pages on the next run. When the merge leaves nothing to publish,
nothing is pushed. The `finish:` line shows `push_retries=<n>`, how often a push was tried
again; without a retry the key is missing. Any other conflict in that merge fails the publish
(`PUBLISH FAILED: merging origin/main failed (conflict in …); resolve it in /home/you/wiki by
hand`), and so does a last push that is still refused (`PUBLISH FAILED: git push to main failed:
… (origin/main kept moving: 3 attempts)`); the next run publishes what this one could not. Only
this refusal is tried again, never one by the forge itself (`[remote rejected]`: a hook, or a
protected branch, which goes to the fallback). Two pushes at the very same moment are such a
refusal — git prints `remote: error: cannot lock ref …`, then `! [remote rejected] …
(incorrect old value provided)` — and end as a `publish_error` too. `pr_only` and the fallback
push to spine's own branch and need no retry.

Switching from `pr_only` to `direct_write`, or lifting the protection of `branch` after a
fallback, leaves spine's pull request from `spine/<name>` open: spine pushes to `branch` from then
on and never looks at that pull request again. Close it by hand; its changes reach `branch` with
the next push.

A publish that fails — the forge out of reach, a refused push, a failed API call — prints
`PUBLISH FAILED: <reason>` after the `finish:` line, and the run ends with rc 2. Its counts and
its commit stay, the run record keeps the reason as `publish_error`, and the next run publishes
what this one could not. A Developer token's first push into an empty GitLab project fails so
too, though `spine check` said it could push: the check cannot see that protection (see the
GitLab token under [A forge](#a-forge-forgejo-gitlab)).

### Edit links

With a forge, `review.md` links to it: every unreadable chat file gets
`[✎](https://git.example/you/wiki/_edit/main/chats/2026/….md)`, the file in the forge's editor,
and every page under "Pages written" its history (`[history](…/commits/branch/main/pages/….md)`).
The pages link their sources' chat files without ✎: a summary is corrected in the home wiki, with
`spine wiki edit` or any editor (see [Correcting a summary](#correcting-a-summary-spine-wiki-edit)),
and the next run of the wiki that maintains the pages rebuilds them (see "Correcting a page"). A
correction in another wiki's copy is overwritten by its author's next run. The links always point
at `branch`, with `pr_only` too: a page that exists only in an open pull request gives 404 there
until the merge. Turning a forge on, or changing `branch`, rewrites `review.md` once (its links),
without an LLM call.

### Good to know

- **A local wiki with a history of its own** cannot be pulled into a forge repo: git's
  `refusing to merge unrelated histories`. Start from a clone of the forge's repo, or push the
  local wiki to an empty forge repo first (`git push origin main`, with your own credentials).
- **`pr_only` against an empty forge repo** needs `branch` (`main`) on the forge first: a pull
  request needs something to go into. Push a first commit there, or start with `direct_write`.
- **A staged `topics.toml`** can block a merge that is no fast-forward (`git merge failed: …`):
  commit it or unstage it.
- **A forge URL that redirects** (http to https, a renamed repo) fails with git's `The requested
  URL returned error: 301` (or 302): spine never follows a redirect with the token. Use the URL
  the forge redirects to, as the remote `origin` and as `web_url`.
- **Your own git configuration wins** where it is scoped to the URL: an `http.<url>.extraHeader`
  or `http.<url>.followRedirects` in a config file overrides spine's settings for that remote.
  Entries in `GIT_CONFIG_COUNT`/`GIT_CONFIG_KEY_<n>`/`GIT_CONFIG_VALUE_<n>` of your environment
  (a `safe.directory`, a `user.name`) stay in force; spine adds its settings after them. A
  command that carries the token leaves out those of the sections `http`, `credential`, `url`,
  `include` and `includeIf` (an included file could carry the others), and `GIT_CONFIG_PARAMETERS` (what `git -c` hands down to an alias or a hook).
- **Proxies** in the environment (`HTTPS_PROXY`, …) are honoured, by git and by the API calls.
  Use an `https://` `web_url` and remote, so the token never goes to a proxy in clear.
- **`CERTIFICATE_VERIFY_FAILED`** on every https call with the python.org Python on macOS: it
  ships without CA certificates. Run its `Install Certificates.command`, or point
  `SSL_CERT_FILE` at certifi's bundle.
- **Several instances publishing at once**: with `direct_write` the later push merges and is
  tried again (see "When another push came first" under
  [Publishing](#publishing-mode-and-the-fallback)); two pushes at the very same moment end as
  `PUBLISH FAILED`, and the next run publishes.

## Approval and `maintain_pages`

Two switches of every wiki, the home wiki as well as any other:

- **`approval = "manual"`** puts the approval gate in front of the wiki, as in front of any sink
  (see [Sharing chats with a team bank](sinks.md#sharing-chats-with-a-team-bank)): `sync` writes
  only the chats approved for it. `spine approvals --sink wiki` lists the chats waiting,
  `--show <id>` prints the chat file the wiki would get, `spine approve <id> --sink wiki` lets
  the next sync write it, and `spine reject <id> --sink wiki` keeps it out and removes its file
  (see "Deleting a chat").
  - `--show` prints the chat file as rendered from the enrichment; for another wiki than the
    home wiki, the copy of the home wiki's file, your edits there included, with this wiki's
    `topics` line (and `author`, with `with_author`; see [Several wikis](#several-wikis)). For a
    chat that grew after a split moved it, the `topics` line sync writes can differ: it keeps
    the labels of the split.
  - Approving a chat that still waits for its enrichment (`--show` prints
    `(waiting for the enrichment: …)`) approves a summary nobody has seen: approve after
    `spine enrich`. For another wiki, a chat whose file the home wiki does not have yet (for the
    chat as it is now) waits for the home wiki: `--show` prints
    `(waiting for the home wiki: <id>: no chat file in the home wiki yet)` (or `… the home
    wiki's chat file cannot be read (…)`, `… the home wiki's chat file is of an older state of
    the chat`) and `spine approve` marks it `(waits for the home wiki)`; the first sync after
    the home wiki has the file delivers it.
- **`maintain_pages`** (default `true`). With `false`, another instance maintains the pages:
  this one writes, commits and publishes the chat files only — no topic pages, no
  `mapping.toml`, index, year lists, `review.md` or schema files, no LLM call. It does not read
  the page template, the prompts or `language`, and `spine wiki regen` and `relabel` are refused
  (`wiki regen: this wiki does not maintain pages (maintain_pages = false)`, rc 2). Its
  `finish:` line holds the chat counts and `committed`, then what publishing did. A rewritten
  chat file still keeps the labels a split gave it, from the state the maintaining instance
  committed. It still needs `[enrich]`: the chat files are the enrichment's summaries.

## Several wikis

Spine writes as many wikis as you give it `[[sink]]` tables with `provider = "wiki"`. Exactly
one of them is the **home wiki**, your own: the home of your chats' summaries, rendered there
from the enrichment, and the place where you correct them. Every other wiki is the same sink with
the same keys and switches (`approval`, `maintain_pages`, `mode`, `tags`, `with_author`, …); it
differs only in that it copies its chat files from the home wiki. The home wiki is local, without
a forge and without pages (see [Setting it up](#setting-it-up)); a wiki on a forge is always a
further wiki. A Hindsight sink with `content = "summary"` copies from the home wiki as well: the
body of each chat file goes into its bank (see
[What a Hindsight sink gets](sinks.md#what-a-hindsight-sink-gets-content)). What another wiki is
for is up to its configuration: your own wiki with pages on a forge, and a wiki you share with
colleagues:

```toml
author = "Ada Example"                   # top level: your name, for with_author

[[sink]]
name           = "home"
provider       = "wiki"
repo           = "wikis/home"
home           = true                    # the home wiki: your own, on this computer
maintain_pages = false

[[sink]]
name       = "wiki"                      # your pages, on your forge
provider   = "wiki"
repo       = "wikis/wiki"
forge      = "forgejo"
web_url    = "https://git.example/ada/wiki"
token_file = "secrets/wiki-wiki-token"

[[sink]]
name           = "team-ada"             # with your name in it: it names the branch spine/team-ada
provider       = "wiki"
repo           = "~/team-wiki"          # your clone of the shared repo
forge          = "forgejo"
web_url        = "https://git.example/team/wiki"
token_file     = ".team-token"
branch         = "main"
tags           = ["homelab", "ai"]      # only the chats of these areas
approval       = "manual"               # only the chats you approve for it
with_author    = true                   # author: "Ada Example" in every chat file it writes
maintain_pages = true                   # your instance writes the pages; a colleague's has false
```

The rules, the same for every other wiki:

- **The home wiki** has `home = true`. With two or more wiki sinks that is required, on exactly
  one (`config error: wiki sinks 'home', 'team-ada': set home = true on exactly one (your own
  wiki, the home of the summaries)`). A single wiki sink is the home wiki without it, and
  `home = false` on it is an error. Every wiki needs a repo of its own, since the sync cursor
  and the retry list are keyed by the repo's path (`config error: [[sink]] 'team-ada': same repo
  as 'home'; every wiki needs a repo of its own`), and a forge branch of its own: the same
  `web_url` with the same `branch` (`main` when absent) twice is an error
  (`config error: [[sink]] 'team-ada': same forge branch as 'wiki' (https://git.example/ada/wiki
  main); every wiki needs a branch of its own`); the same forge repo on another branch is fine.
- **Coverage.** What is not in the home wiki, no other wiki can get. So the areas of every other
  wiki lie within the home wiki's: when the home wiki has a `tags` filter, every other wiki needs
  one within it, and `include_untagged` only if the home wiki has it too. Else it is a config
  error, such as `config error: [[sink]] 'team-ada': areas medai not in the home wiki 'home'
  (tags ai, homelab)`. A home wiki without a filter takes every area.
- **Copied chat files.** Another wiki renders no chat file from the enrichment: it copies the
  chat's file from the home wiki's working copy, your edits and its line ends included, under the
  chat's own name. So it has no chat template (`config error: [[sink]] 'team-ada': chat_template
  belongs to the home wiki 'home': this wiki copies its chat files`), and `--show` prints that
  copy. Before every run it checks the home wiki's repo; a missing one skips it
  (`sink 'team-ada': the home wiki 'home': wiki repo … does not exist (run spine wiki init)`,
  rc 2).
- **`author`.** With `with_author = true` a wiki sets `author: "<author>"` (the top-level
  `author`) in the front matter of every chat file it writes, the home wiki as well as another.
  Without it, a copy keeps the `author` line of the home wiki's file as it is, or none. Turning
  `with_author` on at the home wiki puts no `author` into the chat files that are there already
  and unchanged; each gets it when its chat grows.
- **Labels belong to each wiki.** The `topics` line of a copy is not the home wiki's but, as in
  any wiki, the raw labels of the chat's enrichment. A chat with several areas brings all its
  labels, also those outside the wiki's areas (as in any wiki with a `tags` filter). A copy
  written again for a grown chat keeps the labels a split of this wiki gave the old one, and
  `spine wiki relabel --sink team-ada` gives the copies the labels of their current enrichment
  (the files of other authors have no enrichment here and are skipped). So a topic that two
  wikis split differently stays split as each did it.
- **Waiting for the home wiki.** A chat that passes another wiki's `tags` filter is delivered to
  it only once the home wiki has the chat's file for the chat as it is now (readable, with the
  chat's current content fingerprint). Until then it waits on that wiki's retry list
  (`deferred`), as for its enrichment: the home wiki has not run yet, its pull failed, or it has
  `approval = "manual"` and the chat is not approved for it — a chat the home wiki does not get,
  no other wiki gets either. A chat the filter routes elsewhere never waits. While a chat waits,
  `spine approvals` does not list it; `spine approve` takes it all the same and marks it
  `(waits for the home wiki)`.
- **Always like the home wiki.** At the end of every run of another wiki (also with
  `maintain_pages = false`, and in `spine wiki regen` and `relabel`), it makes its copies equal
  to the home wiki's files, without a new approval and without an LLM call: every chat file of
  this wiki whose chat the home wiki has a file of, with the same content fingerprint, gets that
  file's text, with its own `topics` line (and its `author` line, with `with_author`). So a
  summary you correct in the home wiki reaches the other wiki on the next run (`chats_synced`
  on the `finish:` line, `… synced chats` in the commit message), and a change a colleague
  makes to such a copy is overwritten. A wiki that maintains pages then rebuilds the pages of
  a corrected chat in the same run (see "Correcting a page"). The limits:
  - A chat that changed (another content fingerprint) keeps its old copy until the run delivers
    the chat; with `approval = "manual"`, after you approve it again.
  - It never creates or removes a file: that stays with delivering (filter, approval), with
    `spine delete` and with `spine reject`.
  - A file whose `author` is another than the one the copy would get is left alone: it is
    someone else's. So when another wiki turns `with_author` on, or changes the name it sets
    (the top-level `author`), its old copies count as someone else's and follow no correction
    until their chat grows.
  - A file that cannot be read, on either side, is skipped; each wiki's `review.md` lists it, if
    that wiki maintains pages.
- **Order.** `spine sync` and `spine run` run the home wiki before every other sink, whatever the
  order in `spine.toml`; the rest keeps that order. So the other wikis find this run's chat
  files. `spine sync --sink team-ada` alone neither runs nor pulls the home wiki: it reads the
  home wiki's working copy as its last run left it.
- `spine wiki regen` and `relabel` take any wiki that maintains pages; without `--sink` they
  mean the one wiki that maintains pages, and with several they ask for `--sink` (see
  [`spine wiki regen`](#spine-wiki-regen-and-spine-wiki-relabel)). The vocabulary for the enrichment comes from every wiki (see
  [The vocabulary for the enrichment](#the-vocabulary-for-the-enrichment)).
- `spine delete` removes the chat's file from every wiki, `spine reject --sink <wiki>` from that
  wiki only (see [Deleting a chat](#deleting-a-chat)).

### Chats that wait for the home wiki

A run of another wiki that delivers nothing while chats wait for the home wiki prints
``WARNING: <n> conversation(s) wait for the home wiki (no chat file there for their current
state): run `spine sync` with the home wiki first.`` Running the home wiki first helps when it
has not seen the chat as it is now. It does not help when

- the home wiki's file of the chat cannot be read: fix it (the home wiki's `review.md` lists it
  under "Unreadable chat files", if the home wiki maintains pages);
- the home wiki has `approval = "manual"` and the chat is not approved for it, or changed since:
  approve it there first (`spine approve <id> --sink wiki`). Until then it waits in every other
  wiki whose areas it is in (`deferred`, tried again every run), and this warning comes back on
  every run that delivers nothing there; approving it at home ends the wait. Rejecting it at home
  does not: the chat then waits in the other wikis for good, and rejecting it for another wiki
  does not help either, because the wait comes before that wiki's approval;
- the home wiki's pull failed (a conflict): resolve it by hand (see
  [Pulling before every run](#pulling-before-every-run));
- `--tags` on the command line gave another wiki areas outside the home wiki's: the flag is not
  checked against the home wiki's areas, so those chats wait for that run, with this warning, and
  drop off with the next run under the configured filter.

`spine approvals --sink team-ada --show <id>` names the reason for one chat (see
[Approval and maintain_pages](#approval-and-maintain_pages)).

### A conflict in a chat file

Spine resolves a merge conflict in its generated files only, never in a chat file. When the same
chat file changed in your working copy and on the forge — say the instance that maintains the
pages split one and rewrote the labels of your copy, while your run rewrote or deleted that copy
— the merge stops, on the pull before a run as in the retry of a push. The wiki is skipped
(`sink 'team-ada': merging origin/main failed (conflict in chats/2026/….md); resolve it in
/home/you/team-wiki by hand`, rc 2), or its publish fails, run after run, until someone resolves
the conflict by hand (see [Pulling before every run](#pulling-before-every-run)).

### What a colleague sets

A colleague runs a spine of their own (their own SSOT, enrichment and approvals) and gives the
shared wiki a `[[sink]]` of their own, with the same `web_url` and `branch`:

```toml
author = "Bob Example"

[[sink]]
name           = "team-bob"
provider       = "wiki"
repo           = "~/team-wiki"
forge          = "forgejo"
web_url        = "https://git.example/team/wiki"
token_file     = ".team-token"         # Bob's own token
branch         = "main"
tags           = ["homelab"]
approval       = "manual"
with_author    = true
maintain_pages = false
```

- **`maintain_pages = false`**: one instance maintains the pages of a wiki, here yours. Every
  other writes and publishes its chat files only, and the maintaining instance folds them into
  the pages on its next run.
- **Their own token**, of their own account on the forge.
- **Their own `author`**, with `with_author = true`: every chat file says whose it is, and the
  sync at the end of your runs leaves their files alone.
- **A sink name of their own.** The name names the branch `spine/<name>` that `mode = "pr_only"`
  and the fallback push to with `--force`: two instances under the same name would overwrite each
  other's pull request. A name with their own name in it (`team-bob`) keeps them apart. Spine
  cannot check this: one instance does not see the other's configuration.

If the shared wiki is their only wiki, it is their home wiki: their chat files are rendered there
from their enrichment, not copied, and `with_author` still puts their name in. If they keep a
wiki of their own besides, that one has `home = true` and the shared wiki copies from it, as
yours does. Two instances that publish to one branch at once are what the retry of a push is for
(see "When another push came first" under [Publishing](#publishing-mode-and-the-fallback)).

### The areas a wiki brings along: `_meta/areas.txt`

A wiki may carry its own area list, `_meta/areas.txt` at the top of its repo, in the format of
`areas.txt` (see [Enrichment](enrichment.md)): one area per line as a lowercase slug, optionally
`: hint`; blank lines and `#` lines are skipped. It is optional and kept by hand, like
`topics.toml`: whoever sets up a team wiki creates it with the team's areas and commits it, and
the team keeps it there. Spine never writes it, never commits it (commit it yourself) and never
resolves a merge conflict in it; the app never writes it either, so nobody's private list (say
`garden`) ends up in a shared wiki.

**The effective area list** is your own list (`[enrich] areas`) merged with the
`_meta/areas.txt` of every wiki sink, the home wiki included, in the order of `spine.toml`. It is
built anew on every read and stored nowhere:

- Your own list comes first, in its order, then each wiki's; an area stands once, where it
  first occurs.
- An area's hints come from every list that gives it one, in the same order, each once
  (compared without surrounding blanks), joined with `; `. Your `homelab: servers, network` and
  the team's `homelab: company servers, VPN` give the model `- homelab: servers, network;
  company servers, VPN`. A list without a hint for the area adds none; which wiki a hint came
  from is not shown to the model. The app points out such differences (see
  [The app](app.md)).
- It is the area list everywhere one counts: `$areas` in the prompt, the schema and the check of
  the model's answer, the vocabulary (topics whose area is in no list are left out), the check of
  every `tags` filter, and the area boxes of the app's sink forms.

So whoever joins a team wiki files their chats under the team's areas from the next run on,
without keeping the team's areas in their own `areas.txt`; an area the team adds later counts
the same way. Your own `areas.txt` is still required (`[enrich] areas`); a colleague whose only
wiki is the team wiki writes the team's list into it, and equal entries merge. Areas mean the
same in every list: there is no mapping of your `homelab` onto the team's `infra`.

Each wiki is read from its working copy as its last run left it, as for the vocabulary: a change
the team makes counts once a run has pulled it (`spine run --enrich` enriches before its sync
pulls, so from the run after). A new area applies to chats enriched from then on, new and grown
ones. Chats enriched before keep their areas until `spine enrich --all` and
`spine sync --replay --sink NAME` (see [Enrichment](enrichment.md)).

**A filter does not grow by itself.** A `tags` filter is your consent to what you share: an area
the team adds reaches the team wiki from your instance only once you add it to that wiki's
`tags` (in the app with **Aufnehmen**). Only the list of possible areas grows by itself.

What goes wrong, and what it does:

- **No `_meta/areas.txt`**, or one with no area (only blank and `#` lines): the wiki adds no
  areas. Nothing is said.
- **A wiki without its working copy** (the home wiki too): it adds no areas, with
  `WARNING: … sink 'team-ada': no working copy (run spine wiki init); its areas are left out`,
  rc 2. (The enrichment stops anyway on a home wiki without its working copy, for its
  vocabulary.)
- **Your own list cannot be read or is invalid**: an error, as without wikis: the enrichment
  stops before anything is read in or sent, and every sink with a `tags` filter reports it and
  is skipped (rc 2); the other sinks run.
- **The home wiki's `_meta/areas.txt` cannot be read or is invalid**: the same error
  (`sink 'home': its area list _meta/areas.txt is invalid: …:3: duplicate area 'ai'`).
- **A `_meta/areas.txt` (or its `_meta`) that is a symbolic link**, or one that lies outside the
  working copy, is never read: a link committed to the shared wiki could point at a file of
  your machine, say a token, whose lines would reach the model, the app and the delivered tags.
  It counts as a file that cannot be read
  (`sink 'team-ada': its area list _meta/areas.txt cannot be read (it is a symbolic link or lies
  outside the working copy)`), with nothing of its content in the message: an error for the home
  wiki, a warning for another, as below. Commit the list as a plain file.
- **Another wiki's `_meta/areas.txt` cannot be read or is invalid** (a colleague's typo): only
  that wiki's areas are left out,
  `WARNING: … sink 'team-ada': its area list _meta/areas.txt is invalid: …; its areas are left out`,
  the rest goes on and the command ends with rc 2. A sync pulls the fix. Chats enriched in the
  meantime lack that wiki's areas and are not re-enriched by themselves, and a filter naming one
  of them warns as below.

These warnings come from `spine enrich` and `--enrich` (after the command's name, `enrich:`,
`run:`, …), once per command; from `sync` and from `approvals`, `approve` and `reject` only when
a sink they run has a `tags` filter (the list matters to a sink only through its filter);
`spine run --enrich` prints them at its start, with the enrichment's checks, and its sync does
not repeat them. `spine check` names the effective list on its
`areas` line (see [sinks.md](sinks.md#checking-the-setup-spine-check)). A command that writes a
run record keeps them under `warnings`.

**A filter naming an area in no list** — say the team removed or renamed `kunden` from its
`_meta/areas.txt` while your `tags` still names it — is a warning, not an error:
`WARNING: sink 'team-ada': tags filter names area(s) in no area list: kunden`, rc 2. The sink
runs and filters as written (the old area still takes the chats whose enrichment carries it), so
a team that changes its list stops no member's sink. `sync` and `run` record it under the run's
`warnings` and as the sink's `stale_tags` in the run log; `approvals`, `approve` and `reject`
warn the same way (`approve` and `reject` record it under their run's `warnings` too), and
`spine check` on its `areas` line. Take the area out of the filter (in the app
with **Entfernen**) to end the warning; see
[Area routing](sinks.md#area-routing-into-separate-banks).

## Reading the wiki through the knowledge-proxy

Agents read the wiki through the knowledge-proxy (spine itself never does). Give the wiki a
forge (or push the repo to one yourself), then add it to the proxy's config as a read-only wiki
source — no `mode`: spine is the wiki's only writer:

```toml
[sources.wiki]
type = "wiki"
purpose = """Your own wiki, written by spine from your AI chats: one summary per chat and one \
page per topic that summarises them. Conversational: check hard facts in facts_wiki."""
repo_url = "https://git.example/you/wiki.git"
web_url = "https://git.example/you/wiki/src/branch/main/"
trust = "conversational"
ignore = ["_meta/**", "SCHEMA.md"]   # spine's bookkeeping, not for search
# token_file = "/run/secrets/wiki_token"   # read:repository, for a private repo
```

`kp validate <clone>` checks the wiki against its `wiki-schema.toml`. The example is a wiki on
Forgejo: the proxy has its own list of forges and builds heading anchors by Forgejo's rule, so
on a wiki on GitLab a link to a heading may resolve differently in the proxy than in GitLab.

## Not yet

Several instances that maintain the pages of one wiki (the retry of a push is a safety net; it
computes no page again), regenerating pages as a check, and compacting a page's history.
