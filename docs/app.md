# The local app

`spine-app` is a small web app on your own machine: it serves an overview of one instance on
`127.0.0.1` and opens it in your browser, and its button **Jetzt aktualisieren** brings the
instance up to date. The app never writes the data itself: what changes something runs the CLI
(`spine …`) as a child process, and the page names the same command for the terminal. The app lives in the same repository and distribution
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

The app reads its settings from the `[app]` table of `spine.toml`:

```toml
[app]
port = 47117        # the default; an integer from 1024 to 65535
enrich_batch = 25   # the default; chats per portion of "Jetzt aktualisieren" (at least 1)
```

When the app changes `spine.toml` itself, it goes through the core's check: it reads the file
afresh (with `tomlkit`, part of the app extra), applies the change, writes the result as
`spine.toml.new` in the same folder (so relative paths resolve as they will), and puts it in
place only if `load_config` (and the app's check of `[app]`) accepts it; otherwise the file stays
byte for byte as it was, and the core's message is shown. What the change does not touch stays
as it was, comments and order included. Secrets never go into `spine.toml`: the app writes each
into a file of its own under `secrets/` (mode `0600` on macOS and Linux), which `spine.toml`
names by a relative path such as `token_file = "secrets/<name>"`; no page, log or message shows
them.

The app prefers that port.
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
`spine.toml` the page reads. A broken `spine.toml` does not stop the start: one that cannot be
read, is no UTF-8 text or no valid TOML, or whose `[app]` table the app cannot use, is reported
on stderr and in `logs/app.log`, the app starts with the default `[app]` settings, and the
overview shows the message with the path, so you can repair the file while the app runs. One
the core rejects for another reason shows the core's message on the page as well.

For the last run the overview takes what the run recorded in the run log. A run that enriched
says how many chats it enriched and how many stale ones it left for a later run ("3 angereichert,
7 offen"). Each sink of the run gets a line with its counts above 0: the chats it sent
("übertragen", also those its correction pass sent again), the deferred ones ("wartet", in grey:
they wait for a precondition such as their enrichment and go out with a later run, which is no
error), those an `approval = "manual"` sink holds back ("ohne Freigabe") and the failed ones
("Fehler", in red). A sink that could not be set up, or whose finish failed, shows the core's
message in red; one with nothing to do says "nichts Neues". An older run that did not record
these counts shows none of them; a recorded value of an unexpected type counts as absent.

The overview only reads. It opens `spine.db` read-only, and only when the file exists; it never
creates or changes it, and never waits for a CLI run that is writing it. While the instance has
no database yet the page says so, and says when `spine.toml` has no source yet.

## Jetzt aktualisieren

The button in the overview's header fills and updates the instance. It runs the CLI as a child
process, `python -m spine <command> --config <spine.toml>`, with the app's Python, in the folder
of `spine.toml` (the CLI reads relative `[[knowledge]]` paths against the current folder):

- with `[enrich]` and a `[[sink]]`: `spine run --enrich --limit N` in **portions** until nothing
  is left, `N` being `[app] enrich_batch` (default 25). After each portion the app reads its
  record in the run log: another portion follows while the last one enriched chats and left
  some. A portion that enriched nothing (only chats that keep failing are left, say), one that
  failed before enriching, one that was cancelled, or one that left no fewer chats than the
  portion before ends the update: a chat that grows while the update runs (a session still in
  use) is stale again, and must not keep the update going for good. The enrichment takes the
  newest chats first, and every portion syncs what it enriched.
- with a `[[sink]]` but no `[enrich]`: one `spine run`;
- without a `[[sink]]`: one `spine ingest` (a `run` would fail in its sync without a sink).

Under the button the page names the same command for the terminal (`spine run --enrich --limit
25`, `spine run` or `spine ingest`, with `--config <name>` for a file not named `spine.toml`), to
run in the folder of `spine.toml`: nothing is possible only through the page. The terminal runs
one portion; run it again for the next.

While it runs, the page shows its output live (the last 200 lines, fetched every second) and,
for the portions, "x von y angereichert" (x the chats the portions enriched, y that plus the
chats the last portion left plus the chats that failed). Chats whose enrichment failed are
shown apart ("k gescheitert"): a later portion of the same update skips them (`run --skip`), so
a chat that keeps failing is tried once per update, and the next update tries it again. Once
the run ends the page loads the overview anew and shows its result, the overview's last run
among it.

- **Anhalten** (only for the portions) lets the running portion end regularly and starts no
  further one.
- **Abbrechen** ends the running command now, with the processes it started (on Windows the
  command alone): terminate, and kill after ten seconds. What it wrote until then stays; its run
  stays unfinished in the run log.

One run at a time: while one runs the button is locked, and so it is while `spine.toml` cannot
be used or has no source yet. A run that cannot start says why on the page (another one runs,
`spine.toml` cannot be used, with the message of the core, it has no source, or its log file
under `logs/` cannot be created). Runs started in a terminal at the same time are not
prevented.

A run belongs to the app, not to the tab: close the tab and it goes on, and the overview shows it
with its output when you open it again. Its full output goes to `logs/run-<date>-<time>-<n>.log`
of the instance (the newest 50 such files are kept).

## Quitting, and starting again

The app runs until you quit it with **Beenden** in the sidebar (or Ctrl-C in the terminal it was
started from). Closing the tab quits nothing: start `spine-app` again to get the page back.
During a run **Beenden** asks first: **Lauf abbrechen und beenden** cancels the run and quits
(the app waits for the cancelled command to end), **Weiterlaufen lassen** goes back to the
overview. Ctrl-C cancels a running run as well, and so do, on macOS and Linux, `kill`, closing
the terminal it was started from and logging out (SIGTERM, SIGHUP): the app quits as with
**Beenden**; started with `nohup spine-app &`, closing the terminal leaves it running (an
ignored SIGHUP stays ignored). On Windows, closing its console window or ending it in the Task
Manager ends the app at once, without that: a running command goes on without the app until it
next writes output, which then has nowhere to go, and ends with an error (its run in the run
log shows that error or stays unfinished). Quit with **Beenden** or Ctrl-C there.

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
  which opens the start URL (also when the app is already running). A tab of an earlier start
  that still shows a run loads anew and shows that page. So a bookmark works while the app
  that set its cookie runs; after a start with `--no-browser` it lands on that page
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
up, a `spine.toml` it starts despite (as a warning), and errors of the app and of waitress. It never holds the secret: only the app's root URL
`http://127.0.0.1:<port>` is logged, never the start URL with its key, and requests are not
logged.

## Everything else: the CLI

The app has the overview and "Jetzt aktualisieren". Everything else (single commands such as
`sync --replay`, the wikis, approvals, deleting) stays with the CLI (see the
[README](../README.md) and the other documents in `docs/`), pointed at the same instance with
`--config`.
