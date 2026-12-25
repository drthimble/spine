# Deleting a chat

A rare special case, not an everyday tool: `spine delete` removes **whole** chats — every
branch of each — from the SSOT and from every configured sink that can delete. Find the
chats' `document_id`s with `spine docs` first:

```bash
spine docs --match "export"                          # document_id  source  last_ts  n_events  title
spine delete perplexity:3f2a… perplexity:9c1d…        # preview (rc 2)
spine delete perplexity:3f2a… perplexity:9c1d… --yes  # delete; one status per sink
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
case), `--source NAME` keeps one source. `spine delete` reads its sinks from the `[sinks.<name>]`
tables in `spine.toml` only. Without a sink it refuses to run,
so a forgotten `--config` cannot go unnoticed; an instance that really has no sinks passes
`--ssot-only` to delete from the SSOT alone (refused when a sink is defined).
`--sink NAME` (repeatable) limits it to those sinks, for example to delete from the others while
one cannot be reached, and afterwards names the other sinks that could delete but were not
touched (`not touched: … — re-run without --sink to delete there too`). It knows them by their
`provider` (those whose sink can delete); none of them is built for that.

With `--yes`, every sink must be buildable (else rc 2, nothing touched; leave it out with
`--sink`), every chat id is checked (an unknown one: rc 2, nothing touched), and every wiki with
a forge is pulled once; a failure stops the command there. Deleting never reads the home wiki, so
`spine delete --sink <another wiki>` works without it (see
[The home wiki](wiki-sharing.md#the-home-wiki)); what deleting does in a wiki is in
[Deleting a chat](wiki.md#deleting-a-chat).

Then each chat is deleted in this order; one whose sink fails does not stop the others:

1. The chat goes on the **delete list**, together with the ids of all its branch documents.
   From then on ingest skips it, even when a later export brings it back grown, and sync never
   delivers it again.
2. Every sink that can delete removes those branch documents (status `deleted`). Hindsight
   deletes the documents and the chat's summary document (`<chat id>#summary`), whatever the
   sink's `content` (see [What a Hindsight sink gets](sinks.md#what-a-hindsight-sink-gets-content));
   each wiki removes the chat's file and its facts from your `_facts/<author>.json` (where the
   wiki has it), commits that and, with a forge, publishes it; its pages are
   rebuilt by the next sync. A sink that cannot delete, like the radar, is reported as
   `unsupported`; the preview lists it as `<name> (cannot delete)`.
3. Only once **every** configured sink that can delete has deleted it in this run: the chat's
   events are removed from the SSOT, then its enrichment, its approvals for every sink and its
   entries in this instance's facts basket, with their proposals (see
   [facts.md](facts.md#the-basket)).

The state of a fetched chat (`fetched_chats`: claude.ai's id of the chat and a time, no title and no
text) stays, so that it is not fetched again.

The facts basket lives in the SSOT of the wiki maintainer's instance; a delete cleans only the
local SSOT. When you delete a chat on your own instance and someone else maintains the wiki, the
chat's facts leave your `_facts/<author>.json` (step 2), and the maintainer's basket
follows at the maintainer's next run: an open entry whose key no facts file has any more is
deleted, with its proposal (if another chat still has the key, the entry stays with that chat
as its evidence). Another instance of yours that has the same chat keeps sharing its facts
until you delete the chat there too.
Settled entries (a fact decided, already on the page, fitting no page, or failed) stay as they
are, with the deleted chat as their evidence (its id, title, chat file and your name), until
they age out `max_chat_age_days` after their decision (see
[facts.md](facts.md#max_chat_age_days)).

If a sink fails (`failed: <reason>`), or `--sink` left out a sink that can delete, the chat stays
on the delete list **with its events**: ingest, sync, the enrichment and the approvals skip it
all the same, so it goes nowhere again, but it keeps its title until it is gone everywhere. The
run ends with rc 2 and `re-run to finish: <ids>`; simply run that again (without `--sink`): the
stored branch ids are reused, documents a sink no longer has count as done, and then the SSOT is
cleaned. The run log records each chat as `{"document_id", "purged", "sinks", "pending"}`,
`pending` naming the sinks that failed or were not touched.

What deletion does **not** reach (accepted limits):

- Hindsight's Knowledge Pages and Mental Models keep the information until they are next
  refreshed.
- git history and backups (older `spine backup` zips, `spine.db.before-restore`, `spine export`
  dumps) keep what they already hold — the wiki's git history and its clones (a forge, the
  Thalamus' mirror) too. The home wiki's history can be purged with a backup, see
  [below](#purging-a-chat-from-the-home-wikis-history).
- The raw source exports (`knowledge/<source>/…`, `~/.claude/projects`) still contain the chat;
  only the delete list keeps it out of the SSOT. The raw-file archive keeps the chat too, if
  `[archive]` is on ([Keeping the raw files](sources.md#keeping-the-raw-files)): Spine never
  deletes anything there.

## Purging a chat from the home wiki's history

Deleting removes the chat's file from the home wiki with a commit, but its text stays in the
wiki's git history. When a chat has to be gone from there too, rebuild the home wiki from a
backup: a backup holds the home wiki's files without their history (`.git`), and a restore into
a missing working copy makes a new repo with a single commit.

1. Delete the chat: on the **Chats** page of the app, or with `spine delete <id> --yes`.
2. If your home wiki maintains topic pages, run once (**Update now**, or `spine sync`): the
   pages that had the chat as a source are rebuilt without it. Make sure the run printed no
   `PAGE FAILED` line: a failed page keeps its old text ([wiki](wiki-pages.md#when-a-page-is-written)); otherwise fix it and
   run again before step 3. Check your own pages and anything else you wrote yourself for the chat's
   text; the backup takes every file git sees.
3. Make a backup with the home wiki: **Download** on the **Backup** card with **Home wiki**
   ticked alone, or `spine backup purge.zip --only wiki`.
4. Delete the home wiki's folder: `wikis/home` in the instance folder the **Instance** card
   shows, or the `repo` of the home wiki in `spine.toml`.
5. Restore the home wiki from that backup: upload it on the **Backup** card (the configuration
   and the database are not needed for this: from a backup that holds them too, tick **Home
   wiki** alone and press **Update preview**), or
   `spine restore purge.zip --only wiki`, then the same with `--yes`. The preview says `working
   copy missing: a new repo is made`. The restore leaves out the chat file of every chat on the
   delete list, should the backup hold one.

Afterwards `git log` in the home wiki's folder shows a single commit, `Restore from backup <time
of the backup>`. If the app starts while the folder is missing, it makes an empty repo there;
the restore then commits onto that empty repo, with the same result.

This purges the home wiki alone. It does not reach:

- wikis with a forge (a home wiki with a forge too: it is never in a backup) and team wikis:
  their history lies on the forge and in its clones;
- Hindsight: see the limits above;
- the raw-file archive: with `[archive]` the chat's raw file is still there, and Spine never
  deletes anything from it; remove it by hand (an upload's archive file holds every chat of that
  upload);
- older backups and `spine.db.before-restore`: delete those that still hold the chat.
