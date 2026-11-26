"""spine_app.thalamus: finding Thalamus next to the app or on PATH, and the calls of its app's
contract (`thalamus app --include … --no-browser`, `--url`, `--quit`), here against
tests/app_fake_thalamus.py (app_helpers.fake_thalamus). Every fake a test starts is stopped at the
test's end."""
import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from spine_app import thalamus
from spine_app.thalamus import (LOG_NAME, ThalamusError, ensure_running, find_thalamus,
                                running_url, start, stop)
from tests.app_helpers import fake_thalamus, thalamus_scenario  # noqa: F401

EXE_NAME = "thalamus.exe" if sys.platform == "win32" else "thalamus"


def _alive(pid: int) -> bool:
    """Whether `pid` runs (POSIX only: on Windows os.kill(pid, 0) ends the process)."""
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


@pytest.fixture
def fake(fake_thalamus):
    return fake_thalamus


_scenario = thalamus_scenario


def _state(exe: Path) -> dict:
    return json.loads((exe.parent / "running.json").read_text(encoding="utf-8"))


def _starts(exe: Path) -> int:
    starts = exe.parent / "starts.log"
    return len(starts.read_text(encoding="utf-8").splitlines()) if starts.exists() else 0


def _handovers(exe: Path) -> list:
    """The argv of each `app --include` the running fake took over (none started)."""
    path = exe.parent / "handovers.log"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    return [json.loads(line) for line in lines]


# --- finding it ---------------------------------------------------------------------------------

def _program(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_find_next_to_argv0(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    own = _program(tmp_path / "bin" / EXE_NAME)
    assert find_thalamus(str(tmp_path / "bin" / "spine-app")) == own


def test_find_uses_the_link_folder(tmp_path, monkeypatch):
    # uv puts links to the tools' environments into its bin folder: Thalamus is next to the
    # link of spine-app, not next to the file it points to.
    if sys.platform == "win32":
        pytest.skip("uv's bin folder holds copies on Windows, no links")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    target = _program(tmp_path / "tools" / "spine" / "bin" / "spine-app")
    link = tmp_path / "bin" / "spine-app"
    link.parent.mkdir()
    link.symlink_to(target)
    own = _program(tmp_path / "bin" / EXE_NAME)
    assert find_thalamus(str(link)) == own


def test_find_falls_back_to_path(tmp_path, monkeypatch):
    on_path = _program(tmp_path / "path" / EXE_NAME)
    monkeypatch.setenv("PATH", str(on_path.parent))
    assert find_thalamus(str(tmp_path / "bin" / "spine-app")) == on_path


def test_not_installed_is_none(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    (tmp_path / "bin").mkdir()
    assert find_thalamus(str(tmp_path / "bin" / "spine-app")) is None


def test_find_defaults_to_the_own_program(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    own = _program(tmp_path / "bin" / EXE_NAME)
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "bin" / "spine-app")])
    assert find_thalamus() == own


# --- the calls ----------------------------------------------------------------------------------

def test_status_of_none_running(fake):
    assert running_url(fake) is None


def test_status_of_an_empty_answer(fake):
    _scenario(fake, empty_url=True)
    assert running_url(fake) is None


@pytest.mark.skipif(sys.platform == "win32",
                    reason="killing the fake's thalamus.cmd leaves its python holding the pipes")
def test_status_times_out(fake):
    _scenario(fake, hang_url=True)
    began = time.monotonic()
    assert running_url(fake) is None
    assert time.monotonic() - began < 4


def test_start_returns_the_url(fake, tmp_path):
    config = tmp_path / "inst" / "spine.toml"
    logs = tmp_path / "inst" / "logs"
    url = start(fake, config, logs)
    state = _state(fake)
    assert url == state["url"] == running_url(fake)
    assert state["argv"] == ["app", "--include", str(config), "--no-browser"]
    assert "started" in (logs / LOG_NAME).read_text(encoding="utf-8")
    if sys.platform != "win32":                     # detached: a session of its own
        assert os.getsid(state["pid"]) == state["pid"] != os.getsid(0)


def test_start_appends_to_the_log(fake, tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / LOG_NAME).write_text("an earlier run\n", encoding="utf-8")
    start(fake, tmp_path / "spine.toml", logs)
    assert (logs / LOG_NAME).read_text(encoding="utf-8").startswith("an earlier run\n")


def _old_log(logs: Path) -> None:
    """A thalamus.log in `logs` with 30 lines of earlier runs."""
    logs.mkdir()
    (logs / LOG_NAME).write_text("".join(f"old line {i}\n" for i in range(30)),
                                 encoding="utf-8")


def test_start_failure_returns_what_this_start_wrote(fake, tmp_path):
    # The log's lines of earlier runs are not this start's: they are not shown.
    _scenario(fake, fail_start=True)
    logs = tmp_path / "logs"
    _old_log(logs)
    began = time.monotonic()
    with pytest.raises(ThalamusError) as exc:
        start(fake, tmp_path / "spine.toml", logs)
    assert time.monotonic() - began < 10         # it ended: no wait for START_TIMEOUT
    assert str(exc.value) == "fake thalamus: cannot start"
    assert (logs / LOG_NAME).read_text(encoding="utf-8").startswith("old line 0\n")


class _Ended:
    """A started process that has ended (exit 1) without a running app."""

    def poll(self):
        return 1

    def wait(self):
        return 1


def test_start_failure_shows_at_most_its_last_20_lines(tmp_path, monkeypatch):
    logs = tmp_path / "logs"
    _old_log(logs)

    def popen(argv, *, stdout, **kwargs):       # a start that writes 30 lines and ends
        stdout.write("".join(f"new line {i}\n" for i in range(30)).encode())
        stdout.flush()
        return _Ended()

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(thalamus, "running_url", lambda exe: None)
    with pytest.raises(ThalamusError) as exc:
        start(tmp_path / EXE_NAME, tmp_path / "spine.toml", logs)
    assert str(exc.value).splitlines() == [f"new line {i}" for i in range(10, 30)]


def test_start_gives_up_after_the_timeout(fake, tmp_path, monkeypatch):
    _scenario(fake, hang_url=True)
    monkeypatch.setattr(thalamus, "STATUS_TIMEOUT", 0.5)
    monkeypatch.setattr(thalamus, "START_TIMEOUT", 1.0)
    with pytest.raises(ThalamusError) as exc:
        start(fake, tmp_path / "spine.toml", tmp_path / "logs")
    assert "started" in str(exc.value)


def test_start_of_a_missing_program(tmp_path):
    with pytest.raises(ThalamusError, match="cannot start"):
        start(tmp_path / EXE_NAME, tmp_path / "spine.toml", tmp_path / "logs")


def test_start_names_a_logs_folder_it_cannot_create(fake, tmp_path):
    logs = tmp_path / "logs"
    logs.write_text("a file in the way", encoding="utf-8")
    with pytest.raises(ThalamusError) as exc:
        start(fake, tmp_path / "spine.toml", logs)
    assert str(exc.value).startswith(f"cannot create {logs}: ")
    assert not (fake.parent / "running.json").exists()


# --- the start on Windows, with a stand-in for Popen ------------------------------------------

DETACHED, GROUP, BREAKAWAY, NO_WINDOW = 0x8, 0x200, 0x1000000, 0x8000000
URL = "http://127.0.0.1:47300/start"


class _Process:
    """A started process as start() uses it (poll, and wait in its reaper thread)."""

    def poll(self):
        return None

    def wait(self):
        return 0


@pytest.fixture
def windows(tmp_path, monkeypatch):
    """start() as on Windows (tmp_path is made before): `calls` lists the creationflags of each
    Popen and `kwargs` its other keyword arguments, a call with flags in `refuse` raises
    OSError, and Thalamus answers `app --url` at once."""
    win = SimpleNamespace(calls=[], kwargs=[], refuse=set(), exe=tmp_path / "thalamus.exe",
                          config=tmp_path / "spine.toml", logs=tmp_path / "logs")

    def popen(argv, *, creationflags, **kwargs):
        win.calls.append(creationflags)
        win.kwargs.append(kwargs)
        if creationflags in win.refuse:
            raise PermissionError(13, "Access is denied")
        return _Process()

    monkeypatch.setattr(sys, "platform", "win32")
    for name, value in (("DETACHED_PROCESS", DETACHED), ("CREATE_NEW_PROCESS_GROUP", GROUP),
                        ("CREATE_BREAKAWAY_FROM_JOB", BREAKAWAY), ("CREATE_NO_WINDOW", NO_WINDOW)):
        monkeypatch.setattr(subprocess, name, value, raising=False)
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(thalamus, "running_url", lambda exe: URL)
    return win


def _detached_output(windows, kwargs: dict) -> None:
    """`kwargs` (of a Popen) start the child without input, its output and errors into the log."""
    assert kwargs["stdin"] == subprocess.DEVNULL
    assert kwargs["stdout"].name == str(windows.logs / LOG_NAME)
    assert kwargs["stderr"] == subprocess.STDOUT


def test_windows_start_breaks_away_from_the_job(windows):
    # Without DETACHED_PROCESS: thalamus.exe is uv's console launcher, and its python child
    # would get a console window of its own, whose closing ends Thalamus.
    assert start(windows.exe, windows.config, windows.logs) == URL
    assert windows.calls == [NO_WINDOW | GROUP | BREAKAWAY]
    [kwargs] = windows.kwargs
    _detached_output(windows, kwargs)


def test_windows_start_within_a_job_that_allows_no_breakaway(windows):
    windows.refuse.add(NO_WINDOW | GROUP | BREAKAWAY)
    assert start(windows.exe, windows.config, windows.logs) == URL
    assert windows.calls == [NO_WINDOW | GROUP | BREAKAWAY, NO_WINDOW | GROUP]
    for kwargs in windows.kwargs:
        _detached_output(windows, kwargs)


def test_breakaway_fallback_is_logged(windows, caplog):
    # Within the job, Thalamus may end with Spine: the log says so.
    windows.refuse.add(NO_WINDOW | GROUP | BREAKAWAY)
    with caplog.at_level("WARNING", logger="spine_app.thalamus"):
        start(windows.exe, windows.config, windows.logs)
    [record] = [r for r in caplog.records if r.name == "spine_app.thalamus"]
    assert record.levelname == "WARNING"
    assert "may end with Spine" in record.getMessage()
    assert "Access is denied" in record.getMessage()


def test_breakaway_logs_nothing(windows, caplog):
    with caplog.at_level("WARNING", logger="spine_app.thalamus"):
        start(windows.exe, windows.config, windows.logs)
    assert [r for r in caplog.records if r.name == "spine_app.thalamus"] == []


def test_windows_start_that_fails_both_ways(windows):
    windows.refuse.update({NO_WINDOW | GROUP | BREAKAWAY, NO_WINDOW | GROUP})
    with pytest.raises(ThalamusError, match="cannot start .*Access is denied"):
        start(windows.exe, windows.config, windows.logs)
    assert len(windows.calls) == 2


def test_ensure_running_starts_one_when_none_runs(fake, tmp_path):
    config, logs = tmp_path / "spine.toml", tmp_path / "logs"
    url = ensure_running(fake, config, logs)
    assert url == running_url(fake)
    assert _starts(fake) == 1 and _handovers(fake) == []


def test_ensure_running_hands_the_include_to_a_running_one(fake, tmp_path):
    # One that runs already (say, started by hand without Spine's spine.toml) still gets
    # `app --include <spine.toml>`, which it takes over: Spine's wikis are seen. No second one.
    url = start(fake, tmp_path / "by hand.toml", tmp_path / "logs")
    pid = _state(fake)["pid"]
    config = tmp_path / "spine.toml"
    assert ensure_running(fake, config, tmp_path / "logs") == url
    assert _handovers(fake) == [["app", "--include", str(config), "--no-browser"]]
    assert _starts(fake) == 1 and _state(fake)["pid"] == pid
    assert "handed over" in (tmp_path / "logs" / LOG_NAME).read_text(encoding="utf-8")


def test_fake_hands_over_like_thalamus(fake, tmp_path):
    # The fake's own contract: a second `app --include` while one runs ends at once with 0
    # and leaves the running one alone.
    start(fake, tmp_path / "spine.toml", tmp_path / "logs")
    before = _state(fake)
    done = subprocess.run([str(fake), "app", "--include", str(tmp_path / "other.toml"),
                           "--no-browser"], capture_output=True, text=True, timeout=10)
    assert (done.returncode, done.stdout.strip()) == (0, "handed over")
    assert _state(fake) == before and _starts(fake) == 1
    assert running_url(fake) == before["url"]


def test_stop(fake, tmp_path):
    start(fake, tmp_path / "spine.toml", tmp_path / "logs")
    assert stop(fake) is True
    assert running_url(fake) is None
    assert not (fake.parent / "running.json").exists()


@pytest.mark.skipif(sys.platform == "win32",
                    reason="_alive needs os.kill(pid, 0), which ends the process on Windows")
def test_stop_ends_the_process(fake, tmp_path):
    start(fake, tmp_path / "spine.toml", tmp_path / "logs")
    pid = _state(fake)["pid"]
    stop(fake)
    deadline = time.monotonic() + 5
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(pid)


def test_stop_when_none_runs_does_nothing(fake):
    _scenario(fake, fail_quit=True)                 # --quit would fail: it is not called
    assert stop(fake) is False
    assert not (fake.parent / "quit").exists()


def test_stop_failure_carries_the_output(fake, tmp_path):
    start(fake, tmp_path / "spine.toml", tmp_path / "logs")
    _scenario(fake, fail_quit=True)
    with pytest.raises(ThalamusError, match="fake thalamus: cannot quit"):
        stop(fake)


def test_stop_failure_without_output_names_the_exit_code(fake, tmp_path):
    start(fake, tmp_path / "spine.toml", tmp_path / "logs")
    _scenario(fake, silent_fail_quit=True)
    with pytest.raises(ThalamusError) as exc:
        stop(fake)
    assert str(exc.value) == "exit 3"


@pytest.mark.parametrize("outcome", ["started", "failed", "crashed"])
def test_start_in_background_is_starting_until_it_ended(monkeypatch, tmp_path, caplog, outcome):
    # Until ensure_running has ended, also by an error, starting() is True and wait_for_start
    # waits; afterwards it says so in the log when the start failed.
    release, began = threading.Event(), threading.Event()

    def ensure(*args):
        began.set()
        release.wait(10)
        if outcome == "failed":
            raise ThalamusError("fake thalamus: cannot start")
        if outcome == "crashed":
            raise RuntimeError("boom")
        return "http://127.0.0.1:47300/start"

    monkeypatch.setattr(thalamus, "ensure_running", ensure)
    assert not thalamus.starting()
    thalamus.start_in_background(tmp_path / EXE_NAME, tmp_path / "spine.toml", tmp_path)
    assert thalamus.starting()                  # at once, before the thread ran
    assert began.wait(5)
    began_waiting = time.monotonic()
    thalamus.wait_for_start(0.3)
    assert time.monotonic() - began_waiting >= 0.25 and thalamus.starting()
    release.set()
    thalamus.wait_for_start(5)
    assert not thalamus.starting()
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert warnings == {"started": [],
                        "failed": ["cannot start Thalamus: fake thalamus: cannot start"],
                        "crashed": ["cannot start Thalamus"]}[outcome]
