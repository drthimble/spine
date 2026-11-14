# The local app

`spine-app` is a small web app on your own machine: it serves an overview of one instance on
`127.0.0.1` and opens it in your browser. It only reads; everything that changes something
still goes through the CLI (`spine …`). The app lives in the same repository and distribution
as the core (`spine_app/` next to `spine/`); the core stays standard-library only, and the app
brings its two packages, Flask and waitress, as the optional extra `app`.

## Installing

From the repository:

```bash
pip install '.[app]'                        # the core and the app; the command spine-app
uv run --extra app python -m spine_app      # or, without installing, from the repository root
```

`python -m spine_app` is the same as `spine-app` (as `python -m spine` is `spine`); the
examples below use `spine-app`. Without the extra, the app stops with `spine-app needs the app
extra: pip install 'spine[app]'` (rc 2).

## Starting

```bash
spine-app                                   # the instance in your user folder
spine-app --config ~/knowledge/spine.toml   # the instance of an existing spine.toml
spine-app --no-browser                      # serve, but do not open the browser
```

An **instance** is one folder: its `spine.toml`, the `spine.db` it names, and what the app keeps
next to them: `secrets/` (the app's secret, readable by you only), `logs/` and, while the app
runs, `app.json` (its port and process id).

- **Without `--config`** the app uses a folder of your user and creates it on the first start,
  with a minimal `spine.toml` (`db = "spine.db"`) and no sources yet:
  - macOS: `~/Library/Application Support/spine/`
  - Windows: `%LOCALAPPDATA%\spine\` (not the roaming `%APPDATA%`: on a network share SQLite's
    WAL mode fails)
  - elsewhere: `$XDG_DATA_HOME/spine/`, or `~/.local/share/spine/` without `XDG_DATA_HOME`
- **With `--config PATH`** the folder of that `spine.toml` is the instance, so the app shows
  the same data the CLI works on with the same `--config`. A path that is no file stops the app
  with `no spine.toml at <path>` (rc 2).

The app prefers the port in the `[app]` table of `spine.toml`:

```toml
[app]
port = 47117        # the default; an integer from 1024 to 65535
```

If another program holds it, the app takes a free port and says so (`port 47117 is taken;
using 53412`). Once it listens it prints `spine-app: http://127.0.0.1:<port>` and opens the
browser.

## The overview

One page for the instance: the number of chats (and how many had activity in the last seven
days), the topics with a page in the home wiki, the last run of the CLI and how it ended, the
sources (`[[knowledge]]`, marked when their path is missing) and the sinks (`[[sink]]`) of
`spine.toml`. A `spine.toml` that is no valid TOML, or whose `[app]` table the app cannot use,
stops the start with a message (rc 2); one the core rejects for another reason shows the core's
message on the page instead.

The overview only reads. It opens `spine.db` read-only, and only when the file exists; it never
creates or changes it, and never waits for a CLI run that is writing it. To fill or update the
instance, run the CLI, for example `spine run --config <the instance's spine.toml>`; the page
names that command while the instance has no database yet.

## Quitting, and starting again

The app runs until you quit it with **Beenden** in the sidebar (or Ctrl-C in the terminal it was
started from). Closing the tab quits nothing: start `spine-app` again to get the page back.

A second start of the same instance starts no second server. It finds the running app through
`app.json`, opens the browser on it and ends (`spine-app is already running:
http://127.0.0.1:<port>`). An `app.json` left behind by a crash, or one pointing at a port where
something else answers, is ignored and the app starts as usual.

## Protection

Any web page in your browser can send requests to `127.0.0.1`, and on a machine with several
users anyone can reach it. So:

- The app listens on `127.0.0.1` only; there is no option for another address.
- Every request must name the app's own host (`127.0.0.1:<port>` or `localhost:<port>`),
  against DNS rebinding; every request that changes something (a POST) must come from the
  app's own pages (its `Origin`, or else its `Referer`), against forms of foreign pages.
- Every page needs the instance's cookie. The app's secret lives in `secrets/app.secret`; the
  launcher opens the start URL `/start?key=<secret>` once, the app sets the cookie from it
  (`HttpOnly`, `SameSite=Strict`, valid for a year) and redirects to the overview without the
  key in the address bar. Without the cookie a page says "Bitte über die Verknüpfung öffnen":
  start `spine-app` again. Bookmarks keep working as long as the cookie lives, also after a
  restart. The cookie's name carries the instance's id, so two instances on one machine
  neither overwrite nor accept each other's cookie.

Delete `secrets/app.secret` to get a new secret on the next start; every browser then needs the
start URL again.

## The log

The app logs into `logs/app.log` of the instance (rotated at 1 MB, three old files kept): its
port, a port it had to change, its stop, and errors of the app and of waitress. It never holds
the secret: the start URL is logged without its key, and requests are not logged.

## Everything else: the CLI

Stage A of the app is this overview. Ingesting, syncing, the enrichment, the wikis, approvals
and deleting all stay with the CLI (see the [README](../README.md) and the other documents in
`docs/`), pointed at the same instance with `--config`.
