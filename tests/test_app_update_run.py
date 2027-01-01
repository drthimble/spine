"""The helper that updates Dr.Thimble, as a process of its own, as Spine starts it: quit, back up,
install, check, or bring the former version back. The apps and the installers are fakes
(tests/fake_update.py)."""
import ast
import json
import os
import shutil
import subprocess
import sys
import textwrap
from contextlib import contextmanager
from pathlib import Path

import pytest

from spine_app import update_helper
from spine_app.update_data import HELPERS
from tests import fake_update
from tests.app_helpers import wait_until
from tests.test_app_update_data import _database, _listed, snapshot

OLD, NEW, NEXT = "26l30o11", "27a14p20", "27b01a00"
PYTHON = sys._base_executable
SOURCE = Path(update_helper.__file__).parent
LEFT = {"backup", "helper.lock", "installer", "state.json"}      # in updates/ after any end


class World:
    """An installation of the three fakes with their data, and an update that is ready to go."""

    def __init__(self, root):
        self.root, self.data = root, root / "data"
        self.updates = root / "instance" / "updates"
        self.environ = {**os.environ, "HOME": str(root), "USERPROFILE": str(root)}
        (root / "faults").mkdir()
        (root / "old").write_text(OLD, encoding="utf-8")
        self.release(NEW)
        for app in fake_update.PROGRAMS:
            (root / f"{app}.build").write_text(OLD, encoding="utf-8")
            fake_update.write_launcher(root, app)
        (root / "spine.running").touch()
        _database(self.data / "spine.db")
        _database(self.data / "thalamus.db", "calls")
        _database(self.data / "colliculus.db", "questions")
        (self.data / "spine.toml").write_text("former = true\n", encoding="utf-8")
        (self.data / "wikis" / "home").mkdir(parents=True)
        (self.data / "wikis" / "home" / "page.md").write_text("# Page\n", encoding="utf-8")
        fake_update.write_installer(root, self.updates / "installer", OLD)
        (self.updates / "backup").mkdir()
        (self.updates / "backup" / "manifest.json").write_text("former", encoding="utf-8")
        self.prepare()

    def release(self, build):
        """The build the next update brings."""
        self.new = build
        (self.root / "new").write_text(build, encoding="utf-8")

    def prepare(self, **more):
        """What Spine lays down before it starts the helper."""
        new = self.updates / "new"
        shutil.rmtree(new, ignore_errors=True)
        fake_update.write_installer(self.root, new / "DrThimble", self.new)
        for name in HELPERS:
            shutil.copy(SOURCE / name, new / name)
        data = self.data
        self.plan = {
            "version": 1, "from": self.builds(), "to": self.new,
            "updates": str(self.updates), "installer": str(new / "DrThimble"),
            "programs": {app: str(fake_update.launcher(self.root / "bin", name))
                         for app, name in fake_update.PROGRAMS.items()},
            "lists": {"spine": _listed([data / "spine.db"], [data / "spine.toml"], [data / "wikis"]),
                      "thalamus": _listed([data / "thalamus.db"]),
                      "colliculus": _listed([data / "colliculus.db"])},
            "wait": 30.0, "pause": 0.0, **more}
        (new / "plan.json").write_text(json.dumps(self.plan), encoding="utf-8")

    def command(self):
        new = self.updates / "new"
        return [PYTHON, "-I", str(new / "update_helper.py"), "update", str(new / "plan.json")]

    def run(self, command=None):
        """The exit code of the helper, run from a folder that is none of its own."""
        self.done = subprocess.run(command or self.command(), cwd=self.root, env=self.environ,
                                   stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=120, check=False)
        return self.done.returncode

    def patched(self, patch, command=None):
        """`command` with the helper's module `h` changed by `patch` before its main runs."""
        *_, script, kind, path = command or self.command()
        entry = self.root / "entry.py"
        entry.write_text(
            f"import os, sys\nsys.path.insert(0, {str(Path(script).parent)!r})\n"
            f"sys.dont_write_bytecode = True\nimport update_helper as h\nh.PAUSE = 0.0\n"
            f"{textwrap.dedent(patch)}\nsys.exit(h.main([{kind!r}, {path!r}]))\n",
            encoding="utf-8")
        return [PYTHON, "-I", str(entry)]

    def restore(self, folder):
        return self.run([PYTHON, "-I", str(folder / "update_helper.py"), "restore", str(folder)])

    def fault(self, name, *, spoils_data=False):
        if name == "database_is_damaged":
            (self.data / "thalamus.db").write_bytes(b"no database" * 500)
        for each in (name, *(["spoils_data"] if spoils_data else [])):
            (self.root / "faults" / each).touch()

    def clear(self, name):
        (self.root / "faults" / name).unlink()

    @property
    def calls(self):
        return (self.root / "calls.log").read_text(encoding="utf-8").splitlines()

    def builds(self):
        """The build of each app that is there."""
        return {app: (self.root / f"{app}.build").read_text(encoding="utf-8")
                if fake_update.launcher(self.root / "bin", name).exists() else None
                for app, name in fake_update.PROGRAMS.items()}

    def snapshot(self):
        return snapshot(self.data)

    def state(self):
        return json.loads((self.updates / "state.json").read_text(encoding="utf-8"))

    def write_state(self, **state):
        (self.updates / "state.json").write_text(json.dumps(state), encoding="utf-8")

    def log(self):
        path = self.root / "instance" / "logs" / "update.log"
        return path.read_text(encoding="utf-8", errors="replace")

    def spine_runs(self):
        wait_until((self.root / "spine.running").exists)        # it is started detached
        return True

    def former_backup_untouched(self):
        backup = self.updates / "backup"
        return ([path.name for path in backup.iterdir()] == ["manifest.json"]
                and (backup / "manifest.json").read_text(encoding="utf-8") == "former")

    def complete(self):
        """The backups that have a manifest, with the build they bring back."""
        found = {}
        for name in ("backup", "backup-new", "backup-old"):
            path = self.updates / name / "manifest.json"
            if path.is_file() and path.read_text(encoding="utf-8") != "former":
                found[name] = json.loads(path.read_text(encoding="utf-8"))["from"]["spine"]
        return found

    def held(self):
        """The same backups, with the line of spine.toml each holds: it tells the data apart."""
        return {name: next((self.updates / name / "spine").glob("*-spine.toml")).read_text(
            encoding="utf-8").strip() for name in self.complete()}

    def go_on(self, *, seen):
        """An update that worked, then work with the new version: `second` is what counts now.
        `seen`: Spine has cleared state.json, as the user has read it."""
        assert self.run(self.patched("")) == 0, self.log()
        (self.data / "spine.toml").write_text("second = true\n", encoding="utf-8")
        assert self.held() == {"backup": "former = true"}
        if seen:
            self.seen()
        self.release(NEXT)
        self.prepare()

    def seen(self):
        (self.updates / "state.json").unlink(missing_ok=True)

    def abort(self):
        """An update that gives up before it has changed anything."""
        self.prepare()
        self.fault("spine_does_not_quit")
        assert self.run(self.patched("")) == 1
        assert self.state()["status"] == "aborted", self.log()
        self.clear("spine_does_not_quit")

    def names(self):
        return {path.name for path in self.updates.iterdir()}


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def test_an_update_that_works(world):
    assert world.run() == 0, world.log()
    assert world.calls[:3] == ["spine-app --quit", "thalamus app --quit", "colli app --quit"]
    assert world.builds() == {"spine": NEW, "thalamus": NEW, "colliculus": NEW}
    state = world.state()
    assert (state["status"], state["error"]) == ("updated", None)
    assert (state["from"], state["to"]) == (world.plan["from"], NEW)
    manifest = json.loads((world.updates / "backup" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["from"] == world.plan["from"]
    assert world.names() == LEFT
    assert not (world.updates / "backup" / update_helper.MARKER).exists()


def test_the_installer_runs_with_the_way_back_written_down(world):
    assert world.run() == 0, world.log()
    seen = json.loads((world.root / "seen.json").read_text(encoding="utf-8"))
    assert (seen["status"], seen["step"]) == ("running", "install")
    backup = world.updates / "backup-new"
    assert seen["restore"] == [PYTHON, "-I", str(backup / "update_helper.py"), "restore",
                               str(backup)]


def test_the_log_holds_what_the_installer_says_and_no_key(world):
    (world.root / "instance" / "logs").mkdir()
    (world.root / "instance" / "logs" / "update.log").write_text("of the last one", encoding="utf-8")
    world.fault("one_app_keeps_the_old_build")
    assert world.run() == 1
    log = world.log()
    assert f"the installer of {NEW} says hello" in log
    assert f"the installer of {OLD} says hello" in log
    assert "of the last one" not in log
    assert fake_update.KEY not in log + world.done.stdout + world.done.stderr


@pytest.mark.parametrize("fault", ["installer_fails", "installer_removes_the_apps",
                                   "spine_does_not_answer", "one_app_keeps_the_old_build",
                                   "thalamus_does_not_start", "spine_does_not_start"])
def test_whatever_fails_the_former_state_is_back(world, fault):
    before = world.snapshot()
    if fault in ("spine_does_not_answer", "spine_does_not_start"):
        world.prepare(wait=5.0)
    world.fault(fault, spoils_data=True)
    assert world.run() == 1
    assert world.state()["status"] == "restored" and world.state()["error"], world.log()
    assert world.snapshot() == before and set(world.builds().values()) == {OLD}
    assert world.spine_runs()
    assert world.former_backup_untouched()
    assert world.names() == LEFT
    assert (world.updates / "installer" / "build.txt").read_text(encoding="utf-8").strip() == OLD


@pytest.mark.parametrize("fault, step", [("spine_does_not_quit", "quit"),
                                         ("thalamus_does_not_quit", "quit"),
                                         ("database_is_damaged", "backup")])
def test_nothing_is_installed_without_a_backup(world, fault, step):
    world.fault(fault)
    assert world.run() == 1
    assert "install" not in " ".join(world.calls)
    assert (world.state()["status"], world.state()["step"]) == ("aborted", step)
    assert world.state()["error"]
    assert world.spine_runs()
    assert world.former_backup_untouched()
    assert world.names() == LEFT


def test_a_spine_that_still_runs_is_not_started_again(world):
    world.fault("spine_does_not_quit")
    assert world.run() == 1
    assert "spine-app" not in world.calls


def test_a_plan_that_cannot_be_read_aborts(world):
    (world.updates / "new" / "plan.json").write_text("{", encoding="utf-8")
    assert world.run() == 1
    assert (world.state()["status"], world.state()["step"]) == ("aborted", "quit")
    assert not (world.updates / "new").exists()


def test_a_restore_that_fails_too_keeps_the_backup(world):
    before = world.snapshot()
    world.fault("installer_removes_the_apps", spoils_data=True)
    world.fault("old_installer_fails")
    assert world.run() == 1
    state = world.state()
    assert state["status"] == "failed" and "restore" in state["restore"]
    assert (world.updates / "backup-new" / "manifest.json").is_file()
    # What the message says to run works once the cause is gone.
    world.clear("old_installer_fails")
    assert world.run(state["restore"]) == 0, world.log()
    assert set(world.builds().values()) == {OLD} and world.state()["status"] == "restored"
    assert world.snapshot() == before
    assert world.former_backup_untouched()
    assert world.names() == LEFT
    assert "since" in world.done.stdout         # what came after the backup is replaced


def test_an_app_that_does_not_stop_keeps_the_restore_from_the_data(world):
    world.fault("one_app_keeps_the_old_build", spoils_data=True)
    world.fault("new_thalamus_does_not_quit")
    assert world.run() == 1
    assert world.state()["status"] == "failed"
    assert (world.data / "spine.toml").read_text(encoding="utf-8") == "changed = true\n"
    assert f"install {OLD}" not in world.calls
    assert (world.updates / "backup-new" / "manifest.json").is_file()


@pytest.mark.parametrize("state", [
    {"status": "failed", "step": "restore"}, {"status": "running", "step": "install"},
    {"status": "running", "step": "check"}, {"status": "running", "step": "restore"},
    {"status": "running", "step": "reinstall"}])
def test_an_open_failure_keeps_its_backup(world, state):
    """backup-new/ is the only good copy then."""
    world.write_state(**state)
    (world.updates / "backup-new").mkdir()
    (world.updates / "backup-new" / "manifest.json").write_text("the only one", encoding="utf-8")
    before = (world.updates / "state.json").read_bytes()
    assert world.run() == 1
    assert (world.updates / "state.json").read_bytes() == before
    assert (world.updates / "backup-new" / "manifest.json").read_text(
        encoding="utf-8") == "the only one"
    assert not (world.root / "calls.log").exists()


@pytest.mark.parametrize("state", [
    {"status": "aborted", "step": "backup"}, {"status": "restored", "step": "restore"},
    {"status": "running", "step": "backup"}])
def test_what_an_earlier_run_left_does_not_stop_an_update(world, state):
    world.write_state(**state)
    (world.updates / "backup-new").mkdir()
    assert world.run() == 0, world.log()


@contextmanager
def hanging(world):
    """A helper whose installer hangs, as a process; killed at the end, the installer not."""
    world.fault("installer_hangs")
    helper = subprocess.Popen(world.command(), cwd=world.root, env=world.environ,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)
    try:
        wait_until((world.root / "seen.json").exists)
        yield helper
    finally:
        helper.kill()
        helper.wait()


def test_a_second_helper_changes_nothing(world):
    assert not update_helper.helper_runs(world.updates)
    assert not (world.updates / "helper.lock").exists()         # asking creates nothing
    with hanging(world):
        assert update_helper.helper_runs(world.updates)
        state, log, calls = world.state(), world.log(), world.calls
        for command in (world.command(), state["restore"]):
            assert world.run(command) == 1
            assert "at work" in world.done.stdout + world.done.stderr
        assert (world.state(), world.log(), world.calls) == (state, log, calls)
        assert (world.updates / "new").is_dir() and "backup-new" in world.complete()
    # The lock falls with the process, also while the installer it started lives on.
    assert not update_helper.helper_runs(world.updates)
    world.clear("installer_hangs")


def test_a_helper_that_dies_leaves_the_way_back(world):
    before = world.snapshot()
    with hanging(world):
        pass
    world.clear("installer_hangs")
    state = world.state()
    assert (state["status"], state["step"]) == ("running", "install")
    assert world.run(state["restore"]) == 0, world.log()
    assert world.snapshot() == before and world.state()["status"] == "restored"
    assert world.names() == LEFT


def test_a_later_restore_from_backup(world):
    before = world.snapshot()
    world.fault("spoils_data")
    assert world.run() == 0, world.log()
    assert world.snapshot() != before
    backup = world.updates / "backup"
    held = sorted(path.relative_to(backup) for path in backup.rglob("*"))
    assert world.restore(backup) == 0, world.log()
    assert world.snapshot() == before and set(world.builds().values()) == {OLD}
    assert world.state()["status"] == "restored"
    assert sorted(path.relative_to(backup) for path in backup.rglob("*")) == held


def test_a_backup_that_cannot_be_used_changes_nothing(world):
    assert world.run() == 0, world.log()
    state, calls = world.state(), world.calls
    (world.updates / "backup" / "manifest.json").write_text("{", encoding="utf-8")
    assert world.restore(world.updates / "backup") == 1
    assert "manifest.json" in world.done.stdout
    assert world.state() == state and world.calls == calls


def test_restore_txt_names_the_folder_it_lies_in(world):
    world.fault("installer_fails")
    world.fault("old_installer_fails")
    assert world.run() == 1
    text = (world.updates / "backup-new" / "RESTORE.txt").read_text(encoding="utf-8")
    assert update_helper.shown(world.state()["restore"]) in text
    for fault in ("installer_fails", "old_installer_fails"):
        world.clear(fault)
    assert world.run(world.state()["restore"]) == 0, world.log()
    world.prepare()
    assert world.run() == 0, world.log()
    text = (world.updates / "backup" / "RESTORE.txt").read_text(encoding="utf-8")
    assert update_helper.shown(world.state()["restore"]) in text
    assert str(world.updates / "backup") in world.state()["restore"]
    assert "backup-new" not in text and OLD in text and NEW in text


def test_a_swap_of_the_backups_that_was_cut_off_is_finished_by_the_next_update(world):
    """The former backup was out of the way, the new one not yet in its place."""
    assert world.run() == 0, world.log()
    backup = world.updates / "backup"
    shutil.copytree(backup, world.updates / "backup-new")
    (world.updates / "backup-new" / update_helper.MARKER).touch()
    backup.rename(world.updates / "backup-old")
    world.prepare()
    world.fault("spine_does_not_quit")
    assert world.run() == 1
    assert (backup / "manifest.json").is_file()
    assert world.names() == LEFT


SWAP_FAILS = """
    real = os.rename
    def rename(source, target):
        if str(source).endswith("backup-new"):
            raise PermissionError(13, "in use", str(source))
        real(source, target)
    os.rename = rename
"""


@pytest.mark.parametrize("seen", [False, True])
@pytest.mark.parametrize("again", ["swap", "plan", "quit"])
def test_an_abort_keeps_a_backup_it_has_not_made(world, again, seen):
    """The first update could not put its backup in the place of the former one."""
    update_helper.remove(world.updates / "backup")
    assert world.run(world.patched(SWAP_FAILS)) == 0, world.log()
    assert world.state()["status"] == "updated"
    assert world.state()["restore"][-1] == str(world.updates / "backup-new")
    assert world.complete() == {"backup-new": OLD}
    if seen:
        (world.updates / "state.json").unlink()         # Spine does so once the user has seen it
    for _ in range(2):
        world.prepare()
        if again == "plan":
            (world.updates / "new" / "plan.json").write_text("{", encoding="utf-8")
        if again == "quit":
            world.fault("spine_does_not_quit")
        assert world.run(world.patched(SWAP_FAILS if again == "swap" else "")) == 1
        assert world.state()["status"] == "aborted"
        assert list(world.complete().values()) == [OLD]
    world.prepare()
    if again == "quit":
        world.clear("spine_does_not_quit")
    assert world.run() == 0, world.log()
    assert list(world.complete()) == ["backup"]


def test_a_cut_before_the_swap_names_the_new_backup(world):
    assert world.run(world.patched("h._swap_backups = lambda run: os._exit(9)")) == 9
    assert world.state()["status"] == "updated"
    assert world.state()["restore"][-1] == str(world.updates / "backup-new")
    assert world.run(world.state()["restore"]) == 0, world.log()
    assert set(world.builds().values()) == {OLD}


CUT_IN_BACKUP = "h._write_restore_text = lambda *args: os._exit(9)"      # it is complete then


@pytest.mark.parametrize("seen", [False, True])
def test_a_backup_of_an_update_that_installed_nothing_takes_no_place(world, seen):
    world.go_on(seen=seen)
    assert world.run(world.patched(CUT_IN_BACKUP)) == 9
    assert world.held() == {"backup": "former = true", "backup-new": "second = true"}
    for _ in range(2):
        if seen:
            world.seen()
        world.abort()
        assert world.held() == {"backup": "former = true"}


def test_a_backup_of_harmed_data_takes_no_place(world):
    world.go_on(seen=True)
    world.fault("one_app_keeps_the_old_build", spoils_data=True)
    assert world.run(world.patched("""
        def fails(folder):
            raise h.StepFailed("no room")
        h.restore_data = fails
    """)) == 1
    assert world.state()["status"] == "failed"
    assert (world.data / "spine.toml").read_text(encoding="utf-8") == "changed = true\n"
    for fault in ("one_app_keeps_the_old_build", "spoils_data"):
        world.clear(fault)
    world.seen()
    world.prepare()
    assert world.run(world.patched(CUT_IN_BACKUP)) == 9
    world.seen()
    for _ in range(2):
        world.abort()
        assert world.held() == {"backup": "second = true"}


@pytest.mark.parametrize("seen", [False, True])
def test_a_spent_backup_takes_no_place(world, seen):
    """Cut after `restored` was written, before the backup was removed."""
    world.go_on(seen=seen)
    world.fault("one_app_keeps_the_old_build")
    assert world.run(world.patched("""
        end = h.Run.end
        def cut(self, status, **fields):
            end(self, status, **fields)
            os._exit(9)
        h.Run.end = cut
    """)) == 9
    assert world.state()["status"] == "restored"
    world.clear("one_app_keeps_the_old_build")
    if seen:
        world.seen()
    world.abort()
    assert world.held() == {"backup": "former = true"}


CUT_BEFORE_THE_MARKER = "h._mark = lambda backup: os._exit(9)"


def test_a_restore_by_hand_protects_the_backup_it_uses(world):
    """Nothing was installed when the update was cut, so its backup had no marker yet; but then the
    restore that state.json asks for is cut as well, with the data put back in part."""
    world.go_on(seen=False)
    before = world.snapshot()
    assert world.run(world.patched(CUT_BEFORE_THE_MARKER)) == 9
    assert world.run(world.patched("""
        import update_data
        real, copied = update_data._copy, []
        def copy(*args):
            copied.append(1)
            if len(copied) == 2:
                os._exit(9)
            real(*args)
        update_data._copy = copy
    """, world.state()["restore"])) == 9
    assert world.snapshot() != before
    world.seen()
    world.abort()
    assert world.held() == {"backup": "second = true"}
    backup = world.updates / "backup"
    assert world.run(world.patched("", ["", str(backup / "update_helper.py"), "restore",
                                        str(backup)])) == 0
    assert world.snapshot() == before


def test_a_restore_without_that_protection_does_not_begin(world):
    world.go_on(seen=False)
    assert world.run(world.patched(CUT_BEFORE_THE_MARKER)) == 9
    state, data = world.state(), world.snapshot()
    (world.updates / "backup-new" / update_helper.MARKER).mkdir()
    assert world.run(world.patched("", state["restore"])) == 1
    assert "Nothing was changed" in world.done.stdout
    assert world.state() == state and world.snapshot() == data


def test_a_restore_that_changed_nothing_leaves_no_marker(world):
    """Else a copy that turned out to be damaged would take the place of the good backup."""
    world.go_on(seen=False)
    assert world.run(world.patched(CUT_BEFORE_THE_MARKER)) == 9
    [copy] = (world.updates / "backup-new" / "spine").glob("*-spine.toml")
    copy.write_text("x", encoding="utf-8")
    assert world.run(world.patched("", world.state()["restore"])) == 1
    world.seen()
    world.abort()
    assert world.held() == {"backup": "former = true"}


def test_whether_a_helper_runs_is_asked_more_than_once(tmp_path, monkeypatch):
    """Two that ask at the same moment see each other."""
    (tmp_path / "helper.lock").touch()
    real, held = update_helper._lock_now, [1, 2]

    def lock(fd):
        if held:
            held.pop()
            raise update_helper._HELD
        real(fd)
    monkeypatch.setattr(update_helper, "_lock_now", lock)
    assert not update_helper.helper_runs(tmp_path)


def test_a_lock_that_cannot_be_asked_counts_as_held(tmp_path):
    (tmp_path / "helper.lock").mkdir()
    assert update_helper.helper_runs(tmp_path)


def test_what_spine_started_in_the_background_is_stopped_too(world):
    """A companion that comes up only after it was asked to quit."""
    world.fault("one_app_keeps_the_old_build")
    assert world.run() == 1
    back = world.calls[world.calls.index(f"install {NEW}"):world.calls.index(f"install {OLD}")]
    quits = [call for call in back if call.endswith("--quit")]
    assert quits[-5:] == ["spine-app --quit", "thalamus app --quit", "colli app --quit",
                          "thalamus app --quit", "colli app --quit"]


@pytest.mark.parametrize("fault", ["thalamus_does_not_quit", "damaged_copy"])
@pytest.mark.parametrize("state", [True, False])
def test_a_restore_by_hand_that_changes_nothing_leaves_the_state(world, fault, state):
    assert world.run() == 0, world.log()
    path = world.updates / "state.json"
    if not state:
        path.unlink()
    before, data = path.read_bytes() if state else None, world.snapshot()
    world.fault(fault)
    # A Spine that cannot run: it stays there as long as the backup is not known to be good.
    if fault == "damaged_copy":
        world.fault("spine_does_not_start")
        [copy] = (world.updates / "backup" / "spine").glob("*-spine.toml")
        copy.write_text("x", encoding="utf-8")
    assert world.restore(world.updates / "backup") == 1
    assert (path.read_bytes() if path.exists() else None) == before
    assert world.snapshot() == data and set(world.builds().values()) == {NEW}
    if fault == "damaged_copy":
        assert "spine.toml" in world.done.stdout
    else:
        assert "restart the computer" in world.done.stdout
        assert world.spine_runs()
    assert "Nothing was changed" in world.done.stdout


NOTE_STEPS = """
    import json
    def noting(name):
        real = getattr(h, name)
        def call(run, *args, **kw):
            updates = getattr(run, "updates", None) or run.parent       # restore_data has a folder
            state = json.loads((updates / "state.json").read_text(encoding="utf-8"))
            with open(%r, "a", encoding="utf-8") as file:
                print(name, state["status"], state["step"], file=file)
            return real(run, *args, **kw)
        setattr(h, name, call)
    for name in ("_quit_apps", "restore_data", "_install"):
        noting(name)
"""


@pytest.mark.parametrize("by_hand", [False, True])
def test_the_way_back_says_when_spine_may_start_again(world, by_hand):
    """`restore` from before the apps are quit until the data are back, then `reinstall`: in that
    the former installer starts Spine."""
    if by_hand:
        assert world.run() == 0, world.log()
        command = world.state()["restore"]
    else:
        world.fault("one_app_keeps_the_old_build")
        command = None
    noted = world.root / "noted"
    assert world.run(world.patched(NOTE_STEPS % str(noted), command)) == (0 if by_hand else 1)
    assert world.state()["status"] == "restored", world.log()
    assert noted.read_text(encoding="utf-8").splitlines()[-3:] == [
        "_quit_apps running restore", "restore_data running restore", "_install running reinstall"]


def test_spine_starts_also_when_the_step_that_lets_it_cannot_be_written(world):
    """A full disk: state.json would go on saying `restore`, and Spine would refuse to start."""
    before = world.snapshot()
    world.fault("one_app_keeps_the_old_build", spoils_data=True)
    assert world.run(world.patched("""
        real = h.Run._replace
        def replace(self, content):
            if b'"running"' in content and b'"reinstall"' in content:
                raise OSError(28, "No space left on device")
            real(self, content)
        h.Run._replace = replace
    """)) == 1
    assert "No space left" in world.log()
    assert world.state()["status"] == "restored", world.log()
    assert world.snapshot() == before and world.spine_runs()


def test_a_failed_way_back_starts_spine_where_it_can(world):
    world.fault("one_app_keeps_the_old_build")
    world.fault("old_installer_fails")
    assert world.run() == 1
    assert world.state()["status"] == "failed"
    assert world.spine_runs()
    assert world.calls[-1] == "spine-app"


def test_data_that_are_stuck_in_between_start_no_spine(world):
    world.fault("one_app_keeps_the_old_build")
    assert world.run(world.patched("""
        def stuck(folder):
            raise h.UndoFailed("stuck")
        h.restore_data = stuck
    """)) == 1
    assert world.state()["status"] == "failed"
    assert world.calls[-1] == "colli app --quit"


def test_a_restore_by_hand_says_where_the_installer_writes(world):
    assert world.run() == 0, world.log()
    assert world.restore(world.updates / "backup") == 0
    assert "minutes" in world.done.stdout
    assert str(world.root / "instance" / "logs" / "update.log") in world.done.stdout


@pytest.mark.parametrize("blocked", ["logs", "state.json"])
def test_no_log_or_state_does_not_stop_a_restore(world, blocked):
    before = world.snapshot()
    world.fault("spoils_data")
    assert world.run() == 0, world.log()
    path = world.root / "instance" / "logs" if blocked == "logs" else world.updates / blocked
    shutil.rmtree(path) if path.is_dir() else path.unlink()
    if blocked == "logs":
        path.write_text("a file in the way", encoding="utf-8")
    else:
        path.mkdir()
    assert world.restore(world.updates / "backup") == 0, world.done.stdout
    assert world.snapshot() == before and set(world.builds().values()) == {OLD}


def test_without_a_state_nothing_is_changed(world):
    """A power cut during an install that state.json does not know of would pass for none."""
    (world.updates / "state.json").mkdir()
    assert world.run() == 1
    assert not (world.root / "calls.log").exists() and world.spine_runs()


def test_the_command_of_the_installer(tmp_path):
    script = str(tmp_path / ("install.ps1" if os.name == "nt" else "install.sh"))
    command = update_helper.installer_command(tmp_path)
    assert command[-1] == script
    assert command[0] == ("powershell.exe" if os.name == "nt" else "/bin/sh")


def test_the_real_waits():
    assert (update_helper.WAIT, update_helper.PAUSE) == (60.0, 3.0)


@pytest.mark.parametrize("argv", [[], ["update"], ["restore"], ["other", "x"]])
def test_other_arguments_are_refused(argv, capsys):
    assert update_helper.main(argv) == 1
    assert "restore" in capsys.readouterr().err


def test_the_sequence_needs_nothing_but_the_standard_library_and_its_neighbour():
    tree = ast.parse(Path(update_helper.__file__).read_text(encoding="utf-8"))
    names = {(n.module or "") if isinstance(n, ast.ImportFrom) else a.name
             for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    others = {name for name in names if name.partition(".")[0] not in sys.stdlib_module_names}
    assert others == {"update_data", "spine_app.update_data"}
