# The local app

`spine-app` is a small web app on your own machine. It serves one instance on `127.0.0.1`, opens
it in your browser and speaks English or German ([Language](#language)). It is light or dark as
your system is set; it has no switch of its own for that. Its pages:

- **Overview**: the instance at a glance, and **Update now**, which brings it up to date.
- **Approvals**: which chats go to a sink that takes only the chats you approve.
- **Unconfirmed facts** (beta): the proposed edits to the human pages of the wikis whose facts you
  decide, each with a diff and Yes / No.
- **Chats**: every chat, to find, read, correct its summary, decide and delete.
- **Settings**: the sources, the language model, the sinks, backup and restore.

The overview, **Update now**, **Approvals**, **Unconfirmed facts** and **Chats** are in
[Daily work in the app](app-daily-work.md), the settings in
[The settings](app-settings.md), backup and restore in [Backup and restore](backup.md).

The app writes `spine.toml`, `tags.txt`, uploaded files and the files of keys and tokens itself.
Everything that changes the SSOT or a sink it does by running the CLI (`spine …`) as a child
process, and the page names the same command for a terminal. The app lives next to the core in
the same repository (`spine_app/` beside `spine/`); its packages (Flask, waitress, tomlkit) are
the optional extra `app`. For what the core does, see [the README](../README.md) and
[architecture.md](architecture.md); every key of `spine.toml` is in
[`spine.toml.example`](../spine.toml.example).

## Installing

Most users install Spine with [Dr.Thimble](https://github.com/drthimble/drthimble), the
package that installs Spine, Thalamus (which gives Claude Desktop and Claude Code access to
the wikis and banks) and Colliculus (which finds questions worth talking about) together, makes the shortcut **Dr.Thimble** and starts Spine; from then on,
that shortcut starts Spine. Its README says how to install, update and uninstall. What the
package expects of Spine (the commands `spine` and `spine-app`, `spine-app --quit` and
`--backup-list`, the extra `app`) is in its [docs/contract.md](https://github.com/drthimble/drthimble/blob/main/docs/contract.md):
a change to any of it here needs a change there.

On Windows `spine-app` is a GUI program: it opens no console window and prints nothing in a
terminal; what a start reports is in [the log](#the-log).

### For development

```bash
uv run --extra app spine-app                # from the repository root
```

Installing from source (uv and the committed `uv.lock`, the tests, pip) is in
[install.md](install.md).

## Starting

```bash
spine-app                                   # the instance in your user folder
spine-app --config ~/knowledge/spine.toml   # the instance of an existing spine.toml
spine-app --no-browser                      # serve, but do not open the browser
spine-app --quit                            # stop the running app of the instance
spine-app --url                             # print the start URL of the running app
spine-app --backup-list                     # print what an update must save
```

An **instance** is one folder: its `spine.toml`, the database it names, and what the app keeps
next to them: `secrets/` (the keys and tokens; on macOS and Linux readable by you only),
`logs/`, `wikis/` (the working copies of the wikis), `updates/` (what the last check for a new
version found, the installer of the installed version and the backup of the last
[update](update.md), which holds your keys), `app.lock` (one app per instance; never
delete it) and, while the app runs, `app.json`. Every relative path in `spine.toml` counts from
that folder.

- **Without `--config`** the app uses a folder of your user, created on the first start with a
  minimal `spine.toml` and no source yet, so it opens on the settings' page **Sources**:
  - macOS: `~/Library/Application Support/spine/`
  - Windows: `%LOCALAPPDATA%\spine\`
  - elsewhere: `$XDG_DATA_HOME/spine/`, or `~/.local/share/spine/`
- **With `--config PATH`** the folder of that `spine.toml` is the instance, so the app shows the
  data the CLI works on with the same `--config`. A path that is no file stops the app (rc 2).

The folder of your user, `secrets/`, `logs/` and the database are created so that only your own user
account can read them (macOS, Linux). In that folder each start also takes the rights of others from
the database, `logs/`, `secrets/` and the archive in `knowledge/`; the wikis keep theirs, since you may
share one on purpose. In a folder you chose with `--config`, what is there already keeps its rights.

The app reads its own settings from the `[app]` table of `spine.toml`: `port` (default 47117),
`enrich_batch`, the chats one click on **Update now** summarizes (default 25), and
`summary_versions`, the earlier versions of a summary a chat's page lists at most (1 to 100,
default 10; the home wiki's git history holds the older ones), and `thalamus` and `colliculus`,
whether the app starts that companion app with itself (default off; the switches on the settings'
page [Data & instance](app-settings.md#data--instance) set them), and `update_check`, whether it
looks for a newer Dr.Thimble (default on; its switch is there too); see `spine.toml.example`. If
another program holds the port, the app takes a free one and says so.
Once it serves, it prints `spine-app: http://127.0.0.1:<port>` and opens the browser. With
`thalamus` or `colliculus` on, it also starts that app with its `spine.toml` included (one that
runs already takes the include over), without waiting for it; one that does not start, or is not
installed, stops nothing and goes into `logs/app.log`.

A `spine.toml` the app cannot use (unreadable, no valid TOML, an unusable `[app]`) does not stop
the start: the app starts with the default `[app]` settings and the pages show what is wrong, so
you can repair the file while the app runs. Until `[app]` is repaired, its switches `thalamus` and
`colliculus` act as off: the app starts neither, and the overview's card **Companion apps** and
the sidebar's **Thalamus ↗** and **Colliculus ↗** are missing.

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
- this documentation.

A run keeps the title it was started with, in the language of that moment. The language of a
wiki's pages is a setting of that wiki, not of the app ([Sinks](app-settings.md#sinks)).

The main labels:

| English | German |
|---|---|
| Overview · Approvals · Unconfirmed facts · Chats · Settings · Thalamus ↗ · Colliculus ↗ · Quit | Übersicht · Freigaben · Unbestätigte Fakten · Chats · Einstellungen · Thalamus ↗ · Colliculus ↗ · Beenden |
| Settings' pages: Sources · Processing · Sinks · Data & instance | Eingang · Verarbeitung · Ziele · Daten & Instanz |
| Cards: Sources, Archive raw data · Tags, Language model · Author, Wiki, Hindsight · Backup, Thalamus, Colliculus, New versions, Instance | Quellen, Rohdaten archivieren · Tags, Sprachmodell · Autor, Wiki, Hindsight · Sicherung, Thalamus, Colliculus, Neue Versionen, Instanz |
| Update now · Cancel · Output · Copy | Jetzt aktualisieren · Abbrechen · Ausgabe · Kopieren |
| Check · Create working copy · Save · Edit · Remove | Prüfen · Arbeitskopie anlegen · Speichern · Ändern · Entfernen |
| Language model: Advanced (sampling: temperature, top_p, …) · server default | Sprachmodell: Erweitert · Standard des Servers |
| Add source · Add files · Upload manifest · Script to copy | Quelle hinzufügen · Dateien hinzufügen · Manifest hochladen · Skript zum Kopieren |
| Add wiki · Add bank · Approval: automatic (all chats) / by me (approved chats only) | Wiki hinzufügen · Bank hinzufügen · Freigabe: automatisch (alle Chats) / durch mich (nur freigegebene) |
| View · Approve · Reject · Approve selected · Reject selected | Ansehen · Freigeben · Ablehnen · Ausgewählte freigeben · Ausgewählte ablehnen |
| Delete selected … · Delete … · Delete permanently | Ausgewählte löschen … · Löschen … · Endgültig löschen |
| Download · Upload · Restore · Restore now | Herunterladen · Hochladen · Wiederherstellen · Endgültig wiederherstellen |
| Overview card Companion apps: Thalamus: MCP server for your agents' memory, Colliculus: questions worth talking about · Open ↗ · Start · Stop | Karte Begleit-Apps: Thalamus: MCP-Server für das Gedächtnis deiner Agenten, Colliculus: Fragen, über die es sich zu sprechen lohnt · Öffnen ↗ · Starten · Stoppen |
| A chat's state: new · changed · approved · rejected | neu · geändert · freigegeben · abgelehnt |

## Quitting, and starting again

**Quit** in the sidebar or `spine-app --quit` quits the app. During a run **Quit** asks first:
**Cancel the run and quit**, or **Let it run**; during a restore, which cannot be cancelled,
**Quit once it is done**. Its title says so: "Stops Spine; during a run it first asks what
becomes of the run." Closing the tab quits nothing: the app runs on, and starting
`spine-app` (the shortcut Dr.Thimble) again opens it. Where it runs in a terminal, Ctrl-C quits
it as well (on Windows only `python -m spine_app` runs in one).

`spine-app --quit` asks the running app over HTTP to quit, as **Quit** → **Cancel the run and
quit** does, on every system. Ending the app in the Task Manager, or a crash, ends it at once; a
command it was running may then run on without it.

A second start of the same instance starts no second server: it opens the browser on the
running app and ends (`spine-app is already running: …`), or with rc 2 after three seconds when that
one's key is gone. `spine-app --quit` ends with
`spine-app stopped` or `spine-app is not running` (rc 0), or rc 2 when the app did not stop
within 20 s, or cannot be reached because its key `secrets/app.secret` is gone while it runs (quit it
on its page then). During a restore the app quits only once the restore is done, so `--quit` may
report rc 2 although the app quits a little later. Dr.Thimble's installer uses it before an
update or uninstall.

`spine-app --url` prints the start URL of the running app (rc 0): the address with its key, which
lets a browser in, so it goes to stdout only and never into the log. When no app of the instance
runs it prints `spine-app is not running` to stderr and nothing to stdout (rc 1); rc 2 when one runs
whose key is gone. Like `--quit` it creates nothing. Thalamus and Colliculus call it, with `--config` of the
`spine.toml` they include, when **Spine** in their sidebar is clicked, and open the URL; their
overview's card **Companion apps** asks it as well. That card also starts Spine, with
`spine-app --config <spine.toml> --no-browser`, detached: a start while the app of the instance
runs already starts no second server, opens nothing and ends with rc 0. Neither ever calls
`spine-app --quit`.

`spine-app --backup-list` is for [the update](update.md): it prints, as one JSON object, the
database, files and folders of the instance that an update must save, as absolute paths, only those
that exist, with the build of the installed Dr.Thimble. It creates nothing; rc 2 with the reason
when it cannot tell. `--no-browser`, `--quit`, `--url` and `--backup-list` exclude each other.

While [an update](update.md) quits the apps and saves the data, a start of your own instance ends
with rc 2 and says so.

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
despite, a companion app it could not start, and its errors. It never holds the secret, and requests
are not logged. Each run's output is in its own file under `logs/` ([Update now](app-daily-work.md#update-now)),
and that of the last [update of Dr.Thimble](update.md) in `logs/update.log`.

## What the app leaves to the CLI

The app covers the daily work: updating, approving, reading, correcting and deleting chats,
backup and restore, and the setup. The rest stays with the CLI, pointed at the same instance
with `--config` (see `spine <command> --help` and the [README](../README.md)):

- `spine ingest PATH --source FORMAT` (one file or folder), `spine enrich <id…>` or
  `--since`/`--limit` (re-enrich some chats; **Redo every summary** under
  [Processing](app-settings.md#processing) does all of them), `spine sync --replay` (rebuild the sinks from the
  start);
- `spine wiki regen` and `spine wiki relabel` for a wiki's topic pages, and `spine wiki rewrite`
  without `--since` ([wiki-pages.md](wiki-pages.md));
- `spine export` and `spine import`, for repair and moving (not a backup);
- `spine stats` and `spine docs`.
