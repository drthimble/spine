# Deleting a chat

A rare special case, not an everyday tool: `spine delete` removes one **whole** chat — every
branch of it — from the SSOT and from every configured `[[sink]]` that can delete. Find the
chat's `document_id` with `spine docs` first:

```bash
python -m spine docs --match "export"          # document_id  source  last_ts  n_events  title
python -m spine delete perplexity:3f2a…        # preview: title, events, branches, sinks (rc 2)
python -m spine delete perplexity:3f2a… --yes  # delete; prints one status per sink
```

`spine docs` lists every chat, newest activity first. Its title is the chat's own title, or else
the first 60 characters of its first message without the leading `<system-reminder>` blocks
Claude Code puts in front of it. `--match TEXT` searches the title and the `document_id` (any
case), `--source NAME` keeps one source. `spine delete` reads its sinks from the `[[sink]]`
tables in `spine.toml` only (it takes no sink flags and refuses to run without a `[[sink]]`);
`--sink NAME` limits it to one of them, and afterwards names the other sinks that could delete
but were not touched (`not touched: … — re-run without --sink to delete there too`). It knows
them by their `provider` (those whose sink can delete); none of them is built for that.

Before anything is deleted, every wiki is checked (its repo; with a forge, its token; the preview
does this too) and, with `--yes` and a forge, pulled; a failure stops the command there.
Deleting never reads the home wiki (see [Several wikis](wiki.md#several-wikis)), so
`spine delete --sink <another wiki>` works without it.

With `--yes`, in this order:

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
3. The chat's events are removed from the SSOT, then its enrichment and its approvals for every
   sink.

If a sink fails (`failed: <reason>`, rc 2), simply run the same command again: the chat is
already on the delete list, so the stored branch ids are reused even though the events are gone,
and documents a sink no longer has count as done. If the wiki's commit fails after its file was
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
