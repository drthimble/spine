"""Stand-ins for the three apps and for the installer of a zip, for the tests of the update helper
(tests/test_app_update_run.py). Each is a launcher that runs this script:

    <python> fake_update.py <world> app <spine|thalamus|colliculus> [arguments of the app]
    <python> fake_update.py <world> install <folder of the installer>

State lies in the folder <world>:
- `<app>.build`: the build of the installed app; `bin/`: the launchers of the apps;
- `spine.running`: there while Spine "runs" (`spine-app` makes it, `--quit` removes it);
- `calls.log`: a line for each call, in order ("spine-app --quit", "install <build>");
- `seen.json`: state.json as the installer of the new version found it;
- `faults/<name>`: a file for each fault that is on; `old` and `new`: the two builds;
- `data/`: what the apps listed, which the new version changes with the fault spoils_data.

The installer does what the real one does: it stops Spine and refuses one that cannot run, keeps
itself in updates/installer and starts Spine, which refuses to start while state.json says that the
data are saved or put back.
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

PROGRAMS = {"spine": "spine-app", "thalamus": "thalamus", "colliculus": "colli"}
KEY = "the-key-of-the-start-url"
LIFETIME = 60.0         # seconds after which a fake that hangs ends by itself


def launcher(folder: Path, name: str) -> Path:
    return folder / (f"{name}.cmd" if os.name == "nt" else name)


def write_launcher(world: Path, app: str) -> None:
    path = launcher(world / "bin", PROGRAMS[app])
    path.parent.mkdir(exist_ok=True)
    script = Path(__file__).absolute()
    if os.name == "nt":
        path.write_text(f'@"{sys.executable}" "{script}" "{world}" app {app} %*\n',
                        encoding="utf-8")
    else:
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "{world}" app {app} "$@"\n',
                        encoding="utf-8")
        path.chmod(0o755)


def write_installer(world: Path, folder: Path, build: str) -> None:
    """A folder like the one of an unpacked zip, for both systems."""
    folder.mkdir(parents=True)
    script = Path(__file__).absolute()
    (folder / "build.txt").write_text(f"{build}\n", encoding="utf-8")
    (folder / "install.sh").write_text(
        f'here=$(cd "$(dirname "$0")" && pwd)\n'
        f'exec "{sys.executable}" "{script}" "{world}" install "$here"\n', encoding="utf-8")
    (folder / "install.ps1").write_text(
        f"& '{sys.executable}' '{script}' '{world}' install $PSScriptRoot\n"
        "exit $LASTEXITCODE\n", encoding="utf-8")


def main(argv: list[str]) -> int:
    world, kind, name, *args = Path(argv[0]), *argv[1:]
    return app(world, name, args) if kind == "app" else install(world, Path(name))


def _on(world: Path, fault: str) -> bool:
    return (world / "faults" / fault).exists()


def _note(world: Path, line: str) -> None:
    with (world / "calls.log").open("a", encoding="utf-8") as calls:
        calls.write(line + "\n")


def _build(world: Path, app: str) -> str:
    return (world / f"{app}.build").read_text(encoding="utf-8")


def app(world: Path, name: str, args: list[str]) -> int:
    _note(world, " ".join([PROGRAMS[name], *args]))
    new = _build(world, name) == (world / "new").read_text(encoding="utf-8")
    running = world / "spine.running"
    if new and _on(world, f"{name}_does_not_start"):
        raise ImportError(f"{name} is broken")
    if args[-1:] == ["--quit"]:
        if _on(world, f"{name}_does_not_quit") or new and _on(world, f"new_{name}_does_not_quit"):
            print(f"{name} did not stop", file=sys.stderr)
            return 2
        if name == "spine":
            running.unlink(missing_ok=True)
        return 0
    if args[-1:] == ["--url"]:
        if not running.exists() or new and _on(world, "spine_does_not_answer"):
            print("Spine is not running", file=sys.stderr)
            return 1
        print(f"http://127.0.0.1:1/start?key={KEY}")
        return 0
    if args[-1:] == ["--backup-list"]:
        print(json.dumps({"version": 1, "build": _build(world, name), "databases": [], "files": [],
                          "folders": []}))
        return 0
    if name == "spine" and not args:
        running.touch()
        return 0
    return 2


def install(world: Path, folder: Path) -> int:
    build = (folder / "build.txt").read_text(encoding="utf-8").strip()
    _note(world, f"install {build}")
    print(f"the installer of {build} says hello", flush=True)
    updates = world / "instance" / "updates"
    new = build == (world / "new").read_text(encoding="utf-8")
    spine = launcher(world / "bin", PROGRAMS["spine"])
    if spine.exists():
        rc = run_spine(world, "--quit")
        if rc:
            print(f"could not run spine-app --quit (rc {rc})", file=sys.stderr)
            return 1
    if new:
        shutil.copy(updates / "state.json", world / "seen.json")
        if _on(world, "installer_hangs"):
            end = time.monotonic() + LIFETIME
            while _on(world, "installer_hangs") and time.monotonic() < end:
                time.sleep(0.05)
            return 1
        if _on(world, "spoils_data"):
            _spoil(world / "data")
    elif _on(world, "old_installer_fails"):
        return 1
    if new and _on(world, "installer_removes_the_apps"):
        shutil.rmtree(world / "bin")
        return 1
    for name in PROGRAMS:
        if new and name == "colliculus" and _on(world, "one_app_keeps_the_old_build"):
            continue
        (world / f"{name}.build").write_text(build, encoding="utf-8")
        write_launcher(world, name)
        if new and _on(world, "installer_fails"):
            return 1                    # after the first of the three
    if folder != updates / "installer":
        shutil.rmtree(updates / "installer", ignore_errors=True)
        shutil.copytree(folder, updates / "installer")
    if _data_in_use(updates / "state.json"):
        print("spine-app: an update is saving the data or putting them back", file=sys.stderr)
        return 2
    return run_spine(world)


def _data_in_use(path: Path) -> bool:
    if not path.is_file():
        return False
    state = json.loads(path.read_text(encoding="utf-8"))
    return state["status"] == "running" and state["step"] in ("quit", "backup", "restore")


def run_spine(world: Path, *args: str) -> int:
    spine = launcher(world / "bin", PROGRAMS["spine"])
    return subprocess.run([str(spine), *args], check=False).returncode


def _spoil(data: Path) -> None:
    con = sqlite3.connect(data / "spine.db")
    with con:
        con.execute("CREATE TABLE new_table (x)")
        con.execute("DELETE FROM chats")
    con.close()
    (data / "spine.toml").write_text("changed = true\n", encoding="utf-8")
    shutil.rmtree(data / "wikis" / "home")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
