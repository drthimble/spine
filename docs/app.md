# The local app

`spine-app` is a small web app on your own machine. It serves one instance on `127.0.0.1`, opens
it in your browser and speaks English or German ([Language](#language)). Its pages:

- **Overview**: the instance at a glance, and **Update now**, which brings it up to date.
- **Approvals**: which chats go to a sink that takes only the chats you approve.
- **Chats**: every chat, to find, read, correct its summary, decide and delete.
- **Settings**: the sources, the language model, the sinks, backup and restore.

The app writes `spine.toml`, `areas.txt`, uploaded files and the files of keys and tokens itself.
Everything that changes the SSOT or a sink it does by running the CLI (`spine …`) as a child
process, and the page names the same command for a terminal. The app lives next to the core in
the same repository (`spine_app/` beside `spine/`); its packages (Flask, waitress, tomlkit) are
the optional extra `app`. For what the core does, see [the README](../README.md) and
[architecture.md](architecture.md); every key of `spine.toml` is in
[`spine.toml.example`](../spine.toml.example).

## Installing

### From the zip

Colleagues install the app from `spine-app-<version>.zip`. It holds one folder with the wheel,
`install.sh` (macOS), `install.cmd` with `install.ps1` (Windows) and a short `README.txt`.
Extract the whole zip first.

Install git once (the wikis are git repositories); the scripts check for it but do not install
it:

```bash
xcode-select --install                      # macOS
winget install Git.Git                      # Windows
```

Then, in the extracted folder:

- **macOS:** in the Terminal, `sh install.sh`.
- **Windows:** double-click `install.cmd`. If SmartScreen says it protected your PC, click
  *More info*, then *Run anyway*; if a company policy refuses scripts, ask your IT.

The script checks for git, fetches [uv](https://docs.astral.sh/uv/) when it is missing, quits a
running Spine (`spine-app --quit`), installs the wheel into an environment of its own with a
Python 3.11 or later that uv fetches and manages itself (it never uses a Python the machine has
installed), makes the
shortcut **Spine** (macOS: `~/Applications/Spine.app`; Windows: the Start menu; on Linux
`install.sh` makes none) and starts the app. From then on, start Spine with that shortcut. The
commands `spine` and `spine-app` land in uv's folder for tools; when that folder is not on your
`PATH`, the script says how to add it.

- **Update:** extract the new zip and run its script the same way. It quits the app (a run that
  is going on ends with it), installs the new wheel over the old one and starts the app again.
  The instance folder is not touched. If it keeps failing, `uv tool uninstall spine` and run the
  script again; its message says the same.
- **Uninstall:** `sh install.sh --uninstall` (macOS) or `install.cmd -Uninstall` in a Command
  Prompt (Windows), in the extracted folder. It removes the environment and the shortcut. uv,
  its Python and the instance folder with your data stay; delete the folder yourself when you no
  longer need it.
- **Network:** the scripts need astral.sh (for uv), GitHub (uv's Python, on the first install)
  and PyPI (the packages); uv uses the proxy in `HTTPS_PROXY`. An offline zip does not exist yet.

On Windows `spine-app` is a GUI program: it opens no console window and prints nothing in a
terminal; what a start reports is in [the log](#the-log).

### Building the zip

```bash
python3 tools/build_app_zip.py              # dist/spine-app-<version>.zip
python3 tools/build_app_zip.py --out-dir DIR
```

The script needs uv on `PATH`. It builds the wheel, puts it into the zip with the scripts of
`tools/installer/` and `README.txt`, sets the line endings of the scripts itself, and prints the
zip's path; without uv, or when the build fails, it stops with rc 2. The version is `version` in
`pyproject.toml`: raise it before every zip you hand out, so that a zip and the installed Spine
name one build.

### For development

```bash
uv run --extra app spine-app                # from the repository root
pip install '.[app]'                        # or install the core and the app
```

`python -m spine_app` is the same as `spine-app`. Without the extra the app stops with
`spine-app needs the app extra: pip install 'spine[app]'` (rc 2).

## Starting

```bash
spine-app                                   # the instance in your user folder
spine-app --config ~/knowledge/spine.toml   # the instance of an existing spine.toml
spine-app --no-browser                      # serve, but do not open the browser
spine-app --quit                            # stop the running app of the instance
```

An **instance** is one folder: its `spine.toml`, the database it names, and what the app keeps
next to them: `secrets/` (the keys and tokens; on macOS and Linux readable by you only),
`logs/`, `wikis/` (the working copies of the wikis), `app.lock` (one app per instance; never
delete it) and, while the app runs, `app.json`. Every relative path in `spine.toml` counts from
that folder.

- **Without `--config`** the app uses a folder of your user, created on the first start with a
  minimal `spine.toml` and no source yet, so it opens on the settings' page **Sources**:
  - macOS: `~/Library/Application Support/spine/`
  - Windows: `%LOCALAPPDATA%\spine\`
  - elsewhere: `$XDG_DATA_HOME/spine/`, or `~/.local/share/spine/`
- **With `--config PATH`** the folder of that `spine.toml` is the instance, so the app shows the
  data the CLI works on with the same `--config`. A path that is no file stops the app (rc 2).

The app reads its own settings from the `[app]` table of `spine.toml`: `port` (default 47117)
and `enrich_batch`, the chats one click on **Update now** enriches (default 25); see
`spine.toml.example`. If another program holds the port, the app takes a free one and says so.
Once it serves, it prints `spine-app: http://127.0.0.1:<port>` and opens the browser.

A `spine.toml` the app cannot use (unreadable, no valid TOML, an unusable `[app]`) does not stop
the start: the app starts with the default `[app]` settings and the pages show what is wrong, so
you can repair the file while the app runs.

Once `spine.toml` has `[enrich]`, the app sets up your own wiki, the home of the summaries,
whenever it starts (and when the language model is saved): see [the wiki](wiki.md). If that
fails, the app starts all the same, and the reason is in `logs/app.log`.

## Language

The app speaks English and German. The foot of the sidebar, under **Quit**, has the switcher,
**English** and **Deutsch**; a click switches the page you are on. The choice is kept in this
browser, per instance, not in `spine.toml`, so it works while `spine.toml` is broken. Without a
choice the app takes the language your browser asks for, if it is English or German, else
English. Dates follow the language too.

The app's own messages follow the page's language, including its refusals of a `spine.toml`
change (such as an unusable `[app]` table). The messages of the core that the app shows as its
own (a refusal at a form, an error in `spine.toml`, a hint under a run's output) come as
[message codes](architecture.md#message-codes) and are shown in the page's language as well; a
message the app has no text for is shown in the core's English. English in either language:

- the CLI's own output, in a terminal and in a run's output on the page (the app translates the
  section names, counters and hints it makes of it), and the previews of a deletion and of a
  restore, which show the core's output as it is;
- a reason inside a message (a system error, a TOML error): the sentence around it is translated;
- the console script for claude.ai and this documentation.

A run keeps the title it was started with, in the language of that moment. The language of a
wiki's pages is a setting of that wiki, not of the app ([Sinks](#sinks)).

The main labels:

| English | German |
|---|---|
| Overview · Approvals · Chats · Settings · Quit | Übersicht · Freigaben · Chats · Einstellungen · Beenden |
| Settings' pages: Sources · Processing · Sinks · Data & instance | Eingang · Verarbeitung · Ziele · Daten & Instanz |
| Cards: Sources, Archive raw data · Areas, Language model · Author, Wiki, Hindsight · Backup, Instance | Quellen, Rohdaten archivieren · Bereiche, Sprachmodell · Autor, Wiki, Hindsight · Sicherung, Instanz |
| Update now · Cancel · Output · Copy | Jetzt aktualisieren · Abbrechen · Ausgabe · Kopieren |
| Check · Create working copy · Save · Edit · Remove | Prüfen · Arbeitskopie anlegen · Speichern · Ändern · Entfernen |
| Add source · Add files · Upload manifest · Script to copy | Quelle hinzufügen · Datei hinzufügen · Manifest hochladen · Skript zum Kopieren |
| Add wiki · Add bank · Approval: automatic (all chats) / by me (approved chats only) | Wiki hinzufügen · Bank hinzufügen · Freigabe: automatisch (alle Chats) / durch mich (nur freigegebene) |
| View · Approve · Reject · Approve selected · Reject selected | Ansehen · Freigeben · Ablehnen · Ausgewählte freigeben · Ausgewählte ablehnen |
| Delete selected … · Delete … · Delete permanently | Ausgewählte löschen … · Löschen … · Endgültig löschen |
| Download · Upload · Restore · Restore now | Herunterladen · Hochladen · Wiederherstellen · Endgültig wiederherstellen |
| A chat's state: new · changed · approved · rejected | neu · geändert · freigegeben · abgelehnt |

## The overview

The overview shows the instance at a glance:

- **Chats**: how many, how many had activity this week (today and the six days before), and,
  while a sink takes approvals, how many wait for one. The numbers link to **Chats** and
  **Approvals**.
- **Topics with a page**: in the first wiki that maintains pages (your own wiki keeps none).
- **Last run**: the command, when it started and how it ended ("no errors", "with issues", or
  "running or cancelled" for a run that has not finished: it may run in a terminal, or it was
  cancelled or killed; "running" when it is the app's own run). A run that enriched says how
  many chats it enriched and how many it left for later. Each sink gets a line: the chats it
  sent, those waiting for a precondition such as their enrichment (no error: a later run sends
  them), its errors, and for a wiki where it published ("pushed to <branch>", or a link to the
  pull request it opened; GitLab calls it a merge request) and the pages that failed. A sink
  with nothing to do says "nothing new". Backups, previews of a deletion and successful
  approval decisions do not count as the last run.
- **Sources** and **Sinks** of `spine.toml`. Each wiki and Hindsight bank links to its row in
  the settings and shows chips for what it does: how a wiki publishes ("directly to <branch>"
  or "pull request"), what a bank gets ("whole chats" or "summaries"), "approved only · N open"
  for a sink that takes only approved chats, "Areas: …" for an area filter, "all chats" for a
  sink that takes everything, and "with author". A radar sink, which has no form, shows its
  name alone.

The overview also says when a wiki has no working copy yet (create it in the settings, see
[Sinks](#sinks)) and when your own wiki is missing.

The overview only reads: it never creates or changes the database. Until the instance is set
up (while the core rejects `spine.toml`, or it has no source yet), the overview sends you to the
settings, which say what is missing.

## Update now

The button at the top of the overview reads the sources, enriches the chats and passes them on
to the sinks, by running the CLI in the folder of `spine.toml`:

- with a language model (`[enrich]`) and a sink: one `spine run --enrich --limit N`, N being
  **Chats per update** (`[app] enrich_batch`, default 25). The enrichment takes the newest
  chats first and passes them on to the sinks; the chats past N wait for the next click. One
  click never enriches more: each enriched chat can bring approvals to decide, and clicking
  again paces them. A chat whose enrichment failed is tried again by the next click and counts
  toward N there too;
- with a sink but no language model: one `spine run`;
- without a sink: one `spine ingest` (the chats are read in, not enriched or sent).

Beside the button the page names the same command for a terminal, with **Copy**: run it in the
folder of `spine.toml`, where `spine` finds that file.

While a run goes on, every page shows it under its head: the output live (the last 200 lines),
folded under **Output**, a bar with the step it is in ("Reading sources", "Summaries",
"Sending", "Archiving raw data", "Sending to <name>") and how far it got. Once an update with a
language model ended, it shows "x of y enriched" (with "k failed") and how many chats still wait
for the next click. Close the tab and the run goes on; the app shows it again
when you come back. Once it ends, the page loads anew and shows the result; the output stays
open after an error or a cancel. Under the output the page explains the messages it knows,
such as a wiki without a working copy, or a language model that cut its answers off (press
**Check** at the language model, see [Processing](#processing)).

**Cancel** ends the running command now. What it wrote until then stays.

One run at a time: while one runs (an update, a **Check**, **Create working copy**, approving,
rejecting, deleting, restoring), the other buttons that start one are locked. A run that cannot
start says why on the page. Runs in a terminal at the same time are not prevented. The full
output of each run is in `logs/run-<date>-<time>-<n>.log` (the newest 50 are kept).

## Approvals

**Approvals** is in the sidebar while `spine.toml` has a sink with `approval = "manual"`: a wiki
or bank with **Approval: by me (approved chats only)**, or a radar sink written so by hand. Its
number is the chats waiting for a decision. How manual approval works in the core is in
[sinks.md](sinks.md) and [wiki.md](wiki.md).

The page has a card per such sink with "N open" and its open chats, newest activity first: the
title (the chat's own and, below it, the title of its enrichment when that differs), the
source, the date of the newest turn, and "new" (never decided) or "changed" (decided on an older
state of the chat). Only chats the sink would get once approved are listed: one still waiting
for its enrichment or for your own wiki, or one its area filter leaves out, is not. The filter
keeps the chats whose title or id contains its text; **also show decided chats** adds the
approved and rejected ones. A card lists at most 200 chats. A sink that cannot be built (an
unreadable key file, a wiki without its working copy, …) shows the core's message instead.

- **View** (or the title) opens the chat's page with what this sink would get
  ([A chat's page](#a-chats-page)).
- **Approve selected** and **Reject selected** run `spine approve` or `spine reject` for the
  ticked chats as a run, at most 200 at a time.

Approving only decides: the next **Update now** sends the chat. Rejecting removes the chat from
this sink only: from a bank its documents, from a wiki its chat file in a commit that is
published at once; a radar sink cannot delete, so a copy it got stays. To take an approval back,
reject the chat. An approval covers the chat as it is now: when it grows it comes up again
("changed"). A summary you correct in your own wiki reaches every sink that has the chat with
the next run, without a new approval.

The decisions are kept in the SSOT under the sink's name. A sink removed and added again under
the same name gets them back; to start afresh, give it another name. That is also why a sink
with **Approval: by me** cannot be renamed in its form.

## Chats

**Chats** lists every chat of the SSOT, whatever the sinks: also one still waiting for its
enrichment, and on an instance without a language model or without sinks. Newest activity
first, each row has a checkbox, the title (as on the approvals page), the source, the date of
the newest turn, whether your own wiki has its summary ("yes" or "not yet") and **View**. The
list shows at most 200 chats. The filter keeps the chats whose title, id or summary contains its
text, in any case ("ÄRZTIN" finds "Ärztin"): that is how a sensitive chat is found.

### A chat's page

**View** opens the chat's page: its title, source, date and id, whether your own wiki has its
summary, and **Delete …**. Below:

- **Approvals** (while a sink has **Approval: by me**): the chat's state for each such sink
  ("new", "changed", "approved", "rejected", or "not up for approval"), with **Approve** and
  **Reject**, and **Preview**, which shows exactly what that sink would get, with **Copy**.
  **View** on the approvals page opens the chat with that preview.
- **Summary**: the summary from your own wiki in a field. Correct it and **Save** (it runs
  `spine wiki edit`). The summary belongs to the chat, not to a sink: every sink of summaries
  gets the corrected text, those that have the chat already with the next run, without a new
  approval. If the chat changed since the page was loaded and its summary was written anew, the
  save is refused and your text stays in the field; reload the page. There is no field while
  your own wiki has no summary of the chat as it is now.
- **Conversation**, folded: the chat's main branch as text, to find what the summary leaves
  out.

While a run goes on, the page's buttons are locked, and a note says which ones wait for it.

### Deleting chats

**Delete selected …** on the list and **Delete …** on a chat's page first show a preview: what
`spine delete` would delete, and every sink with what it does: "deletes the chat", "cannot
delete; a copy already sent stays" (a radar sink), or "unreachable" with the reason (a token or
key that cannot be read, a wiki without its working copy). Then what stays wherever the chat
went: its text in the git history of every wiki, a radar's copy, older backups and exports, the
source files and the raw-data archive (the chat is never read in again, though).

**Delete permanently** runs the deletion. When a sink cannot be reached, the button is **Delete
from the reachable sinks**; the deletion then stays incomplete: the chat is on the delete list
(no run reads, enriches or sends it again), and the list marks it **Deletion incomplete: still
in <sinks>** until a later deletion reaches the rest. With no reachable sink there is no button.
An instance without sinks deletes from the SSOT alone. At most 200 chats at a time. What
deleting does in the core is in [deleting.md](deleting.md).

## The settings

**Settings** sets the instance up, on four pages in the order of setting up:

| Page | Address | Cards |
|---|---|---|
| **Sources** | `/settings/sources` | **Sources**, **Archive raw data** |
| **Processing** | `/settings/processing` | **Areas**, **Language model** |
| **Sinks** | `/settings/sinks` | **Author**, **Wiki**, **Hindsight** |
| **Data & instance** | `/settings/data` | **Backup**, **Instance** |

**Settings** in the sidebar opens the first page where something is still missing (marked
**incomplete** in the tab bar), else **Sources**. Each card but **Instance** folds to its title and one
line of state, and is open where the setup needs something, after its form was refused or saved, or
when a link leads to it. Each page starts with a short help, and the cards have their own.

A form changes its section of `spine.toml` only. The app reads the file afresh, applies the
change, has the core check the result, and only then puts it in place, keeping your comments and
everything it did not change. What the core refuses is not saved: its message stands at the
form, the field it is about marked, the file unchanged and your input kept. A saved form says
**Saved.** at its card.

While the core rejects `spine.toml`, every page shows its message with the file's path and every
card is open. A file that is no valid TOML locks the forms until you repair it by hand. A form
whose entry was changed by hand meanwhile is refused: reload the page.

**Keys and tokens** never go into `spine.toml`, a page or a log. A key typed into a form goes
into a file of its own under `secrets/` (on macOS and Linux readable by you only), which
`spine.toml` names
(`…_file = "secrets/<name>"`); it is written only after `spine.toml` took the change, so a
refused form changes no key, and you type it in again. An empty field keeps the key that is
set. To keep a key out of the browser, create the file yourself, the key on one line
(`secrets/llm-api-key` for the language model; the names of the sinks' files are under
[Sinks](#sinks)), and save with the field empty. A card shows a key only as "set" or "not set".

**Check** (at **Sources**, at **Language model**, at each wiki and bank) runs `spine check` for
that part as a run, and the page shows its result.

### Sources

**Sources** are the `[[knowledge]]` entries of `spine.toml`, each a row with its name, whether
its folder is there and how many files are waiting. **Add source** offers:

| Name | Format |
|---|---|
| claude.ai – official export | `claude-chat-export` |
| claude.ai – console (with attachments) | `claude-chat` |
| Claude Code | `claude-code` |
| **Older formats:** ChatGPT, Perplexity, Hermes | `chatgpt`, `perplexity`, `hermes` |

[sources.md](sources.md) says what each format reads.

- Every format but Claude Code reads its own folder of the instance, `knowledge/<format>`,
  and gets its files through **Add files** (several at once, up to 512 MB in all). Each name must
  match the format's pattern, which the page names; a name that is taken gets `-1`, `-2`, …. A
  run reads the files and deletes them, so the folder empties again.
- **claude.ai – official export** also has **Upload manifest**: see
  [Fetching the claude.ai export](#fetching-the-claudeai-export).
- **claude.ai – console** has **Script to copy**: the script for the browser console, with
  **Copy**. The steps are in [claude-chat-import.md](claude-chat-import.md).
- **Claude Code** is read where Claude Code keeps its transcripts (`~/.claude/projects`, on
  Windows `%USERPROFILE%\.claude\projects`, or the `projects` folder of `CLAUDE_CONFIG_DIR`
  when that is set in the environment the app was started in); nothing is copied. For
  transcripts elsewhere, open **Other folder…** and give the folder. Claude Code deletes
  transcripts after `cleanupPeriodDays` (30 by default), and Spine reads them only on **Update
  now**: update more often than that, or raise the value in Claude Code's `settings.json`.

Each format can be added once, Claude Code once per folder. **Remove** takes the entry out of
`spine.toml`; its files stay.

**Archive raw data**, the box **Archive every imported file**, switches the raw-file archive
([sources.md](sources.md#keeping-the-raw-files)). It is for further development, so that chats
can be imported again from the original once importing has been improved; normally it stays off.
Ticked, a run packs a copy of every upload into it before deleting it, and mirrors the Claude
Code folders; it writes `[archive]` with `path = "knowledge/archive"`. Unticked, `[archive]`
goes, but the archive on disk stays: it grows with every import and Spine never cleans it up, not
even when a chat is deleted. The card shows the archive's folder and size.

#### Fetching the claude.ai export

1. Request the export in your settings at claude.ai. Its e-mail brings a manifest file
   (`member-manifest-*.json`).
2. **Upload manifest** at the source. The page lists a link per chat file
   (`conversations-000.zip`, …); the rest of the export, and any link that is not claude.ai's,
   is left out.
3. Click the links one by one, signed in to claude.ai. They are valid for 24 hours and often
   only once: let each download finish; if one fails, request a new export.
4. **Add files** takes the downloaded zips.
5. **Update now** reads them in and deletes them.

This export holds no attachments; the console way has them.

### Processing

**Areas** writes the instance's `areas.txt`: one area per line as a short lowercase name
(`a-z`, `0-9`, `-`), optionally followed by `: ` and a hint; the format is that of
`areas.txt.example`, and the card shows an example. The field starts empty: keep the list your
team agreed on. The core checks the text before it is written; a refused list names the line.
Below the field the card shows, read-only, the areas each wiki brings along in its own
`_meta/areas.txt`, areas the lists describe differently, and warnings about a wiki's list that
cannot be used. The language model and the area filters of the sinks use all of them together;
the app never writes a wiki's list ([enrichment.md](enrichment.md), [wiki.md](wiki.md)).

**Language model** writes `[enrich]`: **Address** (`base_url`, an endpoint that speaks the
OpenAI API), **Model**, **Language** of the summaries (empty means German), **Key**, and
**Chats per update** (`[app] enrich_batch`, 1 to 10000). Save the areas first: without a valid
`areas.txt` the form is refused. Other keys of `[enrich]` you wrote by hand stay. When
`[enrich]` names another area file (by hand), the card says so, and the box **Use areas from
areas.txt** switches it to `areas.txt`. With address, model and language unchanged and no key
typed in, the form changes only **Chats per update**.

**Check** of the language model asks it a test question. A model that thinks first spends its
output limit on thinking, and long chats fail. **Check** finds the setting that turns the
thinking off (in `extra_body`), or, when no known way turns it off, raises `max_output_tokens`,
and writes that into `[enrich]`. The card's state says "thinking off" only in the first case,
while `extra_body` holds such a setting. Saving a new model or address takes the old model's setting out and starts
**Check** by itself. If the model must think, do not press **Check**. When nothing works, the
card's help (under **More**) and [enrichment.md](enrichment.md) say what is left to set by hand.

Saving the language model also sets up your own wiki ([Starting](#starting)); if that cannot be
done right now, the card says so. **Remove** takes `[enrich]` out of `spine.toml`; the key file
and `areas.txt` stay. Your own wiki stays in `spine.toml` too, and since a wiki needs the
enrichment, every run then reports it as an error and leaves it out, until you remove it under
**Wiki**, which offers that once there is no language model.

### Sinks

The page's help, under **What both forms share**, says what the wiki and bank forms have in
common:

- **Approval**: **automatic (all chats)** (`approval = "auto"`) or **by me (approved chats
  only)** (`approval = "manual"`: only the chats you approve on [Approvals](#approvals)).
- **Areas** (`tags`): a box per area; only chats in a ticked area go in, and with **also chats
  without an area** those without one too. No box ticked means every area. What a sink got
  already stays. An area that is in no list is refused. Without a valid area list the boxes are
  locked and a save keeps the filter as it is.
- **with author** (`with_author`): the sink sends the name of the card **Author** with every
  chat. It needs an author.
- A sink's **name** is its name in Spine (lowercase letters, digits and `-`, not starting with
  `-`, at most 40), not the repository's or the bank's. Keys and tokens go into `secrets/wiki-<name>-token` and
  `secrets/hindsight-<name>-key`.

**Author** sets the top-level `author` of `spine.toml`, the name every sink with **with author**
sends. **Remove** works once no sink has **with author** any more.

**Wiki** lists the wiki sinks, your own wiki first, each with **Check**, **Create working
copy** (while its working copy is missing), **Remove** and **Edit**. Your own wiki says **Home of
your summaries; stays on this computer**; it has no **Edit**, and **Remove** only while there is
no language model (with one, the app would set it up again). What your own wiki is, and how
several wikis share the chat files, is in [the wiki](wiki.md).

**Add wiki** sets up a further wiki on a forge, Forgejo or GitLab:

1. Create an empty repository on the forge (on GitLab a project), without a README.
2. Choose the **Forge**, enter the repository's address (`https://host/owner/repo` on Forgejo,
   `https://host/group/project` on GitLab, subgroups too; no `.git`, no user or password), a
   name, the branch (default `main`), the **Page language** (empty: that of the language model),
   the token, how it publishes, **Maintain pages**, approval, areas and author, and save. The
   card's help says which token each forge needs, and what GitLab needs for the first push.
3. **Create working copy** clones the repository into `wikis/<name>` of the instance (`spine
   wiki init`). Only then does **Update now** write into that wiki.

**Publish**: **directly to the branch** pushes every change to it (as a pull request when the
branch is protected); **as a pull request** (on GitLab **as a merge request**) proposes every
change from the branch `spine/<name>`, for you or your team to merge on the forge.
Unticking **Maintain pages** makes the wiki write only its chat files, no topic pages, as when
another instance maintains the pages of a team wiki. The shipped page template has German
headings: for pages in another language the row says that the wiki needs a `page_template` of
its own (by hand). The core checks the rules of several wikis on every save (each needs a
repository or branch of its own, and more; see [the wiki](wiki.md)), and its message stands at
the form.

At a sink's row the app notes areas worth a look: **The wiki has areas that your filter leaves
out: …** with **Add**, which adds them to that sink's filter, and **No longer in the list: …**
with **Remove**, which takes them out (**Remove (drops the filter)** when none would be left).
Your own wiki has neither: its filter exists only by hand.

A wiki without a forge (your own wiki, or one written by hand) shows **local**; it has no form
and is changed in `spine.toml` by hand.

**Hindsight** lists the Hindsight banks, each with **Check**, **Remove** and **Edit**. **Add
bank** takes a name, the **Address** (`base_url`), the **Bank**, the **Content** (**whole
chats** or **summaries**), the key if the Hindsight instance needs one, approval, areas and
author. Your own bank is best given whole chats; a team bank the summaries with **Approval: by
me**, so you approve exactly the text it gets ([sinks.md](sinks.md)). **Summaries** work once
the language model is set up, since they come from your own wiki.

**Remove** of a wiki or bank takes its `[[sink]]` out of `spine.toml`; its key or token file,
its working copy and its approvals stay. A radar sink has no form and does not show on this
page: it is written into `spine.toml` by hand.

### Data & instance

**Backup** backs up and restores the whole SSOT (`spine.db`): the chats, approvals, enrichments,
the state of the sinks and the run log. It does not hold `spine.toml`, the keys or the wikis.

- **Download** runs `spine backup` and sends the copy as `spine-<date>.db`. Keep it safe: it
  holds every chat word for word.
- **Restore**: choose a backup file and **Upload** (up to 512 MB; restore a larger one with
  `spine restore <file>` in a terminal). A page shows the preview of `spine restore`: what the
  backup and the current database hold, the chats deleted since the backup (they are deleted
  again, so a restore never brings one back), and warnings, such as chats read in since the
  backup or a backup of another instance. **Restore now** runs the restore; the current
  database is kept as `spine.db.before-restore`. A later restore replaces that file, so it
  holds only the database before the latest restore. **Cancel** on the preview discards the
  upload.
- **Cancel** of a running restore: on macOS and Linux it leaves the database as it was, unless
  the backup has already taken its place (the output then ends with `restored …`: the restore is
  done, and a second one would replace `spine.db.before-restore`, your only copy of the old
  database). On Windows it ends the restore at once, which may leave a temporary file beside the
  database or, between its two moves, the database only as `spine.db.before-restore`.

After a restore, what was read in since the backup is missing until the next run reads it in
again from its source files (an upload folder is empty once read, unless **Archive raw data** keeps
a copy), and the approvals since the backup are asked again. The sinks get the difference once
more with the next run.

Download, upload with the preview of a restore, the preview of a deletion and saving a summary
are short actions: the page waits for each. One is refused while a run goes on or another is in
progress, and no run starts meanwhile; the page says so.

**Instance** shows where the instance keeps its files: its folder (with `secrets/` and
`wikis/`), `spine.toml`, the database and the logs.

### What the forms leave to you

These are changed in `spine.toml` by hand (each is in `spine.toml.example`):

- a radar sink, a wiki without a forge, which wiki is your own (`home`);
- `[enrich]` keys beyond the form, such as `timeout`, `max_output_tokens`, `max_input_tokens`
  and `extra_body`;
- a wiki's `page_template` or `push_attempts`, a bank's `timeout` or `async_sources`.

Some changes the forms cannot make well:

- A sink with **Approval: by me** cannot be renamed (its approvals are kept under its name):
  add a new one and approve its chats again.
- Renaming a wiki that publishes as a pull request leaves the branch of its old name on the
  forge: merge or delete it there.
- A `spine.toml` that is a symbolic link becomes a regular file when a form saves it; the file
  the link pointed to stays unchanged.
- Removing the last source can take a comment just before the next table with it.

A value the forms cannot work with (`knowledge = "x"` instead of `[[knowledge]]`, say) is
refused at the form: repair it by hand.

## Quitting, and starting again

**Quit** in the sidebar or `spine-app --quit` quits the app. During a run **Quit** asks first:
**Cancel the run and quit**, or **Let it run**. Closing the tab quits nothing: the app runs on,
and starting `spine-app` (the shortcut) again opens it. Where it runs in a terminal, Ctrl-C
quits it as well (on Windows only `python -m spine_app` runs in one).

On Windows `spine-app --quit`, or ending the app in the Task Manager, ends it at once; a command
it was running ends with it (when the app cannot arrange that, it logs a warning). To end a run
cleanly, use **Quit** → **Cancel the run and quit**.

A second start of the same instance starts no second server: it opens the browser on the
running app and ends (`spine-app is already running: …`). `spine-app --quit` ends with
`spine-app stopped` or `spine-app is not running` (rc 0), or rc 2 when the app did not stop
within 20 s. The installer uses it before an update or uninstall.

## Protection

Any web page in your browser can send requests to `127.0.0.1`, and on a machine with several
users anyone can reach it. So the app listens on `127.0.0.1` only, answers only requests for its
own address, accepts changes only from its own pages, and lets in only a browser that opened it
through the shortcut (`spine-app` opens it with the instance's secret, kept in
`secrets/app.secret`). A tab of an earlier start of the app says **Please open the app with its
shortcut**: start `spine-app` again. A refused request shows **The app does not accept this
request** and changes nothing. To renew the secret, quit the app and delete
`secrets/app.secret`; the next start makes a new one.

## The log

The app logs into `logs/app.log` of the instance (rotated at 1 MB, three old files kept): its
address, a port it had to change, its stop, why a start failed, a `spine.toml` it started
despite, and its errors. It never holds the secret, and requests are not logged. Each run's
output is in its own file under `logs/` ([Update now](#update-now)).

## What the app leaves to the CLI

The app covers the daily work: updating, approving, reading, correcting and deleting chats,
backup and restore, and the setup. The rest stays with the CLI, pointed at the same instance
with `--config` (see `spine <command> --help` and the [README](../README.md)):

- `spine ingest PATH --source FORMAT` (one file or folder), `spine enrich --all` (re-enrich every
  chat), `spine sync --replay` (rebuild the sinks from the start);
- `spine wiki regen` and `spine wiki relabel` for a wiki's topic pages ([wiki.md](wiki.md));
- `spine export` and `spine import`, for repair and moving (not a backup);
- `spine stats` and `spine docs`.
