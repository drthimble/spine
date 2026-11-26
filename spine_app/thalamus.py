"""Thalamus, the agents' access to the wikis and banks, as the app runs it: the contract is the
call of its CLI (Spine never reads or writes Thalamus' config):

- `thalamus app --include <spine.toml> --no-browser` starts its app and blocks while it runs;
  while one runs, it hands the include over to that one and ends with exit 0;
- `thalamus app --url` prints the start URL with exit 0 when one runs, exit 1 when none runs;
- `thalamus app --quit` stops the running one and waits until it has stopped.

The app starts Thalamus detached (a session or process group of its own, its output appended to
logs/thalamus.log of the instance): quitting Spine never ends Thalamus, agents use it with the app
closed as well. No Flask here."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import BinaryIO

from spine.errtext import os_reason

STATUS_TIMEOUT = 3.0     # seconds `app --url` may take
START_TIMEOUT = 20.0     # seconds a start may take until `app --url` answers
QUIT_TIMEOUT = 30.0      # seconds `app --quit` may take
LOG_NAME = "thalamus.log"
_POLL = 0.25             # seconds between two `app --url` while starting
_TAIL_LINES = 20         # lines of thalamus.log a failed start shows

logger = logging.getLogger(__name__)   # not `log`: the log file of a start is `log`

# Set while no start_in_background runs (cleared by one, set again when it has ended).
_idle = threading.Event()
_idle.set()


class ThalamusError(Exception):
    """A start or stop of Thalamus failed; the text is Thalamus' output or a short English
    reason."""


def find_thalamus(argv0: str | None = None) -> Path | None:
    """The program `thalamus` (on Windows thalamus.exe): the one in the folder of the app's own
    program `argv0` (default sys.argv[0]), where uv puts both tools, else the one on PATH (the
    folder is often missing from PATH when the app runs from its bundle); None when Thalamus is
    not installed. The folder is the one of `argv0` as called, not of the file a link points to:
    uv's folder holds links into the tools' environments."""
    name = "thalamus.exe" if sys.platform == "win32" else "thalamus"
    own = Path(sys.argv[0] if argv0 is None else argv0).absolute().parent / name
    if own.is_file():
        return own
    found = shutil.which("thalamus")
    return None if found is None else Path(found)


def running_url(exe: Path) -> str | None:
    """The start URL of the running Thalamus (`app --url`); None when none runs, or when the call
    fails, prints no URL or does not answer within STATUS_TIMEOUT."""
    try:
        done = subprocess.run([str(exe), "app", "--url"], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=STATUS_TIMEOUT, **_no_window())
    except (subprocess.TimeoutExpired, OSError):
        return None
    url = done.stdout.strip()
    return url if done.returncode == 0 and url else None


def start(exe: Path, config_path: Path, logs_dir: Path) -> str:
    """Start Thalamus detached with the spine.toml `config_path` included, its output appended to
    `logs_dir`/LOG_NAME, and wait until `app --url` answers: the start URL. One that cannot be
    started, ends without a running app or does not answer within START_TIMEOUT is a
    ThalamusError with the last lines this start wrote to the log (or why the log or the program
    failed)."""
    log_path = logs_dir / LOG_NAME
    try:
        logs_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ThalamusError(f"cannot create {logs_dir}: {os_reason(exc)}") from exc
    try:
        log = log_path.open("ab")
    except OSError as exc:
        raise ThalamusError(f"cannot write {log_path}: {os_reason(exc)}") from exc
    with log:
        offset = log.seek(0, os.SEEK_END)        # where this start's output begins
        try:
            proc = _spawn_detached(
                [str(exe), "app", "--include", str(config_path), "--no-browser"], log)
        except OSError as exc:
            raise ThalamusError(f"cannot start {exe}: {os_reason(exc)}") from exc
    # A thread waits for it: it holds the process while it runs (collected running, it would be
    # warned about) and collects its exit status at once (no zombie while the app runs). A
    # daemon: the app quits without waiting for it.
    threading.Thread(target=proc.wait, name="thalamus-reaper", daemon=True).start()
    deadline = time.monotonic() + START_TIMEOUT
    while True:
        # Asked before `app --url`: one that ends may have handed over to a running one.
        ended = proc.poll() is not None
        url = running_url(exe)
        if url is not None:
            return url
        if ended or time.monotonic() >= deadline:
            raise ThalamusError(_tail(log_path, offset))
        time.sleep(_POLL)


def start_in_background(exe: Path, config_path: Path, logs_dir: Path) -> None:
    """ensure_running in a daemon thread of its own (the app's start does not wait for it, a quit
    neither): a start that fails goes into the log. Until it has ended, starting() is True and
    wait_for_start() waits for it: the app opens its overview at once, before Thalamus answers,
    and the overview would offer "Start" for a Thalamus that is starting already."""
    _idle.clear()

    def run() -> None:
        try:
            ensure_running(exe, config_path, logs_dir)
        except ThalamusError as exc:
            logger.warning("cannot start Thalamus: %s", exc)
        except Exception:
            logger.exception("cannot start Thalamus")
        finally:
            _idle.set()

    threading.Thread(target=run, name="thalamus-start", daemon=True).start()


def starting() -> bool:
    """Whether a start_in_background has not ended yet."""
    return not _idle.is_set()


def wait_for_start(timeout: float = START_TIMEOUT) -> None:
    """Wait until no start_in_background runs, for up to `timeout` seconds."""
    _idle.wait(timeout)


def ensure_running(exe: Path, config_path: Path, logs_dir: Path) -> str:
    """The start URL of a Thalamus that runs with the spine.toml `config_path` included: always
    start(), also when one runs already, which then takes the include over (one started by hand
    without it would not see Spine's wikis otherwise)."""
    return start(exe, config_path, logs_dir)


def stop(exe: Path) -> bool:
    """Stop the running Thalamus (`app --quit`) and wait until it has stopped: True; nothing when
    none runs or answers (running_url): False. A quit that fails is a ThalamusError with
    Thalamus' output (its exit code when it printed nothing)."""
    if running_url(exe) is None:
        return False
    try:
        done = subprocess.run([str(exe), "app", "--quit"], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=QUIT_TIMEOUT, **_no_window())
    except subprocess.TimeoutExpired as exc:
        raise ThalamusError(f"{exe} app --quit did not end within {QUIT_TIMEOUT:g} s") from exc
    except OSError as exc:
        raise ThalamusError(f"cannot start {exe}: {os_reason(exc)}") from exc
    if done.returncode != 0:
        raise ThalamusError((done.stdout + done.stderr).strip() or f"exit {done.returncode}")
    return True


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


def _spawn_detached(argv: list[str], log: BinaryIO) -> subprocess.Popen:
    """Start `argv` as a child that outlives the app, its output into `log`: a session of its own
    (POSIX), or a process group of its own with a console that has no window (Windows; as the
    app's CLI children, actions.py). Not DETACHED_PROCESS: thalamus.exe is uv's console launcher,
    and its python child would get a console window of its own, whose closing ends Thalamus. On
    Windows it also breaks away from the app's job (uv's launcher runs the app in one, which may
    end its members with it); a job that allows no breakaway refuses that start, and the child
    starts once more within the job, which the app's log warns about."""
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": subprocess.STDOUT}
    if sys.platform != "win32":
        return subprocess.Popen(argv, start_new_session=True, **kwargs)
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        return subprocess.Popen(argv, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB,
                                **kwargs)
    except OSError as exc:
        logger.warning("Thalamus starts within Spine's job (no breakaway: %s); it may end "
                       "with Spine", os_reason(exc))
        return subprocess.Popen(argv, creationflags=flags, **kwargs)


def _no_window() -> dict:
    """Popen's arguments for a call of a moment: on Windows without a console window."""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
