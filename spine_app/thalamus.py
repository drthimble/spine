"""Thalamus, the agents' access to the wikis and banks, as the app runs it: the contract is the
call of its CLI (Spine never reads or writes Thalamus' config):

- `thalamus app --include <spine.toml> --no-browser` starts its app and blocks while it runs;
- `thalamus app --url` prints the start URL with exit 0 when one runs, exit 1 when none runs;
- `thalamus app --quit` stops the running one and waits until it has stopped.

The app starts Thalamus detached (a session or process group of its own, its output appended to
logs/thalamus.log of the instance): quitting Spine never ends Thalamus, agents use it with the app
closed as well. No Flask here."""
from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from spine.errtext import os_reason

STATUS_TIMEOUT = 3.0     # seconds `app --url` may take
START_TIMEOUT = 20.0     # seconds a start may take until `app --url` answers
QUIT_TIMEOUT = 30.0      # seconds `app --quit` may take
LOG_NAME = "thalamus.log"
_POLL = 0.25             # seconds between two `app --url` while starting
_TAIL_LINES = 20         # lines of thalamus.log a failed start shows


class ThalamusError(Exception):
    """A start or stop of Thalamus failed; the text is Thalamus' own output."""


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
    fails or does not answer within STATUS_TIMEOUT."""
    try:
        done = subprocess.run([str(exe), "app", "--url"], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=STATUS_TIMEOUT, **_no_window())
    except (subprocess.TimeoutExpired, OSError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def start(exe: Path, config_path: Path, logs_dir: Path) -> str:
    """Start Thalamus detached with the spine.toml `config_path` included, its output appended to
    `logs_dir`/LOG_NAME, and wait until `app --url` answers: the start URL. One that cannot be
    started, ends without a running app or does not answer within START_TIMEOUT is a
    ThalamusError with the last lines of the log."""
    log_path = logs_dir / LOG_NAME
    try:
        logs_dir.mkdir(parents=True, exist_ok=True)
        with log_path.open("ab") as log:
            proc = subprocess.Popen(
                [str(exe), "app", "--include", str(config_path), "--no-browser"],
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, **_detached())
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
            raise ThalamusError(_tail(log_path))
        time.sleep(_POLL)


def ensure_running(exe: Path, config_path: Path, logs_dir: Path) -> str:
    """The start URL of the running Thalamus; start() it when none runs."""
    url = running_url(exe)
    return url if url is not None else start(exe, config_path, logs_dir)


def stop(exe: Path) -> None:
    """Stop the running Thalamus (`app --quit`) and wait until it has stopped; nothing when none
    runs. A quit that fails is a ThalamusError with Thalamus' output."""
    if running_url(exe) is None:
        return
    try:
        done = subprocess.run([str(exe), "app", "--quit"], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=QUIT_TIMEOUT, **_no_window())
    except subprocess.TimeoutExpired as exc:
        raise ThalamusError(f"{exe} app --quit did not end within {QUIT_TIMEOUT:g} s") from exc
    except OSError as exc:
        raise ThalamusError(f"cannot start {exe}: {os_reason(exc)}") from exc
    if done.returncode != 0:
        raise ThalamusError((done.stdout + done.stderr).strip())


def _tail(log_path: Path) -> str:
    """The last _TAIL_LINES lines of the log; empty when it cannot be read."""
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-_TAIL_LINES:])


def _detached() -> dict:
    """Popen's arguments for a child that outlives the app: a session of its own (POSIX), or a
    process group of its own without the app's console (Windows)."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.DETACHED_PROCESS
                | subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _no_window() -> dict:
    """Popen's arguments for a call of a moment: on Windows without a console window."""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
