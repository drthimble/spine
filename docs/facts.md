# The facts sink

Your chats mention hard facts: a port, a path, a host's address, how often a plant gets water.
The enrichment pulls them out of every chat (`hard_facts`). A sink with `provider = "facts"`
compares them with your **facts wiki**, the curated git wiki Thalamus reads as `facts_wiki`, and
proposes exact edits to its pages. You confirm or reject each proposal; Spine never changes the
facts wiki on its own.

This first slice collects the facts and makes the proposals. A sync writes nothing into the
facts wiki: it reads Spine's clone of it after a pull.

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
spine wiki init --sink facts         # clones web_url into repo, on branch
spine check --sink facts             # the clone, origin, the token, the right to push
```

`spine check` fails while the clone is missing (it asks the forge already, as for a wiki), when
`origin` is not the connection's `web_url` + `.git`, when the token cannot be read, and when the
token may not push to the branch: `main is protected: Spine writes confirmed facts directly,
without a pull request; …`.

## A sync

`spine sync` (and `spine run`) treats the facts sink like every other sink: it reads the chats
behind its cursor, waits for a current enrichment and keeps a retry list. Before the run it pulls
the facts wiki, as a wiki sink pulls its forge's branch. A missing clone or a failed pull skips
the sink (`sink 'facts': …`, rc 2); the other sinks still run.

1. Each chat's hard facts with `status = "confirmed"`, a scope and `origin` `observed` or `user`
   go into the **inbox**, unless the chat is older than `max_chat_age_days`.
2. Entries older than `max_chat_age_days` leave the inbox, with their proposal.
3. Every entry without a proposal is routed to a page of the facts wiki: one LLM call per 60
   entries gets the page index (path, title, `type`, `description` and headings of every page
   but `README.md`, `INDEX.md` and paths with a segment that starts with `_`). An entry that
   fits no page leaves the inbox (`unrouted`).
4. Each page that got new entries has its open proposals dropped and gets one LLM call with its
   current text and all its entries. Each edit the LLM proposes names its entries, its kind
   (`change`, `add`, or `same`: the page says so already), an `old` text found exactly once on
   the page, the `new` text and a reason. A `same` entry leaves the inbox; every other edit
   becomes an open proposal. An invalid answer gets one repair round.

A page whose answer stays invalid fails for this run: its entries stay in the inbox without a
proposal, and the next sync tries it again.

## The inbox

The inbox and the proposals live in the SSOT (tables `fact_inbox` and `fact_proposals`), so the
backup holds them. There is one entry per sink, normalized topic and key, and normalized scope
(case and spacing do not count).

- A **newer chat with another value overwrites** the entry's value, chat and date. Its
  proposal is dropped; its entries are routed again in the same run.
- A chat not older with the **same value** (the same chat delivered again because it grew, was
  enriched again or replayed, or a later chat that repeats the fact) only gives the entry its
  chat and date, so the entry ages from the newest chat. Its proposal stays, with its id, and
  no LLM call is made.
- An older chat (a new enrichment of an old chat) changes nothing.
- An entry leaves the inbox when you confirm or reject its proposal, when the page says so
  already, when no page fits, or when it grows older than `max_chat_age_days`. A later chat that
  names the same fact puts it back: a newer chat is new information.

## `max_chat_age_days`

How old a chat may be, in days from its `chat_date` to today, for its facts to count (default
30, at least 1). Facts of older chats never enter the inbox, and an entry leaves it once its
chat is that old. So neither the first sync nor a new enrichment of every chat floods you with
proposals of old news.

## The run log

After the counts line, `spine sync` prints the sink's line. The run log (see
[architecture.md](architecture.md#run-log)) keeps the same values under
`sinks.<name>.finish`, with `failed_pages` as a list of `[page, reason]`:

```text
new_events=12 conversations=3 items=5 deferred=0 excluded=0 failed=0 unapproved=0
  FACTS FAILED homelab/ports.md: invalid edits for homelab/ports.md after 2 attempts: …
  finish: inbox=4 new=5 expired=0 routed=5 unrouted=1 pages=2 proposals=2 same=1 calls=4 repairs=1 input_tokens=5120 output_tokens=830
```

- `inbox`: entries in the inbox after the run. `new`: facts put in by this run (new, or
  overwritten with another value). `expired`: entries that grew too old.
- `routed`, `unrouted`: entries routed to a page, and those that fit none.
- `pages`: pages asked for edits. `proposals`: proposals made. `same`: entries the facts wiki
  holds already.
- `calls`, `repairs`, `input_tokens`, `output_tokens`: what the LLM calls of the run spent.
- `FACTS FAILED <page>: <reason>`, one line per page that failed; it makes the sync end with
  rc 2.

## Costs

A run makes at most one routing call per 60 inbox entries without a proposal, and one call per
page with new entries, each plus a repair round when an answer is invalid. A run with no new
facts and nothing left to route makes no call.
