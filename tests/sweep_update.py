"""Kill the update helper, a real process, before and after every step that writes, renames, removes
or runs something, and go on as the user might: the good backup must survive, and the next update
work. By hand, after a change to spine_app/update_helper.py or update_data.py (20 minutes):

    uv run --all-extras python -m tests.sweep_update

The suite has the boundaries that decide something (tests/test_app_update_cuts.py). Prints a line
for each point with something to say, and the totals; exit code 1 when a point is BAD. "window" is
no failure: cut after the marker and before the installer's first change, which cannot be told from
an install that has begun."""
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path

from spine_app.update_helper import MARKER
from tests.test_app_update_run import NEXT, World

KILL = """
    import update_data as d
    seen = []
    def boundary(name):
        seen.append(name)
        if len(seen) == %d:
            print("CUT", name, flush=True)
            os._exit(9)
    def wrap(owner, name):
        real = getattr(owner, name)
        def call(*args, **kw):
            boundary("before " + name)
            result = real(*args, **kw)
            boundary("after " + name)
            return result
        setattr(owner, name, call)
    for name in ("back_up", "_write_restore_text", "_mark", "_install", "_check", "_quit",
                 "restore_data", "_swap_backups", "remove_backup", "retry", "remove"):
        wrap(h, name)
    for name in ("_replace", "discard", "start"):
        wrap(h.Run, name)
    for name in ("_put_back", "remove"):
        wrap(d, name)
"""
FAILS = "one_app_keeps_the_old_build"
MODES = {"update": [], "failing update": [FAILS],
         "failing way back": [FAILS, "old_installer_fails"],
         # By hand, after an update that was cut before its marker, or in its install.
         "restore, unmarked": "h._mark = lambda backup: os._exit(9)",
         "restore, marked": "h._check = lambda run, builds: os._exit(9)"}


def sweep(folder: Path, mode: str, seen: bool) -> tuple[int, int]:
    """(points, bad ones)"""
    bad, title = 0, f"{mode}, {'seen' if seen else 'command'}"
    for point in range(1, 1000):
        world = World(_new(folder / f"{title} {point}"))
        by_hand = isinstance(MODES[mode], str)
        world.go_on(seen=seen and not by_hand)
        before = world.snapshot()
        faults = ["spoils_data", *([] if by_hand else MODES[mode])]
        for fault in faults:
            world.fault(fault)
        command = None
        if by_hand:
            assert world.run(world.patched(MODES[mode])) == 9
            command = world.state()["restore"]
        world.run(world.patched(KILL % point, command))
        if "CUT" not in world.done.stdout:
            break
        for fault in faults:
            world.clear(fault)
        notes = go_on(world, before, seen)
        bad += any(note.startswith("BAD") for note in notes)
        if notes:
            where = world.where
            print(f"{title}, {point} {where}: {'; '.join(notes)}", flush=True)
    print(f"{title}: {point - 1} points, {bad} bad", flush=True)
    return point - 1, bad


def _new(folder: Path) -> Path:
    folder.mkdir()
    return folder


def go_on(world: World, before: dict, seen: bool) -> list[str]:
    world.where, notes = world.done.stdout.partition("CUT ")[2].strip(), []
    marked = any((world.updates / name / MARKER).exists() for name in ("backup-new", "backup"))
    begun = f"install {NEXT}" in world.calls
    state = world.state() if (world.updates / "state.json").exists() else {}
    failed = state.get("status") == "failed" or (state.get("status") == "running"
                                                 and state["step"] not in ("quit", "backup"))
    if seen:
        world.seen()
    elif failed and (world.run(world.patched("", state["restore"]))
                     or world.snapshot() != before):
        notes.append("BAD the command does not bring it back")
    harmed = world.snapshot() != before
    for step in ("cut", "first abort", "second abort"):
        if step != "cut":
            world.abort()
        held = list(world.held().values())
        if not held or "changed = true" in held or harmed and "second = true" not in held:
            notes.append(f"BAD {step}: {world.held()}")
        elif not harmed and not begun and "former = true" not in held:
            notes.append(f"{'window' if marked else 'BAD'} {step}: {world.held()}")
    world.prepare()
    if world.run(world.patched("")) or list(world.complete()) != ["backup"]:
        notes.append(f"BAD the next update: {world.state()['error']} {world.held()}")
    return notes


def main() -> int:
    with tempfile.TemporaryDirectory() as folder, ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda job: sweep(Path(folder), *job),
                                product(MODES, (True, False))))
    points, bad = (sum(column) for column in zip(*results, strict=True))
    print(f"{points} points, {bad} bad")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
