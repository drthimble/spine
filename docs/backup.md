# Backup and restore

The card **Backup** on the settings' page [Data & instance](app-settings.md#data--instance)
of [the local app](app.md); in a terminal, `spine backup` and `spine restore`.

[Updating with one click](update.md) makes a backup of its own, for its way back only. It holds the
keys, lies on the same disk and goes with the next update that works, so it does not replace this one.

**Backup** saves up to three parts of the instance in one zip, and restores them:

- **Database (SSOT)**: `spine.db`, with the chats, approvals, enrichments, the state of the
  sinks and the run log.
- **Home wiki**: the files of the home wiki's working copy that git sees (tracked and new ones,
  not ignored ones), each as it is on disk, edits not committed yet included, but without its
  history (`.git`).
- **Configuration (spine.toml)**: `spine.toml` as it is on disk, each file it names as a
  setting of its own (`[enrich]` `tags`, `prompt`, `merge_prompt` and `thinking_off`; a wiki
  sink's `page_prompt` and `split_prompt`) that lies in the
  folder of `spine.toml` or below it, and the files of each own
  [language pack](wiki-pages.md#languages) in `languages/<id>/` that `spine.toml` chooses. An own pack
  nothing chooses stays out.

Never in a backup: the keys (`api_key_file`, `token_file`, the files in `secrets/`), the other
wikis (a team wiki, a wiki with a forge, and a home wiki with a forge too: its forge keeps it)
and the raw-file archive. A file inside any wiki's folder never belongs to the configuration,
even when `spine.toml` names it: it is that wiki's content and comes with that wiki (the home
wiki's with **Home wiki**, a forge wiki's when it is cloned).

- **Download**: tick the parts (at first all are ticked) and click **Download**. The app runs
  `spine backup <file> --only <the ticked parts>` and sends the zip as `spine-<date>.zip`.
  Without a tick the button is locked. **Home wiki** is greyed, with the reason, when there is
  none to save: no home wiki, one whose forge keeps it, or one without its working copy. Keep
  the file safe: with the database or the home wiki it holds every chat word for word. A backup
  with **Configuration** alone holds no chats and can be passed on as a template (see
  [A template for someone else](#a-template-for-someone-else)). The download does not show what
  `spine backup` leaves out with a line of its own: a file `spine.toml` names that is not saved
  because it lies outside the folder of `spine.toml` or inside a wiki's folder, or a home wiki
  left out because git sees no file in it. `spine backup <file> --config <instance
  folder>/spine.toml` in a terminal prints those lines (`config: not saved (outside the folder):
  …`, `config: not saved (in wiki <name>): …`).
- **Restore**: choose a backup zip and **Upload** (up to 512 MB; restore a larger one with
  `spine restore <file>` in a terminal). While `spine.toml` cannot be parsed (no valid TOML),
  the upload is locked, as every form is; repair it from a backup in a terminal with `spine
  restore <zip> --only config --config <instance folder>/spine.toml`, then the same with
  `--yes`. A page shows a tick per part the backup holds, all ticked, and under them the preview
  of `spine restore` for those parts. **Update preview** shows the preview anew for the parts
  ticked (no tick: `No part chosen.`). The preview has a block per part:
  - **config**: the files replaced and created; then what this computer still lacks for the
    restored configuration: each key whose file or environment variable is missing
    (`missing key: … — create it before the next run`) and each source whose path is missing
    (`missing source: …`); and the `author` it enters.
  - **db**: what the backup and the current database hold, the chats deleted since the backup
    (they are deleted again, so a restore never brings one back), and warnings, such as chats
    read in since the backup or a backup of another instance.
  - **wiki**: how many files are new, changed and removed in the home wiki; that uncommitted
    changes are committed first (`State before restore`); that its working copy is missing and a
    new repo is made; how many chat files of deleted chats are left out.

  A part the core refuses (a `spine.toml` in the backup that is no valid configuration here,
  say) shows the reason instead of a preview and no **Restore now**: untick it and press **Update
  preview**. A restore trusts the backup it is given, so restore only backups you made or got
  from someone you trust: it refuses a zip that is no backup or holds an entry outside its part
  (an absolute path, a `..`, a `.git`), and writes every file of the configuration part below
  the folder of `spine.toml`, never through a link.
  **Restore now** restores exactly the parts the preview shows, not a tick changed since, in the
  order configuration, database, home wiki. What it replaces is kept: each replaced
  configuration file as `<name>.before-restore` beside it, the database as
  `spine.db.before-restore` (a later restore replaces these copies, so they hold only the state
  before the latest restore), and the home wiki's former state in its git history: the restore
  commits all of it as `Restore from backup <time of the backup>` (no commit when nothing
  changed).
  **Cancel** on the preview discards the upload.
- The configuration is written file by file, `spine.toml` last: an error on the way leaves the
  files written so far and names them (`written already: …`), each replaced one with its
  `.before-restore` copy, and `spine.toml` as it was.
- A part that fails after others were restored leaves those restored: the output ends with
  `restore stopped after <parts>: <reason>`. Restore the rest by uploading the backup again and
  ticking only those parts (or `spine restore <file> --only <parts>`).
- A running restore has no **Cancel**: it takes seconds. Quitting during a restore waits until
  it is done, then the app quits.

After a restore, what was read in since the backup is missing until the next run reads it in
again from its source files (an upload folder is empty once read, unless **Archive raw data** keeps
a copy), and the approvals since the backup are asked again. The sinks get the difference once
more with the next run. The chat files of chats read in since the backup are missing from the
home wiki until the next run writes them, and the other wikis copy from the restored home wiki
on their next run. A restored configuration may add or drop sinks: the next run treats that as
a change made by hand. The settings show the restored configuration at once.

Download, upload with the preview of a restore, the preview of a deletion and saving a summary
are short actions: the page waits for each. One is refused while a run goes on or another is in
progress, and no run starts meanwhile; the page says so.

## A new computer

Install the app on the new computer and start it. Upload a backup with all three parts and
restore them all. Then create the keys the preview named as missing (`missing key: …`), in their
cards or as the files `spine.toml` names, and check the sources the preview named
(`missing source: …`): a Claude Code folder under another user name, say. A `db` or a wiki
`repo` that `spine.toml` gives as an absolute path is where the restore puts the database and the
home wiki, so it has to fit the new computer.

## A template for someone else

Download a backup with **Configuration** alone (CLI: `spine backup <file> --only config`). It
holds `spine.toml`, the files it names (prompts, tag lists) and the own language packs it
chooses (their templates), but no chats, no
wiki and no keys. They upload it and restores it; the preview shows the `author` it
enters and the keys and sources their computer lacks. Their database and home wiki stay as they
are; their own `spine.toml` is kept as `spine.toml.before-restore`. Then they enter their own
author (**Author** on the **Sinks** page), their sources and their keys.

## Purging a chat from the home wiki's history

Deleting a chat leaves its text in the home wiki's git history. A backup holds the home wiki
without its history, so deleting the home wiki's folder and restoring it from a backup made
after the deletion leaves a new repo with a single commit; see
[Purging a chat from the home wiki's history](deleting.md#purging-a-chat-from-the-home-wikis-history).
