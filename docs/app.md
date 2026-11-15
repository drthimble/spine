# The local app

`spine-app` is a small web app on your own machine: it serves an overview of one instance on
`127.0.0.1` and opens it in your browser. It only reads; everything that changes something
still goes through the CLI (`spine …`). The app lives in the same repository and distribution
as the core (`spine_app/` next to `spine/`); the core stays standard-library only, and the app
brings its two packages, Flask and waitress, as the optional extra `app`.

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
version), makes the shortcut anew and starts the app. The instance folder stays untouched.

**Uninstall:** `sh install.sh --uninstall` on macOS, `install.cmd -Uninstall` in a Command
Prompt on Windows, in the extracted folder. It quits Spine and removes its environment and the
shortcut. uv and its Python stay, and so does the instance folder with your data
(`~/Library/Application Support/spine/`, `%LOCALAPPDATA%\spine\`): delete it yourself when you
no longer need it.

**Network:** the scripts need astral.sh (for uv, when it is missing), GitHub (where uv fetches
its own Python, on the first install) and PyPI (the packages, Flask and waitress). uv
uses the proxy named in `HTTPS_PROXY`. Where a company proxy blocks those hosts, the way out is a
zip that also carries uv and the wheels of the packages, installed with `uv tool install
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
process id).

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
sources (`[[knowledge]]`, marked when their path is missing) and the sinks (`[[sink]]`, a
`base_url` without the user and password it may hold) of `spine.toml`. The header names the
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

The app runs until you quit it with **Beenden** in the sidebar, with `spine-app --quit`, by
logging out (the session's SIGTERM), or with Ctrl-C in the terminal it was started from.
Closing the tab quits nothing: start `spine-app` again to get the page back.

A second start of the same instance starts no second server. It finds the running app through
`app.json`, opens the browser on it and ends (`spine-app is already running:
http://127.0.0.1:<port>`). It hands over only to a server that proves it holds the instance's
secret: it asks `/health` with a fresh random challenge, and the answer must carry an HMAC of
that challenge with the secret. An `app.json` left behind by a crash, or one pointing at a port
where something else answers (even another user's program on that port), is ignored and the
app starts as usual; the start URL with its key never goes there.

Two starts at once (a double-click on the shortcut) make one server as well. Each start takes
the instance's lock `app.lock` before it chooses a port and holds it until its server has
stopped; a start that finds the lock held waits up to 20 s for the other one to come up (then it
hands over to it) or to go down (then it starts itself). One that is still waiting after that
stops with `another start of this instance holds <home>/app.lock and does not answer within
20 s` (rc 2). The end of the process releases the lock, also after a crash, so a crashed app
never blocks the next start. Never delete `app.lock`: deleting it while an app holds it would
let the next start lock a new file beside it and start a second server.

`spine-app --quit` stops the running app of the instance (with `--config PATH`, of that
instance) and waits until it has stopped; the installer uses it before an update or uninstall,
since Windows keeps the files of a running program locked. It ends with:

- `spine-app is not running` (rc 0): no app of the instance runs. `--quit` creates nothing, not
  even the instance folder.
- `spine-app stopped` (rc 0): the app has stopped. On macOS and Linux it ends as with
  **Beenden**: it removes its `app.json` and logs `stopped`.
- `the app of <home> did not stop within 10 s` (rc 2), or a message about the instance (a
  `--config` that is no file, a secret it cannot read; rc 2).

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
  launcher opens the start URL `/start?key=<secret>` once, the app sets the cookie from it
  (`HttpOnly`, `SameSite=Strict`, valid for a year) and redirects to the overview without the
  key in the address bar. Without the cookie a page says "Bitte über die Verknüpfung öffnen":
  start `spine-app` again. Bookmarks keep working as long as the cookie lives, also after a
  restart. The cookie's name carries the instance's id, so two instances on one machine
  neither overwrite nor accept each other's cookie.
- No page may be shown in a frame (`X-Frame-Options: DENY`, `Content-Security-Policy:
  frame-ancestors 'none'`, on every answer). For the browser a page on another port of
  `127.0.0.1` is the same site (`SameSite` ignores ports), so it could otherwise show the app in
  a frame and trick your clicks into it.

Browsers keep cookies by host, not by port: the cookie of `127.0.0.1` goes to every port there,
so any other local server you open in the browser receives the app's cookie. To rotate it, stop
the app and delete `secrets/app.secret`: the next start creates a new secret, and every browser
then needs the start URL again.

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
