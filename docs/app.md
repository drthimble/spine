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
uv run --extra app spine-app                # or, without installing, from the repository root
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

If another program holds it (it accepts connections there, or the port cannot be bound), the
app takes a free port and says so (`port 47117 is taken; using 53412`). Once it listens it
prints `spine-app: http://127.0.0.1:<port>` and opens the browser. A server that cannot start
after all (another program took the port in that moment, or `app.json` cannot be written) stops
it with `cannot serve on 127.0.0.1:<port>: <why>` (rc 2).

## The overview

One page for the instance: the number of chats (and how many had activity in the last seven
days), the topics with a page in the home wiki, the last run of the CLI and how it ended, the
sources (`[[knowledge]]`, marked when their path is missing) and the sinks (`[[sink]]`) of
`spine.toml`. The header names the
`spine.toml` the page reads. A `spine.toml` that is no UTF-8 text or no valid TOML, or whose
`[app]` table the app cannot use, stops the start with a message (rc 2); one the core rejects
for another reason shows the core's message on the page instead.

The overview only reads. It opens `spine.db` read-only, and only when the file exists; it never
creates or changes it, and never waits for a CLI run that is writing it. To fill or update the
instance, run the CLI in the instance's folder, `cd <the instance's folder> && spine run`: the
CLI reads relative `[[knowledge]]` paths against the current folder (and needs at least one
`[[knowledge]]` entry). The page names that command while the instance has no database yet, and
says when `spine.toml` has no source yet.

## Quitting, and starting again

The app runs until you quit it with **Beenden** in the sidebar (or Ctrl-C in the terminal it was
started from). Closing the tab quits nothing: start `spine-app` again to get the page back.

A second start of the same instance starts no second server. It finds the running app through
`app.json`, opens the browser on it and ends (`spine-app is already running:
http://127.0.0.1:<port>`). It hands over only to a server that proves it holds the instance's
secret: it asks `/health` with a fresh random challenge, and the answer must carry an HMAC of
that challenge with the secret. An `app.json` left behind by a crash, or one pointing at a port
where something else answers (even another user's program on that port), is ignored and the
app starts as usual; the start URL with its key never goes there.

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
  a valid cookie a page says "Bitte über die Verknüpfung öffnen": start `spine-app` again,
  which opens the start URL (also when the app is already running). So a bookmark works while
  the app that set its cookie runs; after a start with `--no-browser` it lands on that page
  until `spine-app` (the shortcut) is started without `--no-browser` and opens the start URL.
  The cookie's name carries the instance's id, so two instances on one machine neither
  overwrite nor accept each other's cookie.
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
up, and errors of the app and of waitress. It never holds the secret: only the app's root URL
`http://127.0.0.1:<port>` is logged, never the start URL with its key, and requests are not
logged.

## Everything else: the CLI

Stage A of the app is this overview. Ingesting, syncing, the enrichment, the wikis, approvals
and deleting all stay with the CLI (see the [README](../README.md) and the other documents in
`docs/`), pointed at the same instance with `--config`.
