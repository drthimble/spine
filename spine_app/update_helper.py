"""The helper that replaces Spine, Thalamus and Colliculus by a new version, while they are stopped:

    <uv's Python> -I update_helper.py update <plan.json>
    <uv's Python> -I update_helper.py restore <folder of a backup>

`update` quits the apps, backs up their data, runs the installer of the new version and checks that
it works. When it does not, the former version comes back with its data. `restore` is that way back
alone, run by hand: after a failure, or later. Exit code 0 when the new version, or with `restore`
the former one, is there and works, else 1.

It runs detached from Spine, which it stops, and tells in updates/state.json how far it is: a status
("running", then "updated", "restored", "aborted" before anything was changed, or "failed" when the
way back did not work either) and the step. It touches that file every BEAT seconds, so a "running"
that grows old is a helper that died. All else is in logs/update.log.

Spine copies this file and update_data.py beside the download, and both lie in each backup, so they
import nothing but the standard library and nothing of Spine, which they replace."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

if __package__:
    from spine_app.update_data import (MANIFEST, StepFailed, _flush, _remove, _remove_backup,
                                       _retry, _sync, back_up, restore_data)
else:
    # Run as a script: -I leaves the script's own folder out of sys.path.
    sys.dont_write_bytecode = True          # nothing is added to a backup
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from update_data import (MANIFEST, StepFailed, _flush, _remove, _remove_backup, _retry, _sync,
                             back_up, restore_data)

WAIT = 60.0             # seconds the installed Spine has to answer
BEAT = 2.0              # seconds between two touches of state.json
DEAD = 30.0             # seconds without a touch after which a helper counts as dead
POLL = 0.5              # seconds between two questions whether Spine answers
# Seconds for one call of an app. `--quit` ends by itself before that, unless Spine is still busy
# with a restore of its own, which it finishes first.
CALL_WAIT = 10.0
LIST_WAIT = 60.0
QUIT_WAIT = 120.0
NOT_STOPPED = 2         # what the apps' `--quit` ends with when one does not stop

NEW, BACKUP, BACKUP_NEW, BACKUP_OLD = "new", "backup", "backup-new", "backup-old"
STATE = "state.json"
RESTORE_TEXT = "RESTORE.txt"
TITLES = {"spine": "Spine", "thalamus": "Thalamus", "colliculus": "Colliculus"}


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] in ("update", "restore"):
        # Absolute before the working folder changes.
        path = Path(os.path.abspath(argv[1]))
        return update(path) if argv[0] == "update" else restore(path)
    print("usage: update_helper.py update <plan.json> | restore <folder of a backup>",
          file=sys.stderr)
    return 1


# --- the two commands ---

def update(plan_path: Path) -> int:
    updates = plan_path.parent.parent           # updates/new/plan.json
    former = _read_state(updates)
    if former.get("status") == "failed" or (former.get("status") == "running"
                                            and former.get("step") not in ("quit", "backup")):
        # backup-new/ is the only good copy then, and a new backup would empty it.
        print("An earlier update did not end well. Bring the former version back first; "
              f"{updates / STATE} names the command.", file=sys.stderr)
        return 1
    run = Run(updates)
    with run.beating():
        try:
            run.step("quit")
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            run.use(plan, to=plan["to"])
            _settle(run, former)
            _quit_apps(run)
            run.step("backup")
            backup = updates / BACKUP_NEW
            back_up(plan, backup)
            _write_restore_text(backup, plan)
            # On the disk before anything changes: after a power cut it is what Spine shows.
            run.step("install", restore=restore_command(backup))
        except Exception as exc:
            return _abort(run, exc)
        try:
            _install(run, Path(plan["installer"]))
            run.step("check", must=False)
            _check(run, dict.fromkeys(run.programs, plan["to"]))
        except Exception as exc:
            return _bring_back(run, backup, plan["from"], _text(exc))
        return _finish(run)


def restore(folder: Path) -> int:
    """By hand, in a terminal: Spine may be unable to run, so it says there what it does."""
    try:
        manifest = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
        updates, builds = Path(manifest["updates"]), manifest["from"]
        former = _read_state(updates)
        state = updates / STATE
        if former.get("status") == "running" and time.time() - state.stat().st_mtime < DEAD:
            _say("An update is still at work, so nothing was done. Wait for it. Should it hang, "
                 "restart the computer, and run this command again.")
            return 1
        run = Run(updates, by_hand=True)
        run.use(manifest, to=former.get("to"))
    except Exception as exc:
        _say(f"The backup in {folder} cannot be used ({folder / MANIFEST}: {_text(exc)}). "
             "Nothing was changed.")
        return 1
    run.log(f"Bringing back the version {_builds(builds)} with its data, from {folder}.")
    run.log("Everything that was added or changed in Spine, Thalamus and Colliculus since this "
            "backup was made is replaced.")
    with run.beating():
        return _bring_back(run, folder, builds, None)


# --- how they end ---

def _abort(run: Run, exc: Exception) -> int:
    """Nothing was changed: there is nothing to bring back, only Spine to start again."""
    run.log(f"The update did not start: {_text(exc)}")
    for name in (BACKUP_NEW, NEW):
        run.discard(run.updates / name)
    run.end("aborted", error=_text(exc))
    spine = run.programs.get("spine")
    if spine is not None and not _answers(run, spine):
        run.start(spine)
    return 1


def _finish(run: Run) -> int:
    """The new version works: its backup takes the place of the former one."""
    run.log("The update worked.")
    run.discard(run.updates / NEW)
    # Said first: cut off in between, the next update swaps them (_settle). Could it not be said,
    # state.json goes on naming backup-new/, which then has to stay.
    if run.end("updated", restore=restore_command(run.updates / BACKUP)):
        try:
            _swap_backups(run)
        except Exception as exc:
            run.log(f"{run.updates / BACKUP} could not be replaced: {_text(exc)}")
            run.end("updated", restore=restore_command(run.updates / BACKUP_NEW))
    return 0


def _bring_back(run: Run, folder: Path, builds: dict, error: str | None) -> int:
    """Bring the former version of `builds` back with its data from the backup in `folder`, after
    `error`, or by hand without one. Exit code 0 only when it was asked for and worked."""
    if error is not None:
        run.log(f"The update did not work: {error}")
    command = restore_command(folder)
    run.step("restore", must=False, error=error, restore=command)
    try:
        if not _script(folder / "installer").is_file():
            raise StepFailed(f"The installer of the former version is missing: "
                             f"{_script(folder / 'installer')}")
        _quit_apps(run, restoring=True)
        run.log("Putting the data back.")
        for left in restore_data(folder):
            run.log(f"Could not be removed, and may hold keys: {left}")
        _install(run, folder / "installer")
        _check(run, builds)
    except (Exception, KeyboardInterrupt) as exc:
        why = f"The former version could not be brought back: {_text(exc)}"
        run.log(why)
        run.log(f"The backup is kept. To try again, run: {shown(command)}")
        run.end("failed", error=f"{error} {why}" if error else why, restore=command)
        return 1
    run.log("The former version is back and runs.")
    spent = folder.name == BACKUP_NEW
    run.discard(run.updates / NEW)
    # The backup goes only once state.json no longer names it.
    if run.end("restored", error=error, restore=None if spent else command) and spent:
        run.discard(folder)
    return 0 if error is None else 1


# --- the steps ---

def _quit_apps(run: Run, *, restoring: bool = False) -> None:
    """Stop all three, Spine first, which would start the others again. StepFailed when one does not
    stop: its data would change while they are copied. When `restoring`, an app may be gone or
    unable to run, by what the failed install left: then it does not run either."""
    for app, program in run.programs.items():
        if restoring and not os.path.exists(program):
            run.log(f"{TITLES[app]} is not installed.")
            continue
        run.log(f"Stopping {TITLES[app]}.")
        why = None
        try:
            code = run.call(_command(app, program, "--quit"), timeout=QUIT_WAIT)
        except subprocess.TimeoutExpired:
            code, why = NOT_STOPPED, f"no answer within {QUIT_WAIT:g} seconds"
        except OSError as exc:
            code, why = None, _text(exc)
        if code == 0:
            continue
        why = why or f"exit code {code}"
        if code == NOT_STOPPED or not restoring:
            raise StepFailed(f"{TITLES[app]} did not stop ({why}). Quit it on its page.")
        run.log(f"{TITLES[app]} cannot run ({why}).")
        if app == "spine":
            # The installer refuses to replace a Spine that cannot answer, but not one that is gone.
            _remove(Path(program))


def _install(run: Run, folder: Path) -> None:
    """Without a limit of time: to end an installer in the middle would be worse than to wait."""
    run.log(f"Running the installer in {folder}.")
    code = run.call(installer_command(folder))
    if code != 0:
        raise StepFailed(f"The installer failed (exit code {code}).")


def _check(run: Run, builds: dict) -> None:
    """Spine, which the installer started, answers, and each app runs and has its build."""
    run.log("Waiting for Spine to answer.")
    end = time.monotonic() + run.wait
    while True:
        last = time.monotonic() >= end
        if _answers(run, run.programs["spine"], quiet=not last):
            break
        if last:
            raise StepFailed(f"Spine did not answer within {run.wait:g} seconds.")
        time.sleep(POLL)
    for app, program in run.programs.items():
        build = _installed_build(run, app, program)
        if build != builds[app]:
            raise StepFailed(f"{TITLES[app]} has the build {build}, not {builds[app]}.")


def _answers(run: Run, spine: str, *, quiet: bool = True) -> bool:
    """Whether Spine answers. `--url` prints the key, so its output goes nowhere; what it says on
    stderr goes to the log unless `quiet`."""
    try:
        return run.call(_command("spine", spine, "--url"), stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL if quiet else None, timeout=CALL_WAIT) == 0
    except (OSError, subprocess.TimeoutExpired) as exc:
        if not quiet:
            run.log(_text(exc))
        return False


def _installed_build(run: Run, app: str, program: str) -> str | None:
    # A file, not a pipe: on Windows a pipe stays open while a child of an ended program lives.
    with tempfile.TemporaryFile() as out:
        try:
            code = run.call(_command(app, program, "--backup-list"), stdout=out, timeout=LIST_WAIT)
            out.seek(0)
            if code == 0:
                return json.loads(out.read())["build"]
            why = f"exit code {code}"
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as exc:
            why = _text(exc)
    raise StepFailed(f"{TITLES[app]} does not run ({why}).")


def _command(app: str, program: str, option: str) -> list[str]:
    return [program, option] if app == "spine" else [program, "app", option]


def _script(folder: Path) -> Path:
    return folder / ("install.ps1" if os.name == "nt" else "install.sh")


def installer_command(folder: Path) -> list[str]:
    """Not install.cmd on Windows, which waits for a key at its end."""
    if os.name == "nt":
        return ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                str(_script(folder))]
    return ["/bin/sh", str(_script(folder))]


# --- the backups ---

def restore_command(folder: Path) -> list[str]:
    return [sys.executable, "-I", str(folder / "update_helper.py"), "restore", str(folder)]


def shown(command: list[str]) -> str:
    """`command` as the user types it: in a Terminal, on Windows in a Command Prompt."""
    return subprocess.list2cmdline(command) if os.name == "nt" else shlex.join(command)


def _write_restore_text(folder: Path, plan: dict) -> None:
    where = "a Command Prompt" if os.name == "nt" else "a terminal"
    (folder / RESTORE_TEXT).write_text(
        f"The backup of Spine, Thalamus and Colliculus, made on "
        f"{datetime.now().strftime('%Y-%m-%d %H:%M')}, before the update from the build\n"
        f"{_builds(plan['from'])} to {plan['to']}. It holds your keys: give it to nobody.\n\n"
        f"To bring that version back with its data, run this in {where}:\n\n"
        f"{shown(restore_command(folder))}\n\n"
        "It stops the three apps, puts the data of this backup back and installs the former\n"
        "version. Everything that was added or changed in the apps since the backup is replaced.\n",
        encoding="utf-8")


def _builds(builds: dict) -> str:
    return ", ".join(dict.fromkeys(str(build) for build in builds.values()))


def _swap_backups(run: Run) -> None:
    """backup-new/ becomes backup/ by renaming, so that one of them is complete at any moment. Can
    be run again after it was cut off."""
    new, kept, old = (run.updates / name for name in (BACKUP_NEW, BACKUP, BACKUP_OLD))
    if kept.exists():
        _remove_backup(old)
        _retry(os.rename, kept, old)
    try:
        _retry(os.rename, new, kept)
    except OSError:
        if old.exists():
            _retry(os.rename, old, kept)
        raise
    try:
        path = kept / RESTORE_TEXT
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace(shown(restore_command(new)), shown(restore_command(kept))),
                        encoding="utf-8")
    except OSError as exc:
        run.log(f"{RESTORE_TEXT} still names {new}: {_text(exc)}")
    run.discard(old)


def _settle(run: Run, former: dict) -> None:
    """Finish what a cut kept the last update from: the swap of its backups."""
    if former.get("status") == "updated" and (run.updates / BACKUP_NEW / MANIFEST).is_file():
        _swap_backups(run)
    elif (run.updates / BACKUP / MANIFEST).is_file():
        run.discard(run.updates / BACKUP_OLD)


# --- the run ---

class Run:
    """One run of this helper: its state.json, its log and the programs it calls. Its working folder
    is updates/, as Windows cannot remove the one of a running program."""

    def __init__(self, updates: Path, *, by_hand: bool = False) -> None:
        self.updates, self.by_hand = updates, by_hand
        self.programs: dict[str, str] = {}
        self.wait, self.beat = WAIT, BEAT
        self._state: dict = dict.fromkeys(
            ("status", "step", "error", "from", "to", "at", "restore"))
        self._lock = threading.Lock()           # of state.json
        self._log = None
        os.chdir(updates)
        with suppress(OSError):
            path = updates.parent / "logs" / "update.log"
            path.parent.mkdir(exist_ok=True)
            # Not buffered, and appending: the programs write into it as well.
            self._log = path.open("ab", buffering=0)
            if not by_hand:                     # which needs to know why the update failed
                self._log.truncate(0)

    def use(self, plan: dict, *, to: str | None) -> None:
        """Take what plan.json or a manifest names. `wait` and `beat` are there for the tests."""
        self.programs = {app: plan["programs"][app] for app in TITLES}
        self.wait, self.beat = plan.get("wait", WAIT), plan.get("beat", BEAT)
        self._state.update({"from": plan["from"], "to": to})

    def log(self, text: str) -> None:
        if self.by_hand:
            _say(text)
        if self._log is not None:
            with suppress(OSError):
                line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {text}\n"
                self._log.write(line.encode("utf-8", "replace"))

    def step(self, step: str, *, must: bool = True, **fields: object) -> None:
        """Say that `step` begins. Before the install it `must` be written down: a helper that died
        in an install nobody knows of would pass for one that changed nothing."""
        self._write({"status": "running", "step": step, **fields}, must=must)

    def end(self, status: str, **fields: object) -> bool:
        """Say how it ended; whether that could be written."""
        return self._write({"status": status, "error": None, "restore": None, **fields}, must=False)

    def _write(self, fields: dict, *, must: bool) -> bool:
        state = {**self._state, **fields, "at": datetime.now(UTC).isoformat()}
        path = self.updates / STATE
        try:
            with self._lock:
                temp = path.with_name(f"{STATE}.tmp")
                temp.write_text(json.dumps(state, indent=2), encoding="utf-8")
                _flush(temp)
                _retry(os.replace, temp, path)
                _sync(path)
        except Exception as exc:
            if must:
                raise
            self.log(f"Could not write {path}: {_text(exc)}")
            self._state = state
            return False
        self._state = state
        return True

    @contextmanager
    def beating(self) -> Iterator[None]:
        """Touch state.json every `beat` seconds, whatever the run is waiting for."""
        done = threading.Event()

        def beat() -> None:
            while not done.wait(self.beat):
                with self._lock, suppress(OSError):
                    os.utime(self.updates / STATE)
        thread = threading.Thread(target=beat, name="beat", daemon=True)
        thread.start()
        try:
            yield
        finally:
            done.set()
            thread.join()

    def call(self, argv: list[str], *, stdout: object = None, stderr: object = None,
             timeout: float | None = None) -> int:
        """The exit code of a program. What it prints goes to the log as it comes, unless the caller
        takes it."""
        log = subprocess.DEVNULL if self._log is None else self._log
        return subprocess.run(argv, stdin=subprocess.DEVNULL,
                              stdout=log if stdout is None else stdout,
                              stderr=log if stderr is None else stderr, timeout=timeout,
                              check=False,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode

    def start(self, program: str) -> None:
        """Start an app that outlives this helper."""
        self.log(f"Starting {program}.")
        quiet = dict.fromkeys(("stdin", "stdout", "stderr"), subprocess.DEVNULL)
        try:
            if os.name != "nt":
                subprocess.Popen([program], start_new_session=True, **quiet)
                return
            flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            try:
                subprocess.Popen([program], **quiet,
                                 creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB)
            except OSError:                     # a job that lets nobody go
                subprocess.Popen([program], creationflags=flags, **quiet)
        except OSError as exc:
            self.log(f"Could not start {program}: {_text(exc)}")

    def discard(self, folder: Path) -> None:
        """Remove a folder that is no longer needed; one that stays is no failure."""
        try:
            _remove_backup(folder)
        except OSError as exc:
            self.log(f"Could not remove {folder}: {_text(exc)}")


def _read_state(updates: Path) -> dict:
    """What an earlier run wrote; {} without one. One that cannot be read counts as a failure where
    there is a backup that it may be about."""
    path = updates / STATE
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(state, dict):
            return state
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        pass
    return {"status": "failed"} if (updates / BACKUP_NEW / MANIFEST).is_file() else {}


def _say(text: str) -> None:
    with suppress(Exception):       # a terminal that is gone, or cannot show a letter
        print(text, flush=True)


def _text(exc: BaseException) -> str:
    if isinstance(exc, StepFailed):
        return str(exc)
    if isinstance(exc, OSError) and exc.strerror:
        return f"{exc.strerror} ({exc.filename})" if exc.filename else exc.strerror
    return f"{type(exc).__name__}: {exc}"


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
