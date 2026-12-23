# Facts (beta)

**Beta:** built and tested, but with little experience from daily use yet. The commands, the
settings and the format of `_facts/` may still change in a minor release. It is off unless a
wiki accepts facts. How many facts find a page depends on your pages: most facts of a chat
match none, and Spine then proposes nothing.

Your chats mention hard facts: a port, a path, a host's address, how often a plant gets water.
The enrichment pulls them out of every chat (`hard_facts`). A wiki whose `_meta/wiki.toml` has
`facts` in `accepts` takes them: every author shares their facts with the wiki in a file
`_facts/<author>.json`, and the maintainer's instance compares the facts of all those files with
the wiki's human pages and proposes exact edits. The maintainer confirms or rejects each
proposal; Spine never changes a human page on its own.

Facts go to human pages only: a page whose `author` is a person's name (or that has none), in
the page model of [the wiki's files](wiki-files.md#pages-and-their-authors), and only one whose
`tags` match the tags of the fact's chat. A page of spine's (a chat file, a topic page) or of an
agent is never offered. The page index's `template` is the `template` key of a page's front
matter.

A sync writes your facts file, and on the maintainer's instance makes the proposals; it writes
nothing into a human page. Only `spine facts confirm` does, one proposal at a time (see
[Deciding](#deciding)).

## Setting it up

A wiki sink like any other; its `_meta/wiki.toml` says what it takes. A wiki that takes only
facts:

```toml
[wikis.facts]
web_url    = "https://git.example/you/facts"
forge      = "forgejo"
token_file = ".facts-token"          # needs the right to push to the branch

[sinks.facts]
provider = "wiki"
wiki     = "facts"
repo     = "wikis/facts"
# max_chat_age_days = 30
```

```bash
spine wiki init --sink facts --accepts facts   # clones web_url into repo; writes _meta/wiki.toml
spine check --sink facts             # the clone, origin, the token, the right to push, the settings
```

- `spine wiki init --accepts facts` writes `accepts = ["facts"]` into a new `_meta/wiki.toml`
  (`--accepts chats,facts` for both; see [`spine wiki init`](wiki.md#spine-wiki-init)). A file
  that is there stays; its maintainer changes it with `spine wiki settings --sink facts
  --accepts facts`.
- The maintainer (`maintainer` in `_meta/wiki.toml`, spine.toml's `author` on its instance)
  decides the wiki's facts, whether it builds topic pages or not.
- **A wiki that takes no chats is listed by its folders.** With `pages = true` Spine writes a
  `README.md` into every folder (its pages, then its folders, each linked to its own
  `README.md`), so the repository reads like the folders on a disk, and `INDEX.md` with every
  page, its `description` and the date of its last review: the page an AI starts from. A
  `README.md` you wrote in a folder stays yours. The one at the top stays yours only if its
  front matter names you as `author`: one without front matter (such as the one a forge puts
  into a new repository) is written over, and so are `INDEX.md` and `SCHEMA.md`; git's history
  keeps the old ones. See [the lists of a wiki without chats](wiki-files.md#a-wiki-that-takes-no-chats).
- **A wiki in which Spine writes no list at all** is set up with `--pages no`:
  `spine wiki init --sink facts --accepts facts --pages no`. Spine then writes only your facts
  file and the edits you confirm, and every other file stays yours. Switch later with
  `spine wiki settings --sink facts --pages no` (see
  [the wiki's settings](wiki.md#spine-wiki-init)).
- The wiki needs `[enrich]`: the facts come from the enrichment, and the maintainer's proposals
  from its language model.
- spine.toml's `author` names your facts file `_facts/<author>.json`: there is nothing else to
  set, also when you run Spine on a second machine (see
  [One author, several instances](#one-author-several-instances)). For a wiki that accepts
  facts the name must be a file name too, on every system: none of `/ \ < > " | ? *`, no
  leading `.`, at most 200 bytes with `.json`. With a name that is not, the run's facts step
  writes no file and runs no basket
  (`FACTS ERROR this wiki accepts facts: the author '…' cannot name the facts file …`, rc 2;
  the chat files and pages run all the same), and `spine check` fails for that wiki. It is
  checked there, not when `spine.toml` loads, because only the wiki's `_meta/wiki.toml` says
  whether it accepts facts.
- `max_chat_age_days` (on the wiki sink, default 30, at least 1): see
  [below](#max_chat_age_days).
- Facts follow their chat: the wiki gets the facts of the chats it would get, by its `tags`,
  `include_untagged` and `approval = "manual"`. There is no choice per fact.
- With a forge Spine pushes straight to `branch` (default `main`), runs and confirmed facts
  alike; there is no pull request. The token's user must be allowed to push to that branch,
  protected or not; `spine check` says whether it may. A local wiki without a forge works too.

## Your facts file: `_facts/<author>.json`

Every run of `spine sync` (and `spine run`) writes your facts file in each wiki that accepts
facts, before the pages, and commits and pushes it with the run. It holds the facts you share
with that wiki now, computed anew each run from the chats this instance knows:

- the hard facts of each chat the wiki would get now (its gate delivers it) whose enrichment
  has them with `status = "confirmed"`, a scope and `origin` `observed` or `user`;
- a chat that waits (say, for the home wiki) keeps its entries as they were;
- a chat the wiki does not get (excluded by its tags, not approved, deleted) gives none;
- a fact whose chat is older than `max_chat_age_days` drops out;
- one entry per topic + key and scope (case and spacing do not count): the newest chat wins.

The file is written only when its text changes. `spine delete` takes a deleted chat's entries
out of it in the same commit as the chat file. Other commands (`spine check`, `spine wiki
regen|relabel|rewrite`) leave it as it is.

```json
{
  "author": "Ada Example",
  "facts": [
    {
      "chat_date": "2026-11-30",
      "chat_id": "perplexity:3f2a…",
      "chat_path": "chats/2026/perplexity-3f2a1b2c.md",
      "key": "Grafana port",
      "kind": "port",
      "origin": "user",
      "scope": "homelab",
      "status": "confirmed",
      "tags": ["homelab"],
      "title": "Grafana behind the proxy",
      "topic": "homelab",
      "value": "3001"
    }
  ]
}
```

`author` is spine.toml's `author`, the user of each of its facts, who said it; it is the file's
name (a file whose `author` is another name is refused). `chat_date` is the day
only; `chat_path` is the chat's
file in this wiki, `null` when the wiki has none (a wiki that takes no chats). Entries are
sorted by key and scope, keys sorted, indented by two spaces. A file is refused when it is over
5 MB, holds more than 10,000 entries, or breaks this format (no `author`, or one that is no
author's name; an unknown or missing field, a wrong type, an empty key or `chat_id`, a
`chat_date` that is no date). An instance writes only its author's file. `_facts/` is Spine's:
`SCHEMA.md` names it, and Thalamus' wiki check leaves it out.

### One author, several instances

Running Spine on a second machine (a laptop and a Mac mini) with the same `author` is rare, and
for the facts file needs no setting: both instances write the one file `_facts/<author>.json`,
each extending it instead of replacing it.

If that author is the wiki's **maintainer**, sync the wiki from one of the machines only (leave
its sink out of the other's `spine.toml`). The maintainer is a name, not a machine: both would
build the topic pages, each with its own LLM calls, and each would keep a basket of its own, so
a fact you rejected on one is still proposed on the other.

- An instance decides only on the chats it knows (those in its database, deleted ones too). The
  entries of a chat it does not know are the other instance's: it leaves them as they are and
  does not ask its gate about them.
- Per key and scope the newest chat wins, whichever instance has it. Both instances having the
  same chat (say, both import one synced folder) gives one entry; with different values (one
  enriched it anew) the greater entry, the same on both.
- An entry leaves the file when the instance that knows its chat no longer shares it (at that
  instance's next sync, not at the other's), or when its chat is older than
  `max_chat_age_days`, whoever shares it. So an entry of a chat that no instance knows any
  more stays for at most that long.
- When both push at once, the merge conflict in the file merges both sides (per key the newest
  chat): nothing either added is lost. An entry one side had just taken out comes back from
  the other and leaves again with the next sync of the instance that knows its chat. Only a
  side that is no facts file of this author (a hand edit) cannot be merged: this instance's
  side wins then, with a warning (see [The run log](#the-run-log)).

## The maintainer's run

On the maintainer's instance every run then reads all `_facts/*.json` of the wiki and
reconciles them with the **basket** in the SSOT:

1. A file that cannot be read (not UTF-8, not the format, over the limits, a symbolic link, a
   name that cannot be an instance's, two names that differ only in letter case) stops this step
   for the run: `FACTS FILE <path>: <reason>`, rc 2, the basket stays as it is. Fix the file; the
   pages and chat files of the wiki run all the same. So does a problem with the maintainer's
   own file: it is written anew from the young chats only (or not at all), so it may hold a
   part of the facts until the next run.
2. Facts older than `max_chat_age_days` count as absent. Of the others the newest per key and
   scope, from whichever file, sets the basket (see [The basket](#the-basket)); an open entry
   whose key is in no file any more is deleted, with its proposal. Entries older than
   `max_chat_age_days` leave the basket, with their proposal.
3. Then the run notes the wiki's human pages with their tags: a page it did not have at the
   last run, or changed tags, re-open every `unrouted` entry, to be routed in this run
   (`reopened`). Tag a page to bring facts to it.
4. Every open entry without a proposal is routed to a human page. Only pages with a tag whose
   first segment is among the first segments of the chat's tags are offered (a page tagged
   `homelab/backup` matches a chat tagged `homelab`); a page without tags gets no facts. An
   entry no page matches is settled `unrouted` without a call. The others go to the LLM in
   groups with the same matching pages, one call per 60 entries, with an index of only those
   pages (path, title, `template`, `description` and headings). An entry that fits none of them
   is settled `unrouted` too.
5. Each page that got new entries gets one LLM call with its current text and all its entries
   (the new ones and those of its open proposals); only an answer replaces its open proposals.
   Each edit the LLM proposes names its entries, its kind (`change`, or `same`: the page says so
   already), an `old` text found exactly once on the page, in its body (an `old` in the front
   matter is invalid), the `new` text that replaces it, and a reason (asked for as one sentence
   of at most 200 characters; Spine keeps at most 300, cut at a sentence end with "…").
   Something new comes as a change too: `old` is the line(s) it belongs next to, `new` those
   lines plus the new ones. The LLM is told to write in the page's language, style and format
   (values such as versions and ports verbatim) and to extend the page's existing table, list or
   section rather than start a new one. A `same` entry is settled; every change becomes an open
   proposal. Each number in the value of a fact must stand in a line the edit changes or adds,
   not only in a line it keeps as it is (a fact "30010" is no reason to keep the 30010 row of
   another service and add one with 30012). An invalid answer gets one repair round.

An `old` that differs from the page only in spaces or tabs at line ends (they are invisible,
and the LLM tends to move or drop them, as the two spaces of a Markdown line break) counts as
the page's own text when it is exactly once there that way; the proposal keeps the page's
text, and you see the diff against the page before anything is written. A space inside a line
or at its start must match.

When the answer stays invalid after the repair round, the edits that hold on their own are kept
and become proposals; each other edit is left out and named in a `FACTS DROPPED <page>:
<reason>` line, and its facts are settled as `failed`. A page with no valid edit at all, or
whose text cannot be read, fails for this run (`FACTS FAILED`): its open proposals stay as they
were, and its new entries are settled as `failed`. A `failed` fact rests: the page is not asked
again for it on every sync; only another value brings it back. A request that fails (the
server, the network) or an answer cut off settles nothing: its entries are routed again by the
next sync. A routing call that fails, or a basket that cannot be used (the SSOT locked, a table
Spine cannot read), is `FACTS ERROR <reason>` (rc 2): the basket stays as it is, and the wiki's
pages, chat files and commit go on.

## The basket

The basket and the proposals live in the maintainer's SSOT (tables `fact_inbox` and
`fact_proposals`, and `fact_pages`, the human pages of each wiki with their tags at its last
run), so the backup holds them. There is one entry per wiki sink, normalized topic and key, and
normalized scope (case and spacing do not count), whichever user said it. Each entry keeps its
evidence: the user (the author of its facts file), the chat's id, day, title and its file in
the wiki, and the chat's tags.

- An entry is **settled** once you confirm or reject its proposal, when the page says so
  already (`same`), when no page fits (`unrouted`), or when the LLM's edit for it stayed
  invalid (`failed`). A settled entry stays in the basket as a tombstone, without a proposal:
  it is not routed again (an `unrouted` one until a page is added or tagged anew, or its chat's
  tags change), not counted, and neither `spine facts` nor the app shows it. It leaves the
  basket once it is older than `max_chat_age_days` counted from its decision (the chat date it
  had then), however often chats repeat it since; the next file that names it puts it in anew.
- **Another value** in the files (a newer chat, or another user's older value that comes to
  the front when the newer one drops out) overwrites the entry and opens a settled entry again.
  Its proposal is dropped; its entries are routed again in the same run.
- The **same value** only gives the entry its evidence (chat, day, user, title, chat file,
  tags). Its proposal stays, with its id; a settled entry stays settled and still ages from its
  decision. No LLM call is made, and a fact you rejected is not proposed again.
- A key that is in **no file** any more (no user shares it now) deletes its open entry and its
  proposal; that proposal's other entries are routed again. Tombstones stay until they age out.
- `spine delete` of a chat removes its entries in your own basket, settled or not, with the
  proposals they are part of, and takes them out of your facts file; the other facts of those
  proposals are routed again by the next sync. So does a restore that deletes again what was
  deleted since the backup. Another maintainer's basket is not touched: its open entries of
  the chat leave at its next run (their key is in no file), its tombstones only when they age
  out.

## `max_chat_age_days`

How old a chat may be, in days from its `chat_date` to today, for its facts to count (default
30, at least 1), a key of the wiki sink. Facts of older chats leave your facts file, count as
absent in the maintainer's run, and an entry leaves the basket once its chat is that old. So
neither the first sync nor a new enrichment of every chat floods you with proposals of old
news.

## Deciding

Only the maintainer's instance decides, for a wiki sink whose facts it decides (`facts` in
`accepts`, spine.toml's `author` its `maintainer`); for any other `--sink` it says `facts:
<name> is no wiki whose facts this instance decides (facts in accepts, maintainer = <author>)`
(rc 2).

```bash
spine facts list --sink facts               # the open proposals
spine facts show 12 --sink facts            # one proposal: facts, reason, diff
spine facts confirm 12 14 --sink facts      # yes: write each edit into the wiki
spine facts reject 13 --sink facts          # no: drop the proposal and its facts
spine facts reject 16 --fact 41 --fact 42 --sink facts   # no to these facts only
spine facts release 15 --sink facts         # match again: put its facts back, write nothing
```

`list` prints one line per open proposal, by page and newest chat first: its id, the page, the
fact (`<topic> <key> = <value>`, `+N` for N more facts in the same edit) and the day of the
newest chat. `show` prints the proposal's facts, each with its id, its chat, its user and day,
the LLM's reason and the edit as a diff with five lines of context, against the page as Spine's
clone has it now (nothing is pulled). When the edit's `old` text is no longer exactly once on
the page, it says `the place changed` instead.

```text
proposal 12: homelab/ports.md
fact 41: homelab Grafana port = 3001, chat perplexity:3f2a… of Ann (2026-11-30)
reason: The chat names another port.
 | Port | Service |
 |------|---------|
-| 3000 | Grafana |
+| 3001 | Grafana |
```

**Confirm** (yes), for each id in turn:

1. With a forge, pull the wiki (fetch, fast-forward only). A commit in Spine's clone that
   origin does not have stops this id (`…; run spine sync first`: it publishes what a run
   left), and so does an uncommitted change of a file git tracks there: nothing is written, the
   push carries your confirmed edit alone, and nothing in the clone is committed, merged or
   thrown away. A local wiki pulls nothing but refuses a page with uncommitted changes. Then
   the wiki's settings are read again: when this instance no longer decides its facts (the
   maintainer was handed over), the id fails and nothing is written.
2. If the edit's `old` text is no longer exactly once on the page (someone changed that
   place, or the page is gone), the proposal is dropped and nothing is written; its facts stay
   in the basket and the next sync compares them with the page as it is now (often: the page
   says so already). The outcome is `changed`.
3. Replace `old` by `new`. The front matter stays as it is, `updated` too: `updated` is your
   review of the whole page. An edit that would change the front matter is refused. A page
   with Windows line ends (CRLF) keeps them: the edit's lines get them too.
4. Commit that page alone, with `author` and `author_email` as the commit's author. The
   message carries what a log would:

   ```text
   spine: facts: homelab/ports.md: homelab Grafana port = 3001

   Confirmed by Ann

   homelab Grafana port = 3001, chat perplexity:3f2a… of Ann (2026-11-30)
   ```

5. With a forge, push straight to the branch. If the push is refused because someone else
   pushed first, Spine resets the clone to `origin/<branch>`, pulls once more and repeats from
   step 2. If it is refused again, or for another reason (no right to push, a hook), the local
   commit is dropped: the clone is reset to `origin/<branch>`, the proposal stays open, and the
   error names git's reason, for want of rights with `(spine pushes straight to <branch>: give
   the token push rights there)` (rc 2). A local wiki only commits.
6. The proposal is gone and its facts are settled. The outcome is `confirmed`.

**Reject** (no) drops the proposal; its facts are settled and not proposed again unless a chat
gives them another value. The wiki is not touched. If the fact itself was wrong, correct the
chat's summary.

**Release** (match again) drops the proposal and puts its facts back in the basket, unassigned:
the next sync compares them with the page as it is then. It is for a proposal whose place
changed (`show` says `the place changed`) or whose page is gone or cannot be read. Nothing is
pulled and nothing is written into the wiki, so it works on a page that cannot be read. Spine writes only an edit you saw: release never applies the old edit, even
when the page has its place back.

Each id prints one line, `<id>: confirmed (<page>, pushed to <branch>)` (a local wiki:
`(<page>, committed)`), `<id>: changed (…)`, `<id>: rejected`, `<id>: released`, or `<id>:
<error>` for an unknown id or a failure; the others still run, and the command ends with rc 2
if one failed. The run log keeps the decision under `facts`: the action, the sink, the ids (and
`facts`), the ids of each outcome and the failed ones; a token that cannot be read fails each
id with its line. `list` and `show` only read and write no run.

**Reject some facts** (`reject ID --fact N [--fact M…]`, one proposal only): when an edit
carries several facts and some of them are wrong, those are rejected as above and the proposal
is dropped; its other facts go back to the basket, and the next run writes a new edit for them,
which you see and decide again. Nothing of the old edit is kept, since it was written for all
of its facts. It prints `<id>: rejected (facts N, M; the other facts go back to be matched
again)`.

## The run log

The facts step adds its values to the wiki's `finish:` line, each with the prefix `facts_`.
The run log (see [architecture.md](architecture.md#run-log)) keeps the same values under
`sinks.<name>.finish`, with `facts_failed_pages`, `facts_dropped_edits` and `facts_files` as
lists of `[path, reason]`:

```text
new_events=12 conversations=3 items=5 deferred=0 excluded=0 failed=0 unapproved=0
  FACTS FAILED homelab/ports.md: invalid edits for homelab/ports.md after 2 attempts: …
  finish: chats_new=3 … facts_shared=7 facts_inbox=4 facts_new=5 facts_gone=0 facts_expired=0 facts_reopened=0 facts_routed=5 facts_unrouted=1 facts_pages=2 facts_proposals=2 facts_same=1 facts_failed=1 facts_calls=4 facts_repairs=1 facts_input_tokens=5120 facts_output_tokens=830
```

- `facts_shared`: the entries of your facts file after the run (every instance).
- The rest only on the maintainer's instance. `facts_inbox`: open entries in the basket after
  the run (settled ones do not count). `facts_new`: entries added or overwritten with another
  value. `facts_gone`: open entries deleted because no file has their key. `facts_expired`:
  entries that grew too old. `facts_reopened`: unrouted entries opened again by a new or newly
  tagged page.
- `facts_routed`, `facts_unrouted`: entries routed to a page, and those that fit none.
- `facts_pages`: pages asked for edits. `facts_proposals`: proposals made. `facts_same`:
  entries the page holds already. `facts_failed`: entries settled as `failed`.
- `facts_calls`, `facts_repairs`, `facts_input_tokens`, `facts_output_tokens`: what the LLM
  calls of the step spent.
- `FACTS FILE <path>: <reason>`, one line per facts file that cannot be read or written; it
  makes the sync end with rc 2.
- `FACTS FAILED <page>: <reason>`, one line per page that failed; rc 2.
- `FACTS DROPPED <page>: <reason>`, one line per edit left out of an answer whose other edits
  were kept; no failure, the rc stays.
- `FACTS ERROR <reason>`, a failed routing call or a basket that cannot be used; rc 2.
- `WARNING: _facts/<author>.json was changed elsewhere and could not be merged: this instance's
  facts stay, the other side's are gone`, a merge conflict in a facts file whose other side
  was no facts file of this author (a hand edit), so it took this instance's side (in a pull
  or a push, of any command that pulls the wiki: sync, `spine wiki`, delete, reject); a warning
  of the run, rc 2. Two instances of one author writing at once merge without it.

## The language model

The facts calls use the language model of `[enrich]` in its strict mode: the sampling of
`[enrich.strict]` (unset: `temperature` 0.2 and nothing else) instead of the one of `[enrich]`,
which is made for summaries; its edits copy page text exactly. See
[Sampling](enrichment.md#sampling).

## Costs

A maintainer's run makes at most one routing call per 60 basket entries without a proposal and
with the same matching pages (none for an entry no page matches), and one call per page with
new entries, each plus a repair round when an answer is invalid. A run with no new facts and
nothing left to route makes no call. Writing your facts file makes none.
