"""The helper that replaces Spine, Thalamus and Colliculus by a new version, while they are stopped:

    <uv's Python> -I update_helper.py update <plan.json>
    <uv's Python> -I update_helper.py restore <folder of a backup>

`update` quits the apps, backs up their data, runs the installer of the new version and checks that
it works. When it does not, the former version comes back with its data. `restore` is that way back
alone, run by hand: after a failure, or later. Exit code 0 when the new version, or with `restore`
the former one, is there and works, else 1.

It runs detached from Spine, which it stops, and tells in updates/state.json how far it is: a status
("running", then "updated", "restored", "aborted" before anything was changed, or "failed" when the
way back did not work either) and the step. While it runs it holds the lock updates/helper.lock, so
there is never a second one, and a "running" without a holder (helper_runs) is a helper that died.
All else is in logs/update.log.

Spine copies this file and update_data.py beside the download, and both lie in each backup, so they
import nothing but the standard library and nothing of Spine, which they replace."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

if __package__:
    from spine_app.update_data import (MANIFEST, StepFailed, UndoFailed, back_up, flush, remove,
                                       remove_backup, restore_data, retry, sync)
else:
    # Run as a script: -I leaves the script's own folder out of sys.path.
    sys.dont_write_bytecode = True          # nothing is added to a backup
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from update_data import (MANIFEST, StepFailed, UndoFailed, back_up, flush, remove,
                             remove_backup, restore_data, retry, sync)

if os.name == "nt":
    import msvcrt

    def _lock_now(fd: int) -> None:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)          # the first byte: nothing was read before

    def _unlock(fd: int) -> None:
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)          # closing alone frees it only later

    _HELD: type[OSError] = PermissionError
else:
    import fcntl

    def _lock_now(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)

    _HELD = BlockingIOError

WAIT = 60.0             # seconds the installed Spine has to answer
# Seconds until the companions are asked to quit once more: Spine starts them in the background, and
# one may come up only after it was asked.
PAUSE = 3.0
# Seconds to try for the lock: Spine takes it for a moment when it asks whether a helper runs.
LOCK_WAIT = 2.0
ASK_WAIT = 0.3          # the same for Spine: two that ask at once see each other
POLL = 0.5              # seconds between two questions whether Spine answers
# Seconds for one call of an app. `--quit` ends by itself before that, unless Spine is still busy
# with a restore of its own, which it finishes first.
CALL_WAIT = 10.0
LIST_WAIT = 60.0
QUIT_WAIT = 120.0
NOT_STOPPED = 2         # what the apps' `--quit` ends with when one does not stop

NEW, BACKUP, BACKUP_NEW, BACKUP_OLD = "new", "backup", "backup-new", "backup-old"
STATE = "state.json"
# The steps of state.json in which nothing was changed yet, and those in which no Spine may start,
# as it would write into data that are copied or put back (update_prepare.saving). In the others,
# `install`, `check` and `reinstall`, an installer starts Spine itself.
UNTOUCHED = ("quit", "backup")
SAVING = (*UNTOUCHED, "restore")
LOCK = "helper.lock"
# In backup-new/ from the moment its update installs, or a restore from it touches the data, until
# the way back is done: with it, that backup is the good one, whatever became of state.json. Without
# it, it holds what is installed anyway.
MARKER = "install-begun"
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


# --- one at a time ---

def helper_runs(updates: Path) -> bool:
    """Whether a helper is at work on `updates`, for Spine. Creates nothing. A lock that cannot be
    asked counts as held: an update that is refused does no harm."""
    end = time.monotonic() + ASK_WAIT
    while True:
        try:
            fd = os.open(updates / LOCK, os.O_RDWR)
            try:
                _lock_now(fd)
                _unlock(fd)
                return False
            finally:
                os.close(fd)
        except FileNotFoundError:
            return False
        except OSError:                         # held, or not to be asked
            if time.monotonic() >= end:
                return True
        time.sleep(0.02)


@contextmanager
def _only_one(updates: Path) -> Iterator[None]:
    """Hold the lock. The system frees it when this process ends, however it ends; the programs it
    starts do not get it (Python passes on no file they are not given). StepFailed when another
    helper has it."""
    fd = os.open(updates / LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        end = time.monotonic() + LOCK_WAIT
        while True:
            try:
                _lock_now(fd)
                break
            except _HELD:
                if time.monotonic() >= end:
                    raise StepFailed("Another update or restore is still at work. Wait for it. "
                                     "Should it hang, restart the computer, and run this command "
                                     "again.") from None
            time.sleep(0.1)
        try:
            yield
        finally:
            _unlock(fd)
    finally:
        os.close(fd)


# --- the two commands ---

def update(plan_path: Path) -> int:
    updates = plan_path.parent.parent           # updates/new/plan.json
    try:
        with _only_one(updates):
            return _update(updates, plan_path)
    except (OSError, StepFailed) as exc:        # of the lock: _update ends in a state by itself
        print(f"Nothing was changed. {_text(exc)}", file=sys.stderr)
        return 1


def _update(updates: Path, plan_path: Path) -> int:
    former = _read_state(updates)
    if former.get("status") == "failed" or (former.get("status") == "running"
                                            and former.get("step") not in UNTOUCHED):
        # backup-new/ is the only good copy then, and a new backup would empty it.
        print("An earlier update did not end well. Bring the former version back first; "
              f"{updates / STATE} names the command.", file=sys.stderr)
        return 1
    run, backup = Run(updates), None
    try:
        _settle(run)
        run.step("quit")
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        run.use(plan, to=plan["to"])
        _quit_apps(run)
        run.step("backup")
        backup = updates / BACKUP_NEW
        back_up(plan, backup)
        _write_restore_text(backup, plan)
        # On the disk before anything changes: after a power cut it is what Spine shows.
        run.step("install", restore=restore_command(backup))
        # After the state: cut off in between, nothing was installed, and this backup is not needed.
        _mark(backup)
    except Exception as exc:
        return _abort(run, exc, backup)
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
    except (OSError, ValueError, KeyError, TypeError) as exc:
        _say(f"The backup in {folder} cannot be used ({folder / MANIFEST}: {_text(exc)}). "
             "Nothing was changed.")
        return 1
    try:
        with _only_one(updates):
            run = Run(updates, by_hand=True)
            run.use(manifest, to=_read_state(updates).get("to"))
            run.log(f"Bringing back the version {_builds(builds)} with its data, from {folder}.")
            run.log("Everything that was added or changed in Spine, Thalamus and Colliculus since "
                    "this backup was made is replaced.")
            run.log(f"The installer takes some minutes; what it says is in {run.log_path}.")
            return _bring_back(run, folder, builds, None)
    except (OSError, StepFailed, KeyError, TypeError) as exc:
        _say(f"Nothing was changed. {_text(exc)}")
        return 1


# --- how they end ---

def _abort(run: Run, exc: Exception, backup: Path | None) -> int:
    """Nothing was changed: there is nothing to bring back, only Spine to start again. `backup` is
    the one this run began, if any; another one in its place may be the only good one."""
    run.log(f"The update did not start: {_text(exc)}")
    if backup is not None:
        run.discard(backup)
    run.discard(run.updates / NEW)
    run.end("aborted", error=_text(exc))
    _start_spine(run)
    return 1


def _finish(run: Run) -> int:
    """The new version works: its backup takes the place of the former one."""
    run.log("The update worked.")
    run.discard(run.updates / NEW)
    # Said before the swap and again after it, so that a cut in between never leaves a command for
    # the backup before. Could it not be said, state.json goes on naming backup-new/, which stays.
    if run.end("updated", restore=restore_command(run.updates / BACKUP_NEW)):
        try:
            _swap_backups(run)
        except Exception as exc:
            run.log(f"{run.updates / BACKUP} could not be replaced: {_text(exc)}")
        else:
            run.end("updated", restore=restore_command(run.updates / BACKUP))
    return 0


def _bring_back(run: Run, folder: Path, builds: dict, error: str | None) -> int:
    """Bring the former version of `builds` back with its data from the backup in `folder`, after
    `error`, or by hand without one. Exit code 0 only when it was asked for and worked. By hand, a
    failure before the data were touched leaves state.json as it was."""
    command = restore_command(folder)
    by_hand = error is None
    # Whether anything differs from what this command found. After a failed update it does.
    changed = not by_hand
    spent = folder.name == BACKUP_NEW           # it goes once it has done its work
    marked = not spent or (folder / MARKER).is_file()
    if not by_hand:
        run.log(f"The update did not work: {error}")
    try:
        # Before the apps are quit: no Spine may come up again until the data are back.
        run.step("restore", must=False, error=error, restore=command)
        if not _script(folder / "installer").is_file():
            raise StepFailed(f"The installer of the former version is missing: "
                             f"{_script(folder / 'installer')}")
        broken = _quit_apps(run, restoring=True)
        if not marked:
            # From here on the data may be half put back, and this is the only good copy.
            _mark(folder)
        run.log("Putting the data back.")
        former, changed = changed, True
        try:
            left = restore_data(folder)
        except UndoFailed:
            raise
        except StepFailed:                      # it took back all it had done
            changed = former
            raise
        for path in left:
            run.log(f"Could not be removed, and may hold keys: {path}")
        if broken:
            # The installer refuses to replace a Spine that cannot answer, but not one that is gone.
            remove(Path(run.programs["spine"]))
        _let_spine_start(run)
        _install(run, folder / "installer")
        _check(run, builds)
    except (Exception, KeyboardInterrupt) as exc:
        why = f"The former version could not be brought back: {_text(exc)}"
        run.log(why if changed else f"{why} Nothing was changed.")
        run.log(f"The backup is kept. To try again, run: {shown(command)}")
        if changed:
            run.end("failed", error=why if by_hand else f"{error} {why}", restore=command)
        else:
            if not marked:
                run.discard(folder / MARKER)
            run.take_back()
        if not isinstance(exc, UndoFailed):     # no app on data that are half one, half the other
            _start_spine(run)
        return 1
    run.log("The former version is back and runs.")
    run.discard(run.updates / NEW)
    if spent:
        run.discard(folder / MARKER)
    # The backup goes only once state.json no longer names it.
    if run.end("restored", error=error, restore=None if spent else command) and spent:
        run.discard(folder)
    return 0 if by_hand else 1


def _let_spine_start(run: Run) -> None:
    """The data are back, and the installer starts Spine, which refuses as long as state.json says
    `restore`. Could the next step not be written (a full disk), the file goes: the marker in the
    backup still tells the next update what it needs to know."""
    if run.step("reinstall", must=False):
        return
    state = _read_state(run.updates)
    if state.get("status") == "running" and state.get("step") in SAVING:
        run.discard(run.updates / STATE)


def _start_spine(run: Run) -> None:
    """Its pages say what happened."""
    spine = run.programs.get("spine")
    if spine is not None and os.path.exists(spine) and not _answers(run, spine):
        run.start(spine)


# --- the steps ---

def _quit_apps(run: Run, *, restoring: bool = False) -> bool:
    """Stop all three, Spine first, which would start the others again. StepFailed when one does not
    stop: its data would change while they are copied. When `restoring`, an app may be gone or
    unable to run, by what the failed install left: then it does not run either. Returns whether
    Spine is there but cannot run."""
    broken = False
    for app in run.programs:
        broken |= not _quit(run, app, restoring) and app == "spine"
    if restoring:
        time.sleep(run.pause)
        for app in run.programs:
            if app != "spine":
                _quit(run, app, restoring)
    return broken


def _quit(run: Run, app: str, restoring: bool) -> bool:
    """False when the app is there but cannot run."""
    title, program = TITLES[app], run.programs[app]
    if restoring and not os.path.exists(program):
        run.log(f"{title} is not installed.")
        return True
    run.log(f"Stopping {title}.")
    why = None
    try:
        code = run.call(_command(app, program, "--quit"), timeout=QUIT_WAIT)
    except subprocess.TimeoutExpired:
        code, why = NOT_STOPPED, f"no answer within {QUIT_WAIT:g} seconds"
    except OSError as exc:
        code, why = None, _text(exc)
    if code == 0:
        return True
    why = why or f"exit code {code}"
    if code == NOT_STOPPED or not restoring:
        again = "run the command again" if restoring else "try again"
        raise StepFailed(f"{title} did not stop ({why}). Quit it on its page, end its process or "
                         f"restart the computer, then {again}.")
    run.log(f"{title} cannot run ({why}).")
    return False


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
        remove_backup(old)
        retry(os.rename, kept, old)
    try:
        retry(os.rename, new, kept)
    except OSError:
        if old.exists():
            retry(os.rename, old, kept)
        raise
    try:
        path = kept / RESTORE_TEXT
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace(shown(restore_command(new)), shown(restore_command(kept))),
                        encoding="utf-8")
    except OSError as exc:
        run.log(f"{RESTORE_TEXT} still names {new}: {_text(exc)}")
    run.discard(kept / MARKER)
    run.discard(old)


def _mark(backup: Path) -> None:
    """On the disk before anything changes."""
    path = backup / MARKER
    path.write_text("Installing has begun: this is the only good copy.\n", encoding="utf-8")
    flush(path)
    sync(path)


def _settle(run: Run) -> None:
    """Put the backup an earlier update left in backup-new/ in its place, backup/, or away. The
    folder itself says which (MARKER): state.json may be gone or tell of a later run."""
    new = run.updates / BACKUP_NEW
    if (new / MANIFEST).is_file() and (new / MARKER).is_file():
        _swap_backups(run)
        return
    run.discard(new)
    if (run.updates / BACKUP / MANIFEST).is_file():
        run.discard(run.updates / BACKUP_OLD)


# --- the run ---

class Run:
    """One run of this helper: its state.json, its log and the programs it calls. Its working folder
    is updates/, as Windows cannot remove the one of a running program."""

    def __init__(self, updates: Path, *, by_hand: bool = False) -> None:
        self.updates, self.by_hand = updates, by_hand
        self.programs: dict[str, str] = {}
        self.wait, self.pause = WAIT, PAUSE
        self._state: dict = dict.fromkeys(
            ("status", "step", "error", "from", "to", "at", "restore"))
        self._state["step"] = "quit"
        self._found: bytes | None = None        # state.json as this run found it
        with suppress(OSError):
            self._found = (updates / STATE).read_bytes()
        self.log_path = updates.parent / "logs" / "update.log"
        self._log = None
        os.chdir(updates)
        with suppress(OSError):
            self.log_path.parent.mkdir(exist_ok=True)
            # Not buffered, and appending: the programs write into it as well.
            self._log = self.log_path.open("ab", buffering=0)
            if not by_hand:                     # which needs to know why the update failed
                self._log.truncate(0)

    def use(self, plan: dict, *, to: str | None) -> None:
        """Take what plan.json or a manifest names. `wait` and `pause` are there for the tests."""
        self.programs = {app: plan["programs"][app] for app in TITLES}
        self.wait, self.pause = plan.get("wait", WAIT), plan.get("pause", PAUSE)
        self._state.update({"from": plan["from"], "to": to})

    def log(self, text: str) -> None:
        if self.by_hand:
            _say(text)
        if self._log is not None:
            with suppress(OSError):
                line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {text}\n"
                self._log.write(line.encode("utf-8", "replace"))

    def step(self, step: str, *, must: bool = True, **fields: object) -> bool:
        """Say that `step` begins; whether that could be written. Before the install it `must` be: a
        helper that died in an install nobody knows of would pass for one that changed nothing."""
        return self._write({"status": "running", "step": step, **fields}, must=must)

    def end(self, status: str, **fields: object) -> bool:
        """Say how it ended; whether that could be written."""
        return self._write({"status": status, "error": None, "restore": None, **fields}, must=False)

    def take_back(self) -> None:
        """Have state.json as this run found it: nothing was changed."""
        path = self.updates / STATE
        try:
            if self._found is None:
                path.unlink(missing_ok=True)
            else:
                self._replace(self._found)
        except OSError as exc:
            self.log(f"Could not write {path}: {_text(exc)}")

    def _write(self, fields: dict, *, must: bool) -> bool:
        state = {**self._state, **fields, "at": datetime.now(UTC).isoformat()}
        try:
            self._replace(json.dumps(state, indent=2).encode())
        except Exception as exc:
            if must:
                raise
            self.log(f"Could not write {self.updates / STATE}: {_text(exc)}")
            self._state = state
            return False
        self._state = state
        return True

    def _replace(self, content: bytes) -> None:
        path = self.updates / STATE
        temp = path.with_name(f"{STATE}.tmp")
        temp.write_bytes(content)
        flush(temp)
        retry(os.replace, temp, path)
        sync(path)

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

    def discard(self, path: Path) -> None:
        """Remove a file or a folder that is no longer needed; one that stays is no failure."""
        try:
            if path.is_dir():
                remove_backup(path)
            else:
                remove(path)
        except OSError as exc:
            self.log(f"Could not remove {path}: {_text(exc)}")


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
