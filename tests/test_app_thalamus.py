"""spine_app.thalamus: finding Thalamus next to the app or on PATH, and the calls of its app's
contract (`thalamus app --include … --no-browser`, `--url`, `--quit`), here against
tests/app_fake_thalamus.py. Every fake a test starts is stopped at the test's end."""
import json
import os
import shutil
import signal
import sys
import time
from pathlib import Path

import pytest

from spine_app import thalamus
from spine_app.thalamus import (LOG_NAME, ThalamusError, ensure_running, find_thalamus,
                                running_url, start, stop)

FAKE = Path(__file__).resolve().parent / "app_fake_thalamus.py"
EXE_NAME = "thalamus.exe" if sys.platform == "win32" else "thalamus"


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


@pytest.fixture
def fake(tmp_path):
    """The launcher of a fake Thalamus in a folder of its own (the fake keeps its state there);
    a fake still running at the end is asked to quit, then killed."""
    folder = tmp_path / "fake"
    folder.mkdir()
    script = folder / FAKE.name
    shutil.copy(FAKE, script)
    if sys.platform == "win32":
        exe = folder / "thalamus.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
    else:
        exe = folder / "thalamus"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n',
                       encoding="utf-8")
        exe.chmod(0o755)
    yield exe
    running = folder / "running.json"
    if running.exists():
        pid = json.loads(running.read_text(encoding="utf-8"))["pid"]
        (folder / "quit").touch()
        deadline = time.monotonic() + 5
        while _alive(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        if _alive(pid):
            os.kill(pid, signal.SIGKILL if hasattr(signal, "SIGKILL") else signal.SIGTERM)


def _scenario(exe: Path, **scenario) -> None:
    (exe.parent / "fake_thalamus.json").write_text(json.dumps(scenario), encoding="utf-8")


def _state(exe: Path) -> dict:
    return json.loads((exe.parent / "running.json").read_text(encoding="utf-8"))


def _starts(exe: Path) -> int:
    starts = exe.parent / "starts.log"
    return len(starts.read_text(encoding="utf-8").splitlines()) if starts.exists() else 0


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


def test_start_failure_returns_the_log_tail(fake, tmp_path):
    _scenario(fake, fail_start=True)
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / LOG_NAME).write_text("".join(f"old line {i}\n" for i in range(30)),
                                 encoding="utf-8")
    began = time.monotonic()
    with pytest.raises(ThalamusError) as exc:
        start(fake, tmp_path / "spine.toml", logs)
    assert time.monotonic() - began < 10         # it ended: no wait for START_TIMEOUT
    lines = str(exc.value).splitlines()
    assert lines[-1] == "fake thalamus: cannot start"
    assert len(lines) == 20 and lines[0] == "old line 11"


def test_start_gives_up_after_the_timeout(fake, tmp_path, monkeypatch):
    _scenario(fake, hang_url=True)
    monkeypatch.setattr(thalamus, "STATUS_TIMEOUT", 0.5)
    monkeypatch.setattr(thalamus, "START_TIMEOUT", 1.0)
    with pytest.raises(ThalamusError) as exc:
        start(fake, tmp_path / "spine.toml", tmp_path / "logs")
    assert "started" in str(exc.value)


def test_start_of_a_missing_program(tmp_path):
    with pytest.raises(ThalamusError):
        start(tmp_path / EXE_NAME, tmp_path / "spine.toml", tmp_path / "logs")


def test_ensure_running_does_not_start_twice(fake, tmp_path):
    config, logs = tmp_path / "spine.toml", tmp_path / "logs"
    url = ensure_running(fake, config, logs)
    assert _starts(fake) == 1
    assert ensure_running(fake, config, logs) == url
    assert _starts(fake) == 1


def test_stop(fake, tmp_path):
    start(fake, tmp_path / "spine.toml", tmp_path / "logs")
    pid = _state(fake)["pid"]
    stop(fake)
    assert running_url(fake) is None
    deadline = time.monotonic() + 5
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(pid)


def test_stop_when_none_runs_does_nothing(fake):
    _scenario(fake, fail_quit=True)                 # --quit would fail: it is not called
    stop(fake)
    assert not (fake.parent / "quit").exists()


def test_stop_failure_carries_the_output(fake, tmp_path):
    start(fake, tmp_path / "spine.toml", tmp_path / "logs")
    _scenario(fake, fail_quit=True)
    with pytest.raises(ThalamusError, match="fake thalamus: cannot quit"):
        stop(fake)
