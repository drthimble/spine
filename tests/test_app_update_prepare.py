"""spine_app.update_prepare: what Spine does of an update while it still runs. The apps are fakes,
GitHub is a function, and the helper is only written down, except in one test, where it runs with
the fakes of tests/fake_update.py."""
import hashlib
import io
import json
import logging
import os
import stat
import sys
import threading
import zipfile
from contextlib import nullcontext, suppress
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError, URLError

import pytest

from spine_app import backup_list, update_data, update_prepare
from spine_app.actions import Busy, Held, Runner
from spine_app.instance import open_instance
from spine_app.release_check import Release
from spine_app.update_data import HELPERS
from spine_app.update_helper import _only_one
from spine_app.update_prepare import (MB, Update, can_update, clear_result,
                                      read_result)
from tests import fake_update
from tests.app_helpers import BASE, FAKE, OWN, PORT, in_english, log_in, wait_until

OLD, NEW = "26l30o11", "27a14p20"
TOP = f"DrThimble-{NEW}"
INSTALLERS = ("install.sh", "install.ps1")
CONSTRAINTS = tuple(f"{app}-constraints.txt" for app in fake_update.PROGRAMS)
ICONS = ("drthimble.icns", "drthimble-night.icns", "drthimble.ico", "drthimble-night.ico")


def wheel(app, build):
    return f"drthimble_{app}-2.0.0+{build}-py3-none-any.whl"


def package(build=NEW):
    """The files of a zip, {name within its folder: content}."""
    return {**dict.fromkeys(INSTALLERS, b"#!/bin/sh\n"),
            **dict.fromkeys((*CONSTRAINTS, *ICONS), b""),
            **{wheel(app, build): app.encode() for app in fake_update.PROGRAMS}}


def zipped(files, top=f"{TOP}/"):
    """A zip of `files`; a name may also be a ZipInfo."""
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w") as archive:
        if top:
            archive.writestr(top, b"")
        for name, data in files.items():
            archive.writestr(top + name if isinstance(name, str) else name, data)
    return content.getvalue()


def release_of(content, **changes):
    return Release(**{"build": NEW, "notes": "", "sha256": hashlib.sha256(content).hexdigest(),
                      "size": len(content), **changes})


class Helper:
    """In place of the helper's process: runs until `end`."""

    def __init__(self):
        self.calls, self.ended, self.code = [], threading.Event(), 1
        self.failure, self.says = None, b""

    def spawn(self, argv, log, title):
        if self.failure:
            raise self.failure
        self.calls.append(argv)
        log.write(self.says)
        return self

    def wait(self):
        self.ended.wait()
        return self.code


class World:
    """The user's own instance in a home of its own, with two fake companions."""

    def __init__(self, root, monkeypatch):
        self.root, self.monkeypatch = root, monkeypatch
        for name in ("HOME", "USERPROFILE", "LOCALAPPDATA"):
            monkeypatch.setenv(name, str(root))
        monkeypatch.setenv("XDG_DATA_HOME", str(root / "data"))
        monkeypatch.setenv("PATH", str(root / "bin"))           # no program of this computer
        self.bin = root / "bin"
        self.bin.mkdir()
        self.spine = self.bin / ("spine-app.exe" if os.name == "nt" else "spine-app")
        self.spine.touch()
        monkeypatch.setattr(sys, "argv", [str(self.spine)])
        monkeypatch.setattr(backup_list, "_build", lambda: OLD)
        self.instance = open_instance(None)
        self.updates = self.instance.updates_dir
        (self.instance.home / "spine.db").write_bytes(b"x" * 1000)
        kept = self.updates / "installer"
        kept.mkdir(parents=True)
        for name, data in package(OLD).items():
            (kept / name).write_bytes(data)
        (kept / "build.txt").write_text(f"{OLD}\n", encoding="utf-8")
        self.thalamus_db = root / "thalamus.db"
        self.thalamus_db.write_bytes(b"x" * 500)
        self.lists = {"thalamus": self.listed(databases=[str(self.thalamus_db)]),
                      "colli": self.listed()}
        for name in self.lists:
            self.companion(name)
        self.tool("git", "git version 2")
        self.tool("uv", "uv 0.13.0 (abc 2026-12-17)")
        self.content = zipped(package())
        self.release = release_of(self.content)
        self.requests = []
        self.helper = Helper()
        self.runner = Runner(self.instance.config_path, self.instance.logs_dir,
                             command=(sys.executable, str(FAKE)))
        self.update = Update(self.instance, self.runner, urlopen=self.urlopen,
                             spawn=self.helper.spawn)

    @staticmethod
    def listed(**changes):
        return {"version": 1, "build": OLD, "databases": [], "files": [], "folders": [], **changes}

    def find(self, name):
        return fake_update.launcher(self.bin, name)

    def companion(self, name, *, code=0, says=None, warns=""):
        """A program `name` that answers `app --backup-list`, and fails for anything else."""
        says = json.dumps(self.lists[name]) if says is None else says
        script = self.root / f"{name}.py"
        script.write_text(
            f"import sys\nif sys.argv[1:] != ['app', '--backup-list']: sys.exit(9)\n"
            f"sys.stdout.write({says!r})\nsys.stderr.write({warns!r})\nsys.exit({code})\n",
            encoding="utf-8")
        path = self.find(name)
        path.write_text(f'@"{sys.executable}" "{script}" %*\n' if os.name == "nt" else
                        f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        path.chmod(0o755)

    def tool(self, name, says, folder=None):
        path = fake_update.launcher(folder or self.bin, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"@echo {says}\n" if os.name == "nt" else f"#!/bin/sh\necho '{says}'\n",
                        encoding="utf-8")
        path.chmod(0o755)
        return path

    def urlopen(self, request, timeout):
        self.requests.append(request)
        return io.BytesIO(self.content)

    def start(self, release=None):
        self.update.start(release or self.release, self.updates / "backup-x", "<p>help</p>")

    def fails(self, release=None):
        """The error the preparation ends with: nothing started, nothing left, no hold."""
        self.start(release)
        wait_until(lambda: not self.update.running)
        wait_until(self.free)
        assert self.helper.calls == [] and not (self.updates / "new").exists()
        assert self.update.error is not None
        return self.update.error

    def started(self, release=None):
        """The command that started the helper."""
        self.start(release)
        wait_until(lambda: self.helper.calls or not self.update.running)
        assert self.update.error is None
        return self.helper.calls[0]

    def free(self):
        with suppress(Busy), self.runner.hold("a test"):
            return True
        return False

    def write_state(self, **state):
        state = {"step": "quit", "error": None, "restore": None, "to": NEW,
                 "at": "2027-01-14T12:00:00+00:00", **state}
        (self.updates / "state.json").write_text(json.dumps(state), encoding="utf-8")


@pytest.fixture
def world(tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch)
    yield world
    world.helper.ended.set()
    world.runner.shutdown()
    wait_until(lambda: not world.update.running)


# --- ready ------------------------------------------------------------------------------------

def test_everything_is_ready_before_the_helper_starts(world):
    command = world.started()
    new = world.updates / "new"
    assert command == [sys._base_executable, "-I", str(new / "update_helper.py"), "update",
                       str(new / "plan.json")]
    plan = json.loads((new / "plan.json").read_text(encoding="utf-8"))
    own = plan["lists"].pop("spine")
    programs = {app: Path(path) for app, path in plan.pop("programs").items()}
    assert programs == {"spine": world.spine, "thalamus": world.find("thalamus"),
                        "colliculus": world.find("colli")}
    assert own["databases"] == [str((world.instance.home / "spine.db").resolve())]
    assert plan == {
        "version": 1, "from": dict.fromkeys(("spine", "thalamus", "colliculus"), OLD), "to": NEW,
        "updates": str(world.updates), "backup": str(world.updates / "backup-x"),
        "installer": str(new / TOP),
        "lists": {"thalamus": world.lists["thalamus"], "colliculus": world.lists["colli"]}}
    assert (new / "RESTORE.html").read_text(encoding="utf-8") == "<p>help</p>"
    for name in HELPERS:
        source = Path(update_data.__file__).with_name(name)
        assert (new / name).read_bytes() == source.read_bytes()
    assert {path.name: path.read_bytes() for path in (new / TOP).iterdir()} == package()
    assert not (world.updates / "backup-x").exists()
    assert world.update.running
    [request] = world.requests
    assert request.full_url == world.release.zip_url


def test_the_updates_are_the_users_alone(world):
    world.updates.chmod(0o755)
    world.started()
    assert stat.S_IMODE(world.updates.stat().st_mode) == 0o700


def test_what_an_earlier_try_left_is_gone(world):
    (world.updates / "new").mkdir()
    (world.updates / "new" / "old").touch()
    world.started()
    assert not (world.updates / "new" / "old").exists()


def test_a_warning_of_an_app_goes_into_the_log(world, caplog):
    world.companion("thalamus", warns="not in the backup: /elsewhere/key")
    world.started()
    assert "Thalamus --backup-list: not in the backup: /elsewhere/key" in caplog.text


# --- what is installed ------------------------------------------------------------------------

def test_without_git_or_uv_nothing_begins(world, monkeypatch):
    monkeypatch.setattr(update_prepare, "HOMEBREW", ())
    git, uv = (fake_update.launcher(world.bin, name) for name in ("git", "uv"))
    git.unlink()
    error = world.fails()
    assert error.code == "tools" and "git" in error.detail
    world.tool("git", "")
    uv.unlink()
    error = world.fails()
    assert error.code == "tools" and "uv is missing" in error.detail and world.requests == []


@pytest.mark.parametrize("says, good", [
    ("uv 0.12.9 (Homebrew 2026-01-01)", False), ("uv 1.0.0", True), ("no version", True)])
def test_an_old_uv_stops(world, says, good):
    world.tool("uv", says)
    if good:
        world.started()
    else:
        error = world.fails()
        assert error.code == "tools" and "0.12.9" in error.detail and "0.13" in error.detail


@pytest.mark.parametrize("variable, folder", [
    (None, ".local/bin"), (None, ".cargo/bin"), ("UV_INSTALL_DIR", "a"), ("UV_INSTALL_DIR", "a/bin"),
    ("XDG_BIN_HOME", "a"), ("HOMEBREW", "a")])
def test_uv_is_found_where_the_installer_looks(world, monkeypatch, variable, folder):
    fake_update.launcher(world.bin, "uv").unlink()
    monkeypatch.setattr(update_prepare, "HOMEBREW",
                        (str(world.root / "a"),) if variable == "HOMEBREW" else ())
    if variable:
        monkeypatch.setenv(variable, str(world.root / "a"))
    world.tool("uv", "uv 0.14.0", world.root / folder)
    world.started()


def test_mixed_builds_stop(world):
    world.lists["colli"]["build"] = "26l01a00"
    world.companion("colli")
    error = world.fails()
    assert error.code == "builds"
    assert "Colliculus 26l01a00" in error.detail and f"the kept installer {OLD}" in error.detail
    assert world.requests == []


def test_a_spine_of_another_build_stops(world, monkeypatch):
    monkeypatch.setattr(backup_list, "_build", lambda: None)
    assert world.fails().code == "builds"


@pytest.mark.parametrize(("answer", "told"), [
    ({"code": 2, "says": "", "warns": "unrecognized arguments: --backup-list"}, "unrecognized"),
    ({"code": 3, "says": ""}, "exit code 3"),
    ({"says": ""}, "Colliculus"),
    ({"says": "[]"}, "Colliculus"),
    ({"says": json.dumps(World.listed(version=2))}, "Colliculus"),
])
def test_an_app_that_gives_no_list_stops(world, answer, told):
    world.companion("colli", **answer)
    error = world.fails()
    assert error.code == "list" and "Colliculus" in error.detail and told in error.detail


def test_an_app_that_is_not_installed_stops(world):
    world.find("thalamus").unlink()
    error = world.fails()
    assert (error.code, error.detail) == ("list", "Thalamus is not installed")


def test_an_app_that_does_not_answer_stops(world, monkeypatch):
    monkeypatch.setattr(update_prepare, "LIST_TIMEOUT", 0.2)
    # Short: on Windows the timeout ends the fake's .cmd alone, and its Python is waited for. (The
    # real programs are uv's launchers, which take their Python with them.)
    (world.root / "thalamus.py").write_text("import time\ntime.sleep(3)\n", encoding="utf-8")
    error = world.fails()
    assert error.code == "list" and "Thalamus: TimeoutExpired" in error.detail


def test_a_spine_toml_that_cannot_be_used_stops(world):
    world.instance.config_path.write_text("db = ", encoding="utf-8")
    error = world.fails()
    assert error.code == "list" and "Spine" in error.detail


# --- space ------------------------------------------------------------------------------------

def test_too_little_space_stops(world, monkeypatch):
    folder = world.root / "folder"
    (folder / "sub").mkdir(parents=True)
    (folder / "sub" / "file").write_bytes(b"x" * 300)
    (folder / "link").symlink_to(world.root, target_is_directory=True)
    world.lists["thalamus"]["folders"] = [str(folder)]
    world.companion("thalamus")
    config = world.instance.config_path.stat().st_size
    wikis = world.instance.home / "wikis"
    assert not wikis.exists()
    need = 2 * (1000 + config + 500 + 300) + 200 * MB
    asked = []

    def free(amount):
        def disk_usage(path):
            asked.append(Path(path))
            return SimpleNamespace(free=amount)
        monkeypatch.setattr(update_prepare.shutil, "disk_usage", disk_usage)

    free(need - 1)
    error = world.fails()
    assert error.code == "space" and "200 MB" in error.detail
    assert asked == [world.updates] and world.requests == []
    free(need)
    world.started()


# --- the download -----------------------------------------------------------------------------

def test_a_wrong_checksum_stops(world):
    assert world.fails(release_of(world.content, sha256="0" * 64)).code == "checksum"


@pytest.mark.parametrize("change", [1, -1])
def test_a_download_cut_short_stops(world, change):
    """Or one that is longer than GitHub says."""
    size = len(world.content) + change
    assert world.fails(release_of(world.content, size=size)).code == "download"


@pytest.mark.parametrize(("failure", "told"), [
    (HTTPError("https://example.com", 404, "gone", None, None), "HTTP Error 404: gone"),
    (URLError(ConnectionRefusedError(61, "Connection refused")), "Connection refused"),
    (TimeoutError("timed out"), "timed out"), (ValueError("no address"), "no address")])
def test_a_download_that_fails_says_why(world, failure, told):
    def urlopen(request, timeout):
        raise failure

    world.update._urlopen = urlopen
    error = world.fails()
    assert error.code == "download" and told in error.detail


def test_a_download_that_breaks_off_stops(world):
    class Broken(io.BytesIO):
        def read(self, size=-1):
            if self.tell():
                raise ConnectionResetError(54, "Connection reset by peer")
            return super().read(10)

    world.update._urlopen = lambda request, timeout: Broken(world.content)
    assert world.fails().code == "download"


def test_a_log_that_cannot_be_written_stops(world):
    (world.instance.logs_dir / "update.log").mkdir()
    assert world.fails().code == "write"


def test_without_a_stand_in_only_https_is_followed(world, monkeypatch):
    handlers = []

    def build_opener(*given):
        handlers.extend(given)
        return SimpleNamespace(open=world.urlopen)

    monkeypatch.setattr(update_prepare.urllib.request, "build_opener", build_opener)
    world.update._urlopen = None
    world.started()
    assert handlers == [update_prepare.HttpsOnly]


# --- the zip ----------------------------------------------------------------------------------

def test_a_file_that_is_no_zip_is_refused(world):
    world.content = b"<html>"
    assert world.fails(release_of(world.content)).code == "zip"


# --- one at a time ----------------------------------------------------------------------------

def test_a_run_and_an_update_exclude_each_other(world):
    from spine_app.web import create_app
    from spine_app.web.state import EXTENSION
    (world.root / "chats").mkdir()
    world.instance.config_path.write_text(
        f'db = "spine.db"\n[[sources]]\nformat = "claude-code"\n'
        f"path = '{world.root / 'chats'}'\n", encoding="utf-8")
    go = threading.Event()
    job = world.runner.start("a run", lambda job: go.wait() and None)
    with pytest.raises(Busy) as refused:
        world.start()
    assert not isinstance(refused.value, Held) and not world.update.running
    go.set()
    job.wait()

    world.started()
    app = create_app(world.instance, secret="s", port=PORT, shutdown=lambda: None,
                     runner=world.runner)
    assert isinstance(app.extensions[EXTENSION].update, Update)
    client = in_english(log_in(app.test_client(), "s"))
    response = client.post(f"{BASE}/update", headers=OWN, follow_redirects=True)
    assert "Another short action" in response.get_data(as_text=True)
    assert world.runner.current() is job


def test_a_second_start_is_refused(world):
    world.started()
    with pytest.raises(Held):
        world.start()
    assert world.update.running and len(world.helper.calls) == 1


def test_an_update_beside_a_helper_is_refused(world):
    (world.updates / "new").mkdir()
    with _only_one(world.updates), pytest.raises(Held):
        world.start()
    assert (world.updates / "new").exists() and world.free() and not world.update.running


# --- how it ends ------------------------------------------------------------------------------

def test_the_hold_ends_when_the_helper_gives_up(world):
    world.started()
    assert not world.free()
    world.write_state(status="aborted", step="quit", error="Thalamus did not stop.")
    world.helper.ended.set()
    wait_until(world.free)
    assert (world.update.running, world.update.error) == (False, None)
    assert read_result(world.updates).status == "aborted"
    assert not (world.updates / "new").exists()


def test_a_helper_that_ends_without_a_word_is_an_error(world):
    world.started()
    world.helper.ended.set()
    wait_until(world.free)
    assert (world.update.error.code, world.update.error.detail) == (
        "write", f"The update ended at once (exit code 1): {world.instance.logs_dir / 'update.log'}")


def test_what_a_quit_left_of_a_download_is_removed_at_the_next_start(world):
    new = world.updates / "new"
    (new / "DrThimble").mkdir(parents=True)
    with _only_one(world.updates):
        update_prepare.remove_new(world.updates)
        assert new.exists()
    update_prepare.remove_new(world.updates)
    assert not new.exists() and (world.updates / "installer").exists()
    update_prepare.remove_new(world.updates / "nowhere")


def test_nothing_is_removed_under_a_helper(world):
    world.started()
    with _only_one(world.updates):
        world.helper.ended.set()
        wait_until(world.free)
        assert (world.updates / "new" / "plan.json").exists()


def test_a_helper_that_cannot_start_is_an_error(world):
    world.helper.failure = PermissionError(13, "Permission denied")
    error = world.fails()
    assert error.code == "write" and "Permission denied" in error.detail


def test_what_nobody_foresaw_is_an_error_too(world, monkeypatch, caplog):
    def broken(*args):
        raise RuntimeError("a bug")

    monkeypatch.setattr(update_prepare, "_check_space", broken)
    with caplog.at_level(logging.ERROR):
        error = world.fails()
    assert (error.code, error.detail) == ("write", "RuntimeError: a bug")
    assert "Traceback" in caplog.text


def test_a_new_start_forgets_the_last_error(world):
    world.fails(release_of(world.content, sha256="0" * 64))
    world.started()
    assert world.update.error is None


@pytest.mark.parametrize("fault", [None, "installer_fails"])
def test_the_helper_understands_what_was_prepared(tmp_path, monkeypatch, fault):
    """With the real helper, and the fakes of the apps and the installers."""
    root = tmp_path / "world"
    (root / "faults").mkdir(parents=True)
    (root / "old").write_text(OLD, encoding="utf-8")
    (root / "new").write_text(NEW, encoding="utf-8")
    (root / "spine.running").touch()
    if fault:
        (root / "faults" / fault).touch()
    for app in fake_update.PROGRAMS:
        (root / f"{app}.build").write_text(OLD, encoding="utf-8")
        fake_update.write_launcher(root, app)
    home = root / "instance"
    fake_update.write_installer(root, home / "updates" / "installer", OLD)
    fake_update.write_installer(root, root / TOP, NEW)
    for folder, build in ((home / "updates" / "installer", OLD), (root / TOP, NEW)):
        for app in fake_update.PROGRAMS:
            (folder / wheel(app, build)).touch()
        for name in (*CONSTRAINTS, *ICONS):
            (folder / name).touch()
    instance = open_instance(None, home=home)
    monkeypatch.setattr(update_prepare, "locate_instance", lambda config: instance)
    monkeypatch.setattr(backup_list, "_build", lambda: OLD)
    monkeypatch.setattr(sys, "argv", [str(fake_update.launcher(root / "bin", "spine-app"))])
    monkeypatch.setenv("PATH", os.pathsep.join((str(root / "bin"), os.environ["PATH"])))
    content = zipped({path.name: path.read_bytes() for path in (root / TOP).iterdir()})
    runner = Runner(instance.config_path, instance.logs_dir)
    update = Update(instance, runner, urlopen=lambda request, timeout: io.BytesIO(content))
    backup = instance.updates_dir / f"backup-{NEW}"
    update.start(release_of(content), backup, "<p>help</p>")
    wait_until(lambda: not update.running, timeout=90)
    assert update.error is None
    result = read_result(instance.updates_dir)
    assert (result.status, result.new) == ("restored" if fault else "updated", NEW)
    assert (backup / "RESTORE.html").exists() is not bool(fault)
    assert not (instance.updates_dir / "new").exists()
    assert (root / "colliculus.build").read_text(encoding="utf-8") == (OLD if fault else NEW)


# --- the result -------------------------------------------------------------------------------

@pytest.mark.parametrize(("step", "status"), [
    ("quit", "aborted"), ("backup", "aborted"), ("install", "interrupted"),
    ("check", "interrupted"), ("restore", "interrupted"), ("reinstall", "interrupted"),
    ])
def test_the_result_of_a_helper_that_died(world, step, status):
    world.write_state(status="running", step=step)
    with _only_one(world.updates):
        assert read_result(world.updates).status == "running"
    assert read_result(world.updates).status == status


def test_a_helper_that_ends_meanwhile_did_not_die(world, monkeypatch):
    world.write_state(status="running", step="check")

    def ends(updates):
        world.write_state(status="updated")
        return False

    monkeypatch.setattr(update_prepare, "helper_runs", ends)
    assert read_result(world.updates).status == "updated"


def test_a_result_has_all_the_helper_says(world):
    assert read_result(world.updates) is None
    world.write_state(status="restored", step="restore", error="x", restore=["python", "-I"], to=NEW, at="2027-01-14T12:00:00+00:00")
    result = read_result(world.updates)
    assert (result.status, result.step, result.error) == ("restored", "restore", "x")
    assert (result.restore, result.new) == (["python", "-I"], NEW)
    assert result.at.isoformat() == "2027-01-14T12:00:00+00:00"
    clear_result(world.updates)
    assert read_result(world.updates) is None
    clear_result(world.updates)


def test_a_result_is_not_forgotten_while_a_helper_writes_it(world):
    world.write_state(status="running", step="install")
    with _only_one(world.updates):
        clear_result(world.updates)
        assert read_result(world.updates).status == "running"


@pytest.mark.parametrize("change", [
    None, "instance", "checksum", "installer", "failed", "interrupted", "helper", "aborted"])
def test_can_update(world, tmp_path, change):
    instance, release, held = world.instance, world.release, nullcontext()
    if change == "instance":
        (tmp_path / "other").mkdir()
        (tmp_path / "other" / "spine.toml").touch()
        instance = open_instance(str(tmp_path / "other" / "spine.toml"))
        (instance.updates_dir / "installer").mkdir(parents=True)
        (instance.updates_dir / "installer" / "build.txt").write_text(OLD, encoding="utf-8")
    elif change == "checksum":
        release = release_of(world.content, sha256=None)
    elif change == "installer":
        (world.updates / "installer" / "build.txt").write_text(NEW, encoding="utf-8")
    elif change == "helper":
        held = _only_one(world.updates)
    elif change == "interrupted":
        world.write_state(status="running", step="install")
    elif change:
        world.write_state(status=change)
    with held:
        assert can_update(instance, OLD, release) is (change not in ("instance", "checksum", "installer", "helper"))
    assert world.helper.calls == []
