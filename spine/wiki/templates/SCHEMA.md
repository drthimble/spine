# Wiki conventions

spine writes this wiki from AI chats: one file per chat with its summary, and one generated page
per topic that summarises the summaries. spine rewrites this file and `wiki-schema.toml` on every
run; edits to them are lost.

## Layout

```text
README.md                       entry: newest topics, the top topics per tag
INDEX.md                        index: the topic pages per tag as a tree, the topic candidates
                                with several chats
SCHEMA.md                       this file
wiki-schema.toml                page types for Thalamus' wiki check
chats/<year>/README.md          the chats of a year, newest first
chats/<year>/<source>-<id>.md   one file per chat (the first 8 characters of its id; 12 or the
                                whole id when another chat holds the name)
pages/<tag>/<topic>[/<subtopic>…].md   one generated page per topic, any depth
notes/…                         your own pages; spine never touches them
_meta/topics.toml               topics by hand; always wins
_meta/tags.txt                  by hand, optional: the tags this wiki brings along
_meta/mapping.toml              where spine put every other topic label
_meta/review.md                 what wants a look: new topics, merges, pages written, problems
_meta/candidates.md             the topic candidates with few chats, linked from INDEX.md
_meta/pages/<topic>.json        the content and the sources of each generated page
```

All names are kebab-case, all links relative. Front matter is one `key: <JSON>` line per key,
which is valid YAML. Every `README.md` and `INDEX.md` is an index page without front matter.

## Chat files

A chat file holds the chat's summary, decisions, state changes, rejected options, open questions
and hard facts. Each hard fact is one line with a box, its topic and key in bold:
``- [ ] **<topic> <key>**: `<value>` (<kind>; <scope>; <status>; <origin>)`` (no topic for a chat
without topics, no scope when it is unclear). Whoever corrects the summary ticks the facts that
hold and are worth looking up, and may add a note behind the parenthesis. Its front matter has
`type: "chat"`, `chat_id`, `source`, `title`, `chat_date`, `updated` (the date of the chat's last
message), `content_fingerprint`, `tags`, `topics`, the chat's topic labels, and `author`, the
name of the person whose chat it is, when their spine sets it.

spine writes a chat file once and rewrites it only when the chat itself changes (a new
`content_fingerprint`). Until then the file is yours to edit, unless it is a copy (below):
correct a summary here, and the correction reaches the topic pages the next time they are
rebuilt, at once with `spine wiki regen <topic>`. spine also rewrites the `topics` line when it
splits a page into subpages or relabels a chat.

In a wiki that copies its chat files from another wiki (its owner's home wiki), each such file
is a copy: correct it in that wiki. The owner's next run makes the copy equal to the file there
again and overwrites changes made to it here, all but the `topics` line. A chat file with an
`author` is that author's own file, or, when the author also keeps a wiki of their own, the copy
of their file there.

## Topic pages

Every page under `pages/` is generated: `pages/` is spine's alone. Its content lies in
`_meta/pages/<topic>.json`; spine renders the Markdown page from it and from the topics on every
run, so links, subpages, the contents line and the sources are always current. Hand changes to a
generated page are lost on the next run: correct the summaries in the chat files, or the topics
in `_meta/topics.toml`, instead.

The front matter of a page has `type: "topic"`, `topic_id`, `title`, `description`, `tags`
(a list with the page's tag), `parent` (the topic above, or `null`), `status` (`active` or
`dormant`), `updated` (the date of the newest source), `synthesized: true`, `sources` (the number
of chats), `sources_since_regen`, `regenerated` and `regen_reason` (when and why the page was last
built from scratch).

Your own pages belong in `notes/`; a file you put under `pages/` is overwritten or removed.

## Topics: `_meta/topics.toml`

Only you write this file, and it always wins over what spine assigns. Each table names a topic
by its path (`tag/topic[/subtopic…]`, lowercase, kebab-case):

```toml
[topics."ai/hermes-agent"]
aliases = ["homelab/hermes"]                                # labels that mean this topic
see_also = ["notes/hermes-setup.md", "homelab/litellm"]     # a file, or a topic with a page
```

An alias moves every chat with that label to the topic; renaming a topic is an alias from the old
path. `see_also` entries join the line of related topics at the top of the topic's page; a `.md`
entry is a path relative to the repo, any other entry a topic.

## Citing sources

Every statement on a topic page cites the chats it comes from. In the page data a source is a
marker such as `[2026/hermes-c80d2500]`: the path of the chat file without `chats/` and `.md`.
The rendered page turns each run of markers into one parenthesis of links named by the chat's
date, relative to the page:

```markdown
Hermes runs on the Mini ([2026-08-31](../../chats/2026/hermes-c80d2500.md), [2026-09-06](../../chats/2026/hermes-2c592a4e.md)).
```

The sources section at the end of a page lists every chat of the page, newest first.
