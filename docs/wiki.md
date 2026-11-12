# The wiki

The wiki sink writes your own wiki into a local git repo: one Markdown file per chat (its
enrichment: title, summary, decisions, facts), the chats' topic labels mapped onto topics, an
index and a review view, and one commit per run. The repo is the wiki's whole state; spine keeps
no wiki state anywhere else. It needs the [enrichment](enrichment.md) — the chat files are made
from it — and gives the enrichment its topic vocabulary in return.

## Setting it up

```bash
git init ~/wiki                 # the wiki repo; its git user.name and user.email author the commits
```

```toml
[[sink]]
name     = "wiki"
provider = "wiki"
repo     = "~/wiki"             # relative paths are anchored to the config file's directory
# chat_template = "chat-template.md"   # optional, see "Your own chat template"
# promote_chats = 3             # the thresholds, see below
```

```bash
python -m spine enrich          # the chat files are made from the enrichments
python -m spine sync --sink wiki
```

- `repo` must be the top of a git work tree. A folder inside another repo (the pipeline's
  checkout, a dotfiles repo in your home) is refused — the commit would land in that repo: `sync`
  prints `sink 'wiki': wiki repo … is not the top of a git work tree (it lies inside …)`, skips
  the wiki (rc 2) and still runs the other sinks. The same for a repo that does not exist.
- The wiki takes `repo`, `chat_template`, the thresholds and, like every sink, a `tags` filter;
  `base_url`, `bank`, `api_key`, `async_sources` and `timeout` are an error for it (`… not used
  by provider 'wiki'`), and the wiki keys are an error on any other sink (`only provider 'wiki'
  takes …`). There is one wiki sink, with `approval = "auto"`; a second one or
  `approval = "manual"` comes with team wikis (project 2) and is a config error until then.
- Without `[enrich]` (the non-LLM mode) `sync` skips the wiki with `sink 'wiki': needs summary,
  topics from the enrichment but no [enrich] is configured (non-LLM mode)`, rc 2. With it, a
  chat gets its file once its enrichment is current, like any sink that waits for the
  enrichment.
- The wiki's sync cursor is keyed by the repo's path: another `repo` starts from the first chat.

After the summary line, `sync` prints the wiki's counts, which the run record keeps under
`sinks.<name>.finish`:

```text
  finish: chats_new=3 chats_rewritten=1 chats_unchanged=0 chats=212 unreadable=0 topics=18 candidates=140 committed=True
```

`chats_*` are this run's chat files (written, rewritten, left as they were), `chats` the readable
chat files in the repo, `topics` the promoted and dormant topics, `candidates` the rest.

## The repo

```text
<repo>/
├── README.md               # the index, generated
├── _meta/
│   ├── topics.toml         # by hand; always wins
│   ├── mapping.toml        # where every other label went, generated
│   └── review.md           # the review view, generated
├── notes/…                 # by hand, never touched
└── chats/<year>/<source>-<8 chars>.md
```

A **chat file** is named by the year of the chat's oldest turn (so the path stays when the chat
grows), its source and the first 8 characters of its id after the `:`. If another chat's file
already lies under that name, the chat takes 12 characters, and if that name is taken too, its
whole id (`claude-chat-2a216988.md`, `claude-chat-2a2169880519.md`,
`claude-chat-2a21698805195c577c94d3598c245269.md`). Spine looks for a chat's file under all three
names, in this order, so a chat keeps the longer name it got even after the other file is gone.
Its front matter, written by spine as one `key: <JSON>` line per key (valid YAML), holds `type`,
`chat_id`, `source`, `title`, `chat_date`, `content_fingerprint`, `areas` and `topics` (the raw
labels of the enrichment, the primary ones first); the body is the chat template filled in. If
the front matter under one of the names cannot be read, or other chats hold all three names, the
chat fails loudly (`FAILED <document_id>: <path> …`, rc 2), nothing is overwritten, and the next
sync tries it again. A file whose front matter you broke is listed under "Unreadable chat files"
in `review.md` and does not count; fix or delete it. A `README.md` below `chats/` is not a chat
file.

**A chat file is written once and rewritten only when the chat itself changes** (its content
fingerprint), so your edits stay — also through `spine enrich --all`, a new `ENRICH_VERSION` or a
`sync --replay`. Edits to chat files go into the next spine commit. Its raw labels stay as they
were enriched; `mapping.toml` and `topics.toml` place them. To give every chat file the labels
(and text) of its current enrichment, delete `chats/` and run `spine sync --replay --sink NAME`;
**your edits to chat files are lost**.

Every run ends with `finish`: it reads `topics.toml`, `mapping.toml` and every chat file, maps
the labels onto topics, writes `mapping.toml`, `README.md` and `review.md`, and commits them with
the chat files. Spine writes every file atomically (a temp file in the same folder, then a
rename), so an aborted run leaves no half-written file, and only when its content changes. Only
`chats/**/*.md`, `README.md`, `_meta/mapping.toml` and `_meta/review.md` are committed: never
`topics.toml` or `notes/`, even when you staged them (commit those yourself), and no other file
below `chats/` (a `.DS_Store`, an editor's swap file). A run without changes makes no commit: the
index and `review.md` carry the date of the newest chat, not today's. If `finish` fails, `sync`
prints `FINISH FAILED: <reason>` and ends with rc 2; a broken `topics.toml` or `mapping.toml`
stops it before it writes any of the three files. What that run left uncommitted (its chat files)
is committed by the next run.

## Topics

A topic is a path `area/topic[/subtopic]` below an area of the area list, such as
`homelab/reverse-proxy`; the path is its id. A path may be of any depth
(`homelab/reverse-proxy/tls/acme`), in chat files, `topics.toml` and `mapping.toml`; the
enrichment names new topics with at most three segments and goes deeper only for a topic of the
vocabulary (see [Enrichment](enrichment.md)). Each label of a chat file goes to a topic by the
first rule that fits:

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
see_also = ["ai/knowledge-pipeline"]        # read and checked; used by the topic pages (M3)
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
`enrich: the wiki's topics are invalid: <file>: <reason>`, rc 2, before anything is sent to the
LLM. The same holds for a `topics.toml` or `mapping.toml` that cannot be read (a missing
permission, a directory of that name): `<file>: cannot be read (<reason>)`.

### Generated: `mapping.toml` and `README.md`

`_meta/mapping.toml` lists `"label" = "topic"` for every label of the chat files that
`topics.toml` does not cover, rewritten on every run with each label's topic as it is now (after
a rename, the new id). `README.md` is the index: a line with the counts, per area its topics
(promoted and dormant) with their chats newest first, then the candidates with 2+ chats and,
folded, the single-chat candidates. Do not edit either; correct in `topics.toml`.

### `_meta/review.md`

A dated view of the wiki as it is now, rebuilt on every run; nothing needs to be ticked off. Each
section shows at most `review_limit` lines, except "Unreadable chat files", which shows all. Most
sections list the newest entries first, each line with its date; "Merge?" is sorted by the share
of shared chats and "Unreadable chat files" by path, and their lines carry no date:

- **Promoted** — topics that became topics, on the day they did;
- **Mapped by path without area** — labels placed by rule 4 (another area, the same path);
- **Same path in several areas** — topics in different areas with the same rest of the path;
  merge them in `topics.toml` if they mean one thing;
- **Merge?** — two promoted topics sharing at least `merge_min_shared` chats and at least
  `merge_overlap` of the smaller one's chats;
- **New candidates (2+ chats)** — candidates by the day they reached their second chat;
- **Dormant** — topics without a chat for more than `dormant_days` days;
- **Unreadable chat files** — every one, with the reason (no cap).

### Thresholds

Set at the wiki's `[[sink]]`; the defaults:

| Key | Default | Meaning |
|---|---|---|
| `promote_chats` | 3 | a candidate becomes a topic at this many chats (all topics below it included) … |
| `promote_days` | 14 | … spread over at least this many days |
| `dormant_days` | 182 | a topic whose last chat lies more days back is dormant (it stays in the index) |
| `vocabulary_chats` | 2 | a topic with at least this many chats goes into the vocabulary |
| `merge_overlap` | 0.6 | a merge is suggested from this share of shared chats (above 0, at most 1) … |
| `merge_min_shared` | 5 | … and only from this many shared chats |
| `review_limit` | 30 | lines per section of `review.md` |

## The vocabulary for the enrichment

When `spine enrich` (or `--enrich`) starts, it reads the wiki's working copy — `topics.toml`,
`mapping.toml` and the chat files — and computes the vocabulary: every topic of `topics.toml`
with its aliases, and every topic with at least `vocabulary_chats` chats, leaving out those whose
area is not in the area list. It shows the model this list through `$topics` and marks each
topic of a result `known` when its raw label is an id or an alias of it (see
[Enrichment](enrichment.md)). So what the last wiki run wrote is what the next
`spine enrich` sees; an edit to `topics.toml` counts from the next `spine enrich` on. Without a
wiki sink there is no vocabulary (`(none yet)`).

A wiki sink without `repo`, a repo that is missing or not the top of a git work tree, an invalid
`topics.toml`, or a broken `_meta/mapping.toml` (which stops the wiki's `finish` too) stops
`spine enrich` with rc 2 before the first LLM call. A grown vocabulary makes no enrichment stale:
`spine enrich --all` re-enriches, but the chat files of unchanged chats keep their labels (see
above for rewriting them).

## Your own chat template

The body of a chat file comes from a template, `spine/wiki/templates/chat.md` by default (German
headings, for the default `language = "German"`). To change it, copy it, edit it and set
`chat_template` at the wiki's `[[sink]]` (relative to the config file's directory).
Placeholders: `$summary` (required), `$title`, `$source`, `$chat_date`, `$decisions`,
`$state_changes`, `$rejected`, `$open_questions` and `$hard_facts`; `$$` is a literal `$`. The
front matter is written by spine, not the template. A template that cannot be read or is invalid
skips the wiki in `sync` (`sink 'wiki': the chat template … cannot be read (…)` or `… is
invalid: …`, rc 2). A new template applies to the chat files written from then on; to rewrite all
of them, see above.

## Deleting a chat

`spine delete` lists the wiki as `wiki (cannot delete)` and reports it `unsupported`: its chat
file stays. Delete the file by hand; the next wiki run commits the removal.

## Not yet (M3)

Topic pages (`pages/`) with their updating, regeneration and validation, "see also" in pages,
deleting in the wiki, pushing to a forge (Forgejo) with edit links, `mode`, `SCHEMA.md` and
`wiki-schema.toml`, and reading the wiki through the knowledge-proxy.
