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

OLD, NEW = "26l30o11", "27a14p20"
PYTHON = sys._base_executable
SOURCE = Path(update_helper.__file__).parent
LEFT = {"backup-former", "helper.lock", "installer", "state.json"}      # in updates/ after a failure


class World:
    """An installation of the three fakes with their data, and an update that is ready to go."""

    def __init__(self, root):
        self.root, self.data = root, root / "data"
        self.updates = root / "instance" / "updates"
        # In place of a browser, which no test opens: it writes down what it is given.
        opened = root / "browser.py"
        opened.write_text(f"import sys\nopen({str(root / 'opened')!r}, 'w').write(sys.argv[1])\n",
                          encoding="utf-8")
        self.environ = {**os.environ, "HOME": str(root), "USERPROFILE": str(root),
                        "BROWSER": f"{Path(PYTHON).as_posix()} {opened.as_posix()} %s"}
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
        (self.updates / "backup-former").mkdir()
        self.backup = self.updates / f"backup-{NEW}"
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
        (new / "RESTORE.html").write_text("<p>help</p>", encoding="utf-8")
        data = self.data
        self.plan = {
            "version": 1, "from": self.builds(), "to": self.new,
            "updates": str(self.updates), "backup": str(self.backup), "installer": str(new / "DrThimble"),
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
    assert state["to"] == NEW
    assert state["restore"][-1] == str(world.backup)
    manifest = json.loads((world.backup / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["from"] == world.plan["from"]
    assert world.names() == LEFT - {"backup-former"} | {world.backup.name}      # older ones go


def test_the_installer_runs_with_the_way_back_written_down(world):
    assert world.run() == 0, world.log()
    seen = json.loads((world.root / "seen.json").read_text(encoding="utf-8"))
    assert (seen["status"], seen["step"]) == ("running", "install")
    backup = world.backup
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
    assert world.names() == LEFT


def test_a_spine_that_still_runs_is_not_started_again(world):
    world.fault("spine_does_not_quit")
    assert world.run() == 1
    assert "spine-app" not in world.calls


def test_a_restore_that_fails_too_keeps_the_backup(world):
    before = world.snapshot()
    world.fault("installer_removes_the_apps", spoils_data=True)
    world.fault("old_installer_fails")
    assert world.run() == 1
    state = world.state()
    assert state["status"] == "failed" and "restore" in state["restore"]
    assert (world.backup / "manifest.json").is_file()
    # What the message says to run works once the cause is gone.
    world.clear("old_installer_fails")
    assert world.run(state["restore"]) == 0, world.log()
    assert set(world.builds().values()) == {OLD} and world.state()["status"] == "restored"
    assert world.snapshot() == before
    assert world.names() == LEFT | {world.backup.name}
    assert "since" in world.done.stdout         # what came after the backup is replaced


def test_an_app_that_does_not_stop_keeps_the_restore_from_the_data(world):
    world.fault("one_app_keeps_the_old_build", spoils_data=True)
    world.fault("new_thalamus_does_not_quit")
    assert world.run() == 1
    assert world.state()["status"] == "failed"
    assert (world.data / "spine.toml").read_text(encoding="utf-8") == "changed = true\n"
    assert f"install {OLD}" not in world.calls
    assert (world.backup / "manifest.json").is_file()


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
        assert (world.updates / "new").is_dir() and world.backup.is_dir()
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
    assert world.names() == LEFT | {world.backup.name}


def test_a_later_restore_from_backup(world):
    before = world.snapshot()
    world.fault("spoils_data")
    assert world.run() == 0, world.log()
    assert world.snapshot() != before
    backup = world.backup
    held = sorted(path.relative_to(backup) for path in backup.rglob("*"))
    assert world.restore(backup) == 0, world.log()
    assert world.snapshot() == before and set(world.builds().values()) == {OLD}
    assert world.state()["status"] == "restored"
    assert sorted(path.relative_to(backup) for path in backup.rglob("*")) == held


def test_a_backup_that_cannot_be_used_changes_nothing(world):
    assert world.run() == 0, world.log()
    state, calls = world.state(), world.calls
    (world.backup / "manifest.json").write_text("{", encoding="utf-8")
    assert world.restore(world.backup) == 1
    assert "Nothing was changed" in world.done.stdout
    assert world.state() == state and world.calls == calls


def test_a_failed_or_interrupted_update_blocks_nothing(world):
    with hanging(world):
        pass
    world.clear("installer_hangs")
    first, world.backup = world.backup, update_helper.backup_folder(world.updates, NEW)
    assert world.backup.name == f"backup-{NEW}-2"
    world.prepare()
    assert world.run() == 0, world.log()
    assert world.backup.is_dir() and not first.exists()


def test_a_restore_by_hand_that_fails_can_be_repeated(world):
    assert world.run() == 0, world.log()
    world.fault("thalamus_does_not_quit")
    assert world.restore(world.backup) == 1
    assert "restart the computer" in world.done.stdout
    assert world.state()["status"] == "failed" and world.spine_runs()
    world.clear("thalamus_does_not_quit")
    assert world.run(world.state()["restore"]) == 0, world.done.stdout


def test_a_lock_that_cannot_be_asked_counts_as_held(tmp_path):
    (tmp_path / "helper.lock").mkdir()
    assert update_helper.helper_runs(tmp_path)


def test_what_spine_started_in_the_background_is_stopped_too(world):
    """A companion that comes up only after it was asked to quit."""
    world.fault("one_app_keeps_the_old_build")
    assert world.run() == 1
    back = world.calls[world.calls.index(f"install {NEW}"):world.calls.index(f"install {OLD}")]
    quits = [call for call in back if call.endswith("--quit")]
    assert quits[-3:] == ["spine-app --quit", "thalamus app --quit", "colli app --quit"]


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


def test_a_failed_way_back_starts_spine_where_it_can(world):
    world.fault("one_app_keeps_the_old_build")
    world.fault("old_installer_fails")
    assert world.run() == 1
    assert world.state()["status"] == "failed"
    assert world.spine_runs()
    assert "spine-app" in world.calls[world.calls.index(f"install {OLD}"):]
    assert not (world.root / "opened").exists()     # its pages tell


def test_without_spine_the_page_with_the_command_opens(world):
    world.prepare(wait=1.0)
    world.fault("installer_removes_the_apps")
    world.fault("old_installer_fails")
    assert world.run() == 1
    page = world.backup / "RESTORE.html"
    assert page.read_text(encoding="utf-8") == "<p>help</p>"
    wait_until((world.root / "opened").exists)
    wait_until(lambda: (world.root / "opened").read_text() == page.as_uri())


def test_data_that_are_stuck_in_between_start_no_spine(world):
    world.prepare(wait=1.0)
    world.fault("one_app_keeps_the_old_build")
    assert world.run(world.patched("""
        def stuck(folder):
            raise h.UndoFailed("stuck")
        h.restore_data = stuck
    """)) == 1
    assert world.state()["status"] == "failed"
    assert "spine-app" not in world.calls[world.calls.index(f"install {NEW}") + 3:]


def test_a_restore_by_hand_says_where_the_installer_writes(world):
    assert world.run() == 0, world.log()
    assert world.restore(world.backup) == 0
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
    assert world.restore(world.backup) == 0, world.done.stdout
    assert world.snapshot() == before and set(world.builds().values()) == {OLD}


def test_without_a_state_nothing_is_changed(world):
    """A power cut during an install that state.json does not know of would pass for none."""
    (world.updates / "state.json").mkdir()
    assert world.run() == 1
    assert "--quit" not in " ".join(world.calls) and world.spine_runs()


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


def test_the_command_talks_to_its_terminal_on_windows(monkeypatch, tmp_path):
    # spine-app is a GUI program there and runs with pythonw.exe, which prints nothing.
    monkeypatch.setattr(sys, "_base_executable", "/uv/python/pythonw.exe")
    assert update_helper.restore_command(tmp_path)[0] == str(Path("/uv/python/python.exe"))
    monkeypatch.setattr(sys, "_base_executable", "/uv/python/bin/python3.14")
    assert update_helper.restore_command(tmp_path)[0] == str(Path("/uv/python/bin/python3.14"))
