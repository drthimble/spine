"""The helper that replaces Spine, Thalamus and Colliculus by a new version, while they are stopped:

    <uv's Python> -I update_helper.py update <plan.json>
    <uv's Python> -I update_helper.py restore <folder of a backup>

`update` quits the apps, backs up their data into a folder of its own, runs the installer of the new
version and checks that it works. When it does not, the former version comes back with its data.
`restore` is that way back alone, run by hand: after a failure, or later. Exit code 0 when the new
version, or with `restore` the former one, is there and works, else 1.

It runs detached from Spine, which it stops. updates/state.json tells how far it is: a status
("running", then "updated", "restored", "aborted" with nothing changed, or "failed" when the way back
did not work either) and the step. Its lock, updates/helper.lock, keeps a second one away and shows
when one has died. All else is in logs/update.log.

Spine copies this file and update_data.py beside the download, and both lie in each backup, so they
import nothing but the standard library and nothing of Spine, which they replace."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
import webbrowser
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

if __package__:
    from spine_app.update_data import (MANIFEST, StepFailed, UndoFailed, back_up, flush, remove,
                                       restore_data, retry, sync)
else:
    # Run as a script: -I leaves the script's own folder out of sys.path.
    sys.dont_write_bytecode = True          # nothing is added to a backup
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from update_data import (MANIFEST, StepFailed, UndoFailed, back_up, flush, remove,
                             restore_data, retry, sync)

if os.name == "nt":
    import msvcrt

    def _lock_now(fd: int) -> None:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)          # the first byte: nothing was read before

    def _unlock(fd: int) -> None:
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)          # closing alone frees it only later
else:
    import fcntl

    def _lock_now(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)

WAIT = 60.0             # seconds the installed Spine has to answer
# Seconds between quitting Spine and the companions on the way back: a Spine that has just started
# starts them in the background, and one may come up only after it was asked to quit.
PAUSE = 3.0
POLL = 0.5              # seconds between two questions whether Spine answers
# Seconds for one call of an app. `--quit` ends by itself before that, unless Spine is still busy
# with a restore of its own, which it finishes first.
CALL_WAIT = 10.0
LIST_WAIT = 60.0
QUIT_WAIT = 120.0
NOT_STOPPED = 2         # what the apps' `--quit` ends with when one does not stop

NEW, STATE, LOCK = "new", "state.json", "helper.lock"
# The steps of state.json in which nothing was changed yet, and those in which no Spine may start,
# as it would write into data that are copied or put back (update_prepare.saving). In the others,
# `install`, `check` and `reinstall`, an installer starts Spine itself.
UNTOUCHED = ("quit", "backup")
SAVING = (*UNTOUCHED, "restore")
RESTORE_PAGE = "RESTORE.html"     # the page of the update (web.release), in new/ and the backup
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
    try:
        fd = os.open(updates / LOCK, os.O_RDWR)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    try:
        _lock_now(fd)
        _unlock(fd)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


@contextmanager
def _only_one(updates: Path) -> Iterator[None]:
    """Hold the lock. The system frees it when this process ends, however it ends; the programs it
    starts do not get it (Python passes on no file they are not given). StepFailed when another
    helper has it."""
    fd = os.open(updates / LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            _lock_now(fd)
        except OSError:
            raise StepFailed("Another update or restore is still at work. Wait for it. Should it "
                             "hang, restart the computer, and run this command again.") from None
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
            return _update(updates, json.loads(plan_path.read_text(encoding="utf-8")))
    except (OSError, ValueError, StepFailed) as exc:
        print(f"Nothing was changed. {_text(exc)}", file=sys.stderr)
        return 1


def _update(updates: Path, plan: dict) -> int:
    run, backup = Run(updates, plan), Path(plan["backup"])
    try:
        run.step("quit")
        _quit_apps(run)
        run.step("backup")
        back_up(plan, backup)
        (backup / RESTORE_PAGE).write_bytes((updates / NEW / RESTORE_PAGE).read_bytes())
        # On the disk before anything changes: after a power cut it is what Spine shows.
        run.step("install", restore=restore_command(backup))
    except Exception as exc:
        run.log(f"The update did not start: {_text(exc)}")
        run.discard(backup)
        run.end("aborted", error=_text(exc))
        _start_spine(run)
        return 1
    try:
        _install(run, Path(plan["installer"]))
        run.step("check")
        _check(run, dict.fromkeys(run.programs, plan["to"]))
    except Exception as exc:
        run.log(f"The update did not work: {_text(exc)}")
        _bring_back(run, backup, plan["from"], _text(exc))
        return 1
    run.log("The update worked.")
    run.end("updated", restore=restore_command(backup))
    for path in updates.glob("backup-*"):
        if path != backup:
            run.discard(path)
    return 0


def restore(folder: Path) -> int:
    """By hand, in a terminal: Spine may be unable to run, so it says there what it does."""
    try:
        manifest = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
        updates, builds = Path(manifest["updates"]), manifest["from"]
        with _only_one(updates):
            run = Run(updates, manifest, by_hand=True)
            run.log(f"Bringing back the version {builds['spine']} with its data, from {folder}.")
            run.log("Everything that was added or changed in the three apps since is replaced. "
                    f"This takes some minutes; what the installer says is in {run.log_path}.")
            return 0 if _bring_back(run, folder, builds, None) else 1
    except (OSError, ValueError, KeyError, TypeError, StepFailed) as exc:
        _say(f"Nothing was changed. {_text(exc)}")
        return 1


def _bring_back(run: Run, folder: Path, builds: dict, error: str | None) -> bool:
    """Bring the former version of `builds` back with its data from the backup in `folder`, after
    `error`, or by hand without one. Whether that worked."""
    command = restore_command(folder)
    try:
        # Before the apps are quit: no Spine may come up again until the data are back.
        run.tell("running", step="restore", error=error, restore=command)
        _quit_apps(run, restoring=True)
        run.log("Putting the data back.")
        for path in restore_data(folder):
            run.log(f"Could not be removed, and may hold keys: {path}")
        run.tell("running", step="reinstall")       # the installer starts Spine
        _install(run, folder / "installer")
        _check(run, builds)
    except (Exception, KeyboardInterrupt) as exc:
        why = f"The former version could not be brought back: {_text(exc)}"
        run.log(why)
        run.log(f"The backup is kept. To try again, run: {shown(command)}")
        run.end("failed", error=f"{error} {why}" if error else why, restore=command)
        if not isinstance(exc, UndoFailed):     # no app on data that are half one, half the other
            _start_spine(run)
        if error and not _comes_up(run):        # by hand the terminal says it
            webbrowser.open((folder / RESTORE_PAGE).as_uri())
        return False
    run.log("The former version is back and runs.")
    run.end("restored", error=error)
    if error:                                   # by hand it may be wanted once more
        run.discard(folder)
    return True


def _start_spine(run: Run) -> None:
    """Detached, unless it runs. Its pages say what happened."""
    if _answers(run):
        return
    apart = ({"start_new_session": True} if os.name != "nt" else {"creationflags":
             subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP})
    with suppress(OSError):                     # the failed install may have removed it
        subprocess.Popen([run.programs["spine"]], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **apart)


# --- the steps ---

def _quit_apps(run: Run, *, restoring: bool = False) -> None:
    """Stop all three, Spine first, which would start the others again. StepFailed when one does not
    stop: its data would change while they are copied. When `restoring`, an app may be gone or
    unable to run, by what the failed install left: then it does not run either."""
    for app, program in run.programs.items():
        if not restoring or os.path.exists(program):
            _quit(run, app, program, restoring)
        if restoring and app == "spine":
            time.sleep(run.pause)


def _quit(run: Run, app: str, program: str, restoring: bool) -> None:
    title = TITLES[app]
    run.log(f"Stopping {title}.")
    try:
        code = run.call(_command(app, program, "--quit"), timeout=QUIT_WAIT).returncode
        why = f"exit code {code}"
    except subprocess.TimeoutExpired:
        code, why = NOT_STOPPED, f"no answer within {QUIT_WAIT:g} seconds"
    except OSError as exc:
        code, why = None, _text(exc)
    if code == 0:
        return
    if code == NOT_STOPPED or not restoring:
        raise StepFailed(f"{title} did not stop ({why}). Quit it on its page, end its process or "
                         "restart the computer, then try again.")
    run.log(f"{title} cannot run ({why}).")
    if app == "spine":
        # The installer refuses to replace a Spine that cannot answer, but not one that is gone.
        remove(Path(program))


def _install(run: Run, folder: Path) -> None:
    """Without a limit of time: to end an installer in the middle would be worse than to wait."""
    run.log(f"Running the installer in {folder}.")
    code = run.call(installer_command(folder)).returncode
    if code != 0:
        raise StepFailed(f"The installer failed (exit code {code}).")


def _check(run: Run, builds: dict) -> None:
    """Spine, which the installer started, answers, and each app runs and has its build."""
    run.log("Waiting for Spine to answer.")
    if not _comes_up(run):
        raise StepFailed(f"Spine did not answer within {run.wait:g} seconds.")
    for app, program in run.programs.items():
        build = _installed_build(run, app, program)
        if build != builds[app]:
            raise StepFailed(f"{TITLES[app]} has the build {build}, not {builds[app]}.")


def _comes_up(run: Run) -> bool:
    end = time.monotonic() + run.wait
    while not _answers(run):
        if time.monotonic() >= end:
            return False
        time.sleep(POLL)
    return True


def _answers(run: Run) -> bool:
    """Whether Spine answers. `--url` prints the key, so its output goes nowhere."""
    try:
        return run.call(_command("spine", run.programs["spine"], "--url"), timeout=CALL_WAIT,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _installed_build(run: Run, app: str, program: str) -> str | None:
    try:
        done = run.call(_command(app, program, "--backup-list"), stdout=subprocess.PIPE,
                        timeout=LIST_WAIT)
        return json.loads(done.stdout)["build"]
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError) as exc:
        raise StepFailed(f"{TITLES[app]} does not run ({_text(exc)}).") from exc


def _command(app: str, program: str, option: str) -> list[str]:
    return [program, option] if app == "spine" else [program, "app", option]


def installer_command(folder: Path) -> list[str]:
    """Not install.cmd on Windows, which waits for a key at its end."""
    if os.name == "nt":
        return ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                str(folder / "install.ps1")]
    return ["/bin/sh", str(folder / "install.sh")]


# --- the backup ---

def backup_folder(updates: Path, build: str) -> Path:
    """The folder that the backup of an update to `build` gets: one that is not there yet."""
    folder, number = updates / f"backup-{build}", 1
    while folder.exists():
        number += 1
        folder = updates / f"backup-{build}-{number}"
    return folder


def restore_command(folder: Path) -> list[str]:
    """Of uv's own Python, in Spine as well, whose environment the installer replaces; on Windows
    python.exe, as the pythonw.exe a GUI program runs with prints nothing in a terminal."""
    python = Path(sys._base_executable)
    if python.name.lower() == "pythonw.exe":
        python = python.with_name("python.exe")
    return [str(python), "-I", str(folder / "update_helper.py"), "restore", str(folder)]


def shown(command: list[str]) -> str:
    """`command` as the user types it: in a Terminal, on Windows in a Command Prompt."""
    return subprocess.list2cmdline(command) if os.name == "nt" else shlex.join(command)


# --- the run ---

class Run:
    """One run of this helper: its state.json, its log and the programs it calls. Its working folder
    is updates/, as Windows cannot remove the one of a running program. `plan` is plan.json or the
    manifest of a backup; `wait` and `pause` in it are there for the tests."""

    def __init__(self, updates: Path, plan: dict, *, by_hand: bool = False) -> None:
        self.updates, self.by_hand = updates, by_hand
        self.programs = {app: plan["programs"][app] for app in TITLES}
        self.wait, self.pause = plan.get("wait", WAIT), plan.get("pause", PAUSE)
        self._state = {"status": "running", "step": "quit", "error": None, "restore": None,
                       "to": plan.get("to")}
        self.log_path = updates.parent / "logs" / "update.log"
        self._log = None
        os.chdir(updates)
        with suppress(OSError):
            self.log_path.parent.mkdir(exist_ok=True)
            # Not buffered, and appending: the programs write into it as well.
            self._log = self.log_path.open("ab", buffering=0)
            if not by_hand:                     # which needs to know why the update failed
                self._log.truncate(0)

    def log(self, text: str) -> None:
        if self.by_hand:
            _say(text)
        if self._log is not None:
            with suppress(OSError):
                line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {text}\n"
                self._log.write(line.encode("utf-8", "replace"))

    def step(self, step: str, **fields: object) -> None:
        """Say that `step` begins; an error when that cannot be written, and the update ends."""
        self._state |= {"step": step, **fields, "at": datetime.now(UTC).isoformat()}
        path = self.updates / STATE
        temp = path.with_name(f"{STATE}.tmp")
        temp.write_text(json.dumps(self._state, indent=2), encoding="utf-8")
        flush(temp)
        retry(os.replace, temp, path)
        sync(path)

    def tell(self, status: str, **fields: object) -> None:
        """Say how far it is, or how it ended; the way back goes on also without that."""
        self._state["status"] = status
        try:
            self.step(**{"step": self._state["step"], **fields})
        except OSError as exc:
            self.log(f"Could not write {self.updates / STATE}: {_text(exc)}")

    def end(self, status: str, *, error: str | None = None,
            restore: list[str] | None = None) -> None:
        self.discard(self.updates / NEW)
        self.tell(status, error=error, restore=restore)

    def call(self, argv: list[str], *, stdout: int | None = None, stderr: int | None = None,
             timeout: float | None = None) -> subprocess.CompletedProcess:
        """Run a program. What it prints goes to the log as it comes, unless the caller takes it."""
        log = subprocess.DEVNULL if self._log is None else self._log
        return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=stdout or log,
                              stderr=stderr or log, timeout=timeout, check=False,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def discard(self, path: Path) -> None:
        """Remove a folder that is no longer needed; one that stays is no failure."""
        try:
            remove(path)
        except OSError as exc:
            self.log(f"Could not remove {path}: {_text(exc)}")


def _say(text: str) -> None:
    with suppress(Exception):       # a terminal that is gone, or cannot show a letter
        print(text, flush=True)


def _text(exc: BaseException) -> str:
    return str(exc) if isinstance(exc, (StepFailed, OSError)) else f"{type(exc).__name__}: {exc}"


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
