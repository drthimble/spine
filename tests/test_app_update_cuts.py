"""The update helper, cut off at each boundary that decides something: after it, whatever the user
does, the good backup is there and the next update works. Here the helper, the apps and the
installers run in this process, which is fast; tests/sweep_update.py kills real processes at every
single step, and is run by hand."""
import io
import shutil
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from spine_app import update_data, update_helper
from tests import fake_update
from tests.test_app_update_run import LEFT, NEXT, World

# What writes, renames or removes one of the things the next run goes by: state.json, the backup
# with its manifest, the marker, the folders of the swap.
DECIDING = ("back_up", "_mark", "retry", "remove", "remove_backup")


class Cut(BaseException):
    """The helper died: nothing of it catches this, and nothing follows."""


class InProcess(World):
    """A World that runs all in this process, and can be set back to how it was."""

    def __init__(self, root, patch):
        root.mkdir()
        self.patch, self.kept = patch, root.with_name("kept")
        super().__init__(root)
        patch.setattr(update_helper, "PAUSE", 0.0)
        patch.setattr(update_helper, "LOCK_WAIT", 0.0)
        for module in (update_helper, update_data):
            patch.setattr(module, "sync", lambda path: None)
            patch.setattr(module, "flush", lambda path: None)
        patch.setattr(update_helper.Run, "call", self.call)
        patch.setattr(update_helper.Run, "start",
                      lambda run, program: fake_update.app(self.root, "spine", []))
        patch.setattr(fake_update, "run_spine", lambda world, *args: self.app("spine", args))

    def app(self, name, args):
        try:
            return fake_update.app(self.root, name, list(args))
        except ImportError:
            return 1

    def call(self, argv, *, stdout=None, stderr=None, timeout=None):
        """Run.call, with what the fakes say on stdout handed over where the helper takes it."""
        said = io.StringIO()
        with redirect_stdout(said):
            if argv[:-1] == update_helper.installer_command(Path(argv[-1]).parent)[:-1]:
                code = fake_update.install(self.root, Path(argv[-1]).parent)
            else:
                name = next(app for app, path in self.plan["programs"].items() if path == argv[0])
                code = self.app(name, argv[1:])
        if hasattr(stdout, "write"):
            stdout.write(said.getvalue().encode())
        return code

    def run(self, command=None):
        *_, kind, path = command or self.command()
        runs, begin = [], update_helper.Run.__init__

        def noted(run, *args, **kw):
            runs.append(run)
            begin(run, *args, **kw)
        with self.patch.context() as patch:
            patch.setattr(update_helper.Run, "__init__", noted)
            try:
                return update_helper.main([kind, path])
            finally:
                for run in runs:
                    run._log.close()            # as the end of the process does

    def patched(self, patch, command=None):
        assert not patch
        return command or self.command()

    def keep(self):
        shutil.copytree(self.root, self.kept, symlinks=True)

    def reset(self):
        self.patch.chdir(self.kept)             # the helper works in updates/
        shutil.rmtree(self.root)
        shutil.copytree(self.kept, self.root, symlinks=True)

    def cut(self, point, command=None):
        """Run the helper until its `point`-th boundary; False when it came to its end before."""
        seen = []

        def boundary():
            seen.append(1)
            if len(seen) == point:
                raise Cut

        def cutting(real):
            def call(*args, **kw):
                boundary()
                result = real(*args, **kw)
                boundary()
                return result
            return call
        with self.patch.context() as patch:
            for name in DECIDING:
                patch.setattr(update_helper, name, cutting(getattr(update_helper, name)))
            try:
                self.run(command)
            except Cut:
                return True
        return False


@pytest.fixture
def world(tmp_path, monkeypatch):
    return InProcess(tmp_path / "world", monkeypatch)


def _each_cut(world, command=None):
    point = 1
    while world.reset() or world.cut(point, command() if command else None):
        yield point
        point += 1
    assert point > 10                           # it did go through them


def _go_on(world, before, point, *, seen):
    """What the user may do after a cut. `seen`: the message is read and gone, the command it showed
    not run. Then an update that gives up, and one that works."""
    begun = f"install {NEXT}" in world.calls or world.snapshot() != before
    marked = (world.updates / "backup-new" / update_helper.MARKER).exists()
    state = world.state() if (world.updates / "state.json").exists() else {}
    if seen:
        world.seen()
    elif state["status"] == "failed" or (state["status"] == "running"
                                         and state["step"] not in ("quit", "backup")):
        assert world.run(state["restore"]) == 0, (point, world.log())
        assert world.snapshot() == before, point
    harmed = world.snapshot() != before
    for step in (lambda: None, world.abort):
        step()
        held = list(world.held().values())
        assert held and "changed = true" not in held, point
        if harmed:
            assert "second = true" in held, point
        elif not begun and not marked:
            assert "former = true" in held, point
    world.prepare()
    assert world.run() == 0, (point, world.log())
    assert list(world.complete()) == ["backup"] and world.names() == LEFT, point


@pytest.mark.parametrize("seen", [False, True])
@pytest.mark.parametrize("faults", [[], ["one_app_keeps_the_old_build"],
                                    ["one_app_keeps_the_old_build", "old_installer_fails"]])
def test_an_update_cut_off_anywhere_leaves_a_way_on(world, faults, seen):
    world.go_on(seen=seen)
    before = world.snapshot()
    for fault in ("spoils_data", *faults):
        world.fault(fault)
    world.keep()
    for point in _each_cut(world):
        for fault in ("spoils_data", *faults):
            world.clear(fault)
        _go_on(world, before, point, seen=seen)


@pytest.mark.parametrize("seen", [False, True])
def test_a_restore_cut_off_anywhere_leaves_a_way_on(world, seen):
    """After an update that was cut off while it installed."""
    world.go_on(seen=False)
    before = world.snapshot()
    world.fault("spoils_data")
    with world.patch.context() as patch:
        def dies(run, builds):
            raise Cut
        patch.setattr(update_helper, "_check", dies)
        with pytest.raises(Cut):
            world.run()
    world.clear("spoils_data")
    assert world.snapshot() != before
    world.keep()
    for point in _each_cut(world, lambda: world.state()["restore"]):
        _go_on(world, before, point, seen=seen)
