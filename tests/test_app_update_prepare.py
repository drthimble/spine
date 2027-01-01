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
import time
import urllib.request
import zipfile
from contextlib import nullcontext, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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
from spine_app.update_prepare import (MB, PrepareError, Update, can_update, clear_result,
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

    def urlopen(self, request, timeout):
        self.requests.append(request)
        return io.BytesIO(self.content)

    def start(self, release=None):
        self.update.start(release or self.release)

    def fails(self, release=None):
        """The error the preparation ends with: nothing started, nothing left, no hold."""
        self.start(release)
        wait_until(lambda: self.update.step == "")
        wait_until(self.free)
        assert self.helper.calls == [] and not (self.updates / "new").exists()
        assert self.update.error is not None
        return self.update.error

    def started(self, release=None):
        """The command that started the helper."""
        self.start(release)
        wait_until(lambda: self.helper.calls or self.update.step == "")
        assert self.update.error is None
        return self.helper.calls[0]

    def free(self):
        with suppress(Busy), self.runner.hold("a test"):
            return True
        return False

    def write_state(self, **state):
        (self.updates / "state.json").write_text(json.dumps(state), encoding="utf-8")


@pytest.fixture
def world(tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch)
    yield world
    world.helper.ended.set()
    world.runner.shutdown()
    wait_until(lambda: world.update.step == "")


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
        "updates": str(world.updates), "installer": str(new / TOP),
        "lists": {"thalamus": world.lists["thalamus"], "colliculus": world.lists["colli"]}}
    for name in HELPERS:
        source = Path(update_data.__file__).with_name(name)
        assert (new / name).read_bytes() == source.read_bytes()
    assert {path.name: path.read_bytes() for path in (new / TOP).iterdir()} == package()
    assert not (world.updates / "backup-new").exists()
    assert world.update.step == "helper"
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


@pytest.mark.parametrize("name", ["build.txt", wheel("thalamus", OLD), *INSTALLERS,
                                  "colliculus-constraints.txt"])
def test_without_the_whole_kept_installer_there_is_no_way_back(world, name):
    for each in INSTALLERS if name in INSTALLERS else (name,):
        (world.updates / "installer" / each).unlink()
    assert world.fails().code == "builds"


@pytest.mark.parametrize(("answer", "told"), [
    ({"code": 2, "says": "", "warns": "unrecognized arguments: --backup-list"}, "unrecognized"),
    ({"code": 3, "says": ""}, "exit code 3"),
    ({"says": ""}, "not a list"),
    ({"says": "[]"}, "not a list"),
    ({"says": "[" * 100_000}, "not a list"),
    ({"says": json.dumps(World.listed(version=2))}, "not a list"),
    ({"says": json.dumps(World.listed(files=["relative"]))}, "not a list"),
    ({"says": json.dumps(World.listed(folders=None))}, "not a list"),
    ({"says": json.dumps({k: v for k, v in World.listed().items() if k != "build"})}, "not a list"),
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
    (world.root / "thalamus.py").write_text("import time\ntime.sleep(20)\n", encoding="utf-8")
    error = world.fails()
    assert error.code == "list" and "Thalamus did not say" in error.detail


def test_a_spine_toml_that_cannot_be_used_stops(world):
    world.instance.config_path.write_text("db = ", encoding="utf-8")
    error = world.fails()
    assert error.code == "list" and "Spine" in error.detail


def test_a_listed_path_that_is_gone_stops(world):
    world.thalamus_db.unlink()
    error = world.fails()
    assert error.code == "list" and str(world.thalamus_db) in error.detail


def test_another_instance_than_the_users_own_is_refused(world, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    (other / "spine.toml").write_text('db = "spine.db"\n', encoding="utf-8")
    world.update._instance = open_instance(str(other / "spine.toml"))
    assert world.fails().code == "list"


@pytest.mark.parametrize("where", ["inside", "gone", None])
def test_a_python_the_installer_would_replace_is_refused(world, monkeypatch, where):
    env = world.root / "env"
    (env / "bin").mkdir(parents=True)
    (env / "bin" / "python").symlink_to(sys._base_executable)
    monkeypatch.setattr(sys, "prefix", str(env))
    monkeypatch.setattr(sys, "_base_executable",
                        where and str(env / "bin" / ("python" if where == "inside" else "none")))
    error = world.fails()
    assert error.code == "list" and "Python" in error.detail


@pytest.mark.parametrize("where", ["updates", "updates/backup", "."])
def test_a_listed_path_that_overlaps_the_updates_stops(world, where):
    """The helper refuses it too, but only once Spine is gone."""
    folder = world.instance.home / where
    folder.mkdir(exist_ok=True)
    world.lists["colli"]["folders"] = [str(folder)]
    world.companion("colli")
    error = world.fails()
    assert error.code == "list" and "overlaps" in error.detail
    assert world.requests == []


def while_downloading(world, change):
    def urlopen(request, timeout):
        change()
        return io.BytesIO(world.content)

    world.update._urlopen = urlopen


def test_the_plan_has_what_the_apps_list_after_the_download(world):
    second = world.root / "second.db"

    def change():
        second.write_bytes(b"x")
        world.lists["thalamus"]["databases"].append(str(second))
        world.companion("thalamus")

    while_downloading(world, change)
    world.started()
    plan = json.loads((world.updates / "new" / "plan.json").read_text(encoding="utf-8"))
    assert plan["lists"]["thalamus"]["databases"] == [str(world.thalamus_db), str(second)]


def test_a_build_that_changes_during_the_download_stops(world):
    def change():
        world.lists["colli"]["build"] = "26l01a00"
        world.companion("colli")

    while_downloading(world, change)
    assert world.fails().code == "builds"


def test_space_that_goes_during_the_download_stops(world, monkeypatch):
    while_downloading(world, lambda: monkeypatch.setattr(
        update_prepare.shutil, "disk_usage", lambda path: SimpleNamespace(free=0)))
    assert world.fails().code == "space"


# --- space ------------------------------------------------------------------------------------

def test_too_little_space_stops(world, monkeypatch):
    folder = world.root / "folder"
    (folder / "sub").mkdir(parents=True)
    (folder / "sub" / "file").write_bytes(b"x" * 300)
    (folder / "link").symlink_to(world.root, target_is_directory=True)
    (world.root / "thalamus.db-wal").write_bytes(b"x" * 50)
    world.lists["thalamus"]["folders"] = [str(folder)]
    world.companion("thalamus")
    config = world.instance.config_path.stat().st_size
    wikis = world.instance.home / "wikis"
    assert not wikis.exists()
    need = 2 * (1000 + config + 500 + 50 + 300) + 200 * MB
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


def test_a_release_without_a_checksum_stops(world):
    assert world.fails(release_of(world.content, sha256=None)).code == "checksum"
    assert world.requests == []


@pytest.mark.parametrize("change", [1, -1])
def test_a_download_cut_short_stops(world, change):
    """Or one that is longer than GitHub says."""
    size = len(world.content) + change
    assert world.fails(release_of(world.content, size=size)).code == "download"


@pytest.mark.parametrize("size", [0, 200 * MB + 1])
def test_a_size_that_cannot_be_is_not_downloaded(world, size):
    assert world.fails(release_of(world.content, size=size)).code == "download"
    assert world.requests == []


@pytest.mark.parametrize(("failure", "told"), [
    (HTTPError("https://example.com", 404, "gone", None, None), "HTTP 404"),
    (URLError(ConnectionRefusedError(61, "Connection refused")), "Connection refused"),
    (TimeoutError("timed out"), "timed out"), (ValueError("no address"), "no address")])
def test_a_download_that_fails_says_why(world, failure, told):
    def urlopen(request, timeout):
        raise failure

    world.update._urlopen = urlopen
    error = world.fails()
    assert (error.code, error.detail) == ("download", told)


def test_a_download_that_breaks_off_stops(world):
    class Broken(io.BytesIO):
        def read1(self, size=-1):
            if self.tell():
                raise ConnectionResetError(54, "Connection reset by peer")
            return super().read1(10)

    world.update._urlopen = lambda request, timeout: Broken(world.content)
    assert world.fails().code == "download"


def test_a_download_that_trickles_ends(world, monkeypatch):
    monkeypatch.setattr(update_prepare, "DOWNLOAD_LIMIT", 0.5, raising=False)
    over = threading.Event()

    class Trickle(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(world.content)))
            self.end_headers()
            with suppress(OSError):
                for byte in world.content:
                    self.wfile.write(bytes([byte]))
                    if over.wait(0.05):
                        break

        def log_message(self, *args):
            pass

    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with ThreadingHTTPServer(("127.0.0.1", 0), Trickle) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        world.update._urlopen = lambda request, timeout: direct.open(
            f"http://127.0.0.1:{server.server_port}/", timeout=timeout)
        begun = time.monotonic()
        try:
            world.start()
            wait_until(lambda: world.update.step == "", timeout=10)
        finally:
            over.set()
            server.shutdown()
    assert world.update.error.code == "download" and "0.5 seconds" in world.update.error.detail
    assert time.monotonic() - begun < 5 and not (world.updates / "new").exists()


def test_a_full_disk_is_no_failure_of_the_download(world, monkeypatch):
    opens = Path.open

    class Full(io.BytesIO):
        def write(self, block):
            raise OSError(28, "No space left on device")

    def full(self, *args, **kwargs):
        return Full() if self.name == "DrThimble.zip" else opens(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", full)
    error = world.fails()
    assert error.code == "write" and "No space left on device" in error.detail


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

def _link():
    entry = zipfile.ZipInfo(f"{TOP}/link")
    entry.create_system = 3
    entry.external_attr = (stat.S_IFLNK | 0o777) << 16
    return entry


@pytest.mark.parametrize("name", [
    "../x", "/x", "C:\\x", "DrThimble-x/../../y", f"{TOP}/../../y", f"{TOP}//x", f"{TOP}/a\\..\\x",
    f"{TOP}/C:x", "other/x", "x", TOP, _link()],
    ids=lambda name: name if isinstance(name, str) else "link")
def test_a_zip_that_leaves_its_folder_is_refused(world, name):
    before = {path for path in world.root.rglob("*") if "logs" not in path.parts}
    content = io.BytesIO(zipped(package()))
    with zipfile.ZipFile(content, "a") as archive:
        archive.writestr(name, b"/etc/passwd")
    world.content = content.getvalue()
    assert world.fails(release_of(world.content)).code == "zip"
    assert {path for path in world.root.rglob("*") if "logs" not in path.parts} == before


@pytest.mark.parametrize("files", [
    {k: v for k, v in package().items() if k not in INSTALLERS},
    {k: v for k, v in package().items() if "colliculus" not in k},
    {**package(), wheel("spine", "27a14p21"): b""},
    {**package(), "INSTALL.SH": b""},
    {k: v for k, v in package().items() if k != "thalamus-constraints.txt"}],
    ids=["no installer", "no wheel", "two wheels", "twice", "no constraints"])
def test_a_zip_that_is_not_ours_is_refused(world, files):
    world.content = zipped(files)
    assert world.fails(release_of(world.content)).code == "zip"


@pytest.mark.parametrize(("platform", "needed"), [
    ("darwin", ICONS[:2]), ("win32", ICONS[2:]), ("linux", ())])
def test_the_icons_of_this_system_must_be_there(tmp_path, monkeypatch, platform, needed):
    """An installer without them ends after it has stopped Spine."""
    monkeypatch.setattr(update_prepare.sys, "platform", platform)
    for name, data in package().items():
        (tmp_path / name).write_bytes(data)
    missing = []
    for name in ICONS:
        (tmp_path / name).unlink()
        try:
            update_prepare._check_package(tmp_path, "zip")
        except PrepareError as exc:
            assert exc.code == "zip" and name in exc.detail
            missing.append(name)
        (tmp_path / name).touch()
    assert missing == list(needed)


def test_a_file_that_is_no_zip_is_refused(world):
    world.content = b"<html>"
    assert world.fails(release_of(world.content)).code == "zip"


def test_a_zip_that_unpacks_without_end_is_refused(world, monkeypatch):
    size = sum(map(len, package().values()))
    monkeypatch.setattr(update_prepare, "MAX_UNPACKED", size - 1)
    assert world.fails().code == "zip"
    monkeypatch.setattr(update_prepare, "MAX_UNPACKED", size)
    world.started()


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
    assert not isinstance(refused.value, Held) and world.update.step == ""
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
    assert world.update.step == "helper" and len(world.helper.calls) == 1


def test_an_update_beside_a_helper_is_refused(world):
    (world.updates / "new").mkdir()
    with _only_one(world.updates), pytest.raises(Held):
        world.start()
    assert (world.updates / "new").exists() and world.free() and world.update.step == ""


def test_a_failed_update_is_mended_first(world):
    world.write_state(status="failed", step="restore")
    with pytest.raises(Held):
        world.start()
    assert world.free()


# --- how it ends ------------------------------------------------------------------------------

def test_the_hold_ends_when_the_helper_gives_up(world):
    world.started()
    assert not world.free()
    world.write_state(status="aborted", step="quit", error="Thalamus did not stop.")
    world.helper.ended.set()
    wait_until(world.free)
    assert (world.update.step, world.update.error) == ("", None)
    assert read_result(world.updates).status == "aborted"
    assert not (world.updates / "new").exists()


def test_a_helper_that_ends_without_a_word_is_an_error(world):
    (world.instance.logs_dir / "update.log").write_text("of the last update\n", encoding="utf-8")
    world.helper.says = b"No module named json\n"
    world.started()
    world.helper.ended.set()
    wait_until(world.free)
    assert (world.update.error.code, world.update.error.detail) == ("write", "No module named json")


def test_what_the_helper_says_is_told_also_when_it_cut_the_log(world):
    log = world.instance.logs_dir / "update.log"
    log.write_text("of the last update\n" * 50, encoding="utf-8")
    world.started()
    log.write_text("Could not write state.json\n", encoding="utf-8")
    world.helper.ended.set()
    wait_until(world.free)
    assert world.update.error.detail == "Could not write state.json"


def test_no_helper_starts_once_spine_stops(world):
    """It would bring back a Spine that the user has quit."""
    while_downloading(world, world.update.stop)
    assert world.fails().code == "write"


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


@pytest.mark.parametrize(("name", "code"), [
    ("_check_space", "list"), ("_download", "download"), ("_unpack", "zip")])
def test_what_nobody_foresaw_is_an_error_too(world, monkeypatch, caplog, name, code):
    def broken(*args):
        raise RuntimeError("a bug")

    monkeypatch.setattr(update_prepare, name, broken)
    with caplog.at_level(logging.ERROR):
        error = world.fails()
    assert (error.code, error.detail) == (code, "RuntimeError: a bug")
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
    update.start(release_of(content))
    wait_until(lambda: update.step == "", timeout=90)
    assert update.error is None
    result = read_result(instance.updates_dir)
    assert (result.status, result.old, result.new) == ("restored" if fault else "updated", OLD, NEW)
    assert not (instance.updates_dir / "new").exists()
    assert (root / "colliculus.build").read_text(encoding="utf-8") == (OLD if fault else NEW)


# --- the result -------------------------------------------------------------------------------

@pytest.mark.parametrize(("step", "status"), [
    ("quit", "aborted"), ("backup", "aborted"), ("install", "interrupted"),
    ("check", "interrupted"), ("restore", "interrupted"), ("reinstall", "interrupted"),
    (None, "interrupted")])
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
    world.write_state(**{
        "status": "restored", "step": "restore", "error": "x \ud800", "restore": ["python", "-I"],
        "from": dict.fromkeys(("spine", "thalamus"), OLD), "to": NEW,
        "at": "2027-01-14T12:00:00+00:00"})
    result = read_result(world.updates)
    assert (result.status, result.step, result.error) == ("restored", "restore", "x ?")
    assert (result.restore, result.old, result.new) == (["python", "-I"], OLD, NEW)
    assert result.at.isoformat() == "2027-01-14T12:00:00+00:00"
    clear_result(world.updates)
    assert read_result(world.updates) is None
    clear_result(world.updates)


def test_a_result_is_not_forgotten_while_a_helper_writes_it(world):
    world.write_state(status="running", step="install")
    with _only_one(world.updates):
        clear_result(world.updates)
        assert read_result(world.updates).status == "running"


@pytest.mark.parametrize("content", ["", "[]", "{}", '{"status": "odd"}', "[" * 100_000])
def test_a_state_that_cannot_be_read_counts_as_failed_beside_a_backup(world, content):
    (world.updates / "state.json").write_text(content, encoding="utf-8")
    assert read_result(world.updates) is None
    backup = world.updates / "backup-new"
    backup.mkdir()
    (backup / "manifest.json").touch()
    result = read_result(world.updates)
    assert result.status == "failed" and result.restore[-2:] == ["restore", str(backup)]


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
        assert can_update(instance, OLD, release) is (change in (None, "aborted"))
    assert world.helper.calls == []


def test_an_error_has_a_known_code():
    assert set(update_prepare.STEPS.values()) <= set(update_prepare.CODES)
    assert str(PrepareError("zip", "of a file name: \ud800")) == "zip: of a file name: ?"
