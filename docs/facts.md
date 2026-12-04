# The facts sink

Your chats mention hard facts: a port, a path, a host's address, how often a plant gets water.
The enrichment pulls them out of every chat (`hard_facts`). A sink with `provider = "facts"`
compares them with your **facts wiki**, the curated git wiki Thalamus reads as `facts_wiki`, and
proposes exact edits to its pages. You confirm or reject each proposal; Spine never changes the
facts wiki on its own.

It routes facts to human pages only: a page whose `author` is a person's name (or that has none), in
the page model of [the wiki's files](wiki-files.md#pages-and-their-authors). A page of spine's (a
chat file, a topic page) or of an agent is never offered. The page index's `template` is the
`template` key of a page's front matter.

A sync collects the facts and makes the proposals; it writes nothing into the facts wiki, it
reads Spine's clone of it after a pull. Only `spine facts confirm` writes, one proposal at a
time (see [Deciding](#deciding)).

## Setting it up

The facts wiki is a repository on a Forgejo, GitLab or GitHub forge. Its connection is the
`[wikis.<name>]` table Thalamus already reads; the facts sink names it with `wiki` and keeps its
own clone in `repo`:

```toml
[wikis.facts]
web_url    = "https://git.example/you/facts"
forge      = "forgejo"
token_file = ".facts-token"          # needs the right to push to the branch directly

[sinks.facts]
provider = "facts"
wiki     = "facts"
repo     = "wikis/facts"             # Spine's own clone of the facts wiki
# max_chat_age_days = 30
```

- The connection needs a token (`token_env` or `token_file`). Spine pushes the facts you confirm
  straight to `branch` (default `main`); there is no pull request way. The token's user must be
  allowed to push to that branch, protected or not.
- The facts sink needs `[enrich]`: its facts come from the enrichment.
- It takes `wiki`, `repo`, `max_chat_age_days` and the keys every sink takes (`tags`,
  `include_untagged`). `approval = "manual"`, `mode` and `push_attempts` are config errors: you
  confirm each proposal instead, and the push is always direct.
- A missing `wiki` or `repo`, a connection without a token and a facts sink without `[enrich]`
  are config errors (rc 2).

Then clone the facts wiki and check the setup:

```bash
spine wiki init --sink facts --accepts facts   # clones web_url into repo; writes _meta/wiki.toml
spine check --sink facts             # the clone, origin, the token, the right to push, the settings
```

Every wiki has a maintainer, the facts wiki too: its `_meta/wiki.toml` (see
[wiki.md](wiki.md)). `spine wiki init --sink facts --accepts facts [--pages yes|no]` writes one
where the facts wiki has none (you as `maintainer`, `accepts = ["facts"]`, `pages` as given,
default `yes`, `agents = false`), commits it alone (`spine: wiki settings`) and pushes it; one that is there
stays. `spine wiki settings --sink facts` shows and changes it as for a wiki. A facts sink
without a valid file does not run: `sink 'facts': <repo>: no _meta/wiki.toml; run `spine wiki
init`` (rc 2, no LLM call), and `spine check` names it.

`spine check` fails while the clone is missing (it asks the forge already, as for a wiki), when
`origin` is not the connection's `web_url` + `.git`, when the token cannot be read, and when the
token may not push to the branch: `main is protected: Spine writes confirmed facts directly,
without a pull request; …`.

## A sync

`spine sync` (and `spine run`) treats the facts sink like every other sink: it reads the chats
behind its cursor, waits for a current enrichment and keeps a retry list. Before the run it pulls
the facts wiki as `confirm` does: fetch and fast-forward only. Spine never commits or merges
anything in its clone on its own, so an uncommitted change of a file git tracks there, or a
commit that origin does not have, is refused, and left as it is for you to commit, push or drop.
A missing clone, such a refusal or a failed pull skips the sink (`sink 'facts': …`, rc 2); the
other sinks still run.

1. Each chat's hard facts with `status = "confirmed"`, a scope and `origin` `observed` or `user`
   go into the **inbox**, unless the chat is older than `max_chat_age_days`.
2. Entries older than `max_chat_age_days` leave the inbox, with their proposal. Then the sink
   notes the pages of the facts wiki: a page it did not have at the last run re-opens every
   `unrouted` entry, to be routed in this run (`reopened`).
3. Every open entry without a proposal is routed to a page of the facts wiki: one LLM call per
   60 entries gets the page index (path, title, `template`, `description` and headings of every
   page but `README.md`, `INDEX.md`, paths with a segment that starts with `_` and symbolic
   links: a shared wiki must not get a link's target, which may lie outside the clone, into
   the prompt). An entry
   that fits no page is settled (`unrouted`, see [The inbox](#the-inbox)).
4. Each page that got new entries gets one LLM call with its current text and all its entries
   (the new ones and those of its open proposals); only an answer replaces its open proposals. Each edit the LLM proposes names its entries, its kind
   (`change`, or `same`: the page says so already), an `old` text found exactly once on the
   page, in its body (an `old` in the front matter is invalid), the `new` text that replaces
   it, and a reason (asked for as one sentence of at most 200 characters; Spine keeps at most
   300, cut at a sentence end with "…"). Something new comes as a change too: `old` is the line(s) it belongs next
   to, `new` those lines plus the new ones. The LLM is told to write in the page's language,
   style and format (values such as versions and ports verbatim) and to extend the page's
   existing table, list or section rather than start a new one. A `same` entry is settled;
   every change becomes an open proposal. Each number in the value of a fact must stand in a
   line the edit changes or adds, not only in a line it keeps as it is (a fact "30010" is no
   reason to keep the 30010 row of another service and add one with 30012). An invalid answer
   gets one repair round.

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
again for it on every sync; only another value from a newer chat brings it back. A request
that fails (the server, the network) or an answer cut off settles nothing: its entries are
routed again by the next sync.

## The inbox

The inbox and the proposals live in the SSOT (tables `fact_inbox` and `fact_proposals`, and
`fact_pages`, the pages of each facts wiki at its last run), so the backup holds them. There is one entry per sink, normalized topic and key, and normalized scope
(case and spacing do not count).

- An entry is **settled** once you confirm or reject its proposal, when the page says so
  already (`same`), when no page fits (`unrouted`), or when the LLM's edit for it stayed
  invalid (`failed`). A settled entry stays in the inbox as a tombstone, without a proposal:
  it is not routed again (an `unrouted` one until the facts wiki gets a new page), not counted,
  and neither `spine facts` nor the app shows it. It leaves the inbox once it is older than
  `max_chat_age_days` counted from its decision (the chat date it had then), however often
  chats repeat it since; the next chat that names it puts it in anew.
- A **newer chat with another value overwrites** the entry's value, chat and date, and opens a
  settled entry again. Its proposal is dropped; its entries are routed again in the same run.
- A chat not older with the **same value** (the same chat delivered again because it grew, was
  enriched again or replayed, or a later chat that repeats the fact) only gives the entry its
  chat and date, so an open entry ages from the newest chat. Its proposal stays, with its id; a
  settled entry stays settled and still ages from its decision. No LLM call is made, and a fact you rejected is not proposed
  again.
- An older chat (a new enrichment of an old chat) changes nothing.
- `spine delete` of a chat removes its entries, settled or not, with the proposals they are
  part of; the other facts of those proposals are routed again by the next sync. So does a
  restore that deletes again what was deleted since the backup.

## `max_chat_age_days`

How old a chat may be, in days from its `chat_date` to today, for its facts to count (default
30, at least 1). Facts of older chats never enter the inbox, and an entry leaves it once its
chat is that old. So neither the first sync nor a new enrichment of every chat floods you with
proposals of old news.

## Deciding

```bash
spine facts list --sink facts               # the open proposals
spine facts show 12 --sink facts            # one proposal: facts, reason, diff
spine facts confirm 12 14 --sink facts      # yes: write each edit into the facts wiki
spine facts reject 13 --sink facts          # no: drop the proposal and its facts
spine facts reject 16 --fact 41 --fact 42 --sink facts   # no to these facts only
spine facts release 15 --sink facts         # match again: put its facts back, write nothing
```

`list` prints one line per open proposal, by page and newest chat first: its id, the page, the
fact (`<topic> <key> = <value>`, `+N` for N more facts in the same edit) and the day of the
newest chat. `show` prints the proposal's facts, each with its id, its chat and day, the LLM's reason
and the edit as a diff with five lines of context, against the page as Spine's clone has it
now (nothing is pulled). When the edit's `old` text is no longer exactly once on the page, it
says `the place changed` instead.

```text
proposal 12: homelab/ports.md (change)
fact 41: homelab Grafana port = 3001, chat perplexity:3f2a… (2026-11-30)
reason: The chat names another port.
 | Port | Service |
 |------|---------|
-| 3000 | Grafana |
+| 3001 | Grafana |
```

**Confirm** (yes) needs `author` in spine.toml; without it `confirm` stops before it pulls
anything (rc 2). For each id, in turn:

1. Pull the facts wiki (fetch, fast-forward only), as a sync does. A commit in Spine's clone
   that origin does not have stops this id, and so does an uncommitted change of a file git
   tracks there: nothing is written, the push carries your confirmed edit alone, and nothing of
   yours in the clone is committed, merged or thrown away.
2. If the edit's `old` text is no longer exactly once on the page (someone changed that
   place, or the page is gone), the proposal is dropped and nothing is written; its facts stay
   in the inbox and the next sync compares them with the page as it is now (often: the page
   says so already). The outcome is `changed`.
3. Replace `old` by `new`. The front matter stays as it is, `updated` too: `updated` is your
   review of the whole page. An edit that would change the front matter is refused. A page
   with Windows line ends (CRLF) keeps them: the edit's lines get them too.
4. Commit that page alone, with `author` and `author_email` as the commit's author. The
   message carries what a log would:

   ```text
   spine: facts: homelab/ports.md: homelab Grafana port = 3001

   Confirmed by Ann

   homelab Grafana port = 3001, chat perplexity:3f2a… (2026-11-30)
   ```

5. Push straight to the branch, never as a pull request. If the push is refused because
   someone else pushed first, Spine pulls once more and repeats from step 2. If it is refused
   again, or for another reason (no right to push, a hook), the local commit is dropped: the
   clone is reset to `origin/<branch>`, the proposal stays open, and the error names git's
   reason (rc 2).
6. The proposal is gone and its facts are settled. The outcome is `confirmed`.

**Reject** (no) drops the proposal; its facts are settled and not proposed again unless a newer
chat gives them another value. The facts wiki is not touched; it needs no `author`. If the fact
itself was wrong, correct the chat's summary.

**Release** (match again) drops the proposal and puts its facts back in the inbox, unassigned:
the next sync compares them with the page as it is then. It is for a proposal whose place
changed (`show` says `the place changed`) or whose page is gone or cannot be read. Nothing is
pulled and nothing is written into the facts wiki, so it needs no `author` and works on a page
that cannot be read. Spine writes only an edit you saw: release never applies the old edit,
even when the page has its place back.

Each id prints one line, `<id>: confirmed (<page>, pushed to <branch>)`, `<id>: changed (…)`,
`<id>: rejected`, `<id>: released`, or `<id>: <error>` for an unknown id or a failure; the
others still run, and the command ends with rc 2 if one failed. The run log keeps the decision
under `facts`: the action, the sink, the ids (and `facts`), the ids of each outcome and the
failed ones; a token that cannot be read fails each id with its line. `list` and `show` only
read and write no run.

**Reject some facts** (`reject ID --fact N [--fact M…]`, one proposal only): when an edit
carries several facts and some of them are wrong, those are rejected as above and the proposal
is dropped; its other facts go back to the inbox, and the next run writes a new edit for them,
which you see and decide again. Nothing of the old edit is kept, since it was written for all
of its facts. It prints `<id>: rejected (facts N, M; the other facts go back to be matched
again)`.

## The run log

After the counts line, `spine sync` prints the sink's line. The run log (see
[architecture.md](architecture.md#run-log)) keeps the same values under
`sinks.<name>.finish`, with `failed_pages` and `dropped_edits` as lists of `[page, reason]`:

```text
new_events=12 conversations=3 items=5 deferred=0 excluded=0 failed=0 unapproved=0
  FACTS FAILED homelab/ports.md: invalid edits for homelab/ports.md after 2 attempts: …
  finish: inbox=4 new=5 expired=0 reopened=0 routed=5 unrouted=1 pages=2 proposals=2 same=1 failed=1 calls=4 repairs=1 input_tokens=5120 output_tokens=830
```

- `inbox`: open entries in the inbox after the run (settled ones do not count). `new`: facts
  put in by this run (new, or overwritten with another value). `expired`: open entries that
  grew too old. `reopened`: unrouted entries opened again by a new page.
- `routed`, `unrouted`: entries routed to a page, and those that fit none.
- `pages`: pages asked for edits. `proposals`: proposals made. `same`: entries the facts wiki
  holds already. `failed`: entries settled as `failed`.
- `calls`, `repairs`, `input_tokens`, `output_tokens`: what the LLM calls of the run spent.
- `FACTS FAILED <page>: <reason>`, one line per page that failed; it makes the sync end with
  rc 2.
- `FACTS DROPPED <page>: <reason>`, one line per edit left out of an answer whose other edits
  were kept; no failure, the rc stays.

## The language model

The facts sink uses the language model of `[enrich]` in its strict mode: the sampling of
`[enrich.strict]` (unset: `temperature` 0.2 and nothing else) instead of the one of `[enrich]`,
which is made for summaries; its edits copy page text exactly. See
[Sampling](enrichment.md#sampling).

## Costs

A run makes at most one routing call per 60 inbox entries without a proposal, and one call per
page with new entries, each plus a repair round when an answer is invalid. A run with no new
facts and nothing left to route makes no call.
