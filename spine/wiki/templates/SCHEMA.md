# Wiki conventions

spine writes this wiki from AI chats: one file per chat with its summary, and one generated page
per topic that summarises the summaries. spine rewrites this file and `wiki-schema.toml` on every
run; edits to them are lost, all but the `ignore` line of `wiki-schema.toml` (below).

The first front matter line of a page, `author`, says whose it is: `spine:<name>` a chat file of
the person `<name>`, `spine` a topic page, `agent:<client>` a page an agent wrote, a name alone (or
no `author`) a page of a person. spine writes only its chat files (`author: spine:<name>`), its
topic pages (`author: spine`) and the files of the layout below. A page of a person or an agent
lies anywhere except `chats/` and the folders starting with `_`, in folders as you need them, and
spine never writes it.

## Layout

```text
README.md                       entry: newest topics, the top topics per tag, the index pages
                                people wrote (a folder's README.md)
INDEX.md                        index: the topic pages per tag as a tree, each with its pages of
                                people and agents by their folders, the topic candidates with
                                several chats
SCHEMA.md                       this file
wiki-schema.toml                the kinds of pages, for Thalamus' wiki check
chats/<year>/README.md          the chats of a year, newest first
<folder>/README.md              in a wiki that takes no chats: the pages and the folders of a
                                folder, written by spine where no README.md lies
chats/<year>/<source>-<id>.md   one file per chat (the first 8 characters of its id; 12 or the
                                whole id when another chat holds the name)
<folder>/<topic>-<suffix>.md    a topic page, in a folder as spine made it; spine never moves it,
                                you may
_meta/wiki.toml                 the settings: maintainer, accepts, pages, agents
_meta/topics.toml               topics by hand; always wins
_meta/tags.txt                  by hand, optional: the tags this wiki brings along
_meta/mapping.toml              where spine put every other topic label
_meta/paths.toml                where each topic page lies, written by spine
_meta/review.md                 what wants a look: new topics, merges, pages written, problems
_meta/candidates.md             the topic candidates with few chats, linked from INDEX.md
_meta/set-aside.json            only where needed: contradictions like one taken off, but kept
_meta/pages/<topic>.json        the content and the sources of each generated page
_corrections/<name>.md          short notes that settle a contradiction on a topic page (below)
_facts/<author>.json            the facts a person shares with this wiki (accepts facts), spine's
                                internals: one file per author
```

All names are kebab-case, all links relative. Front matter is one `key: <JSON>` line per key,
which is valid YAML. Every `README.md` and `INDEX.md` is an index page; the ones at the top and
the year lists have no front matter, a folder's list by spine has `author: "spine"`.

A wiki that takes no chats (`accepts` in `_meta/wiki.toml` has no `chats`) is listed by its
folders: `README.md` at the top and in every folder lists the pages there and the folders, each
linked to its own `README.md`, and `INDEX.md` lists every page with its `description` and the
date of its last review. Spine leaves a `README.md` a person wrote in a folder as it is;
the one at the top it leaves only if its front matter names a person as `author`. Such a wiki has no list of links as a topic's page.

## Chat files

A chat file holds the chat's summary, the user's questions (what they wanted to know, never a
fact or a decision), decisions, state changes, rejected options and open questions; it carries
no hard facts. Its front matter has `author: "spine:<name>"`, `<name>`
being the person whose chat it is (the `author` of their spine), `chat_id`, `source`, `title`,
`chat_date`, `updated` (the date of the chat's last message), `content_fingerprint`, `tags` and
`topics`, the chat's topic labels.

spine writes a chat file once and rewrites it only when the chat itself changes (a new
`content_fingerprint`). Until then the file is yours to edit, unless it is a copy (below):
correct a summary here, and the correction reaches the topic pages the next time they are
rebuilt, at once with `spine wiki regen <topic>`. spine also rewrites the `topics` line when it
splits a page into subpages or relabels a chat.

In a wiki that copies its chat files from another wiki (its owner's home wiki), each such file
is a copy: correct it in that wiki. The owner's next run makes the copy equal to the file there
again and overwrites changes made to it here, all but the `topics` line. A copy keeps the
`author` line of the file it copies: it stays the chat file of that person.

## Topic pages

Every topic with chats, or with a page of a person or an agent tagged with it, has a topic page.
spine finds its topic pages by their head, `author: spine` and `topic_id`, not by their place,
and remembers each one's path in `_meta/paths.toml`. A new page lies beside the page of the topic
above it, a topic without one in a folder named after the first segment of its path. Its name is
the last segment of the topic plus a suffix of six characters (`backup-7f3a9c.md`). Afterwards
spine never moves it, also not when the topic is renamed or retagged. You may move it, in the
file browser of the forge or by hand: spine finds it at the new place and goes on writing it
there. Below `chats/` no topic page is used: spine names it under "Unreadable front matter" and
writes the page anew at the remembered path. A second file with the same `topic_id` is a copy:
spine writes only the file at the remembered path, leaves the copy alone and names it in
`_meta/review.md` under "Copies". When two or more lie elsewhere and none at the remembered
path, the topic rests: spine writes none of them until you remove or adopt all but one.

A generated page's content lies in `_meta/pages/<topic>.json`; spine renders the Markdown page
from it and from the topics on every run, so links, subpages, the contents line and the sources
are always current. Hand changes to a generated page are lost on the next run: correct the
summaries in the chat files, the topics in `_meta/topics.toml`, or write a page of your own.

The front matter of a page has `author: "spine"`, `topic_id`, `title`, `description`, `tags`
(a list with the page's topic), `parent` (the topic above, or `null`), `status` (`active` or
`dormant`), `updated` (the date of the newest source), `synthesized` (`true`; `false` for a list
of links), `sources` (the number of sources), `sources_since_regen`, `regenerated` and
`regen_reason` (when and why the page was last built from scratch). A list of links has
neither `status` nor the last three, but `stale_after: "never"`: it states nothing itself.

**Pages of people and agents are sources.** The `tags` of such a page name its topics: a tag is
a topic, `/` makes a finer one (`homelab/backup`), and a tag of one segment (`homelab`) is a
topic too. A tag is written like a label, lowercase and kebab-case; a tag that is no topic path
is named in `_meta/review.md`, and the page shows in `INDEX.md` under "pages without a topic".
`tags` may be an inline list or a block list. Every tag with at least one such page has a topic
page. spine never splits it into subtopics: a split moves chat files only.

- **Only pages of people** (no chat, no page of an agent): the topic page is a list of links,
  with the title of each page and its `description`, written without a language model.
- **Lists follow your folders.** Wherever spine lists the pages of a topic (a list of links,
  `INDEX.md`), they stand by the folders they lie in. A folder's `README.md` is its index page:
  it leads its folder, the folder's other pages and folders indented below it, and `README.md`
  at the top links it per tag. A folder without one is named (`bread/`).
- **Otherwise** it is a summary written by the language model. At its top, "Geprüft" links the
  pages of people it rests on (plain links, no ✓). A statement carries a ✓ and a link only when
  it is a verbatim quote of a page of a person; a reworded, cut-off or struck-through text never
  gets the ✓.
- **"Widersprüche"** shows what is still open: statements that cannot both hold, each side with
  its source and date, also from chats of one person. The rank decides the current state: a page
  of a person over a chat over a page of an agent; a person's page against one of the others is
  always shown. Once a newer source says what holds, the contradiction leaves the page and the
  change goes into the history. You can say it yourself: see "Corrections".
- A changed page of a person or an agent reaches its topic page on the next run, with one call
  per topic page and run, however many of its pages changed.

To **adopt** a topic page, put your name in its `author` line: from then on it is yours and spine
never changes it. spine then writes a new topic page for that topic beside it, and the adopted
page is one more source of it. The same holds for a chat file you adopt, which is then a page of
yours: it counts through its `tags`, not as a chat. A file whose front matter cannot be read is
not spine's either: spine writes a new page beside it and names the file under "Unreadable front
matter" in `_meta/review.md`. A page without an `author` is read as yours and listed under
"Without author". The links of your pages and agents' pages are checked, and broken ones are
listed under "Broken links"; spine never repairs them. The `ignore` line in `wiki-schema.toml`
is the one line you maintain there: globs you add to it are kept, and the files they match are
not read as pages.

## Corrections: `_corrections/`

To settle a contradiction on a topic page, write a short file `_corrections/<name>.md`:

```markdown
---
author: "sam"
title: "Heating the workshop"
chat_date: "2026-12-27"
topics: ["home/workshop"]
---

The workshop is no longer heated.
```

`topics` is the `topic_id` of the page, on one line in brackets; `author`
says who settled it. Without `chat_date` the date at the start of the file name counts
(`2026-12-27-workshop.md`). A file name has only the letters a to z (either case), digits, `-`, `_`
and `.`. The topic page takes the note in on the next run, as a chat of that date: it overrules
what is older, and a newer chat overrules it. A note dated ahead is not used before its day.
Commit your file: a page links it. It counts nowhere as a chat, and it never overrules
a page of a person: edit that page instead.

To take a contradiction off the page without saying what holds, add `dismissed: true` and give its
subject as the `title`. To recognise it also when spine words it differently, add its sources, as in
`conflict: ["2026/hermes-c80d2500", "@home/shed.md"]` (written as under "Citing sources").
A note takes off one contradiction: one with the same subject and at least one of its sources, or
one that spine words differently but that has the same sources, or at least two of them, and most
of the words of the `title`. In doubt the entry stays. A source of the same day as the note does
not reopen the matter, one of a later day does.

spine writes such files itself from your answers in Colliculus, with `author: "spine:<name>"` as in
a chat file: they are no pages you checked. It never changes them afterwards (a later answer to
the same question is one more file); only when a topic is split does it put the new topic into
`topics`. A file it cannot use is named in `_meta/review.md` under "Page problems". When you change or delete a note, the page is
rebuilt; a contradiction taken off with `dismissed: true` can come back once its file is gone. A
file from Colliculus that you delete is written again while Colliculus still reports the answer:
edit it instead.

## Topics: `_meta/topics.toml`

Only you write this file, and it always wins over what spine assigns. Each table names a topic
by its path (`tag/topic[/subtopic…]`, lowercase, kebab-case):

```toml
[topics."ai/hermes-agent"]
aliases = ["homelab/hermes"]                                # labels that mean this topic
see_also = ["homelab/hermes-setup.md", "homelab/litellm"]   # a file, or a topic with a page
```

An alias moves every chat with that label to the topic; renaming a topic is an alias from the old
path. `see_also` entries join the line of related topics at the top of the topic's page; a `.md`
entry is a path relative to the repo, any other entry a topic.

## Citing sources

Every statement on a topic page cites the sources it comes from. In the page data a chat is a
marker such as `[2026/hermes-c80d2500]`: the path of the chat file without `chats/` and `.md`; a
correction is `corrections/` and its file name without `.md`; a page of a person or an agent is `@` and its path (`[@homelab/ports.md]`). The rendered page turns
each run of markers into one parenthesis of links, named by the chat's date or the page's title,
relative to the page:

```markdown
Hermes runs on the Mini ([2026-08-31](../../chats/2026/hermes-c80d2500.md), [2026-09-06](../../chats/2026/hermes-2c592a4e.md)).
```

The sources section at the end of a page lists every chat and correction of the page, newest
first, then its pages. Chat files link no topic pages.
