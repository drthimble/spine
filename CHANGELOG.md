# Changelog

What changed in each release of Spine. A release counts major.feature.bugfix on its own, apart
from Thalamus's (see [Versions](https://github.com/drthimble/drthimble/blob/main/docs/versions.md)
in Dr.Thimble's docs); each entry says which Thalamus it works with.

## Unreleased

Works with Thalamus 2.1.x. Colliculus needs this release of Spine.

### Breaking changes

- **Every chat is summarized once more**, at the cost of a full run of your language model: the
  summary has a new field, the user's questions (below). The topic pages whose chats change are
  rebuilt by it too. In the app, best start it yourself right after the update with
  **Redo every summary** (under Processing): **Update now** summarizes the chats anew as well, a
  portion per click, but leaves the existing chat files as they are, without the new section. On
  the command line: `spine enrich`, `spine wiki rewrite`, `spine sync`. Your corrections go along
  as the previous summary.
- With prompt files of your own (`[enrich] prompt`, `merge_prompt`), copy the rules for
  `user_questions` and `open_questions` from the shipped ones; with a `page_prompt` of your own,
  the sentence that a user's question is never a fact or a decision and the two rules on
  conflicts. With a language pack of your
  own, add `$user_questions` to its `chat.md`; without it the section is missing.
- Going back to Spine 2.2 with Colliculus switched on or the check for new versions switched off, take
  the lines `colliculus` and `update_check` out of `[app]` in `spine.toml` first: 2.2 does not know
  them and then ignores all of `[app]`, the port included.

### Features

- The chat file has a section **User questions**: what you wanted to know in the chat.
- **Colliculus** is a second companion app beside Thalamus: it finds the questions worth talking
  about in your chats, and your agent asks you. The switch **Start Colliculus with Spine** (Data &
  instance, `[app] colliculus`, off by default) starts it with Spine and shows it in the card
  **Companion apps** and in the sidebar.
- The prompt now says what belongs into the open questions of a chat.
- **Contradictions** on a topic page are now what is still open, also between two chats of yours,
  and no longer every change of mind. Once a newer chat or page says what holds, the entry leaves
  the page and the change goes into the history. Pages take it on when they are next written;
  `spine wiki regen --all` rewrites all of them at once.
- **Corrections**: a short note in the wiki's folder `_corrections/` settles a contradiction on a
  topic page, or takes it off without saying what holds (`dismissed: true`). `SCHEMA.md` in the
  wiki shows how to write one. With Colliculus switched on, every run takes your answers over as
  such notes, and a contradiction you delete there leaves the page. Every Spine that builds pages
  of the same wiki needs this release.
- **New versions and updating with one click**: the overview says when a newer Dr.Thimble is
  published, and **Update Dr.Thimble** updates Spine, Thalamus and Colliculus. It backs up their
  data first and brings the former version back when the new one does not work; should that fail
  too, one command does it, which the update's page and `RESTORE.html` in the backup show
  ([Updating with one click](docs/update.md); `spine-app --backup-list` names what it saves). Spine
  asks GitHub when you open the overview, at most once a day, and sends nothing about you; the
  switch and **Check now** are under Data & instance (`[app] update_check`, on by default). Only a
  Spine installed from a published package of Dr.Thimble asks. The first version with this feature
  has to be installed by hand.
- The links to Thalamus and Colliculus stand apart from Spine's own pages in the sidebar.
- The overview shows the topic pages of every wiki you maintain, a line for each; before, it showed
  only the first one in `spine.toml` and did not say that there were others.

### Fixes

- An answer of the language model that starts with a `<think>` block, also an empty one, is read;
  before, every call to such a server failed as invalid.
- Saving the settings no longer replaces a `spine.toml` that is a link by a plain file: the file it
  points to is changed.
- Removing a sink, a connection or a source no longer takes the comment above the next section of
  `spine.toml` with it, and a new source no longer lands below that comment.
- The card **Companion apps** no longer shows an app as not running when it came up just as the
  page asked.
- `spine-app --quit` and `--url` no longer say that Spine is not running when it runs and only its key
  `secrets/app.secret` was deleted: they end with exit code 2 and say so. A second start says so as
  well, after three seconds.
- Only your own user account can read what is private in what Spine creates: the instance folder, `secrets/`,
  `logs/` and the database. In an instance folder from before, the database, `logs/`, `secrets/` and
  the archive in `knowledge/` lose the rights of others at the next start; a folder you chose with
  `--config`, and the wikis, keep theirs. Nothing changes on Windows.
- On Windows, git takes paths of more than 260 characters in the wikis Spine keeps, as a topic page in a
  deep folder may have.
- The overview is loaded anew when you come back to its tab or with the browser's "back": it could
  go on showing the run before an update that had begun since.
- A successful decision on a fact no longer takes the place of the last update under **Last run**,
  as with approvals; one that failed has a name there.
- The icon of Thalamus in the sidebar and in the card **Companion apps** follows dark mode in Safari too.
- The card **Companion apps** links an app only at a local address; a warning an app printed before
  its address became part of the link.
- Corrected in the app's help and the docs: the official claude.ai export may lack the text of
  attached files for older chats, also in a new export of "all". They said that every export since
  December 2026 has it.

## 2.2.0 (2026-12-25)

Works with Thalamus 2.1.x.

- When the language model cuts off an answer although its thinking is turned off, the run's hint no
  longer sends you to **Check**: it says that the model probably repeated itself and that the next
  run tries again.
- One source per service is enough, however many accounts you have there. The format `claude-chat`
  ("Claude") takes every file of claude.ai: the official export as a zip or as the
  `conversations.json` Safari unpacks from it, and the console script's. `claude-chat-export` still
  works. A ChatGPT export added to a Claude source, or the other way round, is rejected with the
  reason.
- The console script for claude.ai no longer keeps in the browser what it has fetched, which a
  browser could lose, so that it fetched every chat again. Spine notes the state of each chat the
  script brought and writes these into it: it fetches what is new or changed, from every
  organization of any account. Copy it anew for each download; the first one fetches all.
  The script now shows only while `[app] unlock` in `spine.toml` names `"unsupported"`.
- The official claude.ai export is read again when a chat in it has an attached file
  or an image (Spine rejected the whole export for the blocks `document` and `image`). The text of
  a text file comes along where the export has it, which for older chats it may not; the content of
  images and PDFs is not in the export.
- Events from claude.ai keep the account they are from (`account_uuid` in their meta), where the
  file names it. No sink gets it.
- The raw-file archive keeps uploads per source, in `<archive>/<format>/<source name>/`, so the
  files of two accounts stay apart. What it already holds stays where it is.
- The overview's **Last run** shows an update as running right after **Update now**, instead of the
  run before it until the update ends.
- The overview says how many facts wait for your decision, below the open approvals, with a link.

## 2.1.0 (2026-12-23)

Works with Thalamus 2.1.x: it writes wikis in the wiki format `base = 2`, which Thalamus 2.0
does not read.

- The wiki format is `base = 2` (`[frontmatter]` and `[kinds.*]` in `wiki-schema.toml`, the
  `author` line of each page); the next wiki run writes it into every wiki Spine keeps.
- Every page of a wiki names its `author`: a person, a chat file (`spine:<name>`), a topic page
  (`spine`) or an agent (`agent:<client>`). Spine writes only its own. Put your name into the
  `author` line of a topic page or a chat file, and it is yours.
- Pages of people and agents are sources of the topic pages of their `tags`. A topic page ranks
  person over chat over agent and lists where they disagree; topic pages lie in free folders, and
  you may move them.
- A wiki's settings are in the wiki itself, in `_meta/wiki.toml` (`maintainer`, `accepts`,
  `pages`, `agents`); `spine wiki init` writes the file, `spine wiki settings` changes it. A wiki
  without it does not run.
- Every wiki needs the top-level `author`.
- Gone from a wiki's `[sinks.<name>]`, where each is now an error: `maintain_pages` (now `pages`
  in `_meta/wiki.toml`), `with_author` (a chat file always names its author) and `mode`. Spine
  opens no pull requests any more: it pushes to the branch, so the token needs that right.
- Beta: a wiki with `facts` in its `accepts` takes the hard facts of the chats. Spine compares
  them with the pages people wrote there and proposes exact edits; you confirm or reject each, on
  the app's page **Unconfirmed facts** or with `spine facts`. Without a yes nothing is written.
  Off by default; commands, settings and the format of `_facts/` may still change
  ([facts](docs/facts.md)).
- Chat files no longer list the hard facts of a chat.
- On Windows a topic page's path with a backslash or a drive is refused.

Updating from 2.0 (the database stays as it is):

1. In `spine.toml`, delete the lines `maintain_pages`, `mode` and `with_author` from every wiki's
   `[sinks.<name>]`. The app of 2.0 wrote `maintain_pages = false` into `[sinks.home]` itself.
2. Set the top-level `author`, your name, if it is missing.
3. Start the app: it gives the home wiki its `_meta/wiki.toml`. Every other wiki gets one from
   `spine wiki init --sink <name>`, with `--pages no` where it had `maintain_pages = false`.

## 2.0.0 (2026-12-23)

The first public release. Works with Thalamus 2.0.x: it writes wikis in the wiki format
`base = 1`, and both read the same connection blocks `[wikis.*]` and `[hindsight.*]`.

The package is called `drthimble-spine` (PyPI has another project called `spine`); the
commands `spine` and `spine-app` and the import name `spine` are the same as before.

- Chats from ChatGPT, claude.ai, Claude Code, Perplexity, Hermes and OpenWebUI collected into one
  append-only SQLite log, the SSOT.
- Sinks: Hindsight banks and git wikis (local, Forgejo, GitLab, GitHub); a replay rebuilds a
  sink from the log.
- The optional LLM enrichment: title, tags, topics and a summary per chat; tags route chats to
  sinks, wikis are built from the summaries.
- The local app `spine-app`, in English and German: setup through forms, updates, approvals,
  chats; it can start Thalamus.

V1, the tag `v1`, was the version before.
