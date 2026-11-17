# Deleting a chat

A rare special case, not an everyday tool: `spine delete` removes **whole** chats — every
branch of each — from the SSOT and from every configured `[[sink]]` that can delete. Find the
chats' `document_id`s with `spine docs` first:

```bash
python -m spine docs --match "export"          # document_id  source  last_ts  n_events  title
python -m spine delete perplexity:3f2a… perplexity:9c1d…        # preview (rc 2)
python -m spine delete perplexity:3f2a… perplexity:9c1d… --yes  # delete; one status per sink
```

The preview names each chat with its title, its events and branches (and `already deleted, will
retry sink deletions` for one on the delete list), then once the sinks: `<name>`,
`<name> (cannot delete)` or `<name> (cannot be reached: <reason>)` for a sink that cannot be
built (a token missing, no working copy). With `--sink` it also names the sinks that could
delete but are left out (`not touched: … — the chats stay on the delete list until deleted there
too`). Its last line is always `re-run with --yes to delete`.

`spine docs` lists every chat, newest activity first. Its title is the chat's own title, or else
the first 60 characters of its first message without the leading `<system-reminder>` blocks
Claude Code puts in front of it. `--match TEXT` searches the title and the `document_id` (any
case), `--source NAME` keeps one source. `spine delete` reads its sinks from the `[[sink]]`
tables in `spine.toml` only (it takes no sink flags). Without a `[[sink]]` it refuses to run,
so a forgotten `--config` cannot go unnoticed; an instance that really has no sinks passes
`--ssot-only` to delete from the SSOT alone (refused when a `[[sink]]` is defined).
`--sink NAME` (repeatable) limits it to those sinks, for example to delete from the others while
one cannot be reached, and afterwards names the other sinks that could delete but were not
touched (`not touched: … — re-run without --sink to delete there too`). It knows them by their
`provider` (those whose sink can delete); none of them is built for that.

With `--yes`, every chat id is checked first (an unknown one: rc 2, nothing touched), every
sink must be buildable (else rc 2, nothing touched; leave it out with `--sink`), and every wiki is
checked (its repo; with a forge, its token) and, with a forge, pulled once; a failure stops the
command there.
Deleting never reads the home wiki (see [Several wikis](wiki.md#several-wikis)), so
`spine delete --sink <another wiki>` works without it.

Then each chat is deleted in this order; one whose sink fails does not stop the others:

1. The chat goes on the **delete list**, together with the ids of all its branch documents.
   From then on ingest skips it, even when a later export brings it back grown, and sync never
   delivers it again.
2. Every sink with a `delete` hook removes those branch documents (status `deleted`). Hindsight
   deletes the documents and the chat's summary document (`<chat id>#summary`), whatever the
   sink's `content`, so nothing is left in a bank that switched between `chat` and `summary`
   (see [What a Hindsight sink gets](sinks.md#what-a-hindsight-sink-gets-content)); each wiki
   removes the chat's file and commits that, and with a forge publishes it (its pages are
   rebuilt by the next sync, see [The wiki](wiki.md#deleting-a-chat)). A sink without one, like
   the radar, is reported as `unsupported`; the preview lists it as `<name> (cannot delete)`.
3. Only once **every** configured sink that can delete has deleted it in this run: the chat's
   events are removed from the SSOT, then its enrichment and its approvals for every sink.

If a sink fails (`failed: <reason>`), or `--sink` left out a sink that can delete, the chat stays
on the delete list **with its events**: ingest, sync, the enrichment and the approvals skip it
all the same, so it goes nowhere again, but it keeps its title until it is gone everywhere. The
run ends with rc 2 and `re-run to finish: <ids>`; simply run that again (without `--sink`): the
stored branch ids are reused, documents a sink no longer has count as done, and then the SSOT is
cleaned. The run log records each chat as `{"document_id", "purged", "sinks", "pending"}`,
`pending` naming the sinks that failed or were not touched. If the wiki's commit fails after its file was
removed, a re-run reports the wiki as `deleted` (the file is gone), and the next sync commits the
removal.

What deletion does **not** reach (accepted limits):

- Hindsight's Knowledge Pages and Mental Models keep the information until they are next
  refreshed.
- git history and backups (older `spine export` dumps, copies of `spine.db`) keep what they
  already hold — the wiki's git history and its clones (a forge, the knowledge-proxy's mirror)
  too.
- The raw source exports (`knowledge/<source>/…`, `~/.claude/projects`) still contain the chat;
  only the delete list keeps it out of the SSOT. The raw-file archive keeps the chat too, if
  `[archive]` is on ([Keeping the raw files](sources.md#keeping-the-raw-files)): Spine never
  deletes anything there.
