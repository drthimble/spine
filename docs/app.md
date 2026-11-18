# The local app

`spine-app` is a small web app on your own machine: it serves an overview of one instance on
`127.0.0.1` and opens it in your browser, its button **Update now** brings the
instance up to date, its page **Approvals** decides which chats go to a sink that takes only
approved ones, its page **Chats** finds, corrects and deletes single chats, and its
**Settings** set the instance up; it speaks English or German (see [Language](#language)). The
app never writes the data itself: what changes something runs the CLI (`spine …`) as a child
process, and the page names the same command for the terminal. The app lives in the same repository
and distribution as the core (`spine_app/` next to `spine/`); the core stays standard-library only,
and the app brings its packages, Flask, waitress and tomlkit (which edits `spine.toml` keeping its
comments), as the optional extra `app`.

## Installing

Colleagues install the app from a zip, `spine-app-<version>.zip`, with a script for macOS and
one for Windows: see [Installing from the zip](#installing-from-the-zip). For development, use
the repository:

```bash
pip install '.[app]'                        # the core and the app; the command spine-app
uv run --extra app spine-app                # or, without installing, from the repository root
```

`python -m spine_app` is the same as `spine-app` (as `python -m spine` is `spine`); the
examples below use `spine-app`. Without the extra, the app stops with `spine-app needs the app
extra: pip install 'spine[app]'` (rc 2).

## Installing from the zip

The zip holds one folder, `spine-app-<version>/`: the wheel `spine-<version>-py3-none-any.whl`,
`install.sh` (macOS), `install.ps1` with `install.cmd` (Windows) and a short guide,
`README.txt`. Extract the zip first: the scripts install the wheel next to them, and they stop
when they find no wheel or more than one.

Install git first, once (the wikis of the core are git repositories). The scripts check for it
but do not install it themselves, which needs administrator rights or a dialog:

```bash
xcode-select --install                      # macOS
winget install Git.Git                      # Windows
```

Then run the script of your system in the extracted folder:

- **macOS:** in the Terminal, `sh install.sh`. A double-click opens the script instead of
  running it.
- **Windows:** a double-click on `install.cmd`. It starts `install.ps1` with PowerShell and
  `-ExecutionPolicy Bypass` for that run only, and keeps its window open until you press a key.
  If SmartScreen says it protected your PC, click *More info*, then *Run anyway*. If a company
  policy refuses scripts even so, ask your IT. `install.cmd` stops with "extract the whole zip
  first" when `install.ps1` is not next to it (as when it is opened from inside the zip).

The script

1. checks for git; without it, it stops and names the line above that installs it;
2. looks for uv (on `PATH`, or where uv's official installer puts it) and, if there is none,
   fetches it with that installer from astral.sh;
3. quits a running Spine with `spine-app --quit` (see
   [Quitting, and starting again](#quitting-and-starting-again)); if it does not stop (rc 2), or
   `spine-app` itself does not run (any other rc: a broken installation, which the message says
   how to remove), the script stops and changes nothing. Then it installs the wheel into an
   environment of its own: `uv tool install --force --python '>=3.11' "<wheel>[app]"` with
   `UV_PYTHON_PREFERENCE=only-managed`, so uv always uses a Python of its own, fetched once from
   GitHub, whatever Python the machine has (Homebrew, the Microsoft Store or a fresh Mac's
   `/usr/bin/python3` 3.9 do not count);
4. makes the shortcut **Spine**: on macOS a small `~/Applications/Spine.app` (made on your
   machine, so it carries no quarantine flag), on Windows the Start menu entry `Spine.lnk` on
   `spine-app.exe`. On Linux, `install.sh` installs without a shortcut;
5. starts the app once; on macOS through the shortcut with `open`, as every later start, so
   the app does not hang on the Terminal window (where `open --env` is missing, before macOS
   13, it runs the shortcut's program directly).

Start Spine from then on with the shortcut: from `~/Applications`, Launchpad or Spotlight on
macOS, from the Start menu on Windows. The shortcut runs `spine-app` without `--config`, so it
opens the instance in your user folder (see [Starting](#starting)). The commands `spine` and
`spine-app` land in uv's folder for tools (`uv tool dir --bin`, usually `~/.local/bin`); when
that folder is not on your `PATH`, the script says so and names the `uv tool update-shell` that
puts it there for new terminals.

On Windows `spine-app` is a GUI program: it opens no console window, and started in a terminal
it prints nothing there, and the terminal does not wait for it. Most of what a start reports
(its port, a start that fails) is in its log instead (see [The log](#the-log)).

**Update:** extract the new zip and run its script the same way. It quits the running app,
installs the new wheel over the old one (`--force` also takes a rebuilt wheel of the same
version), makes the shortcut anew and starts the app. The instance folder stays untouched. A run
that is going on ends with the app; on Windows, where `--quit` terminates the app, its command
ends with it through a Job Object (see
[Quitting, and starting again](#quitting-and-starting-again)). Should the update on Windows still
stop because a file is in use, a command of a run has outlived the app: wait a few minutes (or
sign out of Windows and in again) and run the script again; to update during a run, quit Spine
first with **Quit** → **Cancel the run and quit**. If it keeps failing (a failed install can
leave the environment half removed), remove the installation with `uv tool uninstall spine` and
run the script again. The script's message says the same.

**Uninstall:** `sh install.sh --uninstall` on macOS, `install.cmd -Uninstall` in a Command Prompt
on Windows, in the extracted folder. It quits Spine (a run that is going on ends with it, as for
an update) and removes its environment and the shortcut; should that stop on a file in use, wait a
few minutes and run it again. uv and its Python stay, and so does the instance folder with your
data (`~/Library/Application Support/spine/`, `%LOCALAPPDATA%\spine\`): delete it yourself when
you no longer need it.

**Network:** the scripts need astral.sh (for uv, when it is missing), GitHub (where uv fetches
its own Python, on the first install) and PyPI (the packages: Flask, waitress and tomlkit). uv
uses the proxy named in `HTTPS_PROXY`. Where a company proxy blocks those hosts, the way out is
a zip that also carries uv and the wheels of the packages, installed with `uv tool install
--offline --find-links <folder>`; this zip does not do that yet.

## Building the zip

```bash
python3 tools/build_app_zip.py              # dist/spine-app-<version>.zip
python3 tools/build_app_zip.py --out-dir DIR
```

The script needs uv on `PATH`. It builds the wheel with `uv build` into a temporary folder (the
sdist first, then the wheel from the sdist, so only what the sdist holds gets into the wheel,
never a stale `build/lib`), puts the wheel, the scripts of `tools/installer/` and `README.txt`
(with the version filled in) into the zip, and prints the zip's path. It sets the line endings
itself, LF for `install.sh` and `README.txt`, CRLF for `install.ps1` and `install.cmd`, however
git checked them out. An existing zip of the same name is replaced. Without uv, or when the
build fails (uv's output above says why), it stops with rc 2. git ignores `dist/`.

The version is `version` in `pyproject.toml`. Raise it before every zip you hand out, so that a
zip, its folder and the installed Spine name one build.

## Starting

```bash
spine-app                                   # the instance in your user folder
spine-app --config ~/knowledge/spine.toml   # the instance of an existing spine.toml
spine-app --no-browser                      # serve, but do not open the browser
spine-app --quit                            # stop the running app of the instance
```

An **instance** is one folder: its `spine.toml`, the `spine.db` it names, and what the app keeps
next to them: `secrets/` (the app's secret, readable by you only), `logs/`, `app.lock` (the lock
of one app per instance; never delete it) and, while the app runs, `app.json` (its port and
process id). Every path in `spine.toml` counts from that folder, as the core reads it: a relative
one (`db`, a `[[knowledge]]` path, a secret file, a wiki's `repo`, …) lies below it, a `~` at the
start is your home folder, an absolute path stays as it is. Without `db` the database is
`knowledge/spine.db` below the folder; the app reads the one the core names.

- **Without `--config`** the app uses a folder of your user and creates it on the first start,
  with a minimal `spine.toml` (a comment that the app's settings edit the file and keep your
  comments, and `db = "spine.db"`) and no sources yet, so the app opens on the settings' page
  **Sources**:
  - macOS: `~/Library/Application Support/spine/`
  - Windows: `%LOCALAPPDATA%\spine\` (not the roaming `%APPDATA%`: on a network share SQLite's
    WAL mode fails)
  - elsewhere: `$XDG_DATA_HOME/spine/`, or `~/.local/share/spine/` without `XDG_DATA_HOME`
- **With `--config PATH`** the folder of that `spine.toml` is the instance, so the app shows
  the same data the CLI works on with the same `--config`. A path that is no file stops the app
  with `no spine.toml at <path>` (rc 2).

The app reads its settings from the `[app]` table of `spine.toml`:

```toml
[app]
port = 47117        # the default; an integer from 1024 to 65535
enrich_batch = 25   # the default; chats per batch of "Update now" (1 to 10000)
```

When the app changes `spine.toml` itself, it goes through the core's check: it reads the file
afresh (with `tomlkit`, part of the app extra), applies the change, writes the result as
`spine.toml.new` in the same folder (so relative paths resolve as they will), and puts it in
place only if `load_config` (and the app's check of `[app]`) accepts it; otherwise the file stays
byte for byte as it was, and the core's message is shown. What the change does not touch stays
as it was, comments and order included. Secrets never go into `spine.toml`: the app writes each
into a file of its own under `secrets/` (mode `0600` on macOS and Linux), which `spine.toml`
names by a relative path such as `token_file = "secrets/<name>"`; no page, log or message shows
them. Every file the app writes (`spine.toml`, `areas.txt`, a secret) is written whole into a
temporary file next to it, flushed to the disk and then put in place with one rename, so a
reader sees the old file or the new one, never a part; a new `areas.txt` gets the mode your
umask gives, a secret file always `0600`.

Before it answers, the app sets up the **home wiki**, your own wiki, the home of the summaries:
once `spine.toml` has `[enrich]` (summaries are made) and no wiki sink with `home = true`, it
appends

```toml
[[sink]]
name = "home"
provider = "wiki"
repo = "wikis/home"
home = true
maintain_pages = false
```

through the core's check, and while the home wiki (one without a forge) has no working copy it
runs `spine wiki init --sink <its name>`, which makes `wikis/home` a git repository. The home
wiki stays on this computer: no forge, no pages, only the chat files with their summaries, which
you can correct before they are shared. Every further wiki (with a forge) and every summary bank
copies from it. Nothing happens without `[enrich]`, or while the core rejects `spine.toml` (the
settings show why). What cannot be done (a sink already named `home`, a change the core refuses,
`spine wiki init` failing) goes into `logs/app.log` as a warning (an unforeseen error with its
traceback), and the app starts all the same; the next start tries again.

The app prefers the port of `[app]`. If another program holds it (it accepts connections there,
or the port cannot be bound), the app takes a free port and says so (`port 47117 is taken; using
53412`). Once it listens it prints `spine-app: http://127.0.0.1:<port>` and opens the browser. A
server that cannot start after all (another program took the port in that moment, or `app.json`
cannot be written) stops it with `cannot serve on 127.0.0.1:<port>: <why>` (rc 2).

## Language

The app speaks English and German. English is its base language, and this document names the
pages and buttons by their English labels (the table below gives the German ones). The foot of
the sidebar, under **Quit**, has the switcher: **English** and **Deutsch**, each language in its
own name, so it is found without knowing the other one. A click (a POST to `/language`, guarded
like every form, see [Protection](#protection)) sets the language and returns to the page it was
sent from, keeping of the address's query only what the page needs to be itself (a chat's page
its chat and sink), so a one-shot notice (`?saved=…`) is not shown again; a page that a form's
POST showed (a refusal, a preview) returns to the start (`/`).

- The choice lives in the browser, in a cookie `spine_lang_<instance id>` (kept a year,
  `HttpOnly`, `SameSite=Strict`), one per instance like the cookie of [Protection](#protection),
  and not in `spine.toml`: the switcher must work just when `spine.toml` is broken and the app
  refuses every change to it. An unknown value counts as none.
- Without that cookie the app takes the first of English and German the browser's
  `Accept-Language` asks for (by weight, then by order; `de-AT` asks for German, `q=0` for
  none), else English. The pages a browser gets without the instance's cookie of
  [Protection](#protection), the locked page and the refused request, choose their language the
  same way: the language cookie, else `Accept-Language`, else English.
- `<html lang>` follows the language, and so do dates, from the app's texts, never from the
  system's locale: "14 November 2026, 09:41" and "Saturday, November 14" in English,
  "14. November 2026, 09:41" and "Samstag, 14. November" in German.
- A run keeps the title it was started with, in the language of that moment.

The messages of the core that the app shows as its own (a refusal above a form, an error of
`spine.toml`, a hint under a run's output, a warning of the area lists) reach it as codes with
their parameters, not as English text, and show in the page's language (see
[Message codes](architecture.md#message-codes)). A message the app has no code for shows as the
core says it, in English. What stays English in either language:

- the CLI: the output of `spine` in a terminal never depends on a language;
- the run's raw output in the run panel (the core's protocol); the app translates the section
  names, the counters, the hints and the results it makes of it;
- a reason within a message (a system error, a TOML error, why an area list is refused): the
  sentence around it is translated, the reason is put in as it is;
- `claude_chat_export.js` (it runs in claude.ai's console, not in the app) and this
  documentation.

The language of a wiki's pages (`language`, the page template) is a setting of the wiki, not of
the app (see [Sinks](#sinks)).

The main labels in both languages:

| English | German |
|---|---|
| Overview · Approvals · Chats · Settings · Quit | Übersicht · Freigaben · Chats · Einstellungen · Beenden |
| Settings' pages: Sources · Processing · Sinks · Data & instance | Eingang · Verarbeitung · Ziele · Daten & Instanz |
| Cards: Sources, Raw data · Areas, Language model · Author, Wiki, Hindsight · Backup, Instance | Quellen, Rohdaten · Bereiche, Sprachmodell · Autor, Wiki, Hindsight · Sicherung, Instanz |
| Update now · Stop · Cancel · Output · Copy | Jetzt aktualisieren · Anhalten · Abbrechen · Ausgabe · Kopieren |
| Check · Create working copy · Save · Edit · Remove | Prüfen · Arbeitskopie anlegen · Speichern · Ändern · Entfernen |
| Add source · Add files · Upload manifest · Script to copy | Quelle hinzufügen · Datei hinzufügen · Manifest hochladen · Skript zum Kopieren |
| Add wiki · Add bank · Approval: automatic (all chats) / by me (approved chats only) | Wiki hinzufügen · Bank hinzufügen · Freigabe: automatisch (alle Chats) / durch mich (nur freigegebene) |
| View · Approve · Reject · Approve selected · Reject selected | Ansehen · Freigeben · Ablehnen · Ausgewählte freigeben · Ausgewählte ablehnen |
| Delete selected … · Delete … · Delete permanently | Ausgewählte löschen … · Löschen … · Endgültig löschen |
| Download · Upload · Restore · Restore now | Herunterladen · Hochladen · Wiederherstellen · Endgültig wiederherstellen |
| Chips: directly to <branch> · pull request · whole chats · summaries · approved only · N open · Areas: … · all chats · with author · incomplete | direkt nach <branch> · Pull-Request · ganze Chats · Zusammenfassungen · nur freigegebene · N offen · Bereiche: … · alle Chats · mit Autor · fehlt |
| A chat's state: new · changed · approved · rejected | neu · geändert · freigegeben · abgelehnt |

## The overview

One page for the instance: the number of chats (and how many had activity in the last seven
days), the topics with a page (in the first wiki of `spine.toml` that maintains pages; the home
wiki keeps none), the last run of the CLI and how it ended, the
sources (`[[knowledge]]`, marked when their path is missing) and the sinks (`[[sink]]`) of
`spine.toml` (**Sinks**, with what each does, below). Where the instance keeps its files
(`spine.toml`, the database, the logs) the settings' card **Instance** says
([Data & instance](#data--instance)). A broken `spine.toml` does not stop the start: one that
cannot be read, is no UTF-8 text or no valid TOML, or whose `[app]` table the app cannot use, is
reported on stderr and in `logs/app.log`, and the app starts with the default `[app]` settings,
so you can repair the file while the app runs. The overview is only for an instance that is set
up: while the core rejects `spine.toml` (or it cannot be read) or it has no `[[knowledge]]` source
yet, `/` sends you to the settings (their page **Sources**), which show the core's message with
the file, or that a source is to be added first. An `[app]` table the app cannot use shows its
message on the overview, with a link to **Chats per batch** under **Language model** (settings'
page **Processing**) or the advice to repair the file by hand.

The overview leads on to the other pages. The tile **Chats** links its number to the page
**Chats**, and while a sink has `approval = "manual"` (and the sidebar shows **Approvals**) it
shows "N waiting for approval", the open chats as the sidebar counts
them, 0 included, as a link to that page. Each
source's name links to its row in the card **Sources** (settings' page **Sources**), each wiki's
and Hindsight bank's name to its row on the settings' page **Sinks**; a radar sink, which the
settings have no form for, shows its name alone.

For the last run the overview takes what the run recorded in the run log, leaving out `spine
backup` and the previews of `spine delete` (the card **Backup** and the Chats page run them;
they change nothing the overview is about) and the successful decisions `spine approve` and
`spine reject` (the page **Approvals** shows their outcome; as the last run they would hide the
last update's). A decision that failed is the last run: a reject whose removal from the bank
failed leaves the chat there, and that must not pass unnoticed. A run that has not
finished says "running" while it is the app's own run (the app runs that command right now, and
the run started after the app's job did), and "running or cancelled" otherwise: it may run in a
terminal, or it was cancelled or killed. A run that enriched says how many chats it enriched and how
many stale ones it left for a later run ("3 enriched, 7 left"). Each sink of the run gets a
line with its counts above 0: the chats it sent ("sent", also those its correction pass sent
again), the deferred ones ("waiting", in grey: they wait for a precondition such as their
enrichment and go out with a later run, which is no error) and the failed ones ("errors", in
red). The chats an
`approval = "manual"` sink held back are not the run's to count: they stay open until you decide,
so the sink's chip under **Sinks** counts them as they are now. A wiki's line adds what its
finish recorded: "pushed to <branch>", or "pull request" ("merge request" on GitLab, by the forge
of the sink of that name in `spine.toml` now) as a link to the pull request it opened or
updated (with "(branch protected)" when the push to a protected branch was refused and the pull
request came instead; only an `http`/`https` address is linked, as it comes from the forge's
answer), and "N pages failed" in red, the failures with their reasons in the tooltip. A
failed publish shows "Publishing failed:" with the core's message in red (the next run
tries again). A sink that could not be set up, or whose finish failed, shows the core's message in
red; one with nothing to do says "nothing new". An older run that did not record these values
shows none of them; a recorded value of an unexpected type counts as absent.

**Sinks** lists each sink with its provider (Wiki, Hindsight, Radar) and target, and chips for
what it does: a wiki with a
forge "directly to <branch>" (`mode = "direct_write"`, the default; `branch` defaults to `main`)
or "pull request" (`mode = "pr_only"`; "merge request" on GitLab), a wiki without a forge
publishes nowhere and gets neither;
a Hindsight bank "whole chats" or "summaries" (`content`); "approved only · N open"
for `approval = "manual"` (N its chats open for approval now, a link to its card on
**Approvals**; when they
cannot be counted, the chip has no number and its tooltip says why); "Areas: a, b" for a `tags`
filter (with "+ no area" for `include_untagged`; no chip without a filter: it takes every
area); "all chats" for an `approval = "auto"` sink without a filter only (with one, its
"Areas" chip says what goes in); and "with author" (`with_author`). The counts are the same the
sidebar's **Approvals** shows, read once per page load.

The overview only reads. It opens `spine.db` read-only, and only when the file exists; it never
creates or changes it, and never waits for a CLI run that is writing it. While the instance has
no database yet the page says so. A database a first run left without chats (it failed before
it read anything in) counts as an empty one: no chats, and the run with its error.

When a wiki with a forge has no working copy yet, the overview names the first such wiki and
points to **Create working copy** at its row on the settings' page **Sinks** (`spine wiki init`);
**Update now**
stays usable, and its run says `wiki repo … does not exist (run spine wiki init)` as well. While
`spine.toml` has `[enrich]` but no wiki with `home = true`, or the home wiki (without a forge) has
no working copy, the overview says that the own wiki is missing: the app sets it up at its start,
and when that fails, the reason is in `logs/app.log`.

## The settings

**Settings** in the sidebar sets the instance up: the sections of `spine.toml`, each as a
card, on four pages in the order of setting up. A tab bar under the head links them (plain
links), and **Settings** stays marked in the sidebar on each:

| Page | Address | Cards |
|---|---|---|
| **Sources** | `/settings/eingang` | **Sources**, **Raw data** |
| **Processing** | `/settings/verarbeitung` | **Areas**, **Language model** (it needs the areas) |
| **Sinks** | `/settings/ziele` | **Author** (before the sinks that may name it), **Wiki**, **Hindsight** |
| **Data & instance** | `/settings/daten` | **Backup**, **Instance** |

The addresses keep their German names; only the pages' texts follow the language.

`/settings`, where the sidebar's item leads, goes to the first page with a card that needs
something (below), else to **Sources**, and takes the address's parameters along (`?open=`, an
`?error=` of the overview); in the tab bar such a page has the red chip **incomplete**. Each page
starts with one short help for its group: where the chats come from and what **Raw data** decides
(**Sources**), what the language model does and that the areas are saved first
(**Processing**), where the chats go (**Sinks**, with what both sink forms share, see
[Sinks](#sinks)), what the SSOT is (**Data & instance**). While `spine.toml` has no source yet,
every page says so on top (**Add a source first**), the others with a link to **Sources**.

The pages read the file as it is (raw TOML), so they also show a file the core rejects: the core's
message, with the file's path, stands on every page, every card is open (the message may be about
any of them), and the tab bar marks no page. A file that is no TOML (or no UTF-8 text, or cannot
be read) only shows its message and the path: the forms stay locked until it is repaired by hand.
An `[app]` table the app cannot use shows its message on every page as well: every form is refused
while it stands, except the form of **Language model** when its **Chats per batch** repairs it
(anything else in `[app]` is repaired in the file by hand).

A form changes its section only, the way the app always writes `spine.toml` (above): what the
core's `load_config` accepts is saved, anything else is refused with the core's message at the
form, the file left byte for byte as it was and your input still in the form. Each form posts to
the address of its page: a refusal shows that page again (status 422), opened at the form (its
card, or the row of the source or sink it belongs to), the message right above it and the field it
is about marked. A saving error (a full disk, no permission) shows at the form as well. A form that
saved goes back to its page at its card and says so there: **Saved.**, after an upload
(**Add files**) **Uploaded.**, after **Remove** **Removed.** (after a sink's
**Remove** of areas, below, **Areas removed.**), after a new language model (below)
**Saved. The language model is being checked now.** or, while a job runs or a short action holds
the app's runner (see [Backup](#backup)), **Saved. The check didn't start because a run or
another action is in progress; click “Check” later.** The address
names it (`?saved=<section>`, `?uploaded=…`, `?removed=…`, `?areas_removed=…`, `?checking=…` or
`?unchecked=…`, the section one of `sources`, `archive`, `areas`, `enrich`, `author`, `wiki`,
`hindsight`; anything else shows nothing), so a reload of that address shows it again.

Each card but **Instance** folds (an HTML `<details>`, no JavaScript): closed, a card shows its
title and one line of state, never an address or a secret: the sources of **Sources** by name,
**Raw data** `on` or `off`, the number of **Areas** (of the effective list; or `none`, `list
invalid`, `a wiki's list is invalid`), the model of **Language model** (or `not set up`)
with `· thinking off` while its `extra_body` holds one of the ways to turn thinking off (each of
the way's keys with exactly its value; the ways of the list `thinking_off` names, if any, and
nothing when that list cannot be read), the name of **Author** (or `no author`), the home wiki with
whether its working copy is there, how it publishes (`directly to <branch>` or `pull request`,
`merge request` on GitLab) and how many further wikis, the number of Hindsight banks, and for
**Backup** what it holds. A key or token that is "not set" is added to that line (`· key not
set`, for a wiki with a forge `· token not set`, with the names when the card has several).
Click the head (or focus it and press Enter or Space) to open or close a card.
**Check** of **Sources** and **Language model** shows in the card's head while it is open; each
wiki and bank has its own in its row. A card is open when:

- the setup still needs something there (and its page gets **incomplete** in the tab bar):
  **Sources** without a source, or with one whose path is missing or holds no file of its format;
  **Areas** without a valid `areas.txt` while `[enrich]` reads it, or with one the core's area
  loader refuses, or while the core builds no area list (below: the home wiki's `_meta/areas.txt`
  refused); **Language model** while `[app]` is unusable (its **Chats per batch** repairs that), or
  once valid areas are saved but `[enrich]` is not; **Wiki** while a wiki has no working copy
  (**Author** never: an author is optional). A missing key or token alone opens no card: the core
  takes each as optional (an endpoint without a key, Hindsight without authentication, a wiki
  pushing with your own git credentials). While the core rejects `spine.toml`, every card is open
  (above);
- its form was refused, or has just been saved (the addresses above);
- the address names it as `?open=<card>` (`sources`, `archive`, `areas`, `enrich`, `author`,
  `wiki`, `hindsight`, `backup`; several are fine). The browser never sends the `#anchor` of a
  link, so the app's links to a card say both, as `/settings/ziele?open=wiki#wiki`: the overview's
  names of sources (`/settings/eingang?open=sources#source-<n>`), wikis and banks
  (`/settings/ziele?open=wiki#sink-<name>`, `open=hindsight` for a bank), its notes on a missing
  working copy and a broken `[app]`, the note **Add a source first**, the approvals
  page's links to **Wiki** and **Hindsight**, the sink forms' links to **Areas** and **Author**,
  and the link **Settings** in the head of a restore's preview (to **Backup**).

### Sources

**Sources** are the `[[knowledge]]` entries: each row names its source by a readable name, says
whether its folder is there and how many files its format finds there. The page counts them on
every load, so it stops at 10000 files ("more than 10000 files"), and leaves out the count of a
recursive format (`claude-code`) once its search has passed 10000 folders (a mistyped path such
as `~`). **Add source** offers every format the core knows (a test keeps every format of
the core named), by name, in this order, the first one chosen:

| Name | format |
|---|---|
| claude.ai – official export | `claude-chat-export` |
| claude.ai – console (with attachments) | `claude-chat` |
| Claude Code | `claude-code` |
| **Older formats:** ChatGPT, Perplexity, Hermes | `chatgpt`, `perplexity`, `hermes` |

The older formats likely go away; the help says what each one takes (ChatGPT the
`conversations.json` from the zip of its export e-mail, Perplexity one `.md` file per chat, where
a chat without a timestamp gets the time it is read in, Hermes `session_export*.jsonl`).

- Every format but Claude Code reads its folder of the instance, `knowledge/<format>` (such as
  `knowledge/chatgpt`), created on saving, and gets its files by **Add files** only. The
  form takes no path for it. A run reads them and deletes them afterwards, so the folder empties
  again: the row of such a source shows no folder, only its name, the files waiting and its
  buttons. The official export's row has **Upload manifest** as well, which lists the download
  links of its zips: see [Fetching the Claude export](#fetching-the-claude-export).
- `claude-chat` (the console): its row has **Script to copy**, which opens the console
  script in a read-only field, with **Copy** to copy it (where the browser does not let the
  page copy, the text stays selected, to copy by hand). The script ships with the app, as
  `spine_app/web/static/claude_chat_export.js` in the package, its only copy; the steps in the
  browser are in [Claude chat import](claude-chat-import.md).
- `claude-code`: `~/.claude/projects` (on Windows `%USERPROFILE%\.claude\projects`), read where
  Claude Code keeps its transcripts, not copied; the row shows that path. Where
  `CLAUDE_CONFIG_DIR` is set and not empty, that folder is Claude Code's config folder in place
  of `~/.claude`, and the default is `<CLAUDE_CONFIG_DIR>/projects`; the app sees the variable of
  the environment it was started in, so it must be set there as well. Transcripts kept elsewhere:
  choose Claude Code, open **Other folder…** and give the folder (saved as given: a path
  starting with `~` stays so in `spine.toml`, and the core reads it in your home folder). The
  field shows only while Claude Code is chosen (or while it holds text), and it is empty, its
  placeholder the default. Claude Code deletes transcripts older than
  `cleanupPeriodDays` (default 30 days, set in `settings.json` of that folder), and Spine reads them
  only on **Update now** (there is no run in the background): updated less often than
  every `cleanupPeriodDays` days, it misses chats. The page says so; the app never changes that
  file, raise the value there yourself.

The form refuses a folder for any format but Claude Code ("Only Claude Code can use another
folder; …"), and a source that is there already, the same format with the same path, one
written by hand included ("ChatGPT has already been added."): each format of the instance's folders
once, Claude Code once per folder. An entry written by hand with a path of its own (for an older
format, say) keeps reading from there, and its row shows that path, as it is no folder of the
instance; as those formats delete what they have read, such a folder counts as an upload folder
too. A relative path counts from the folder of `spine.toml`, whatever folder the CLI runs in, and
a `~` is your home folder. **Remove**
takes the entry out of `spine.toml`; its files stay. A form whose entry has moved in the meantime
(the file was edited by hand) is refused: reload the page.

**Add files** (for a source whose path is a folder) uploads files into that folder, one or
several at once, where the next run reads them, as ones placed there by hand. The help of
`claude-chat` and `claude-chat-export` says where their files come from
([Claude chat import](claude-chat-import.md)). Each name must match the format's pattern
(`claude-export*.json` in `knowledge/claude-chat` for claude-chat, `conversations-*.zip` in
`knowledge/claude-chat-export` for claude-chat-export), else the page names the pattern and
saves none of the files. Every format but `claude-code` deletes its files once a run has read
them, so the folder empties again. A file lands directly in the source's folder and nowhere else (the
name is reduced to a plain file name), and it never replaces a file: a name that is taken gets
`-1`, `-2`, … before its extension; where such a name would no longer match the pattern (chatgpt
reads exactly `conversations.json`), that file is refused (the files of the same upload before it
stay, and the message names them). An upload may be up to 512 MB, all its files together; a
larger one is refused with a message on the page. A run may read the folder meanwhile, so the upload is
written whole under a hidden name no pattern matches (`.<name>.<random>.part`) and only then
given its name with a hard link, which never replaces a file. On a file system without hard
links it is renamed after a check that the name is free; a file placed under that name in the
same moment would be replaced (a tiny race, accepted there).

**Add files** is not offered for a `claude-code` source: Claude Code is read where it
keeps its transcripts, and the app copies nothing into that folder.

**Raw data** switches the raw-file archive
([Keeping the raw files](sources.md#keeping-the-raw-files)) with the box **Keep all raw
data**: from then on a run packs every upload into it before deleting it, and mirrors the
Claude Code folders whole. Ticked, it writes `[archive]` with `path = "knowledge/archive"` and
creates that folder; an `[archive]` already there stays as written, its own `path` and `level`
too. Unticked, the table goes; the archive on disk stays, as Spine never deletes anything there,
not when a chat is deleted either (the help says so). While it is on, the card names the folder as
written and its size (in whole MB, or "under 1 MB", also while no run has made it yet); while it
is off, the help says that uploads read now do not go into the archive (they are deleted
afterwards). The first run with the box ticked packs a large Claude Code folder for a few minutes,
in the run's section "Archiving raw data".

### Processing

**Areas** writes the instance's area file `areas.txt` (next to `spine.toml`) from a text
field, in the format of `areas.txt.example`: one area per line as a lowercase slug (`a-z`,
`0-9`, `-`), optionally followed by `: ` and a hint; blank lines and lines starting with `#`
are skipped. The help shows the format and the example's areas; the field starts empty, as the
app ships no list of its own (keep it after your team's list). Once saved, the field shows the
file to edit it. Before writing, the core's area loader checks the text (on a temporary file
in the instance's folder, removed again): a name that is no slug, a duplicate or a list without
areas is refused with the line it is on, the file unchanged and the text still in the field.
The file is replaced atomically. Saving the areas does not touch `spine.toml`. When `[enrich]
areas` names another file (by hand), the section names it: the field still writes `areas.txt`,
which the language model takes once **Language model** is saved with its box **Use areas from
areas.txt** ticked (until then every save of **Language model** keeps the file written by
hand).

The language model and the sinks use the **effective area list**: `areas.txt` merged with the
`_meta/areas.txt` every wiki may bring along, in the order of `spine.toml` (see
[The areas a wiki brings along](wiki.md#the-areas-a-wiki-brings-along-_metaareastxt)). The core
builds it, from the working copies as they are, and the app shows what it found; the field edits
`areas.txt` only, and the app never writes a wiki's `_meta/areas.txt`. The number in the card's
head is that of the effective list ("list invalid" while the core builds none from a text in
the field; "a wiki's list is invalid" when the field's list is valid and the home wiki's
`_meta/areas.txt` is what the core refuses). Below the field, read-only:

- per wiki whose `_meta/areas.txt` brings areas, a line `from wiki <name>: <areas>`;
- per area that the lists describe differently, a note naming each description and where it
  stands (`“homelab” is described differently: your list: servers, network · wiki team:
  company servers, VPN`; "your list" is always `areas.txt`, also next to a wiki sink named
  `own`). A hint only: the model gets every description;
- the core's warnings, in the page's language with the core's reason as it is (English): another
  wiki whose `_meta/areas.txt` cannot be read (a symbolic link counts as that, and its content is
  never shown) or is invalid is left out of the list (a wiki whose working copy is missing is left
  out as well; its row in **Wiki**, on **Sinks**, says so);
- why the core builds no list at all, once the field holds a text: `areas.txt` refused, or the
  home wiki's `_meta/areas.txt` that cannot be read or is invalid (fixed in that wiki by hand).

**Language model** is one form with **Address** (`base_url`, an OpenAI-compatible endpoint,
checked by the core: http or https, a host, no user or password), **Model** (`model`),
**Language** (`language`, empty means `German`), **Key** (below) and **Chats per batch**
(`[app] enrich_batch`), and **Save** writes them in one change of `spine.toml`: `[enrich]`
with these values and `areas = "areas.txt"` (unless `[enrich]` names another area file by hand,
above), and the batch size.

**Chats per batch** is the number of chats one batch of **Update now** enriches: an
integer from 1 to 10000, else the form is refused with the field marked. It is written only where
it differs from what the file says (no `enrich_batch` counts as the default 25), so a first save
with the default adds no `[app]`, and a broken `enrich_batch` is written anew, which repairs
`[app]` (a value of another type, `25.0` or `true`, counts as broken). When **Address**,
**Model** and **Language** are as the page shows them and no key is typed in, the form leaves
`[enrich]` as it is written (an area file or other keys written by hand included) and changes
the batch size alone, needing no areas; with an `[enrich]` it still takes a key file placed by
hand (below). Without `[enrich]` that means **Address** and **Model**
left empty; a language typed in alone is the start of a model and refused without one.

Save the areas first: without a valid `areas.txt` the form is refused with a message pointing at
**Areas** (unless it changes the batch size alone, or `[enrich]` names its own area file).
Other keys of `[enrich]` written by hand
(`timeout`, `extra_body`, `max_input_tokens`, …) and comments stay, except the setting that turns
thinking off, which a change of model or address removes (and **Check** sets anew). A save that
sets up a model (a new `[enrich]`) or changes it (another `base_url` or `model`) starts **Check**
of the language model by itself once `spine.toml` and the key are written (below), so the new
model gets its own setting for thinking; another language or a new key alone starts nothing.
Changing the model first takes the old model's setting out of `extra_body`: every key a way of the
list sets, with exactly the way's value (the ways of the list `thinking_off` names, if any), for a
way set for one model can trouble the next (a server in the OpenAI style answers an unknown
`chat_template_kwargs` with HTTP 400). Every other key stays, and so does a key with another value;
an `extra_body` this empties goes. A list of ways that cannot be read refuses the save with its path
and the reason. The help explains this, and says what is left by hand when no way works or the model
still cuts off: a higher `max_output_tokens` with a smaller `max_input_tokens`, or a way the list
does not know, in `extra_body` or a list of your own (`thinking_off`), as in
[Enrichment](enrichment.md) under "Thinking models"; the run panel's hints after a **Check** that
finds the model answers directly or no way to turn its thinking off point there. To have the model
think on purpose, do not press **Check**, and set it again after changing the model here.
Every save of **Language model** that writes `[enrich]` also sets up the home wiki, as the start
does (see [Starting](#starting)): with `[enrich]` there are summaries, and the home wiki is
their home. When that cannot be done, the model is saved all the same, the card says so below
its confirmation (**Your own wiki cannot be set up; logs/app.log says why. The app will try
again the next time it starts.**, by the code `&error=home` of the address) and the reason goes
into `logs/app.log`. The set-up holds the app's runner like a short action (see
[Backup](#backup)): while a job runs or another short action holds it, it is left for later,
and the card says **Your own wiki is not set up yet because a run or another action is in
progress. The app sets it up the next time it starts, or you can save here again later.**
(`&error=homelater`). Such a message of a save (also that its **Check** could not start) stands
at the card of the save; one without a card at the top of the page.
**Remove** takes `[enrich]` out of `spine.toml`; the key file and `areas.txt` stay. The
home wiki stays too, and every run then skips it (a wiki needs `[enrich]`): remove it under
**Wiki** (page **Sinks**), which offers that once there is no `[enrich]`.

The key never goes into `spine.toml`, the page, a message or the log. A key typed into the
password field goes into `secrets/llm-api-key` of the instance (mode 0600 on macOS and Linux),
which `spine.toml` names as `api_key_file = "secrets/llm-api-key"`; it replaces a key there and
an `api_key_env` written by hand. The file is written only after `spine.toml` took the change,
so a refused form changes no key; nor does it fill the key in again, so when one was typed in,
its message says the key is not saved and is to be typed in again at the next save. An empty
field keeps a key that is set as it is. To keep the key out of the browser, place the file by
hand (`secrets/llm-api-key`, the key on one line) and save with the field empty: the form then
names that file.

### Sinks

The page's help says where the chats go, and, folded under **What both forms share**, what the
forms of **Wiki** and **Hindsight** share, said once for both: **Approval: by me**, **Areas** and
**with author** (below), and that tokens and keys live under `secrets/` of
the instance (a wiki's token in `secrets/wiki-<name>-token`, a bank's key in
`secrets/hindsight-<name>-key`), never in `spine.toml` and never shown. Each card's own help has
what is its alone. A radar sink has no form and does not show on this page; it is written by hand
(see [Everything else: the CLI](#everything-else-the-cli)), and the overview lists it.

**Author** sets the top-level `author` of `spine.toml`: the name every sink with **with author**
(`with_author = true`) sends, wiki and bank alike (a wiki writes an `author:` line into each chat
file, a bank names the author in each chat's context), so whoever shares a sink with you sees whom
a chat is from. **Save** writes the name (stripped; an empty field is refused and points at
**Remove**); **Remove**, shown while an author is set, takes `author` out of `spine.toml`.
The core refuses that while a sink has `with_author = true`, and its message, naming the sink,
stands at the card: take **with author** off that sink first. The card is open only after its form
was refused or saved, or when the address names it (`?open=author`).

In **Wiki** and **Hindsight**, each wiki and bank is a row with its facts and the chips of the
overview's **Sinks** (how a wiki publishes, what a bank gets, only approved chats with the number
open, the areas, all chats when neither applies, the author), read from the file as written, so
they show what a key set by hand does (while the core rejects `spine.toml` nothing is counted:
"approved only" then has no number and no link), and its buttons; on a narrow window the
buttons wrap below the facts. Its form folds under **Edit**, and the form that adds one under
**Add wiki** or **Add bank**. Such a form is open once it was refused, and after a
save of its sink (the address names it, `?saved=hindsight&item=<name>`); the form that adds one is
open while there is none yet.

**Wiki** lists the wiki sinks (`[[sink]]` with `provider = "wiki"`), your own wiki, the home wiki,
first, each with **Check**, **Create working copy** (while its working copy is missing),
**Remove** and **Edit**, and a form to add one, **Add wiki**. The home wiki is the one
the app sets up itself ([Starting](#starting)): its row says **Home of your summaries; stays on
this computer** and `wikis/home`, and it has no **Edit**, and **Remove** only
without `[enrich]`. The form sets up further wikis, each with a forge, Forgejo or GitLab (see
[A forge](wiki.md#a-forge-forgejo-gitlab)): first create an empty repository on the forge (on GitLab
a project; no README), then choose the **Forge** and enter the repository's address (no `.git`, no
user or password: `https://host/owner/repo` on Forgejo, `https://host/group/project` on GitLab, in
subgroups too) with a name (for the first wiki `wiki` by default: the sink's name in Spine, free to
choose, not the repository's name; the help says so), the branch (default `main`), the language of
its pages and the token (on Forgejo an access token that may write to the repository; on GitLab a
project token with the role Developer or the personal token of a user who is at least Developer in
the project, either with the scopes `api` and `write_repository`, `read_api` is not enough), how it
publishes, **Maintain pages**, the approval, the areas and **with author** (below, for both sink
forms), and save. The form writes `forge` (the one chosen), `web_url`, `branch`, `repo =
"wikis/<name>"` (the working copy in the instance's folder) and `token_file =
"secrets/wiki-<name>-token"`. A new wiki's form starts on Forgejo; a wiki's form shows its own
forge, and saving it keeps that forge unless another is chosen (a form sent without the field, as
from an older page, keeps it too, and a new wiki then gets Forgejo). The core checks the address by
the forge chosen, and its message names the forge's address form, never the address: switching a
GitLab wiki with a subgroup address to Forgejo is refused, the file unchanged. A forge the core does
not know is refused at the form ("Unknown forge"); one written by hand (`forge = "GitLab"`) shows in
the field as it is, "(unknown)", so saving the form unchanged is refused rather than switched to
Forgejo. The help says what GitLab needs beyond that: the first push into an empty project needs a
Maintainer (a token with the role Maintainer for the first run, or a Maintainer pushes the working
copy's first commit with their own credentials; after that Developer is enough), which **Check**
cannot see beforehand, and gitlab.com protects `main` against Developers, so changes then come as a
merge request. **Publish**: **directly to the branch** removes `mode` (the default, `direct_write`:
changes are pushed to the branch, as a pull request when it is protected; a `mode = "direct_write"`
written by hand goes as well), **as a pull request** (**as a merge request** on GitLab) writes `mode
= "pr_only"` (every change is proposed as a pull request from `spine/<name>`, which you or your team
merge on the forge; the core refuses it without a token). **Maintain pages** ticked (the default)
removes `maintain_pages` (a `maintain_pages = true` written by hand goes as well); unticked it
writes `maintain_pages = false`: the wiki writes and publishes its chat files only, no topic pages
and no LLM call, as when another instance maintains the pages of a team wiki (see
[Approval and `maintain_pages`](wiki.md#approval-and-maintain_pages)). **Create working copy** runs
`spine wiki init --sink <name>` as a job (its output in the page, folded once it ended without an
error), which clones the repository into `repo` (for a wiki without a forge it makes `repo` a git
repository); each row says whether its working copy is there yet, and offers the button only while
it is not: then as the main button, with a line that it is the next step, as only then does
**Update now** write into that wiki. **Check** asks the forge before that already: whether it
shows the repository to the token, whether the token may push to it, and whether the repository is
empty or has the branch. It still fails until the working copy is there; its line says `(run spine
wiki init)` only while cloning is the next step, else it names the problem to fix first (`spine
check`, see [sinks.md](sinks.md#checking-the-setup-spine-check)). An empty language means `[enrich]
language`. The shipped page template has German headings, so a wiki whose pages are in another
language needs a `page_template` of its own: the row says so until its `[[sink]]` names one (by
hand); the language `German` or `Deutsch`, in any case, needs none. Other keys of that `[[sink]]`
written by hand (`push_attempts`, `page_template`, …) stay, and so does a `repo` it has already.

Several wikis (see [Several wikis](wiki.md#several-wikis)): every further wiki, a team wiki say,
copies its chat files from the home wiki. **Add wiki** adds one; the form never writes
`home`, neither on the new wiki nor on another one (without a home wiki the core asks for
`home = true` on exactly one, and the app adds its own at the next start or save of
**Language model**). With several wikis the row of the home wiki says **your own wiki**. The core
checks the rules of several wikis on every save, and its message stands at the form, the file
unchanged: each wiki needs a repo of its own and a forge
branch of its own (the same `web_url` on another branch is fine); when the home wiki takes only
some areas (`tags`), a further wiki needs a `tags` filter within them, and `include_untagged` only
if the home wiki has it; `chat_template` belongs to the home wiki.

The areas of the wikis show at the sinks' rows too, each note with a button that changes only that
sink's `tags` and only through the core's check of `spine.toml`, like every save:

- A wiki with a `tags` filter whose own `_meta/areas.txt` names areas the filter lacks says
  **The wiki has areas that your filter leaves out: x, y**. **Add** adds them to the
  end of its `tags`. A filter grows only so, never by itself: it is what you agreed to share. A
  wiki without a filter takes every area and has no note. The note stays as long as the gap does;
  there is no dismissing it.
- A sink, wiki or Hindsight bank, whose `tags` names areas in no list says **No longer in the
  list: x**. **Remove** takes them out of its `tags`. When none would be left, the note says
  beforehand that the sink then takes every area (**The sink then takes all areas.**), and
  the button reads **Remove (drops the filter)**: it removes `tags` and `include_untagged`.
  The card then says **Areas removed.** (the sink stays).

The home wiki has neither note: its filter exists only by hand, and the app never edits it. So a
team wiki joined while the home wiki has a hand-written filter goes in two steps: add it with an
area the two share, make its working copy, and its row then offers the team's areas with
**Add**; an area the home wiki's filter lacks is refused by the coverage rule above, with
the core's message at the card. Each button sends the areas its page showed; when the app now
finds others (another tab saved meanwhile, a file changed), the page asks to be reloaded and
nothing is written.

**Remove** takes the wiki's `[[sink]]` out of `spine.toml`; its token file, its working copy and
its approvals stay (a wiki added again under the same name finds that working copy and gets those
approvals back, see [Approvals](#approvals)). The home wiki (`home = true`) stays while `[enrich]`
is set up: a request to remove it is refused (taken out of `spine.toml` by hand, the app sets it up
again at its next start). Without `[enrich]` (removed under **Language model**, page
**Processing**) it goes like any other wiki, and the app sets it up again only once there is a
language model again. The only wiki goes, unless a Hindsight bank with `content = "summary"` still
needs it (the core says so at the form).

A wiki without a forge (a local wiki: the home wiki, or one written by hand) is shown with **local**
and **Check**, without a token state (the core takes no token there) and without **Edit**: the
form sets up wikis with a forge (Forgejo or GitLab), so such a wiki is changed in `spine.toml` by
hand (a form sent for it anyway is refused). One that is not the home wiki has **Remove** as well
(the home wiki only without `[enrich]`, see above). While its working copy is missing,
**Create working copy** makes it, as a git repository (`spine wiki init`).

**Hindsight** lists the Hindsight sinks, each with **Check**, **Remove** (the `[[sink]]`
goes, its key file and its approvals stay) and **Edit**, and a form to add one, **Add
bank**: name, `base_url`, `bank`, what the bank gets (`content`: **whole chats** = `chat`,
**summaries** = `summary`), the key (`api_key_file = "secrets/hindsight-<name>-key"`), the
approval, the areas and **with author** (below). The help gives the recommendation of
[What a Hindsight sink gets](sinks.md#what-a-hindsight-sink-gets-content): your own bank `chat`
(Hindsight's advice is to keep the richest form), a team bank rather `summary` with `approval =
"manual"`, so you approve exactly the text it gets. The summaries are the chat files of the home
wiki on this computer, which the app sets up with the language model; **summaries** can
be chosen once there is a wiki, and the core checks it anyway,
like the other rules of [Sharing chats with a team bank](sinks.md#sharing-chats-with-a-team-bank)
(a summary or manual sink needs a bank of its own, `with_author` needs a top-level `author`).
Other keys of the `[[sink]]` written by hand (`timeout`, `async_sources`, …) stay.

Both sink forms, wiki and bank, set which chats the sink takes and how; the page's help says each
once, for both (above):

- **Approval**: **automatic (all chats)** writes `approval = "auto"`, **by me (approved chats
  only)** `approval = "manual"`: only the chats you approve for this sink on the page
  **Approvals** go in.
- **Areas** (`tags`): a box per area of the effective list (the card **Areas**); only chats
  the enrichment puts into a ticked area go in. No box ticked means every area, and the form writes
  no `tags`. **also chats without an area** (`include_untagged = true`) adds the chats without an
  area, with a filter only: without one the sink takes them anyway, and the form writes no
  `include_untagged`. What a sink got already stays (a filter re-routes nothing). The core checks
  the areas against the list only when it runs, so the form does: an area that is in no list is
  refused with its name. An area of the filter in no list (written by hand, or one a team took out
  of its wiki's `_meta/areas.txt`) is shown ticked, marked "(not in the list)", and stays only
  while it stays ticked. Without an effective list (no valid `areas.txt`, or the core refuses the
  home wiki's `_meta/areas.txt`) the boxes are locked, show the filter as written with a pointer to
  **Areas**, and a save leaves `tags` and `include_untagged` as they are; so does the save of a
  form whose page showed them locked when a valid list was saved meanwhile (only a form with
  unlocked boxes sets the filter, so a hand-written filter of a team sink is never dropped by a
  page loaded before).
- **with author** writes `with_author = true` (unticked, the key goes): the sink sends the name
  of the card **Author**. Without an author, the box says it needs one and points at that card, and
  the core refuses the save with its message at the form.

The names of sinks in these forms are their names in Spine (`name` of the `[[sink]]`), not the
repository's or the bank's; the help of each card says so. They are lowercase letters, digits and
`-` (at most 40, not starting with `-`): they are part of the secret file's name. A refused name
gets a suggestion where one can be built from the input, a valid name (`my_test_wiki`:
`my-test-wiki`; none for `___`). A name another `[[sink]]` has already is refused at the form. A
sink of these forms renamed keeps the secret file (and, for the wiki, the `repo`) it names; a secret
typed in with the new name goes into the file of the new name. A sink with `approval = "manual"`
cannot be renamed in the form: its approvals are kept under its name (in the SSOT, see
[Approvals](#approvals)), so a new name would show every chat as open again; add a new sink instead
and approve its chats anew. A sink written by hand under a name of another form is changed by hand,
or renamed in the form.

The token and the keys are handled like the language model's key: written into their file
under `secrets/` (mode 0600) only after `spine.toml` took the change, never shown, an empty
field keeps one that is set, a new one replaces a `…_env` written by hand, and a file placed
there by hand is named once the form is saved with the field empty. A secret (an `api_key` or a
token) shows only as "set" or "not set", never its value: it is set when `spine.toml`
names a file that is there and not empty (`…_file`) or an environment variable (`…_env`,
"set (environment variable …)"), or when the file the app would write for it under `secrets/`
is there and not empty. A URL holding a user or password is not shown, and a refused form does
not show it again.

### Data & instance

**Backup** backs up and restores the SSOT: see [Backup](#backup).

**Instance** lists where the instance keeps its files, each path with a line on what it holds:
**Instance folder** (with the keys under `secrets/` and the wikis under `wikis/`),
**Settings** (`spine.toml`, the file these pages write), **Database (SSOT)** (`–` while the
core rejects `spine.toml`) and **Logs** (each run's output and `logs/app.log`). Apart from a
message about one of these files, which names it, this card is the only place the app shows these
paths. It does not fold and has no form.

### Limits of the forms

Each of these is a change by hand:

- Removing the last source takes the whole `[[knowledge]]` array out; `tomlkit` can drop a
  comment that stands just before the next table with it.
- Renaming a wiki with `mode = "pr_only"` leaves the pull-request branch of its old name
  (`spine/<old name>`) in the forge: merge or delete it there.
- A sink with `approval = "manual"` cannot be renamed in the form, but one can set it to
  `auto`, rename it and set it back: its approvals stay under the old name, every chat is open
  again (back under the old name, the approvals count again).
- A `spine.toml` that is a symlink is replaced by a regular file when a form saves it (the
  rename puts the new file where the link was); the file the link pointed to stays unchanged.

A value written by hand that the forms cannot change (`knowledge = "x"` instead of
`[[knowledge]]`, a `sink` that is no array of tables, `[enrich]` or `[app]` that is no table) is
refused with a message at the form: repair it by hand.

### Check

**Check** (for the sources on **Sources**, the language model on **Processing**, each wiki and
each Hindsight sink on **Sinks**) runs `spine check --sources`, `--enrich` or `--sink <name>` as a
job, like **Update now**, and goes back to the page of its card: one at a time, its output
live in the page but folded under **Output** while it runs, one line per check as it finishes, and
once it ends the page shows its result with that output open. It is locked while
the core rejects `spine.toml` (the message is on the page already) or a job runs, and so is
**Create working copy**.

**Check** of the language model also asks the model a test question (see
[Enrichment](enrichment.md) under "Thinking models"). When the model thinks first, the check finds
the way that turns the thinking off, or, with none, the higher `max_output_tokens` to set, and
prints it as a line of its own (`thinking-setting: {…}`, never with the API key). Once the check
ended, before the job counts as done, the app writes that into `[enrich]` of `spine.toml`, as the
forms write (the core checks the result, comments stay): the way's piece laid over `extra_body`
(its keys win, keys set by hand stay), `max_output_tokens` only raised, never lowered. It writes
only while `[enrich] base_url` and `model` are still the ones checked: a way found for one
endpoint can trouble another (HTTP 400). A line of the app at the end of the output says what it
did (`spine-app: wrote [enrich] extra_body to spine.toml`, `… raised [enrich] max_output_tokens
to 16384 …`, that `spine.toml` holds it already, that the model or its address changed since the
check, or why `spine.toml` could not be written), and the hint under the output says it in the
page's language: thinking turned off, `max_output_tokens` raised, the model answers directly (a
run that still cuts off answers: the help of **Language model** names what is left), it thinks and
no known way turns it off (that help again), `spine.toml` holds it already (nothing changed), not
written because the model or its address changed (check again), or `spine.toml` could not be written
(the reason is in the line above; check again after). A check that fails, is cancelled or finds
nothing to set writes nothing. It has no **Stop**, only **Cancel**: it is no batch, and the
job writes after its step. The same job starts by itself when **Language model** saves a new or
changed model (above).

## Fetching the Claude export

claude.ai's official export comes as zips behind download links; a source of the format
`claude-chat-export` walks you through it (the other way, the browser console with attachments,
is in [Claude chat import](claude-chat-import.md)):

1. **Request the export** in your settings at claude.ai. Its e-mail brings a manifest file
   (`member-manifest-*.json`) with the download links.
2. **Upload manifest** at the source (card **Sources** on the settings' page **Sources**)
   reads that file and lists a link per
   chat file (`conversations-000.zip`, further parts as `conversations-001.zip` …). The other
   files of the export (projects, memories, …) are not listed, nor is any link that does not
   start with `https://claude.ai/export/`: the page says how many entries it left out. The
   manifest is read, never stored; a file that is no manifest, names no chat files or is larger
   than 64 KB is refused with a message.
3. **Click the links** one by one: each opens in a new tab, so a popup blocker never gets in the
   way. Be logged in at claude.ai. The links are valid for 24 hours and often only once: let a
   download run to its end; if one breaks off, request a new export.
4. **Add files** below the links takes the downloaded zips, several at once.
5. **Update now** reads them in, as for any source; Spine deletes the zips once read.

This export holds no attachments.

## Update now

The button in the overview's header fills and updates the instance. It runs the CLI as a child
process, `python -m spine <command> --config <spine.toml>`, with the app's Python, in the folder
of `spine.toml`:

- with `[enrich]` and a `[[sink]]`: `spine run --enrich --limit N` in **batches** until nothing
  is left, `N` being `[app] enrich_batch` (default 25; **Chats per batch** in the settings).
  After each batch the app reads its
  record in the run log: another batch follows while the last one enriched chats and left
  some. A batch that enriched nothing (only chats that keep failing are left, say), one that
  failed before enriching, one that was cancelled, or one that left no fewer chats than the
  batch before ends the update: a chat that grows while the update runs (a session still in
  use) is stale again, and must not keep the update going for good. The enrichment takes the
  newest chats first, and every batch syncs what it enriched.
- with a `[[sink]]` but no `[enrich]`: one `spine run`;
- without a `[[sink]]`: one `spine ingest` (a `run` would fail in its sync without a sink).

Under the button the page names the same command for the terminal (`spine run --enrich --limit
25`, `spine run` or `spine ingest`, with `--config <name>` for a file not named `spine.toml`), to
run in the folder of `spine.toml`, with **Copy** beside it: nothing is possible only through
the page. The terminal runs one batch; run it again for the next.

While it runs, the page shows its output live, folded under **Output** (the last 200 lines,
fetched every second; see below), and, for the batches, "x of y enriched" (x the chats the batches
enriched, y that plus the chats the last batch left plus the chats that failed). Chats whose
enrichment failed are shown apart ("k failed"): a later batch of the same update skips them
(`run --skip`), so a chat that keeps failing is tried once per update, and the next update tries it
again. Every page shows the run under its head, a chat's page too, so a run started on one page
can be followed on any other. Once the run ends the page it is shown on (the overview, a page of
the settings, the approvals, the chats, or a chat's page with the sink whose preview it shows)
loads anew and shows its result, the
overview's last run among it. **Stop** and **Cancel** return to that page as well. While
the run goes on, a screen reader is told its state when it changes.

- **Stop** (only for the batches) lets the running batch end regularly and starts no
  further one.
- **Cancel** ends the running command now, with the processes it started (on Windows the
  command alone; the processes it started end with the app at the latest): terminate, and kill
  after ten seconds. What it wrote until then stays; its run stays unfinished in the run log.

Above the output a bar shows how far the running command got, read from the core's own lines: the
section it is in (`--- enrich ---` is "Summaries", `--- sync ---` "Sending",
`--- archive ---` "Archiving raw data", `--- sink: <name> ---`, printed with more than one sink,
"Sending to <name>", any other section its own name) and "i of n" from the section's line per
chat (`[i/n] …`; per file packed in `--- archive ---`). It starts afresh with each section and
each batch; before the first section of a `run` or an `ingest` it says "Reading sources".
Where the core counts nothing (reading the sources, **Check**) the bar runs without a number; while
a wiki builds its pages after its chats it stays full. It need not be exact: it shows that the run
gets on. The output itself is folded under **Output**: closed while the run goes on and after a
clean end, open after an error (rc not 0) or a cancel, so their messages are in view, and once a
**Check** ended, whose output is its result. Opened or closed by hand, it stays so while the page
fetches the run anew, until the page loads again.

The output box has a fixed height while the run goes on, so **Stop** and **Cancel** below it
stay where they are; once the run ended it takes only the room its output needs. **Copy** at its
top copies the lines it shows, folded or not (the full output is in the log file, see below), and
says "Copied" for a moment. While text in the output is selected, while the pointer is on its
**Copy**, while **Output** is pressed and while "Copied" shows, the page fetches nothing, so
you can select and copy by hand and no click is lost to the next fetch; it goes on a second after.
Under the output the page explains the messages it knows, each once, in the page's language, by
the codes of the core's messages (see [Language](#language)): a wiki whose working
copy is missing (`(run spine wiki init)`: create it with **Create working copy** on the settings'
page **Sinks**), answers of the language model cut off at `[enrich] max_output_tokens` (the model
probably thinks first: press **Check** at the language model on **Processing**, which turns its
thinking off or raises the limit), and what **Check** of the language model found and wrote
(above). The settings, the approvals and the chats show the output of their jobs the same way.

One job at a time: while one runs (an update, a **Check**, **Create working copy**, approving or
rejecting) the button is locked, and so it is while the `[app]` table cannot be used. A run that
cannot start says why on the page: another one runs, `spine.toml` cannot be used (the message of
the core, or of the `[app]` table), it has no source, or its log file under `logs/` cannot be
created. A `spine.toml` the core rejects and one without a source send you to the settings'
page **Sources**, which says it there. Runs started in a terminal at the same time are not
prevented.

A run belongs to the app, not to the tab: close the tab and it goes on, and the overview shows it
with its output when you open it again. Its full output goes to `logs/run-<date>-<time>-<n>.log`
of the instance (the newest 50 such files are kept).

## Approvals

**Approvals** in the sidebar is there while the core accepts `spine.toml` and it has a sink with
`approval = "manual"`: a wiki or a Hindsight bank with **Approval: by me (approved chats only)**
in its form, or a radar sink with `approval = "manual"` written by hand. Its number is the chats
these sinks wait to have decided, the sum of what `spine approvals` counts per sink; a sink whose
chats cannot be counted adds nothing to it, and without open chats there is no number; an error
the counts do not expect is logged (see [The log](#the-log)) and hides the item, no page fails
over it. Every page load counts afresh, the overview's and the settings' chips included (measured
on an instance with 835 chats: some 40 to 65 ms for a bank or the home wiki, some 150 ms for a
sink that copies the home wiki's chat files, a further wiki or a summary bank).

The page has a card per manual sink, in the order of `spine.toml`: its name, its kind (Wiki,
Hindsight, Radar), "N open" and a table of its open chats, newest activity first, as `spine
approvals --sink <name>` lists them: a checkbox, the title (the chat's own, as `spine docs` shows
it, and below it, smaller, the title of its enrichment when it has one, current or not, and that
title differs), the source, the date of its newest turn, and "new" (never decided) or "changed"
(decided on an older state of the chat). Only chats the sink would get once approved are listed:
one that waits for its enrichment or for the home wiki, or that the sink's `tags` filter keeps away,
is not (see [Sharing chats with a team bank](sinks.md#sharing-chats-with-a-team-bank) and [Approval
and `maintain_pages`](wiki.md#approval-and-maintain_pages)). The filter above the cards keeps, in
every card, the chats whose own title, enrichment title or document id contains its text
(`--match`); **also show decided chats** adds the decided ones, "approved" and "rejected"
(`--all`). "N open" stays the count of all open chats. A card lists at most 200 chats, the newest;
for more it says how many there are and points to the filter. A sink the core cannot build (a key
file that cannot be read, a `tags` filter while the area list cannot be read, a wiki without its
working copy, …) shows the core's message in red instead of its table, as `spine approvals` refuses
it. The cards fold like those of the settings: a card is open while its sink has open chats or
cannot be built, and every card is open while the filter or **also show decided chats** is set (so
the answer shows in each); a folded card keeps its name, its kind and "N open" in its head, and a
click opens it.

**View** opens the chat's page with this sink's preview (`/chats/chat?id=<id>&sink=<name>`, see
[A chat's page](#a-chats-page)): exactly what the sink would get for it, as `spine approvals
--show` prints it, the chat's state for every manual sink with **Approve** / **Reject** for
this chat, and its summary to correct.

**Approve selected** and **Reject selected** run `spine approve <ids…> --sink <name>` or
`spine reject <ids…> --sink <name>` as a job, like **Check**: one at a time, its output live in
the page but folded under **Output** (open after an error or a cancel), and the page loads anew once
it ended. The app never writes the SSOT itself. It sends only chats the sink lists (open or
decided), at most 200 per job, checked before the job starts; the CLI checks them again (an unknown
or deleted id writes nothing, rc 2). With nothing selected, more than 200 chats, a list that changed
meanwhile (reload the page), a sink that cannot be read or another job running, the page says so and
starts nothing; the buttons are locked while a job runs.

Approving only decides: the next run (**Update now**) delivers the chat. Rejecting
removes the chat from this sink only, the SSOT and the other sinks keep it: from a Hindsight bank
its documents, from a wiki its chat file in a commit that `reject` publishes at once (a push, or
a pull request with `mode = "pr_only"`); a radar sink cannot delete, a copy it got stays. The
hint at the button says so ("Reject: removes the chat from this sink; if it changes, it comes up
for approval again"; for a radar sink "Reject: Radar cannot delete, so a copy already sent is
kept; …"), on the list and on a chat's page. To withdraw an approval, reject the chat.

The help on top says what an approval binds: the chat's content as it is when you decide, not a
text. A chat that grows (a new turn, a fork) is asked again ("changed"); a summary corrected in
the home wiki reaches every sink that has the chat with the next run, without a new approval. It
also says where to correct one: on **View** (the chat's page), before or after the approval.

The decisions are kept in the SSOT under the sink's name, not with its entry in `spine.toml`.
Removing a sink (**Remove** of a wiki or a bank) leaves them there, and a sink added again
under that name with `approval = "manual"` gets them back: the chats approved before count as
approved and the rejected ones stay out (one that changed since is asked again), whatever
repository or bank the new entry names. To start afresh, give it another name. For the same
reason a sink with `approval = "manual"` cannot be renamed in its form.

The page only reads, like the overview: it opens `spine.db` read-only, also while a CLI run
writes it, and never creates it; without it the page says that nothing is read in yet, and a
database the core cannot read shows its message. A `spine.toml` the core rejects sends you to
the settings.

## Chats

**Chats** in the sidebar, between **Approvals** and **Settings**, lists every chat of the
SSOT, whatever the sinks: also one that waits for its enrichment, and on an instance without
`[enrich]` or without any sink. The list comes from the SSOT, not from a wiki, so a chat can be
found and deleted before it went anywhere. Newest activity first, each row has a checkbox, the
title (the chat's own and below it, smaller, the title of its enrichment when that differs, as on
the approvals page), the source, the date of its newest turn, whether the home wiki has its
summary ("yes", or "not yet": also for a chat that grew since its summary was written, until the
next run writes it anew) and **View**. It shows at most 200 chats, the newest; for more it says
how many there are and points to the filter.

The filter keeps the chats whose title, enrichment title, document id or summary contains its
text, in any case and Unicode form ("ÄRZTIN" finds "Ärztin", "STRASSE" finds "Straße"). The
summary is the body of the chat's file in the home wiki, also a file of an older state of the
chat: its text is in the wiki all the same, and the filter is how a sensitive chat is found. A
chat file that cannot be read is no match.

### A chat's page

`/chats/chat?id=<id>` is the one page of a chat, under **Chats** in the sidebar. **View** on
the list opens it; **View** on **Approvals** opens it with that sink's preview
(`&sink=<name>`). The chat's title in either table is the same link (on a narrow window
**View** may lie beyond the table's edge). Its head is the chat's own title and below it, smaller, the title of its
enrichment when that differs. The card under it says whether the home wiki has its summary
("Summary in your own wiki" or "No summary in your own wiki yet") and
names the source, the date of its newest turn and the id, with **Delete …** beside them (the
preview of deleting this chat, below). A chat whose deletion is incomplete is marked **Deletion
incomplete: still in <sinks>**, with the note that it is on the delete list. An id the SSOT does
not know shows "This chat does not exist" (status 404). While a job runs, every button of the page
is locked, and a note says which ones go only after it.

**Approvals** is a card while `spine.toml` has a sink with `approval = "manual"` (none for a
deleted chat): a row per such sink, in the order of `spine.toml`, with its name, its kind and the
chat's state for it: "new", "changed", "approved" or "rejected" as on the list; "not up for
approval" for a chat the sink does not list (it waits for its enrichment or for the home
wiki, or the sink's `tags` filter keeps it away; a note in the card says so); or "cannot be
read" with the core's message for a sink that cannot be built. **Preview** shows what that sink
would get (the address with `&sink=<name>#vorschau`). For a chat the sink lists, **Approve** and
**Reject** decide it for that sink, with the hint of **Reject** as on the list (a radar sink
cannot delete): they run `spine approve <id> --sink <name>` or `spine reject <id> --sink <name>`
as a job, checked as the list's buttons are (see [Approvals](#approvals)), and return to this page,
which shows the job's output and why nothing started, if so.

With a sink in the address, the card **What <name> would get** shows exactly what that sink would
get for the chat, as `spine approvals --show` prints it, with **Copy**. A name that is no sink
with `approval = "manual"`, or a sink the core cannot build, gets a note saying why instead.

**Summary** holds the summary of the home wiki, the body of the chat's file there, in a
field, with **Copy**; correct it there, before or after an approval. **Save** runs `spine
wiki edit <id> --fingerprint <fp> --file -` with the text on its input, waited for (at most 60 s)
rather than as a job, and the page loads again with the saved text ("Saved. Sinks that already
have the chat get the text with the next run."). The summary is the chat's, not a
sink's: every sink of summaries (a further wiki, a Hindsight bank with `content = "summary"`) gets
it, one that waits for your approval once you approve the chat, those that have the chat already
with the next run, without a new approval. **Save** is refused while a job runs or another
short action holds the app's runner, and no job starts while it saves (see
[Backup](#backup)). A refusal (that, or the core's: the chat changed since and its summary
was written anew, an empty text, …) stands above the field, which keeps your text; it keeps the
fingerprint of the summary you started from as well, so saving it again is refused until you load
the page anew. The fingerprint
also catches a run in a terminal that wrote the chat file anew meanwhile; one that writes it at the
very moment of saving is not caught. There is no field without a home wiki, without a chat file of
the chat as it is now, and for a deleted chat.

Below, folded, **Conversation** (with the number of its turns, "N messages") shows the chat's main
branch as text, so passages that the summary does not show can be found. At the foot, **Back to
approvals** (with a sink in the address: to that sink's card) and **Back to chats**. A
run shown on this page returns to it once it ended, with the sink in the address.

### Deleting

**Delete selected …** on the list and **Delete …** on a chat's page first show a preview:
the app runs `spine delete <ids…>` without `--yes`, waited for (at most 60 s), and shows its
output (per chat its id, title, events and branches, then the sinks). Below it is every
`[[sink]]` of `spine.toml` with what it does: "deletes the chat", "cannot delete; a copy already
sent stays" (a radar sink) or "unreachable: <reason>" (a sink the core cannot
build: a token or key that cannot be read, a wiki without its working copy; nothing on the network
is asked here, so a forge or bank that does not answer shows only in the job). Then what stays
wherever the chat went:

- In git the text stays in the history of the home wiki and of every forge wiki.
- A radar sink cannot delete; a copy it got stays.
- Older backups, exports and `spine.db.vor-wiederherstellung` still hold the chat.
- The source files and the raw-file archive (`[archive]`) stay where they are (the chat is never
  read in again, though).

**Delete permanently** starts `spine delete <ids…> --yes` as a job, like **Check** or
**Approve**: its output live in the list's page, which loads anew once it ended. The core would
refuse the whole deletion while one sink cannot be built; so when one is not reachable the button
is **Delete from the reachable sinks** and runs `spine delete <ids…> --yes --sink <name>` for
each reachable sink. With no reachable sink there is no button. An instance without `[[sink]]`
deletes with `--ssot-only`, from the SSOT alone (the core asks for that switch, so a forgotten
`--config` is never overlooked in a terminal). **Cancel** goes back to the chat's page when
the preview came from there, else to the list. The app sends
at most 200 chats per job, only chats with events in the SSOT; with nothing selected, more than
200, a chat that is no longer there (reload the page), another job running or a short action
holding the app's runner (see [Backup](#backup); the preview holds it as well), or sinks
that became reachable or unreachable between the preview and the button, the page says so and
starts nothing. The buttons are locked while a job runs.

A chat leaves the SSOT (its events, enrichment and approvals) only once every sink of
`spine.toml` that can delete has deleted it in one run. A sink that failed in the job (a forge or a
bank that did not answer) or one that could delete and was left out keeps it (an unreachable radar
does not count: it cannot delete, its copy stays either way, and the preview says so): the chat
is then on the delete list, so no run reads it in, enriches it or sends it anywhere and no
approvals page lists it, but the Chats page keeps it, marked **Deletion incomplete: still in
<sinks>** (from the run log: the newest deletion that names it), and its page has no
**Approvals** and no field.
Deleting it again goes through the same preview and deletes the rest (what is gone already counts
as deleted: a missing file, a 404); then it leaves the SSOT and the list.

Apart from deleting, deciding and saving a summary, which go through the CLI, the list and a
chat's page only read: they open `spine.db` read-only and never create it; without it the list
says that nothing is read in yet, and a database the core cannot read shows its message. A
`spine.toml` the core rejects sends you to the settings.

## Backup

The card **Backup**, on the settings' page **Data & instance**, backs up and restores the whole
SSOT (`spine.db`): the chats with their approvals, enrichments, the state of the sinks and the run
log.
It does not hold `spine.toml`, the keys under `secrets/` or the wikis (they are git repositories).
It is the app's only backup; `spine export` and `spine import` stay in the CLI, for repair and
moving (see [Everything else: the CLI](#everything-else-the-cli)).

**Download** runs `spine backup` into a file of its own below `backup-tmp/` of the instance,
waited for (at most 600 s), sends it as the download `spine-<YYYY-MM-DD>.db` and removes it once
sent. Keep that file safe: it holds every chat word for word. The core's refusal stands at the
card.

**Restore** takes a backup: choose its file and **Upload**. The app keeps it as
`restore/upload.db` of the instance (an earlier upload is replaced) and shows the preview of
`spine restore <file>` on a page of its own (waited for, at most 120 s): what the backup and the
current database hold, the chats deleted since the backup (they are deleted again), and warnings
for deletions still incomplete (finish them first: afterwards a chat the backup lacks stays on the
delete list without its events, which the Chats page no longer lists, and only `spine delete`
finishes it), for chats only the current database has (read in since the backup: they are missing
afterwards and come back only while their source files are there; one that does not may stay in
the sinks and can then no longer be deleted, neither here nor with `spine delete`, so delete a
sensitive one first) and for sinks the backup knows but `spine.toml` does not (the backup of
another instance?). Without a
current database (missing or unreadable) it restores all the same, and says that the chats
deleted since are no longer known: delete them again by hand. **Restore now**
starts `spine restore <file> --yes` as a job: the current database becomes
`spine.db.vor-wiederherstellung` (an earlier one is replaced), the backup takes its place, and its
delete list is caught up with the current one first, so a restore never brings back a chat deleted
since. On macOS and Linux **Cancel** of that job leaves the database as it was (the core
stops its copy, removes it or moves the old database back), unless the backup has already taken
the database's place: then the restore is done all the same. The job still shows as
"cancelled", but its output ends with `restored …`; check the output before restoring again,
since a second restore would move the restored database over `spine.db.vor-wiederherstellung`,
the only copy of the old one. On Windows **Cancel** ends the job at once, which may leave a
temp file beside the database or, between the two moves, the database only as
`spine.db.vor-wiederherstellung`. It restores the upload its preview showed, no other: should
another tab have uploaded a backup since (it replaces the file), the button is refused with
"Not restored: this preview is out of date, as another backup has been uploaded since. Please
look at that backup's preview, or upload the file again.", the new upload
kept for its own preview (the page knows the upload by its size and modification time). A run log
that cannot be written after the restore (or after a backup) is a line of the output, not a
failure. **Cancel** of the preview removes the upload
and goes back to the card. A file above the app's upload
limit (512 MB) is refused at the card, which names `spine restore <file>` in a terminal for a
larger one; a refusal of the core stands at the card as well, the upload removed.

Afterwards, what was read in since the backup is missing from the SSOT; the next run reads it in
again as far as its source files are there (an upload folder is empty once read, unless
`[archive]` keeps a copy). Approvals since the backup are missing as well, so those chats are asked
again. The sinks are ahead of the backup's state: the next run delivers the difference once more
(replaced by `document_id`).

**Download**, **Upload**, **Restore now** and **Cancel** are refused while
a job runs (a confirmation so refused removes the upload: its preview may be stale by then;
not when the job is that restore itself, a second click, which reads the upload, nor while a
short action holds the runner, and one that cannot be removed waits for the next start) and while
another short action holds the runner (below; a confirmation so refused keeps the upload, which
may be the one of a new preview being written). The
download's copy and the upload are old copies of the whole SSOT, chats deleted since included: the
job, a refusal and **Cancel** remove the upload, and each start of the app removes
`backup-tmp/` and `restore/` with whatever is left in them (a download cut off by the app ending,
a preview left without either button) and the copy a restore job left beside the database when
it was killed (`spine.db.restore-tmp` and its temp files: a cancel on Windows, a power cut).

The download, the upload with the preview of a restore, **Cancel** of that preview, the
preview of **Delete …** (the list or a chat's page), **Save** of a corrected summary and
the home wiki's set-up when saving the language model are short actions, no jobs: each is waited
for in the request and holds the app's runner while it runs. It is refused while a job runs ("A
run is already in progress.") or while another of them holds the runner, and a job started
meanwhile (from another tab, say) is refused as well: "Another short action, such as a backup or
a preview, is in progress; please try again in a moment." The run panel shows no run for
such an action, and it cannot be cancelled. A preview may still be stale by the time you confirm
it, as a job may have run in between; the confirmation runs the core's command
anew, which checks again. A run in a terminal is beyond the app's runner: one that writes a chat
file at the moment of saving is the case the fingerprint does not catch (see
[A chat's page](#a-chats-page)).

## Quitting, and starting again

The app runs until you quit it with **Quit** in the sidebar or with `spine-app --quit`. Where
it runs in a terminal, Ctrl-C there quits it as well: on macOS and Linux `spine-app` started in
one, on Windows only `python -m spine_app` (with uv: `uv run --extra app python -m spine_app`).
The installed app on Windows is a GUI program without a console window (see
[Installing from the zip](#installing-from-the-zip)): there only **Quit** and
`spine-app --quit` quit it. Closing the tab quits nothing: start `spine-app` again to get the
page back. During a run **Quit** asks first: **Cancel the run and quit** cancels the run
and quits (the app waits for the cancelled command to end), **Let it run** goes back to
the overview. A short action (see [Backup](#backup)) is no run: **Quit** does not ask
about it, and quitting drops its request (a copy it leaves goes at the next start). Ctrl-C cancels
a running run as well, and so do, on macOS and Linux,
`spine-app --quit`, `kill`, closing the terminal it was started from and logging out (SIGTERM,
SIGHUP): the app quits as with **Quit**; started with `nohup spine-app &`, closing the
terminal leaves it running (an ignored SIGHUP stays ignored).

On Windows, `spine-app --quit`, ending the app in the Task Manager or closing the console window
of `python -m spine_app` end it at once (Windows can only terminate the process), without that
cleanup. A running command ends with it all the same: the app puts every command it runs into a
Windows Job Object, which ends the command and the processes it started once the app has ended,
however it ended. Its run stays unfinished in the run log. Should the app not get the Job Object
(it logs a warning, see [The log](#the-log)), the command goes on without the app until it next
writes output, which then has nowhere to go, and ends with an error (its run in the run log shows
that error or stays unfinished). To end a run cleanly, quit with **Quit** → **Cancel the run
and quit**.

A second start of the same instance starts no second server. It finds the running app through
`app.json`, opens the browser on it and ends (`spine-app is already running:
http://127.0.0.1:<port>`). It hands over only to a server that proves it holds the instance's
secret: it asks `/health` with a fresh random challenge, and the answer must carry an HMAC of
that challenge with the secret. An `app.json` left behind by a crash, or one pointing at a port
where something else answers (even another user's program on that port), is ignored and the
app starts as usual; the start URL with its key never goes there.

Two starts at once (a double-click on the shortcut) make one server as well. Each start takes the
instance's lock `app.lock` before it chooses a port and holds it until its server has stopped and,
after that, its wait for a cancelled run's command has ended (up to 15 s); a start that finds the
lock held waits up to 20 s for the other one to come up (then it hands over to it) or to go down
(then it starts itself). One that is still waiting after that stops with `another start of this
instance holds <home>/app.lock and does not answer within 20 s` (rc 2). The end of the process
releases the lock, also after a crash, so a crashed app never blocks the next start. Never delete
`app.lock`: deleting it while an app holds it would let the next start lock a new file beside it
and start a second server.

`spine-app --quit` stops the running app of the instance (with `--config PATH`, of that
instance) and waits until it has stopped; the installer uses it before an update or uninstall,
since Windows keeps the files of a running program locked. It ends with:

- `spine-app is not running` (rc 0): no app of the instance runs. `--quit` creates nothing, not
  even the instance folder.
- `spine-app stopped` (rc 0): the app has stopped. On macOS and Linux it ends as with
  **Quit**: it cancels a run that is going on, removes its `app.json` and logs `stopped`. On
  Windows it is terminated at once, and the command of a running run ends with it (the Job
  Object, see above).
- `the app of <home> did not stop within 20 s` (rc 2), or a message about the instance (a
  `--config` that is no file, a secret it cannot read; rc 2). The 20 s cover the cancel of a run:
  the app gives the cancelled command 10 s before it kills it, and releases its lock only after
  that.

It stops only the instance's own app: it sends the signal (SIGTERM; on Windows the process is
terminated at once, and its `app.json` stays behind) only to the process of `app.json` after
the app on that port has proved, as for a second start, that it holds the instance's secret. A
process named by an `app.json` left behind by a crash is never touched. `--quit` and
`--no-browser` together are an error (rc 2).

## Protection

Any web page in your browser can send requests to `127.0.0.1`, and on a machine with several
users anyone can reach it. So:

- The app listens on `127.0.0.1` only; there is no option for another address.
- Every request must name the app's own host (`127.0.0.1:<port>` or `localhost:<port>`),
  against DNS rebinding; every request that changes something (a POST) must come from the
  app's own pages (its `Origin`, or else its `Referer`), against forms of foreign pages.
- Every page needs the instance's cookie. The app's secret lives in `secrets/app.secret`; the
  launcher opens the start URL `/start?key=<secret>` once, the app checks the key and sets the
  cookie (`HttpOnly`, `SameSite=Strict`) to a random value of this start of the app, never to
  the secret itself, and redirects to the overview without the key in the address bar. Every
  start of the app makes a new value: a cookie of an earlier start no longer lets in. Without
  a valid cookie a page says "Please open the app with its shortcut": start `spine-app` again,
  which opens the start URL (also when the app is already running). A tab of an earlier start
  that still shows a run loads anew and shows that page. So a bookmark works while the app
  that set its cookie runs; after a start with `--no-browser` it lands on that page
  until `spine-app` (the shortcut) is started without `--no-browser` and opens the start URL.
  The cookie's name carries the instance's id, so two instances on one machine neither
  overwrite nor accept each other's cookie.
- A request refused for its host, for coming from a foreign page, or for a wrong key at the
  start URL gets a page saying so ("The app does not accept this request", status 403),
  with the reason in plain words; it changed nothing. These pages, shown without the instance's
  cookie, are in the language of the browser's language cookie or its `Accept-Language`, else in
  English (see [Language](#language)).
- No page may be shown in a frame (`X-Frame-Options: DENY`, `Content-Security-Policy:
  frame-ancestors 'none'`, on every answer). For the browser a page on another port of
  `127.0.0.1` is the same site (`SameSite` ignores ports), so it could otherwise show the app in
  a frame and trick your clicks into it.

Browsers keep cookies by host, not by port: the cookie of `127.0.0.1` goes to every port there,
so any other local server you open in the browser receives the app's cookie. It receives only
the value of the current start, never the secret: a leaked value lets in until the app quits,
and the next start makes a new one. The secret itself goes only into the start URL the launcher
opens; to rotate it, stop the app and delete `secrets/app.secret`, and the next start creates a
new one.

## The log

The app logs into `logs/app.log` of the instance (rotated at 1 MB, three old files kept): its
port, a port it had to change, its stop, a message that ends a start (rc 2) once the log is set
up, a `spine.toml` it starts despite (as a warning), on Windows a command it could not put into
its Job Object (as a warning, see [Quitting, and starting again](#quitting-and-starting-again)),
and errors of the app and of waitress. It never holds the secret: only the app's root URL
`http://127.0.0.1:<port>` is logged, never the start URL with its key, and requests are not
logged.

## Everything else: the CLI

The app has the overview, **Update now**, the approvals, the chats (approving,
correcting and deleting), the backup and the settings. Everything else stays with the CLI (see the
[README](../README.md) and the other documents in `docs/`), pointed at the same instance with
`--config`: single commands such as `sync --replay` and `enrich --all`, `export` and `import` (for
repair and moving: a chat read in wrongly, a V1 SSOT; not a backup, which
[Backup](#backup) is), and the topic pages of a wiki (`spine wiki regen`, `relabel`). What
the forms do not set is written into `spine.toml` by hand:
a radar sink, a wiki without a forge, which wiki is the home wiki (`home`), `[enrich]
max_output_tokens` and `extra_body`, a wiki's `page_template` or `push_attempts`, a bank's
`timeout` or `async_sources`.
