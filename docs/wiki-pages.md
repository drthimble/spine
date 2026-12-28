# Topic pages and languages

The topic pages of a [wiki](wiki.md) that maintains pages, the commands that rebuild pages and
chat files (`regen`, `relabel`, `rewrite`), your own templates and prompts, and the language
packs. The repo and the topics are in [The wiki's files](wiki-files.md).

## Topic pages

Every promoted topic (active or dormant) of a wiki that maintains pages has a page, and so does
every tag of a page of a person or an agent (see [Pages of people and agents](#pages-of-people-and-agents)).
A page is a summary of the summaries: the chats of a topic overlap so much that nobody wants to
read each one. Its content is written by the LLM in the wiki's [language](#languages) and lies as
JSON in `_meta/pages/<topic>.json`, together with its sources (each chat with a fingerprint of
its chat file's body, each page of a person or an agent with a fingerprint of its text), when and
why the page was last built from scratch, and the state of splitting it. Spine renders the
Markdown page from that JSON on every run, without an LLM call and writing only where the text
changed, so the mechanical parts are always current: the related topics, the subpages, the
contents line and the sources. Chat files link no topic pages.

**Where a page lies.** Folders are free; only `chats/<year>/` and the folders starting with `_`
are fixed. A new page lies beside the page of the topic above it (the nearest ancestor with a
page, the first segment included); a topic without one gets a folder named after the first
segment of its path. The file is the last segment of the topic plus `-` and six random
characters (`homelab/backup` → `homelab/backup-7f3a9c.md`); the suffix always comes with the
name, so a name never collides. Spine finds its pages **by their head**, `author: "spine"` and a
`topic_id`, not by their path, and remembers the path of each topic in `_meta/paths.toml`
(written by spine; a topic's entry is dropped with its page).

- **Spine never moves a page**, also not for `spine wiki rewrite`, a topic that is renamed or a
  new tag. A **human may move it**, in the forge's editor or by hand: the next run finds the
  file by its head and writes it at the new place; no page is made at the old one, and `INDEX.md`,
  `README.md`, the page above and the subpages link the new path.
- **Copies:** a second file with the same `topic_id` is a copy. Spine writes and deletes only the
  file at the remembered path, leaves the copy alone and names it in `_meta/review.md` under
  "Copies". With no file at the remembered path and exactly one elsewhere, that one is the page
  (moved); with two or more elsewhere the topic rests, with all of them under "Copies", until a
  person removes one or adopts it.
- **Adopting:** put your name in the `author` line of a topic page and it is yours (a human page
  with no special rules). Spine writes a new page for the topic beside it, with a new suffix, and
  the adopted page becomes one of the new page's sources. Moving and adopting a page at the same
  time is the same: Spine recreates its page at the registered path. A file at the remembered
  path whose front matter cannot be read counts as not Spine's too: it is listed under
  "Unreadable front matter" and gets a new page beside it until you repair it.

The page's headings come from the page template of the wiki's language pack. A page shows, in
this order (the headings of the shipped `en` pack): the title; **Checked** (a line, "Geprüft" in
the `de` pack: the pages of people the page rests on, each as a plain link `[Title](path)`,
without ✓); an overview;
the number of chats and their dates; **Related**: the parent topic, the `see_also` entries, then
up to `related_limit` topics with a page that share at least `related_min_shared` chats;
**Contents**, the contents line; **Current state**; the sections the LLM chooses for the topic;
**Subtopics**, one sentence and a link per subpage; **Contradictions** ("Widersprüche" in the
`de` pack); **Decisions**, **Rejected**, **History** (newest first); **Sources**, every chat of the page, newest
first, then its pages. A fixed section without content shows `—`. Every statement cites its
sources: the LLM writes a marker such as `[2026/hermes-c80d2500]` (the chat file's path without
`chats/` and `.md`) or `[@homelab/ports.md]` (`@` and the path of a page of a person or an agent),
or `[corrections/<name>]` (a correction), and spine turns the markers into links named by the
chat's date or the page's title. A link is
made only to what exists after the run.

**✓ is only for what a person wrote.** A statement in a list (current state, decisions,
rejected, history, a conflict's claim) gets a ✓ after its link to a page of a person only when
its text stands word for word in that page (runs of white space count as one). A reworded, cut-off
or struck-through statement keeps the link without the ✓, and so does a marker in running text
or one that cites a page of an agent. A page of a person is never changed by Spine, and its text
never appears reworded as checked.

The front matter of a page holds `author: "spine"` (its first line), `topic_id`, `title`, `description`, `tags`
(a list with the page's topic), `parent`, `status` (`active` or `dormant`),
`updated` (the date of the newest source), `synthesized` (`true`, or `false` for a list of
links), `sources` (the number of sources),
`sources_since_regen`, `regenerated` and `regen_reason`.

### Pages of people and agents

A page of a person (any `author` that is a name, or none) or of an agent (`agent:<client>`), at
any path outside `chats/` and the folders starting with `_`, is a source of the topics of its
`tags`. Spine reads them all and never writes one.

- **Tags are topics.** A tag is read like a label (`Homelab` → `homelab`); `/` makes a finer
  topic (`homelab/backup-mac`), and a tag of one segment (`homelab`) is a topic too. Tags may be
  an inline list or a block list in the head. Chats flow into the topics of the topic model as
  before, never into a one-segment tag topic. Every tag with at least one such page has a topic
  page; Spine never distributes it onto subtopics, a split moves chat files only. A tag that is no
  topic path, or `tags` that is no list, goes into "Page problems" of `_meta/review.md`, and the
  page stands in `INDEX.md` under "pages without a topic". Renaming a topic (an alias in
  `topics.toml`) takes its pages with it.
- **A list of links without an LLM.** When only pages of people flow into a topic (no chat, no
  page of an agent), its page is a list: the topic's title (the last segment, words in capitals),
  per page a link with its title and `description`, the subtopics and the related topics. The
  links follow the folders the pages lie in, below the folder they all share: a folder's pages
  by path, then its folders, one level deeper each. A folder's `README.md` is its index page
  and leads it, the rest of the folder indented below; a folder without one is named
  (`bread/`). No call
  is made and the page has no page data (`synthesized: false`); it never goes out of date
  (`stale_after: "never"`: it states nothing itself). When a chat or an agent page
  joins, the page is built anew (`new`).
- **Otherwise** the page is a summary, built from chats and pages together, with "Checked" and
  "Contradictions" parts. **Rank when sources disagree: a page of a person over a chat over a page of
  an agent.** The rank decides the current state.
  "Contradictions" ("Widersprüche") shows what is still open: statements that cannot both hold,
  each side with its source and date, also when both come from chats of one person. What the
  sources already settle (a corrected mistake, a decision a later one replaced) is history. A
  person's page against a chat or an agent page is always shown. A contradiction is resolved by
  talking about it, by a short note in `_corrections/` (see [Corrections](#corrections)) or by
  editing your page: once a newer source says what holds, the next run takes it off the page and
  notes the change in the history.
- **`INDEX.md` and `README.md`** list these pages under their topic (`INDEX.md`) and, for a wiki
  without chats (one whose `accepts` lacks `chats`), count them where the chats would be;
  `README.md` links `chats/` only when the wiki has chats.
- **Links** in a page of a person or an agent are checked by the maintainer's instance: a
  relative link to a file that is not there or one that leads out of the repo is listed under
  "Broken links" in `_meta/review.md`. Anchors are not checked here (Thalamus' wiki check does
  that). Spine never repairs a link.
- **`ignore`** in `wiki-schema.toml` is a list of globs; Spine does not read the files they match as
  pages. It keeps globs you add to the shipped ones when it rewrites the file (say, `skill/**`
  for a folder of files that are no pages).

The heading anchors of the contents line follow the wiki's forge: GitLab keeps every `-` ("Fragen
& Antworten" → `#fragen--antworten`), as gitlab.com does; Forgejo, and a wiki without a forge,
join the words by one `-` (`#fragen-antworten`). An older self-hosted GitLab may join runs of `-`
into one, so a link to a heading with `&` or " - " may then jump nowhere.

### When a page is written

The chats that flow into a page are those whose labels lead to its topic, or to a subtopic
without a page of its own; the pages of people and agents are those tagged with the topic. The
pages go into the first batch of a call, whatever their size, ahead of its chats. The chats are
folded onto the page in date order, in batches of at most
`page_batch_tokens` (estimated as characters divided by `[enrich] chars_per_token`): one LLM call
per batch gets the page as it is (empty for a new page), each source with its kind, author and
date, and the next chat files (their body, your edits included), and returns the whole new page.
A topic that has only pages of people has a list of links instead (see above) and costs no call. Each run, per page, the first case that
fits:

- `spine wiki regen` names it (`command`), a split rebuilt it (`split`), or its page JSON cannot
  be read (`invalid data`, listed under "Page problems"): rebuilt from all its chats;
- the page is new, or changes between a list of links and a summary: built from all its sources
  (`new`);
- a source's chat file cannot be read: no call; the page keeps its content and sources, and its
  new chats wait until you fix the file;
- a source is gone (the chat was deleted, relabelled or moved by a split; a page of a person or
  an agent was deleted, or lost the tag): rebuilt from all (`source removed`), so what only
  that source said leaves the page;
- a source's body changed (an edit, or the chat grew): rebuilt from all (`changed chat`); its
  front matter (labels, `author`) does not count;
- a new chat lies before the newest source: rebuilt from all (`late chat`);
- new chats after the newest source, or a new or changed page of a person or an agent: folded
  onto the page, **one call per topic page and run**, however many of its pages changed (a
  change of a page's head alone, such as `updated` or `tags`, waits for its next change of text);
- else the page is left as it is, without a call.

After every batch the page's JSON is written with the chats folded so far, so a run that stops
halfway goes on from there next time; no source is folded twice. An answer that is no valid page
(invalid JSON, a missing field, a marker that cites no source of the page) gets one repair round.
A source that an entry's list names with the square brackets of a marker
(`[2026/hermes-c80d2500]`) counts as its ref: the answer is valid, and the page keeps the ref.
If that fails too, or the call fails, or the output is cut off at `[enrich] max_output_tokens`,
the page fails: `PAGE FAILED <topic>: <reason>`, its page file stays as it was, the other pages go
on, the run ends with rc 2, and the next run tries it again. Before it is written, every page is
checked (its front matter, one H1, every heading of the template once, every link inside the
repo leads to a file or a heading); a page that fails the check fails the same way.

**The lists do not grow forever.** A page holds at most 30 decisions, 20 rejected options and
20 lines of history. The prompt tells the model to merge when there are more: the oldest
entries of each list into one entry per period (a month, a quarter, a year), with the sources
of all of them. Where a list of its answer still has more, Spine merges the oldest entries
itself, as many as needed, into one entry where the first of them stood: their texts in a row
("a; b; c", whole texts while they fit into 400 characters, then "…"), dated by the newest of
them, with the sources of all of them. The oldest are those with the earliest date; rejected
options have no date, so there it is the first ones (the model appends). So no page fails over
a list, and nothing leaves a page without a trace: the merged entry names what its entries
were about, and each of its sources is a link to the chat file that says it in full (its own
decisions, state changes and rejected options). The numbers are fixed.

Without the limits the model copies a long list and appends, and since every answer is the
whole page, a page with many chats would outgrow `[enrich] max_output_tokens` and never be
written. The limits hold a page small while it grows; they do not shrink one that is too large
already: there the answer is cut off before Spine can merge anything. Such a page (its fold
fails with `output cut off at max_output_tokens`, and its lists in `_meta/pages/<topic>.json`
are far over the limits) is rebuilt once with `spine wiki regen <topic>`.

The prompt asks for a `description` of at most 200 characters; one of up to 400 is valid, since
a model cannot count characters (Thalamus shortens a long one in its list by itself).

A topic that is no longer promoted (its chats moved elsewhere) loses its page and its JSON on the
next run (`pages_deleted`).

### Correcting a page

**Correct at the source**: edit the summary in the home wiki's chat file
([`spine wiki edit`](wiki-files.md#correcting-a-summary-spine-wiki-edit) or any editor). The edited body is a
changed source, so the next run of the wiki that maintains the pages rebuilds every page the chat
is on (`changed chat`), one LLM pass per page; no `spine wiki regen` is needed. A wiki that copies
from the home wiki takes the correction in before its page step, so the pages are rebuilt in the
same run. A change to `_meta/topics.toml` reaches a page with `spine wiki regen <topic>`.

**Hand edits to a generated page are lost on the next run**: spine renders it anew every time.
Your own pages belong anywhere outside `chats/` and the folders that start with `_`, with your
name as their `author` (a page without one is yours too, listed under "Without author"); spine
never touches them, and they feed the topic pages through their `tags`. Spine writes and deletes
only its own files: a page whose `author` is `spine`, a chat file whose `author` is
`spine:<name>`. A page you adopt (put your name in its `author` line), or one whose front matter
cannot be read any more, spine neither writes nor deletes: it writes a new topic page beside it
(see "Where a page lies"), and the adopted page, if readable, is a source of it. An adopted page
is no finding in `_meta/review.md`; an unreadable head is ("Unreadable front matter"). In a
merge conflict on a page the forge's side wins when that page is not spine's there (you adopted
it in the forge), also when you moved it; else spine's side. A conflict counts as spine's page
when its own side has `author: spine` and its path is in its `_meta/paths.toml`.

`see_also` entries in `topics.toml` join the related topics (**Related**) after the parent: an
entry ending in `.md` is a file relative to the repo (`how-to/hindsight-setup.md`), any other a
topic with a page (an alias works). An entry that leads nowhere is left out and listed under
"Page problems".

### Corrections

A file in `_corrections/` settles a contradiction on a topic page. `SCHEMA.md` in every wiki shows
how to write one by hand; the model gets it as an ordinary chat of its date, so all rules of
[When a page is written](#when-a-page-is-written) apply: new, it is folded in; changed or deleted,
the page is rebuilt. A date without a time counts as the end of that day; a note dated ahead waits
for its day. A correction makes no
topic page, reaches only pages the model writes, and counts nowhere as a chat.

With `dismissed: true` it only takes the contradiction off the page. Spine does that itself,
without the model, before a page is saved. A note takes off one contradiction, and only one
with the same subject and at least one of its sources, or one that has the same sources, or at
least two of them, and more than half of the longer words of the note's `title`; without
`conflict` only the same subject counts.
Of several the likeliest goes; in doubt the entry stays. Others like it are remembered in
`_meta/set-aside.json` and stay on later runs too; once one of them has left the page or been
reworded, the note takes off only an entry with exactly its subject. Entries with exactly the
same subject are one matter to Spine: if they share a source with the note, they can all go, one per
page and run. A note works on the page of the topic and on those above and below it; there, while the topic
has a page of its own, only the same subject counts. A source of the same day as the note does not
reopen the matter, one of a later day does.

**From Colliculus:** while `[app] colliculus` is on, every run that builds the pages of a wiki
(from the app or the command line) first asks Colliculus (`colli corrections`) for your answers to
its contradictions and writes each as a file, once, with `author: "spine:<name>"` as in a chat
file: what an agent reports of a talk does not count as a page you checked. What you change in it
stays, and a later answer to the same question is one more file. The run's `corrections=<n>` says
how many. Only answers about this very folder count, not those about a wiki of the same name in
another Spine. If Colliculus is missing or does not answer, or an answer cannot be used, the run goes on and prints
a `NOTE`, which the app shows with the last run as a warning. A file taken over that you delete by
hand may come back while Colliculus still reports the answer; leave its `chat_date` as it is, since
Spine tells a later answer by it. Spine commits the files it wrote (also when you delete one) and
those a split gave another topic; what you write by hand you commit yourself, and `_meta/review.md` names one that a
page cites and git does not have. All instances that build pages need this release: an older
Spine skips the folder and rebuilds pages without it.

### Splitting a page

When a page's content grows larger than `split_tokens`, one LLM call proposes subtopics: it gets
the page's overview, the existing subtopics and every chat of the page (its title and the first
`split_excerpt_chars` characters of its chat file's body), and groups the chats under new slugs.
**This one call carries every chat of the page**, so a very large page means one large request;
`split_excerpt_chars` makes it smaller. A group whose topic would not be promoted is dropped,
unless its topic has a page already; so is one that `topics.toml` sends elsewhere. In the chat
files of the groups kept, the labels that name the page's topic become `<topic>/<slug>` (the
`topics` line only; the enrichment in the SSOT keeps the original labels). The page and its new
subpages are rebuilt in the same run; the page's corrections move with their group, and a subpage that grows too large is split in turn.

A page is checked once per run at most; if nothing was split, the next try waits until the page
has grown by `promote_chats` chats ("Large pages" in `review.md` shows it meanwhile). A page whose
fold failed in the run (say, cut off at `[enrich] max_output_tokens`) is checked too, on its
content as stored; if it is split, the rebuild after the split takes the place of the failed
fold. Keep `split_tokens` at about a third of
`max_output_tokens`: the LLM answers with the whole page as JSON, which takes more tokens than
its text. In the app, the thresholds of a wiki with pages are fields of its form's **Advanced**
([app-settings.md](app-settings.md#sinks)). A failed split call is a failure of the page (`PAGE FAILED`).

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

Both need a wiki whose pages this instance builds (`pages = true` and spine.toml's `author` as
the maintainer in its `_meta/wiki.toml`) and `[enrich]`. Without `--sink` they take the only wiki
sink, else the one wiki whose pages this instance builds, whether it is the home wiki or not;
with none or several they stop and say so (several: `name one with --sink`), rc 2. The wiki is checked as in `sync` (the repo,
the token and the forge, the templates, the prompts, the LLM key) before the first call;
with a forge, its branch is pulled first. Then they finish a wiki run as `sync` does (a wiki that
copies from the home wiki first takes in its corrections), with the same `PAGE FAILED`,
`finish:`, `NOTE` and `PUBLISH FAILED` lines and rc 2 when a page or publishing failed. A broken
wiki (an invalid `topics.toml`, a file that cannot be read) ends with `FINISH FAILED: <reason>`,
rc 2.

- **`regen TOPIC …`** rebuilds the pages of the topics named (written like a label; an alias
  works) from all their sources; `--all` rebuilds every generated page. A topic whose page is a
  list of links has nothing to rebuild: `regen` says so (`page <topic>: a list of links,
  nothing to rebuild`) and lists it under "Page problems", and `--all` skips it. Name topics or pass
  `--all`, not both. A topic without a page is an error before any call:
  `wiki regen: 'ai/x' has no page (only promoted or tagged topics have one)`.
- **`relabel`** gives every chat file the labels of its stored enrichment, where that enrichment
  is current for the file (the same content fingerprint and the current `ENRICH_VERSION`); the
  others are skipped. Only the `topics` line changes, and the labels a split gave the file are
  kept. It prints `relabel: relabeled=… unchanged=… skipped=…` first. Use it after
  `spine enrich --all` with a new vocabulary or prompt.

**What it costs:** a rebuild sends every chat and every page of a person or an agent of the page
again, in batches of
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
not have yet is committed first (`spine: keep <file> as it was before rewriting it`), the labels
a split gave the file stay, and a file whose new text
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
  (required), `$title`, `$source`, `$chat_date`, `$user_questions`, `$decisions`,
  `$state_changes`, `$rejected` and `$open_questions`. A chat file holds no hard facts
  (`$hard_facts` is an unknown placeholder and a template error). A new template applies to the
  chat files written from then on.
- **The page template's** placeholders are `$title`, `$overview`, `$chat_count`, `$first`,
  `$last`, `$related`, `$contents`, `$state`, `$sections`, `$subtopics`, `$decisions`,
  `$rejected`, `$history`, `$sources`, `$checked` (the line of checked pages) and `$conflicts`;
  `$overview`, `$state`, `$sections`, `$sources` and `$conflicts` are required (a contradiction
  must never vanish; an own pack needs `$conflicts` added). Its `## ` headings are the fixed sections every page has once; keep placeholders out
  of those lines. Before any LLM call spine renders an empty page with it and checks it as it
  checks every page (`sink 'wiki': the page template is invalid: <file>: expected exactly one
  H1, found 0`). A wiki takes the `page.md` of its own language's pack. A new template applies
  to every page on the next run.
- **The links template** (`links.md`, required in every pack) is the page of a topic with only
  pages of people: `$title`, `$related`, `$pages` (required: a link per page, with its
  `description`) and `$subtopics`. An own pack without a `links.md` is broken until it has one.
- **A prompt** may use `$language`, the `llm_language` of the wiki's pack (the page prompt must).
  A new prompt applies to the pages written from then on (`spine wiki regen --all` rewrites all
  of them).
- In every one of these files, `$$` is a literal `$`, and the front matter is written by spine,
  not the template.

`README.md`, `INDEX.md` and the year lists, too, take their templates from the wiki's pack. A
wiki whose pages this instance does not build (its `_meta/wiki.toml`, see
[the wiki's settings](wiki.md#approval-and-the-wikis-settings)) does not use the prompts, the page
thresholds, `review_limit` or `recent_limit`; `spine.toml` takes them all the same, as only the
wiki knows who builds its pages. Its `language` (which must still name a pack) and the other
thresholds of the topic model count: the enrichment reads them.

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
  every other wiki copies them from the home wiki, so a wiki shared with others may hold chat
  files in several languages.
- A wiki's `language` (default: `[enrich] language`) is the language of its topic pages (their
  headings from the pack's `page.md`, their text through `$language` in the page and split
  prompts), its `README.md`, `INDEX.md` and year lists. Two wikis of one instance may have
  different languages.

Both keys take a pack's id (`language = "en"`). An id no pack has is a config error that names
the ones there are: `[sinks.wiki]: language 'fr' is no language pack; available: de, en`.

**A pack** is a folder `<id>/` (its id: `a-z` first, then `a-z`, `0-9` and `-`) with seven files:
`pack.toml`, `chat.md`, `page.md`, `links.md`, `readme.md`, `index.md` and `year.md`. `pack.toml`, here that
of `de`:

```toml
name = "Deutsch"                # the name in the app's choice, in its own language
llm_language = "German"         # the language as the LLM reads it: $language of the prompts
date = "{day}.{month}.{year}"   # each of {day}, {month}, {year} once
none = "keine"                  # stands in for an empty list or a date without chats
dormant = "ruht"                # after a dormant topic in INDEX.md
page_from = "neu aufgebaut {date}"  # optional: a topic page's last full rebuild, in INDEX.md
years = "Chats nach Jahr"       # optional: the link to chats/ in README.md
all_pages = "Alle Seiten"       # optional: the title of INDEX.md in a wiki that takes no chats
as_of = "Stand {date}"          # optional: the date in its head line
correction = "Korrektur"        # optional, as the next two: the words of a correction Spine writes
decisions = "Entscheidungen"
dismissed = "Nicht weiter verfolgt"

[count]                         # one: at exactly 1, other: else; each with {count}
chats = { one = "{count} Chat", other = "{count} Chats" }
topics = { one = "{count} Thema", other = "{count} Themen" }
pages = { one = "{count} Themenseite", other = "{count} Themenseiten" }
missing = { one = "{count} Chat fehlt", other = "{count} Chats fehlen" }  # optional
                                # (missing: the chats not yet in a page)
checked = { one = "{count} geprüfte Seite", other = "{count} geprüfte Seiten" }  # optional
agent_pages = { one = "{count} Agenten-Seite", other = "{count} Agenten-Seiten" }  # optional
                                # (checked, agent_pages: the pages of people and agents of a
                                # topic without chats, in INDEX.md)
wiki_pages = { one = "{count} Seite", other = "{count} Seiten" }  # optional: the pages of a
                                # wiki that takes no chats, in INDEX.md
```

Every key is required except `page_from`, `years`, `all_pages`, `as_of`, `correction`,
`decisions`, `dismissed`, `count.missing`,
`count.checked`, `count.agent_pages` and `count.wiki_pages`, every text non-empty, and no other key is allowed. An own pack without the
optional ones takes them from the shipped pack of its id, else from `en`. In INDEX.md they follow a topic whose page exists: `· neu aufgebaut 28.11.2026` (its
last full rebuild; folding new chats in keeps that date) and, only when chats that belong in the
page are not yet in it, `· 3 Chats fehlen`.
`chat.md`, `page.md` and `links.md`
are the chat, page and links templates (see
[Your own templates and prompts](#your-own-templates-and-prompts)). The other three are filled in
on every run; spine renders the lists and puts each in as a whole:

- `readme.md`, for `README.md`: `$wiki` (the name of the wiki's sink), `$latest` (the date
  of the newest chat), `$chats` and `$pages` (counted, as "372 Chats"), `$recent` (the list of
  recently added topics) and `$tags` (required: per tag a `## <tag>` heading and its line of
  topics). `$years` is the link to `chats/`, empty in a wiki without chats. The
  link to `INDEX.md` is part of the template. A topic without chats is dated by its newest page.
- `index.md`, for `INDEX.md`: `$latest`, `$chats`, `$topics` and `$pages` (counted),
  `$tree` (required: per tag a `## <tag>` heading and its tree of topics),
  `$vocabulary_chats` (the number), `$candidates` (the candidates with that many chats or more,
  each with its count), `$loose` (the pages of people and agents without a valid tag, under
  "Seiten ohne Thema"), `$fewer_count` and `$fewer` (the number and the list of the others; the
  shipped templates show only the number and link `_meta/candidates.md`, which lists them).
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
chosen disturbs nothing, and the [app](app-settings.md#sinks) leaves it out of its choices and names it with the
reason.
The configuration part of a backup carries the files of the own packs `spine.toml` chooses
(see [backup.md](backup.md)); an own pack that nothing chooses is not in it.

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
- **A wiki whose pages this instance does not build** writes no pages, index or year lists: its
  language does nothing there.
