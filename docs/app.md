# The local app

`spine-app` is a small web app on your own machine. It serves one instance on `127.0.0.1`, opens
it in your browser and speaks English or German ([Language](#language)). Its pages:

- **Overview**: the instance at a glance, and **Update now**, which brings it up to date.
- **Approvals**: which chats go to a sink that takes only the chats you approve.
- **Chats**: every chat, to find, read, correct its summary, decide and delete.
- **Settings**: the sources, the language model, the sinks, backup and restore.

The app writes `spine.toml`, `tags.txt`, uploaded files and the files of keys and tokens itself.
Everything that changes the SSOT or a sink it does by running the CLI (`spine …`) as a child
process, and the page names the same command for a terminal. The app lives next to the core in
the same repository (`spine_app/` beside `spine/`); its packages (Flask, waitress, tomlkit) are
the optional extra `app`. For what the core does, see [the README](../README.md) and
[architecture.md](architecture.md); every key of `spine.toml` is in
[`spine.toml.example`](../spine.toml.example).

## Installing

### From the zip

Colleagues install the app from `spine-app-<version>.zip`. It holds one folder with Spine's
wheel, the wheel of Thalamus (which gives Claude Desktop and Claude Code access to the wikis and
banks), `install.sh` (macOS), `install.cmd` with `install.ps1` (Windows) and a short
`README.txt`. Extract the whole zip first.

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
running Spine (`spine-app --quit`) and a running Thalamus (`thalamus app --quit`), installs each
wheel into an environment of its own with a Python 3.14 that uv fetches and manages itself (it
never uses a Python the machine has installed), makes the
shortcut **Spine** (macOS: `~/Applications/Spine.app`; Windows: the Start menu; on Linux
`install.sh` makes none) and starts the app. From then on, start Spine with that shortcut.
Thalamus gets no shortcut and does not start: it runs when it is switched on in Spine's
settings, or by hand with `thalamus app --include <spine.toml>` (the path of `spine.toml` is on
the card **Instance** of the settings' page [Data & instance](#data--instance)); after that (or
once the switch has been on), `thalamus app` is enough. A Thalamus that does not quit does not
stop the script; it says so and goes on. The commands `spine`, `spine-app` and `thalamus` land
in uv's folder for tools; when that folder is not on your `PATH`, the script says how to add it.

- **Update:** extract the new zip and run its script the same way. It quits the app (a run that
  is going on ends with it) and Thalamus, installs the new wheels over the old ones and starts
  the app again. The instance folders are not touched. If it keeps failing,
  `uv tool uninstall spine` (or `uv tool uninstall thalamus`, when the failing wheel is
  Thalamus's) and run the script again.
- **Uninstall:** `sh install.sh --uninstall` (macOS) or `install.cmd -Uninstall` in a Command
  Prompt (Windows), in the extracted folder. It quits Spine and Thalamus and removes both
  environments and the shortcut. uv, its Python and the instance folders with your data (Spine's
  and Thalamus's, next to each other: `spine` and `thalamus`) stay; delete them yourself when
  you no longer need them.
- **Network:** the scripts need astral.sh (for uv), GitHub (uv's Python, on the first install)
  and PyPI (the packages); uv uses the proxy in `HTTPS_PROXY`. An offline zip does not exist yet.

On Windows `spine-app` is a GUI program: it opens no console window and prints nothing in a
terminal; what a start reports is in [the log](#the-log). Installing, updating and removing
Thalamus on Windows is built but not tried yet, like Thalamus itself on Windows.

### Building the zip

```bash
python3 tools/build_app_zip.py --thalamus ../knowledge-proxy        # dist/spine-app-<version>.zip
python3 tools/build_app_zip.py --thalamus ../knowledge-proxy --out-dir DIR
```

`--thalamus` is required: a checkout of Thalamus (a folder whose `pyproject.toml` names the
project `thalamus`), checked out at the state that is to ship. There is no zip without Thalamus.

The script needs uv on `PATH`. It builds both wheels (`uv build`, in this repository and in
the Thalamus checkout), puts them into the zip with the scripts of `tools/installer/` and
`README.txt` (which names both versions), sets the line endings of the scripts itself, and
prints the zip's path; when `--thalamus` is no Thalamus checkout, without uv, or when a build
fails, it stops with rc 2. The version is `version` in `pyproject.toml`: raise it before every
zip you hand out, so that a zip and the installed Spine name one build.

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

The app reads its own settings from the `[app]` table of `spine.toml`: `port` (default 47117),
`enrich_batch`, the chats one click on **Update now** summarizes (default 25), and
`summary_versions`, the earlier versions of a summary a chat's page lists at most (1 to 100,
default 10; the home wiki's git history holds the older ones), and `thalamus`, whether the app
starts Thalamus with itself (default off; the switch on the settings' page
[Data & instance](#data--instance) sets it); see `spine.toml.example`. If
another program holds the port, the app takes a free one and says so.
Once it serves, it prints `spine-app: http://127.0.0.1:<port>` and opens the browser. With
`thalamus` on, it also starts Thalamus with its `spine.toml` included (one that runs already takes
the include over), without waiting for it; a Thalamus that does not start, or is not installed,
stops nothing and goes into `logs/app.log`.

A `spine.toml` the app cannot use (unreadable, no valid TOML, an unusable `[app]`) does not stop
the start: the app starts with the default `[app]` settings and the pages show what is wrong, so
you can repair the file while the app runs. Until `[app]` is repaired, its switch `thalamus` acts
as off: the app does not start Thalamus, and the overview's card **Agent access** and the
sidebar's **Thalamus ↗** are missing.

Once `spine.toml` has `[enrich]`, the app sets up the home wiki, the home of the summaries,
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
| Overview · Approvals · Chats · Settings · Thalamus ↗ · Quit | Übersicht · Freigaben · Chats · Einstellungen · Thalamus ↗ · Beenden |
| Settings' pages: Sources · Processing · Sinks · Data & instance | Eingang · Verarbeitung · Ziele · Daten & Instanz |
| Cards: Sources, Archive raw data · Tags, Language model · Author, Wiki, Hindsight · Backup, Thalamus, Instance | Quellen, Rohdaten archivieren · Tags, Sprachmodell · Autor, Wiki, Hindsight · Sicherung, Thalamus, Instanz |
| Update now · Cancel · Output · Copy | Jetzt aktualisieren · Abbrechen · Ausgabe · Kopieren |
| Check · Create working copy · Save · Edit · Remove | Prüfen · Arbeitskopie anlegen · Speichern · Ändern · Entfernen |
| Add source · Add files · Upload manifest · Script to copy | Quelle hinzufügen · Datei hinzufügen · Manifest hochladen · Skript zum Kopieren |
| Add wiki · Add bank · Approval: automatic (all chats) / by me (approved chats only) | Wiki hinzufügen · Bank hinzufügen · Freigabe: automatisch (alle Chats) / durch mich (nur freigegebene) |
| View · Approve · Reject · Approve selected · Reject selected | Ansehen · Freigeben · Ablehnen · Ausgewählte freigeben · Ausgewählte ablehnen |
| Delete selected … · Delete … · Delete permanently | Ausgewählte löschen … · Löschen … · Endgültig löschen |
| Download · Upload · Restore · Restore now | Herunterladen · Hochladen · Wiederherstellen · Endgültig wiederherstellen |
| Overview card Agent access: Open Thalamus ↗ · Start · Stop | Karte Agenten-Zugang: Thalamus öffnen ↗ · Starten · Stoppen |
| A chat's state: new · changed · approved · rejected | neu · geändert · freigegeben · abgelehnt |

## The overview

The overview shows the instance at a glance:

- **Chats in the database**: how many, and how many of them have new messages in the last 7 days
  (today and the six days before: chats with activity, not new chats). While a sink takes
  approvals and some are open, a line says how many ("3 approvals open"). The numbers link to
  **Chats** and **Approvals**.
- **Topic pages in the wiki "<name>"**: the topic pages of the first wiki that maintains pages
  (the home wiki keeps none). A "–" says why there is no number: "no wiki maintains topic pages",
  or "no topic page made yet".
- **Last run**: what happened ("Update", "Sources read in", "Sending", "Summarizing", "Wiki
  change", "Approval", …), when it started and how long it took, and its state, in the same
  words as the run panel: "finished, no errors", "finished, with warnings", "finished, with
  errors", "cancelled", "running" (the app's own run) or "not finished (running in a terminal,
  or cancelled)" for a run that never ended: it may run in a terminal, or it was cancelled or
  killed. Its warnings are a folded list ("2 warnings"), each with its text.

  A run that summarized says "5 chats summarized" and how many are left: "84 not summarized
  yet, the next 5 with the next click" (or "with the next click" when one click takes them
  all). Chats whose summary failed show as "1 chat not summarized (error)", with the chat and
  the reason under **Reasons**.

  Each sink gets a line, by its name ("Home wiki home", "team (Wiki)", "notes (Hindsight)"):
  "3 chats sent", the chats it held back and why ("2 chats held back, no summary yet" or "…, not
  in the home wiki yet"; a chat held back for both counts in both), "1 chat not sent, approval
  open", "1 chat not sent (error)" with the reasons under **Reasons**, and for a wiki where it
  published ("published to the branch main", or a link to the pull request it opened; GitLab
  calls it a merge request) and "2 topic pages not updated (error)". A sink with nothing to do
  says "nothing to send". Backups, previews of a deletion and successful approval decisions do
  not count as the last run.

  With a language model and a sink, **What does this mean?** at the end of the card unfolds a
  short help: what a click on **Update now** does (reads the sources in, summarizes up to N
  chats, sends the chats to the sinks); that "not summarized yet" also means a summary out of
  date because the chat has grown since or Spine now writes summaries differently, which the
  sinks that have the chat keep in its old version until it is summarized anew; and that "held
  back" is no error: a sink does not take a chat yet because the chat is missing its summary or
  its file in the home wiki, and once that is there the next run sends it.
- **Sources** and **Sinks** of `spine.toml`. A source shows how many files it has, or "file or
  folder missing – not read in". Each wiki and Hindsight bank links to its row in the settings
  and shows chips for what it does: "Home wiki", how a wiki publishes ("publishes directly to
  <branch>" or "publishes as a pull request"), what a bank gets ("gets whole chats" or "gets
  summaries"), "approved only · N approvals open" for a sink that takes only approved chats
  (just "approved only" while none are open), "Tags: …" (with "+ no tag" when it also takes
  chats without one) for a tag filter, "all chats" for a sink that takes everything, and
  "names the author". A radar sink, which has no form, shows its name alone.
- **Agent access**, only while **Start Thalamus with Spine** is on (`[app] thalamus`, see
  [Data & instance](#data--instance)): "Claude Desktop and Claude Code read your wikis and banks
  through Thalamus." Each load of the overview asks Thalamus once whether it runs (`thalamus app
  --url`, waiting at most 3 seconds). **Thalamus is running.** comes with **Open Thalamus ↗**,
  which opens Thalamus' page in a new tab, and **Stop** (`thalamus app --quit`). **Thalamus is
  not running or does not answer.** comes with **Start**, which starts it as the switch does and
  waits until it answers. The buttons do not change the switch: it decides whether Thalamus
  starts with Spine. A start or stop that fails shows Thalamus' output in the card ("no output,
  see logs/thalamus.log" when it printed nothing). Without Thalamus (a development install) the
  card says it is not installed. Quitting Spine never ends Thalamus. On Windows this is built
  but not yet tried out, as Thalamus itself.

The overview also says when a wiki has no working copy yet (create it in the settings, see
[Sinks](#sinks)) and when the home wiki is missing.

The overview only reads: it never creates or changes the database. Until the instance is set
up (while the core rejects `spine.toml`, or it has no source yet), the overview sends you to the
settings, which say what is missing.

## Update now

The button at the top of the overview reads the sources (an OpenWebUI source with a URL fetches
its chats first), summarizes the chats and passes them on to the sinks, by running the CLI in
the folder of `spine.toml`:

- with a language model (`[enrich]`) and a sink: one `spine run --enrich --limit N`, N being
  **Chats per update** (`[app] enrich_batch`, default 25). It summarizes the newest chats first
  and passes them on to the sinks; the chats past N stay not summarized yet and get their turn
  with the following clicks, up to N each. One click never summarizes more: each summarized chat
  can bring approvals to decide, and clicking again paces them. A chat whose summary failed is
  tried again by the next click and counts toward N there too;
- with a sink but no language model: one `spine run`;
- without a sink: one `spine ingest` (the chats are read in, not summarized or sent).

Beside the button the page names the same command for a terminal, with **Copy**: run it in the
folder of `spine.toml`, where `spine` finds that file.

While a run goes on, every page shows it under its head, titled with what it does ("Update"):
its state ("running · started …"), the output live (the last 200 lines), folded under
**Output**, and a bar with the section it is in and how far it got, counted with a noun:
"Reading sources", "Summarizing chats: 2 of 9 chats", "Sending to the sinks: 3 of 7 chats",
"Sending to <name>: 1 of 200 chats", "Archiving raw data: 3 of 10 files", "Rewriting chat
files: 2 of 5 chats" ([Redo every summary](#processing)). Once an update with
a language model ended, it shows "x of y chats summarized that needed a new summary" (with "k
chats not summarized (error)" and their reasons under **Reasons**) and, while some are left,
how many are not summarized yet and how many more the next click summarizes. Its state uses
the overview's words; the return code is only in the state's tooltip. Close the tab and the run
goes on; the app shows it again when you come back. Once it ends, the page loads anew and shows
the result; the output stays open after an error or a cancel. Under the output the page explains
the messages it knows, such as a wiki without a working copy, or a language model that cut its
answers off (press **Check** at the language model, see [Processing](#processing)).

**Cancel** ends the running command now. What it wrote until then stays. A restore has none (see
[Data & instance](#data--instance)).

One run at a time: while one runs (an update, a **Check**, **Create working copy**, approving,
rejecting, deleting, restoring), the other buttons that start one are locked. A run that cannot
start says why on the page. Runs in a terminal at the same time are not prevented. The full
output of each run is in `logs/run-<date>-<time>-<n>.log` (the newest 50 are kept).

## Approvals

**Approvals** is in the sidebar while `spine.toml` has a sink with `approval = "manual"`: a wiki
or bank with **Approval: by me (approved chats only)**, or a radar sink written so by hand. Its
number is how many approvals are open. How manual approval works in the core is in
[sinks.md](sinks.md) and [wiki.md](wiki.md).

The page has a card per such sink with "N approvals open" and its open chats, newest activity
first: the title (the chat's own and, below it, the title of its enrichment when that differs),
the source, the date of the newest turn, and "new" (never decided) or "changed" (decided on an
older state of the chat). Only chats the sink would get once approved are listed: one the sink
still holds back (no summary yet, or not in the home wiki yet), or one its tag filter leaves
out, is not. The filter keeps the chats whose title or id contains its text; **also show decided
chats** adds the approved and rejected ones. A card lists at most 200 chats. A sink that cannot
be built (an unreadable key file, a wiki without its working copy, …) shows the core's message
instead.

- **View** (or the title) opens the chat's page with what this sink would get
  ([A chat's page](#a-chats-page)).
- **Approve selected** and **Reject selected** run `spine approve` or `spine reject` for the
  ticked chats as a run, at most 200 at a time.

Approving only decides: the next **Update now** sends the chat. Rejecting removes the chat from
this sink only: from a bank its documents, from a wiki its chat file in a commit that is
published at once; a radar sink cannot delete, so a copy it got stays. To take an approval back,
reject the chat. An approval covers the chat as it is now: when it grows it comes up again
("changed"). A summary you correct in the home wiki reaches every sink that has the chat with
the next run, without a new approval.

The decisions are kept in the SSOT under the sink's name. A sink removed and added again under
the same name gets them back; to start afresh, give it another name. That is also why a sink
with **Approval: by me** cannot be renamed in its form.

## Chats

**Chats** lists every chat of the SSOT, whatever the sinks: also one not summarized
yet, and on an instance without a language model or without sinks. Newest activity
first, each row has a checkbox, the title (as on the approvals page), the source, the date of
the newest turn, whether the home wiki has its summary ("yes" or "not yet") and **View**. The
list shows at most 200 chats. The filter keeps the chats whose title, id or summary contains its
text, in any case ("ÄRZTIN" finds "Ärztin"): that is how a sensitive chat is found.

### A chat's page

**View** opens the chat's page: its title, source, date and id, whether the home wiki has its
summary, and **Delete …**. Below:

- **Approvals** (while a sink has **Approval: by me**): the chat's state for each such sink
  ("new", "changed", "approved", "rejected", or "not up for approval"), with **Approve** and
  **Reject**, and **Preview**, which shows exactly what that sink would get, with **Copy**
  (a manual wiki's preview shows `- [ ]` where the write ticks a hard fact kept from the chat
  file's previous version). **View** on the approvals page opens the chat with that preview.
- **Summary**: the summary from the home wiki in a field. Correct it and **Save** (it runs
  `spine wiki edit`). The summary belongs to the chat, not to a sink: every sink of summaries
  gets the corrected text, those that have the chat already with the next run, without a new
  approval. If the chat changed since the page was loaded and its summary was written anew, the
  save is refused and your text stays in the field; reload the page. There is no field while
  the home wiki has no summary of the chat as it is now.
- **Earlier versions (n)**, folded beside the field (below it on a narrow window): what the
  summary said before, newest first, from the home wiki's git history, which the page reads
  anew each time it is shown (nothing is stored). Each version folds on its own: its date and
  time, its kind ("corrected by hand", "kept before a run rewrote it", "restored from a
  backup", "written by a run") and its text, read-only, to compare or copy a paragraph from.
  Unfolding keeps what you typed. **Put into the field** replaces the field's text with that
  version; nothing is saved until **Save**, which makes it the current summary. The current
  summary is not listed, nor a version equal to it; at most `summary_versions` of `[app]` are
  (default 10), and the older ones stay in the git history. With a forge, edits in an editor
  that the pull before a run commits (`spine: changes from an unfinished run`) are listed as
  written by a run. If git cannot read the history, a note says why and the field stays.
- **Conversation**, folded: the chat's main branch as text, to find what the summary leaves
  out.

While a run goes on, the page's buttons but **Put into the field** are locked, and a note says
which ones wait for it.

### Deleting chats

**Delete selected …** on the list and **Delete …** on a chat's page first show a preview: what
`spine delete` would delete, and every sink with what it does: "deletes the chat", "cannot
delete; a copy already sent stays" (a radar sink), or "unreachable" with the reason (a token or
key that cannot be read, a wiki without its working copy). Then what stays wherever the chat
went: its text in the git history of every wiki, a radar's copy, older backups and exports, the
source files and the archive of **Archive raw data** (the chat is never read in again, though).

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
| **Processing** | `/settings/processing` | **Tags**, **Language model** |
| **Sinks** | `/settings/sinks` | **Author**, **Wiki**, **Hindsight** |
| **Data & instance** | `/settings/data` | **Backup**, **Thalamus**, **Instance** |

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
(`secrets/llm-api-key` for the language model, `secrets/source-<name>-api-key` for an
OpenWebUI source; the names of the sinks' files are under [Sinks](#sinks)), and save with the
field empty. A card shows a key only as "set" or "not set".

**Check** (at **Sources**, at **Language model**, at each wiki and bank) runs `spine check` for
that part as a run, and the page shows its result.

### Sources

**Sources** are the `[[sources]]` entries of `spine.toml`, each a row with its title, whether
its folder is there and how many files are waiting. The title is the format's name; a source
with a name of its own shows the name before it (`home · OpenWebUI`), here and on the overview.
**Add source** offers:

| Name | Format |
|---|---|
| claude.ai – official export | `claude-chat-export` |
| claude.ai – console (with attachments) | `claude-chat` |
| Claude Code | `claude-code` |
| Hermes | `hermes` |
| OpenWebUI | `openwebui` |
| **Older formats:** ChatGPT, Perplexity, Hermes – old format | `chatgpt`, `perplexity`, `hermes-legacy` |

[sources.md](sources.md) says what each format reads.

- **Name**: left empty, a source is named after its format, as an entry without `name` is
  ([sources.md](sources.md)). No two sources share a name, so a second source of a format,
  a second Claude Code folder too, needs a name of its own (`home`, `work`): a lowercase letter,
  then up to 39 lowercase letters, digits, `_` or `-`. The name `archive` is not taken: its
  folder `knowledge/archive` is that of **Archive raw data**.
- Every format but Claude Code reads its own folder of the instance, `knowledge/<name>` (for a
  source without a name of its own, `knowledge/<format>`), and gets its files through
  **Add files** (several at once, up to 512 MB in all). Each name must match the format's
  pattern, which the page names; a name that is taken gets `-1`, `-2`, …. A run reads the files
  and deletes them, so the folder empties again.
- **OpenWebUI** also takes **Instance URL** and **API key**, the fields that show while it is
  chosen. With both, every **Update now** fetches all chats of the key's owner, with their text
  attachments, before it reads the folder; without a URL it is a source of uploaded exports
  only, and **Add files** works either way (but never a file named `chat-export-api.json`: the
  fetch writes that name and replaces it). The key goes into `secrets/source-<name>-api-key`,
  which `spine.toml` names; with the key field left empty, a key file already there under that
  name counts as the key, and the confirmation names it. At the source, the row says where it fetches from (or that it takes
  uploads only) and whether its key is set, and a form changes both: an empty key field keeps the
  key that is set, a key typed in replaces one from an environment variable, and an empty URL
  makes it a source of uploads only again (its key file stays). What the instance must allow:
  [OpenWebUI](sources.md#openwebui-upload-or-fetch).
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

**Remove** takes the entry out of `spine.toml`; its files stay, and so does its key file.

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

**Tags** writes the instance's `tags.txt`: one tag per line as a short lowercase name
(`a-z`, `0-9`, `-`), optionally followed by `: ` and a hint; the format is that of
`tags.txt.example`, and the card shows an example. The field starts empty: keep the list your
team agreed on. The core checks the text before it is written; a refused list names the line.
Below the field the card shows, read-only, the tags each wiki brings along in its own
`_meta/tags.txt`, tags the lists describe differently, and warnings about a wiki's list that
cannot be used. The language model and the tag filters of the sinks use all of them together;
the app never writes a wiki's list ([enrichment.md](enrichment.md), [wiki.md](wiki.md)).

**Language model** writes `[enrich]`: **Address** (`base_url`, an endpoint that speaks the OpenAI
API), **Model**, **Key**, and **Chats per update** (`[app] enrich_batch`, 1 to 10000). The
language of the summaries is chosen at the home wiki ([Sinks](#sinks)), as the card's help says:
this form leaves `[enrich] language` as it is, and a new `[enrich]` gets none (the default `de`
applies); one written by hand that is no pack refuses this form too, until it is repaired at the
home wiki. Save the tags first: without a valid `tags.txt` the form is refused. Other keys of
`[enrich]` you wrote by hand stay. When `[enrich]` names another tag file (by hand), the card
says so, and the box **Use tags from tags.txt** switches it to `tags.txt`. With address and
model unchanged and no key typed in, the form changes only **Chats per update**.

**Check** of the language model asks it a test question. A model that thinks first spends its
output limit on thinking, and long chats fail. **Check** finds the setting that turns the
thinking off (in `extra_body`), or, when no known way turns it off, raises `max_output_tokens`,
and writes that into `[enrich]`. The card's state says "thinking off" only in the first case,
while `extra_body` holds such a setting. Saving a new model or address takes the old model's setting out and starts
**Check** by itself. If the model must think, do not press **Check**. When nothing works, the
card's help (under **More**) and [enrichment.md](enrichment.md) say what is left to set by hand.

Saving the language model also sets up the home wiki ([Starting](#starting)); if that cannot be
done right now, the card says so. **Remove** takes `[enrich]` out of `spine.toml`; the key file
and `tags.txt` stay. The home wiki stays in `spine.toml` too, and since a wiki needs the
enrichment, every run then reports it as an error and leaves it out, until you remove it under
**Wiki**, which offers that once there is no language model.

**Redo every summary**, a folded card below the others (with a language model only), is for the
rare case that every chat should be summarized anew: a clearly better model, a changed prompt or
template. Otherwise a chat file is only written anew when its chat grows. **Continue to
confirmation** opens a page that says what it costs and does, as the instance has it: the
number of chats (the deleted ones left out), one call of the language model per chat (a very
long chat one per part and one to merge them); the home wiki's chat files written anew from the
new summaries, where ticked facts and their notes stay while topic, key and value stay the same;
topic pages whose chats change rewritten by the language model (with a wiki that maintains
pages); a sync at the end (with another wiki or a bank with summaries, which take the new texts
over); and that the wording changes, while every previous version stays retrievable on the
chat's page under **Earlier versions**. Without chats the page has no button. You choose the
basis:

- **With the previous summary as a basis** (preselected): the model takes your corrections and
  wording as its basis and mostly keeps them, without a guarantee (the old text stays under
  **Earlier versions**); good after a change to the prompt or template;
- **Fresh from the chat** lets a new, better model write everything from the chat alone; your
  corrections are then only under **Earlier versions**.

**Redo every summary now** starts one run of up to three steps, shown in the run panel like any
other, each step whatever the one before returned:

1. `spine enrich --all` (with **Fresh from the chat** `--fresh`);
2. with a home wiki `spine wiki rewrite --since <the click's time>` ([wiki.md](wiki.md)): only
   chats summarized anew in step 1 get their file written anew, so a chat whose new summary
   failed keeps its file and a correction in it;
3. with a sink `spine sync`, so other wikis and banks with summaries take the new texts.

**Cancel** loses nothing: chat files already rewritten stay new, the others stay as they were,
and every old version stays retrievable under **Earlier versions**. A new click starts over: it
summarizes every chat again.

### Sinks

The page's help, under **What both forms share**, says what the wiki and bank forms have in
common:

- **Approval**: **automatic (all chats)** (`approval = "auto"`) or **by me (approved chats
  only)** (`approval = "manual"`: only the chats you approve on [Approvals](#approvals)).
- **Tags** (`tags`): a box per tag; only chats in a ticked tag go in, and with **also chats
  without a tag** those without one too. No box ticked means every tag. What a sink got
  already stays. A tag that is in no list is refused. Without a valid tag list the boxes are
  locked and a save keeps the filter as it is.
- **with author** (`with_author`): the sink sends the name of the card **Author** with every
  chat. It needs an author.
- A sink's **name** is its name in Spine (lowercase letters, digits and `_`, starting with a
  letter, at most 40; the rule the knowledge-proxy shares), not the repository's or the bank's.
  A name the rule refuses gets a valid one proposed (`Team Bank` → `team_bank`).
- **Sink and connection**: a form writes the sink as `[sinks.<name>]` and where it connects to
  as a connection of the same name, a wiki's remote in `[wikis.<name>]` (named by the sink's
  `wiki`), a bank's server in `[hindsight.<name>]` (named by its `hindsight`); the token or key
  belongs to the connection and goes into `secrets/wiki-<name>-token` or
  `secrets/hindsight-<name>-key`. A connection that is there already under that name (written
  by hand, perhaps for another program) is never taken over: the form refuses the name. A
  connection written by hand under another name, or shared by several sinks, is shown in each
  sink's form, and saving a sink writes into the connection its reference names.

**Author** sets the top-level `author` of `spine.toml`, the name every sink with **with author**
sends, and beside it `author_email` (optional). Every commit Spine makes in a wiki names both as
its git author, self-declared and not checked; with a forge token the team shares, the forge
shows the token's owner as the pusher. A field left empty removes its key; one of the two is
needed. **Remove** removes both, once no sink has **with author** any more.

**Wiki** lists the wiki sinks, the home wiki first, each with **Check**, **Create working
copy** (while its working copy is missing), **Remove** and **Edit**. The home wiki says **Home of
your summaries; stays on this computer**; it has no **Edit**, and **Remove** only while there is
no language model (with one, the app would set it up again). What the home wiki is, and how
several wikis share the chat files, is in [the wiki](wiki.md).

With a language model, the home wiki's row has **Language of the summaries and the home wiki**
(`[enrich] language`) with its own **Save**: a choice of the [language packs](wiki.md#languages) by
their names, the shipped ones (**Deutsch**, the default, and **English**) and your own in
`languages/` next to `spine.toml`. Below it the row says what a change does: it applies to the
summaries of new and growing chats, and existing summaries stay as they are. Only for a home wiki
with pages (`maintain_pages = true`, by hand; the app sets it up without) does it add that
`README.md`, `INDEX.md`, the year lists and the page headings follow with the next run, the text of
a page when the page is next rebuilt, all pages at once with `spine wiki regen --all`. The home wiki
has no `language` of its own, and its own form (with a connection, by hand) has no language field.
One written by hand counts only with pages: then it wins for its pages, the row says so (and leaves
out the sentence on the pages), and a save keeps it. A language written by hand that is no pack
shows as `<id> (unknown)`: the core refuses it until another is chosen. A pack that cannot be used
is not in the choice: the card names it with the reason, as it does a folder `languages/` that is a
file or cannot be read. Without a language model there are no summaries and no choice (the default
`de` applies), and the only wiki's form keeps its own language.

**Add wiki** sets up a further wiki on a forge, Forgejo or GitLab:

1. Create an empty repository on the forge (on GitLab a project), without a README.
2. Choose the **Forge**, enter the repository's address (`web_url`: `https://host/owner/repo`
   on Forgejo, `https://host/group/project` on GitLab, subgroups too; no `.git`, no user or
   password) and its **Clone URL** (`repo_url`, such as `https://host/owner/repo.git` or
   `git@host:owner/repo.git`; required, nothing derives it; no password, and no user in an
   `http(s)` URL), a name, the branch (default `main`), the **Language of the wiki**, the
   token, how it publishes, **Maintain pages**, approval, tags and author, and save. Forge,
   address, clone URL, branch and token go into the connection `[wikis.<name>]`, the rest into
   the sink `[sinks.<name>]`, which names the connection with `wiki = "<name>"`. The card's help
   says which token each forge needs, and what GitLab needs for the first push.
3. **Create working copy** clones the clone URL into `wikis/<name>` of the instance (`spine
   wiki init`); the working copy's `origin` must be exactly that URL. Only then does **Update
   now** write into that wiki.

**Publish**: **directly to the branch** pushes every change to it (as a pull request when the
branch is protected); **as a pull request** (on GitLab **as a merge request**) proposes every
change from the branch `spine/<name>`, for you or your team to merge on the forge.
Unticking **Maintain pages** makes the wiki write only its chat files, no topic pages, as when
another instance maintains the pages of a team wiki.

**Language of the wiki** (`language`) is a choice of the language packs, first **as the
summaries (…)**, which names the language of the summaries and leaves `language` out of the
sink. It is the language of the wiki's topic pages, `README.md`, `INDEX.md` and year lists;
the chat files stay in the language of their summary. Below the choice the form says what a
change does: `README.md`, `INDEX.md`, the year lists and the page headings are in the new
language with the next run, the text of a page when the page is next rebuilt, all pages at once
with `spine wiki regen --all` ([Languages](wiki.md#languages)). A wiki without **Maintain
pages** has no choice: its language does nothing, and a save keeps it as it stands. A language
that is no pack is refused, and a pack that cannot be used is named with the reason below the
card's forms.

The core checks the rules of several wikis on every save (each needs a repository or branch of
its own, and more; see [the wiki](wiki.md)), and its message stands at the form.

At a sink's row the app notes tags worth a look: **The wiki has tags that your filter leaves
out: …** with **Add**, which adds them to that sink's filter, and **No longer in the list: …**
with **Remove**, which takes them out (**Remove (drops the filter)** when none would be left).
The home wiki has neither: its filter exists only by hand.

A wiki without a connection (the home wiki, or one written by hand) shows **local**; it has no
form and is changed in `spine.toml` by hand.

**Hindsight** lists the Hindsight banks, each with **Check**, **Remove** and **Edit**. **Add bank**
takes a name, the **Server URL** (`url`), the **Bank**, the **Content** (**whole chats** or
**summaries**), the key if the Hindsight instance needs one, approval, tags and author. Server URL
and key go into the connection `[hindsight.<name>]`, the bank and the rest into the sink
`[sinks.<name>]`, which names the connection with `hindsight = "<name>"`. Several banks may share
one connection written by hand, each with a bank of its own. Your own bank is best given whole
chats; a team bank the summaries with **Approval: by me**, so you approve exactly the text it gets
([sinks.md](sinks.md)). **Summaries** work once the language model is set up, since they come from
the home wiki.

**Remove** of a wiki or bank takes its sink out of `spine.toml`, and its connection unless
another sink names it too; its key or token file, its working copy and its approvals stay. A
new name moves the sink, and its connection along when that has the sink's old name and no other
sink names it; the working copy and the token or key file it names stay (a token or key typed
in then goes into the file of the new name). A sink with **Approval: by me** cannot be renamed,
since its approvals are kept under its name. A radar sink has no form and does not show on this
page: it is written into `spine.toml` by hand.

### Data & instance

**Backup** saves up to three parts of the instance in one zip, and restores them:

- **Database (SSOT)**: `spine.db`, with the chats, approvals, enrichments, the state of the
  sinks and the run log.
- **Home wiki**: the files of the home wiki's working copy that git sees (tracked and new ones,
  not ignored ones), each as it is on disk, edits not committed yet included, but without its
  history (`.git`).
- **Configuration (spine.toml)**: `spine.toml` as it is on disk, each file it names as a
  setting of its own (`[enrich]` `tags`, `prompt`, `merge_prompt` and `thinking_off`; a wiki
  sink's `chat_template`, `page_template`, `page_prompt` and `split_prompt`) that lies in the
  folder of `spine.toml` or below it, and the files of each own
  [language pack](wiki.md#languages) in `languages/<id>/` that `spine.toml` chooses. An own pack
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
  [A template for a colleague](#a-template-for-a-colleague)). The download does not show what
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

**Thalamus** has the switch **Start Thalamus with Spine** (`[app] thalamus`, off by default).
Thalamus lets Claude Desktop and Claude Code read your wikis and banks. Ticked and saved, the
app writes `thalamus = true` into `[app]` and starts Thalamus at once
(`thalamus app --include <spine.toml> --no-browser`, its output appended to
`logs/thalamus.log`; one that runs already, started by hand perhaps, takes the include over and
no second one starts), and waits until it answers: **Saved. Thalamus is running.** From then on
every start of the app starts it too, and the card **Agent access** on
[the overview](#the-overview) opens, starts and stops it. While the switch is on, the sidebar
of every page has **Thalamus ↗** after **Settings**: it opens Thalamus' page in a new tab, or,
when Thalamus is not installed, does not run or does not answer within a few seconds, the card
**Agent access**, which says which (with **Start** when it is installed). Only the click asks
Thalamus (`thalamus app --url`); a page reads just the switch for it. Unticked and saved, the
key goes (and `[app]` with it when nothing else is left in it), and the app stops a running
Thalamus (`thalamus app --quit`): **Saved. Thalamus has stopped.**, or **Saved. Thalamus is not
running or does not answer.** when there was none to stop. A start or stop that fails keeps the
switch as saved and shows Thalamus' output at the card (a start: the last lines it wrote to
`logs/thalamus.log`; "no output, see logs/thalamus.log" when it printed nothing).
`logs/thalamus.log` collects Thalamus' console output of every start and is not rotated.
Quitting Spine never ends Thalamus: agents use it with the app closed as well. Without Thalamus
(a development install) the card says **Thalamus is not installed; reinstall Spine with the
installer from the zip.** and the box is greyed; one switched on before can still be switched
off. On Windows this is built but not yet tried out, as Thalamus itself.

**Instance** shows where the instance keeps its files: its folder (with `secrets/` and
`wikis/`), `spine.toml`, the database and the logs.

#### A new computer

Install the app on the new computer and start it. Upload a backup with all three parts and
restore them all. Then create the keys the preview named as missing (`missing key: …`), in their
cards or as the files `spine.toml` names, and check the sources the preview named
(`missing source: …`): a Claude Code folder under another user name, say. A `db` or a wiki
`repo` that `spine.toml` gives as an absolute path is where the restore puts the database and the
home wiki, so it has to fit the new computer.

#### A template for a colleague

Download a backup with **Configuration** alone (CLI: `spine backup <file> --only config`). It
holds `spine.toml` and the files it names (prompts, templates, tag lists), but no chats, no
wiki and no keys. Your colleague uploads it and restores it; the preview shows the `author` it
enters and the keys and sources their computer lacks. Their database and home wiki stay as they
are; their own `spine.toml` is kept as `spine.toml.before-restore`. Then they enter their own
author (**Author** on the **Sinks** page), their sources and their keys.

#### Purging a chat from the home wiki's history

Deleting a chat leaves its text in the home wiki's git history. A backup holds the home wiki
without its history, so deleting the home wiki's folder and restoring it from a backup made
after the deletion leaves a new repo with a single commit; see
[Purging a chat from the home wiki's history](deleting.md#purging-a-chat-from-the-home-wikis-history).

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

A value the forms cannot work with (`sources = "x"` instead of `[[sources]]`, say) is
refused at the form: repair it by hand.

## Quitting, and starting again

**Quit** in the sidebar or `spine-app --quit` quits the app. During a run **Quit** asks first:
**Cancel the run and quit**, or **Let it run**; during a restore, which cannot be cancelled,
**Quit once it is done**. Closing the tab quits nothing: the app runs on, and starting
`spine-app` (the shortcut) again opens it. Where it runs in a terminal, Ctrl-C quits it as well
(on Windows only `python -m spine_app` runs in one).

`spine-app --quit` asks the running app over HTTP to quit, as **Quit** → **Cancel the run and
quit** does, on every system. Ending the app in the Task Manager, or a crash, ends it at once; a
command it was running may then run on without it.

A second start of the same instance starts no second server: it opens the browser on the
running app and ends (`spine-app is already running: …`). `spine-app --quit` ends with
`spine-app stopped` or `spine-app is not running` (rc 0), or rc 2 when the app did not stop
within 20 s. During a restore the app quits only once the restore is done, so `--quit` may
report rc 2 although the app quits a little later. The installer uses it before an update or
uninstall.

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
despite, a Thalamus it could not start, and its errors. It never holds the secret, and requests
are not logged. Each run's output is in its own file under `logs/` ([Update now](#update-now)).

## What the app leaves to the CLI

The app covers the daily work: updating, approving, reading, correcting and deleting chats,
backup and restore, and the setup. The rest stays with the CLI, pointed at the same instance
with `--config` (see `spine <command> --help` and the [README](../README.md)):

- `spine ingest PATH --source FORMAT` (one file or folder), `spine enrich <id…>` or
  `--since`/`--limit` (re-enrich some chats; **Redo every summary** under
  [Processing](#processing) does all of them), `spine sync --replay` (rebuild the sinks from the
  start);
- `spine wiki regen` and `spine wiki relabel` for a wiki's topic pages, and `spine wiki rewrite`
  without `--since` ([wiki.md](wiki.md));
- `spine export` and `spine import`, for repair and moving (not a backup);
- `spine stats` and `spine docs`.
