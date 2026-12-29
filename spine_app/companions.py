"""The companion apps, Thalamus (the agents' access to the wikis and banks) and Colliculus (the
questions worth talking about), as the app runs them. The contract is the call of their CLI, the
same for both (Dr.Thimble's docs/contract.md); Spine never reads or writes their config:

- `<command> app --include <spine.toml> --no-browser` starts the app and blocks while it runs;
  while one runs, it hands the include over to that one and ends with exit 0;
- `<command> app --url` prints the start URL with exit 0 when one runs, exit 1 when none runs;
- `<command> app --quit` stops the running one and waits until it has stopped.

The app starts them detached (a session or process group of its own, the output appended to
logs/<key>.log of the instance): quitting Spine never ends one, agents use them with the app closed
as well. No Flask here."""
# Counterparts: Thalamus' src/thalamus/interfaces/web/spine.py, Colliculus' colliculus_app/web/spine.py.
# The same pattern, adapted to each side: a change to what they share goes to all.
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import BinaryIO
from urllib.parse import urlsplit

from spine.errtext import os_reason
from spine.programs import find_program, no_window
from spine_app.app_table import AppSettings
from spine_app.i18n import text_key

STATUS_TIMEOUT = 3.0     # seconds `app --url` may take
START_TIMEOUT = 20.0     # seconds a start may take until `app --url` answers
QUIT_TIMEOUT = 30.0      # seconds `app --quit` may take
_POLL = 0.25             # seconds between two `app --url` while starting
_TAIL_LINES = 20         # lines of its log a failed start shows

logger = logging.getLogger(__name__)   # not `log`: the log file of a start is `log`


class CompanionError(Exception):
    """A start or stop of a companion app failed; the text is the app's output or a short English
    reason."""


class Companion:
    """One companion app: `key` names its switch in [app], its log and its place on the pages,
    `title` is its name, `command` its program; `purpose` and `help` are the keys of what it is
    (its row on the overview) and what its switch does (its card in the settings)."""

    def __init__(self, key: str, title: str, command: str, purpose: str, help: str) -> None:
        self.key, self.title, self.command = key, title, command
        self.purpose, self.help = purpose, help
        self.log_name = f"{key}.log"
        # Set while no start_in_background runs (cleared by one, set again when it has ended).
        self._idle = threading.Event()
        self._idle.set()

    def find(self, argv0: str | None = None) -> Path | None:
        """The companion's program, next to the app's own (`argv0`, default sys.argv[0]) or on PATH
        (spine.programs.find_program); None when the companion is not installed."""
        return find_program(self.command, argv0)

    def running_url(self, exe: Path) -> str | None:
        """The start URL of the running companion (`app --url`); None when none runs, or when the
        call fails, prints anything but a local URL (local_url) or does not answer within
        STATUS_TIMEOUT."""
        try:
            done = subprocess.run([str(exe), "app", "--url"], stdin=subprocess.DEVNULL,
                                  capture_output=True, check=False, text=True, encoding="utf-8",
                                  errors="replace", timeout=STATUS_TIMEOUT, **no_window())
        except (subprocess.TimeoutExpired, OSError):
            return None
        url = done.stdout.strip()
        return url if done.returncode == 0 and local_url(url) else None

    def start(self, exe: Path, config_path: Path, logs_dir: Path) -> str:
        """Start the companion detached with the spine.toml `config_path` included, its output
        appended to `logs_dir`/`log_name`, and wait until `app --url` answers: the start URL.
        Always started, also when one runs already, which then takes the include over (one started
        by hand without it would not see Spine's wikis otherwise). One that cannot be started, ends
        without a running app or does not answer within START_TIMEOUT is a CompanionError with the
        last lines this start wrote to the log (or why the log or the program failed)."""
        log_path = logs_dir / self.log_name
        try:
            logs_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise CompanionError(f"cannot create {logs_dir}: {os_reason(exc)}") from exc
        try:
            log = log_path.open("ab")
        except OSError as exc:
            raise CompanionError(f"cannot write {log_path}: {os_reason(exc)}") from exc
        with log:
            offset = log.seek(0, os.SEEK_END)        # where this start's output begins
            try:
                proc = _spawn_detached(
                    [str(exe), "app", "--include", str(config_path), "--no-browser"], log,
                    self.title)
            except OSError as exc:
                raise CompanionError(f"cannot start {exe}: {os_reason(exc)}") from exc
        # A thread waits for it: it holds the process while it runs (collected running, it would be
        # warned about) and collects its exit status at once (no zombie while the app runs). A
        # daemon: the app quits without waiting for it.
        threading.Thread(target=proc.wait, name=f"{self.key}-reaper", daemon=True).start()
        deadline = time.monotonic() + START_TIMEOUT
        while True:
            # Asked before `app --url`: one that ends may have handed over to a running one.
            ended = proc.poll() is not None
            url = self.running_url(exe)
            if url is not None:
                return url
            if ended or time.monotonic() >= deadline:
                raise CompanionError(_tail(log_path, offset))
            time.sleep(_POLL)

    def start_in_background(self, exe: Path, config_path: Path, logs_dir: Path) -> None:
        """start in a daemon thread of its own (the app's start does not wait for it, a quit
        neither): a start that fails goes into the log. Until it has ended, starting() is True and
        wait_for_start() waits for it: the app opens its overview at once, before the companion
        answers, and the overview would offer "Start" for one that is starting already."""
        self._idle.clear()

        def run() -> None:
            try:
                self.start(exe, config_path, logs_dir)
            except CompanionError as exc:
                logger.warning("cannot start %s: %s", self.title, exc)
            except Exception:
                logger.exception("cannot start %s", self.title)
            finally:
                self._idle.set()

        threading.Thread(target=run, name=f"{self.key}-start", daemon=True).start()

    def starting(self) -> bool:
        """Whether a start_in_background has not ended yet."""
        return not self._idle.is_set()

    def wait_for_start(self, timeout: float = START_TIMEOUT) -> None:
        """Wait until no start_in_background runs, for up to `timeout` seconds."""
        self._idle.wait(timeout)

    def stop(self, exe: Path) -> bool:
        """Stop the running companion (`app --quit`) and wait until it has stopped: True; nothing
        when none runs or answers (running_url): False. A quit that fails is a CompanionError with
        its output (its exit code when it printed nothing)."""
        if self.running_url(exe) is None:
            return False
        try:
            done = subprocess.run([str(exe), "app", "--quit"], stdin=subprocess.DEVNULL,
                                  capture_output=True, check=False, text=True, encoding="utf-8",
                                  errors="replace", timeout=QUIT_TIMEOUT, **no_window())
        except subprocess.TimeoutExpired as exc:
            raise CompanionError(
                f"{exe} app --quit did not end within {QUIT_TIMEOUT:g} s") from exc
        except OSError as exc:
            raise CompanionError(f"cannot start {exe}: {os_reason(exc)}") from exc
        if done.returncode != 0:
            raise CompanionError((done.stdout + done.stderr).strip() or f"exit {done.returncode}")
        return True


def local_url(text: str) -> bool:
    """Whether `text` is the only kind of start URL taken, so that a link never leads to whatever
    the program prints: http to 127.0.0.1 with a port, no user or password, no whitespace (urlsplit
    drops a tab or newline silently)."""
    if any(char.isspace() for char in text):
        return False
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:                   # a port that is no number or out of range
        return False
    return (parts.scheme == "http" and parts.hostname == "127.0.0.1" and port is not None
            and parts.username is None and parts.password is None)


def _tail(log_path: Path, offset: int) -> str:
    """The last _TAIL_LINES lines of the log from byte `offset` on (what one start wrote, not the
    earlier runs'); empty when it cannot be read."""
    try:
        with log_path.open("rb") as log:
            log.seek(offset)
            text = log.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-_TAIL_LINES:])


def _spawn_detached(argv: list[str], log: BinaryIO, title: str) -> subprocess.Popen:
    """Start `argv`, the companion `title`, as a child that outlives the app, its output into `log`:
    a session of its own (POSIX), or a process group of its own with a console that has no window
    (Windows; as the app's CLI children, actions.py). Not DETACHED_PROCESS: the program is uv's
    console launcher, and its python child would get a console window of its own, whose closing ends
    it. On Windows it also breaks away from the app's job (uv's launcher runs the app in one, which
    may end its members with it); a job that allows no breakaway refuses that start, and the child
    starts once more within the job, which the app's log warns about."""
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": subprocess.STDOUT}
    if sys.platform != "win32":
        return subprocess.Popen(argv, start_new_session=True, **kwargs)
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        return subprocess.Popen(argv, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB,
                                **kwargs)
    except OSError as exc:
        logger.warning("%s starts within Spine's job (no breakaway: %s); it may end "
                       "with Spine", title, os_reason(exc))
        return subprocess.Popen(argv, creationflags=flags, **kwargs)


# In the order the pages show them.
# Thalamus' command is `thal`; its older name, which every version has, is the one called.
THALAMUS = Companion("thalamus", "Thalamus", "thalamus", text_key("apps.purpose.thalamus"),
                     text_key("settings.apps.help.thalamus"))
COLLICULUS = Companion("colliculus", "Colliculus", "colli", text_key("apps.purpose.colliculus"),
                       text_key("settings.apps.help.colliculus"))
COMPANIONS = (THALAMUS, COLLICULUS)


def switched_on(settings: AppSettings) -> list[Companion]:
    """The companions whose switch in [app] is on, in their order."""
    return [app for app in COMPANIONS if getattr(settings, app.key)]


def companion_of(key: str) -> Companion:
    """The companion of `key` (one of COMPANIONS)."""
    return next(app for app in COMPANIONS if app.key == key)
