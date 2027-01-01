"""The part of an update of Dr.Thimble that Spine does itself, while all three apps still run: it
asks each what must be saved, checks that there is room for that, downloads the new version and
checks it, and lays all of it with a plan.json into updates/new/. So whatever can fail fails before
anything is touched. Then it starts the helper (update_helper) detached, which quits Spine and does
the rest. What came of that stands in updates/state.json (read_result). No Flask here."""
from __future__ import annotations

import hashlib
import http.client
import json
import logging
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable, Iterator
from contextlib import ExitStack, suppress
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from spine.errtext import os_reason, typed_text
from spine.programs import find_program, no_window
from spine_app import update_data
from spine_app.actions import Held, Runner
from spine_app.backup_list import FORMAT, ListError, backup_list
from spine_app.companions import COMPANIONS, Companion, _spawn_detached
from spine_app.instance import Instance, locate_instance
from spine_app.names import COMMAND
from spine_app.release_check import HttpsOnly, Release
from spine_app.update_data import HELPERS, MANIFEST, SIDE_FILES, StepFailed
from spine_app.update_helper import (BACKUP_NEW, NEW, STATE, TITLES, helper_runs,
                                     installer_command)

MB = 1024 * 1024
MAX_ZIP = 200 * MB
MAX_UNPACKED = 500 * MB         # of all files together, against a zip that unpacks without end
SPARE = 200 * MB                # free beside two copies of the data
LIST_TIMEOUT = 30.0             # seconds an app may take to say what must be saved
DOWNLOAD_TIMEOUT = 30.0         # seconds per connect and read
DOWNLOAD_LIMIT = 15 * 60.0      # seconds for all of it: meanwhile no run can start
_BLOCK = 256 * 1024
_MAX_DETAIL = 2000              # characters kept of a program's output, the last ones
INSTALLER = "installer"         # in updates/: the installer of the version that runs, kept by itself
PLAN = "plan.json"
LOG_NAME = "update.log"         # in logs/: the helper's

# What Update.step says, in this order, each with the code of a failure nobody foresaw in it. In the
# last one the helper is at work, and Spine is about to be stopped.
CHECK, DOWNLOAD, UNPACK, HELPER = "check", "download", "unpack", "helper"
STEPS = {CHECK: "list", DOWNLOAD: "download", UNPACK: "zip", HELPER: "write"}
CODES = ("download", "checksum", "zip", "space", "builds", "list", "write")

logger = logging.getLogger(__name__)


class PrepareError(Exception):
    """An update ended before anything was changed: `code` (one of CODES) says at what, `detail`
    why, in English or in the words of a program."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code, self.detail = code, _sendable(detail)
        super().__init__(f"{code}: {self.detail}")


def _sendable(text: str) -> str:
    """`text` without what UTF-8 cannot hold, such as half a surrogate pair from a file name: a page
    with it could not be sent."""
    return text.encode("utf-8", "replace").decode("utf-8")


# --- what came of an update ---

@dataclass(frozen=True)
class Result:
    """state.json as the helper left it. `status` is one of its own ("running" only while a helper
    is at work) or "interrupted": it died after the install had begun. `old` and `new` are builds,
    `restore` the parts of the command that brings the former version back (None: there is nothing
    to bring back)."""
    status: str
    step: str | None = None
    error: str | None = None
    restore: list[str] | None = None
    new: str | None = None
    old: str | None = None
    at: datetime | None = None


def read_result(updates: Path) -> Result | None:
    """What the last update came to, or how far it is; None when there is nothing to tell."""
    result = _read_state(updates)
    if result is None or result.status != "running" or _helper_at_work(updates):
        return result
    # Read again: the helper may have come to its end between the two looks.
    result = _read_state(updates)
    if result is None or result.status != "running":
        return result
    untouched = result.step in ("quit", "backup")
    return replace(result, status="aborted" if untouched else "interrupted")


def clear_result(updates: Path) -> None:
    """Forget the result, once the user has seen it; not while a helper writes it."""
    if _helper_at_work(updates):
        return
    try:
        (updates / STATE).unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("cannot remove %s: %s", updates / STATE, os_reason(exc))


def _read_state(updates: Path) -> Result | None:
    """state.json as it stands. One that cannot be used counts as a failure where there is a backup
    it may be about, as it does for the helper."""
    try:
        state = json.loads((updates / STATE).read_text(encoding="utf-8"))
        if state["status"] in ("running", "updated", "restored", "aborted", "failed"):
            return _result(state)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        pass
    backup = updates / BACKUP_NEW
    if not (backup / MANIFEST).is_file():
        return None
    return Result("failed", restore=[sys._base_executable, "-I", str(backup / HELPERS[0]),
                                     "restore", str(backup)])


def _result(state: dict) -> Result:
    def text(key: str) -> str | None:
        value = state.get(key)
        return _sendable(value) if isinstance(value, str) else None

    restore, builds, at = state.get("restore"), state.get("from"), text("at")
    return Result(
        status=state["status"], step=text("step"), error=text("error"),
        restore=[_sendable(str(part)) for part in restore] if isinstance(restore, list) else None,
        new=text("to"),
        old=(_sendable(", ".join(dict.fromkeys(map(str, builds.values()))))
             if isinstance(builds, dict) else None),
        at=datetime.fromisoformat(at) if at else None)


def _helper_at_work(updates: Path) -> bool:
    """helper_runs; True also when that cannot be told, so nothing is done beside one."""
    try:
        return helper_runs(updates)
    except OSError as exc:
        logger.warning("cannot tell whether an update runs in %s: %s", updates, os_reason(exc))
        return True


def saving(instance: Instance) -> bool:
    """Whether the helper stops the apps or copies their data just now: a Spine started meanwhile
    would write into what is copied. Only the user's own instance is ever updated."""
    if not _is_default(instance):
        return False
    result = read_result(instance.updates_dir)
    return (result is not None and result.status == "running"
            and result.step in ("quit", "backup"))


# --- whether an update can be offered ---

def can_update(instance: Instance, build: str, release: Release) -> bool:
    """Whether Spine, of the installed `build`, can update to `release` by itself: it runs on the
    user's own instance, the only one the installer and the other apps know; GitHub names a checksum;
    the installer of this very build is kept, for the way back; and no other update is at work or
    ended in a state only its backup can mend. Calls no program, as a page asks it."""
    updates = instance.updates_dir
    return (_is_default(instance) and release.sha256 is not None
            and _kept_build(updates) == build and not _blocked(updates))


def _is_default(instance: Instance) -> bool:
    try:
        default = locate_instance(None)
        return (instance.home.resolve() == default.home.resolve()
                and instance.config_path.name == default.config_path.name)
    except (OSError, RuntimeError):     # a RuntimeError: a user without a home folder
        return False


def _kept_build(updates: Path) -> str | None:
    """The build of the kept installer; None without one."""
    try:
        return (updates / INSTALLER / "build.txt").read_text(encoding="utf-8").strip() or None
    except (OSError, ValueError):
        return None


def _blocked(updates: Path) -> bool:
    """Whether a helper is at work, or the last one left what only its backup can mend."""
    result = read_result(updates)
    return (result is not None and result.status in ("failed", "interrupted")
            or _helper_at_work(updates))


# --- the update ---

class Update:
    """The update of one running Spine. `step` is the one of STEPS that runs, "" while none does;
    `error` says why the last one ended, None when it did not fail here (then read_result tells).
    Both are set by the update's thread and read by the pages': read `step` first, for `error` is
    set before `step` becomes ""."""

    def __init__(self, instance: Instance, runner: Runner, *, urlopen: Callable | None = None,
                 spawn: Callable[..., subprocess.Popen] = _spawn_detached) -> None:
        self._instance, self._runner = instance, runner
        self._urlopen, self._spawn = urlopen, spawn
        # Absolute: plan.json is read by a process with another working folder.
        self._updates = Path(os.path.abspath(instance.updates_dir))
        self.step = ""
        self.error: PrepareError | None = None
        # Reentrant: a signal may call stop() while the main thread is in it.
        self._starting = threading.RLock()
        self._stopped = False

    def start(self, release: Release) -> None:
        """Prepare the update to `release` in a thread of its own and start the helper. The thread
        holds the runner (Runner.hold) until Spine ends or the update is over, so no run begins
        that the helper would cut off. Busy while a run is at work; Held while an update, a restore
        or another short action is, or while a failed update waits to be mended."""
        hold = ExitStack()
        hold.enter_context(self._runner.hold("an update of Dr.Thimble"))
        try:
            if _blocked(self._updates):
                raise Held("an update is at work, or a failed one has to be mended first")
            self.step = CHECK
            self.error = None
            threading.Thread(target=self._work, args=(hold, release), name="spine-update",
                             daemon=True).start()
        except BaseException:
            self.step = ""
            hold.close()
            raise

    def stop(self) -> None:
        """Spine is stopping: no helper starts from here on, for it would bring back a Spine that
        the user has quit. One that has started goes on."""
        with self._starting:
            self._stopped = True

    def _work(self, hold: ExitStack, release: Release) -> None:
        with hold:
            error = None
            try:
                command = self._prepare(release)
                self.step = HELPER
                self._run_helper(command)
            except PrepareError as exc:
                logger.warning("the update to %s did not begin: %s", release.build, exc)
                error = exc
            except Exception as exc:
                logger.exception("the update to %s did not begin", release.build)
                error = PrepareError(STEPS[self.step], typed_text(exc))
            remove_new(self._updates)
            self.error = error
            self.step = ""

    def _prepare(self, release: Release) -> list[str]:
        """Everything up to the command that starts the helper. What costs nothing comes first."""
        python = _python()
        if not _is_default(self._instance):
            raise PrepareError("list", "Only the user's own instance can be updated, not "
                                       f"{self._instance.config_path}")
        if release.sha256 is None:
            raise PrepareError("checksum", "GitHub names no checksum")
        if not 0 < release.size <= MAX_ZIP:
            raise PrepareError("download", f"GitHub names a size of {release.size} bytes")
        self._installed()
        new = self._updates / NEW
        try:
            if os.name != "nt":
                self._updates.chmod(0o700)
            update_data.remove(new)
            new.mkdir(mode=0o700)
        except OSError as exc:
            raise _unwritable(self._updates, exc) from exc

        self.step = DOWNLOAD
        package = new / "DrThimble.zip"
        _download(release, package, self._urlopen)
        self.step = UNPACK
        name = f"DrThimble-{release.build}"
        _unpack(package, new, name)
        _check_package(new / name, "zip")
        # Once more, and this is what the plan says: the settings and the apps may have changed during
        # the download.
        programs, lists, build = self._installed()
        plan = {"version": 1, "from": dict.fromkeys(TITLES, build), "to": release.build,
                "updates": str(self._updates), "installer": str(new / name),
                "programs": {app: str(path) for app, path in programs.items()}, "lists": lists}
        try:
            for helper in HELPERS:
                shutil.copyfile(Path(update_data.__file__).with_name(helper), new / helper)
            (new / PLAN).write_text(json.dumps(plan, indent=2), encoding="utf-8")
        except OSError as exc:
            raise _unwritable(new, exc) from exc
        return [python, "-I", str(new / HELPERS[0]), "update", str(new / PLAN)]

    def _installed(self) -> tuple[dict[str, Path], dict[str, dict], str]:
        """The programs of the three apps, what each lists and the build of all, which an update
        can save and bring back; else PrepareError."""
        programs = _programs()
        lists = {"spine": self._own_list(),
                 **{app.key: _listed_by(app, programs[app.key]) for app in COMPANIONS}}
        build = _one_build(self._updates, {app: lists[app]["build"] for app in TITLES})
        _check_overlap(self._updates, lists)
        _check_space(self._updates, lists)
        return programs, lists, build

    def _own_list(self) -> dict:
        try:
            return backup_list(self._instance)
        except ListError as exc:
            raise PrepareError("list", f"Spine: {exc}") from exc

    def _run_helper(self, command: list[str]) -> None:
        """Start the helper and wait for it. It stops Spine, so this returns only when it gave up
        before. Then state.json says why; PrepareError when it ended without a word there."""
        before = _state_bytes(self._updates)
        path = self._instance.logs_dir / LOG_NAME
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # The helper writes its log itself; here goes what it says when it cannot.
            with path.open("ab") as log, self._starting:
                if self._stopped:
                    raise PrepareError("write", "Spine is being quit")
                offset = log.seek(0, os.SEEK_END)
                process = self._spawn(command, log, "The update")
        except OSError as exc:
            raise PrepareError("write", f"Could not start the update: {_reason(exc)}") from exc
        code = process.wait()
        if _state_bytes(self._updates) == before:
            said = _read_from(path, offset)
            raise PrepareError("write", said or f"The update ended at once (exit code {code})")


def remove_new(updates: Path) -> None:
    """Remove new/, unless a helper runs from it: after an update that failed, and as Spine starts,
    for a quit in the middle of a download leaves it. One that stays is logged."""
    if _helper_at_work(updates):
        return
    try:
        update_data.remove(updates / NEW)
    except OSError as exc:
        logger.warning("cannot remove %s: %s", updates / NEW, os_reason(exc))


def _state_bytes(updates: Path) -> bytes | None:
    try:
        return (updates / STATE).read_bytes()
    except OSError:
        return None


def _read_from(path: Path, offset: int) -> str:
    """What was written to a log since it ended at `offset`: all of one that was cut since."""
    try:
        with path.open("rb") as file:
            file.seek(offset if offset <= file.seek(0, os.SEEK_END) else 0)
            return _tail(file.read())
    except OSError:
        return ""


def _tail(output: bytes) -> str:
    return output.decode("utf-8", "replace").strip()[-_MAX_DETAIL:]


def _reason(exc: OSError) -> str:
    return f"{os_reason(exc)} ({exc.filename})" if exc.filename else os_reason(exc)


def _unwritable(path: Path, exc: OSError) -> PrepareError:
    return PrepareError("write", f"Could not write to {path}: {_reason(exc)}")


# --- what is installed ---

def _python() -> str:
    """uv's own Python, for the helper. Not one in Spine's environment, which the installer replaces
    while the helper runs."""
    python = getattr(sys, "_base_executable", None)
    if not python or not os.path.isfile(python):
        raise PrepareError("list", f"The Python that Spine was installed with is missing: {python}")
    path, home = Path(os.path.abspath(python)), Path(os.path.abspath(sys.prefix))
    if path.is_relative_to(home) or path.resolve().is_relative_to(home.resolve()):
        raise PrepareError("list", f"The Python of the update, {python}, lies in Spine's own "
                                   f"environment {sys.prefix}, which the update replaces")
    return str(path)


def _programs() -> dict[str, Path]:
    """The programs of the three apps, absolute."""
    found = {"spine": find_program(COMMAND), **{app.key: app.find() for app in COMPANIONS}}
    for app, path in found.items():
        if path is None:
            raise PrepareError("list", f"{TITLES[app]} is not installed")
    return {app: path.absolute() for app, path in found.items()}


def _listed_by(app: Companion, program: Path) -> dict:
    """What `app` says must be saved. Its warnings go into Spine's log: they may name files that
    are not saved."""
    command = [str(program), "app", "--backup-list"]
    # Files, not pipes: on Windows a pipe stays open while a child of an ended program lives.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            code = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                  timeout=LIST_TIMEOUT, check=False, **no_window()).returncode
        except subprocess.TimeoutExpired as exc:
            raise PrepareError("list", f"{app.title} did not say within {LIST_TIMEOUT:g} seconds "
                                       "what must be saved") from exc
        except OSError as exc:
            raise PrepareError("list", f"{app.title}: cannot start {program}: "
                                       f"{os_reason(exc)}") from exc
        out.seek(0)
        err.seek(0)
        output, warnings = out.read(), err.read()
    if code != 0:
        said = _tail(output + b"\n" + warnings) or f"exit code {code}"
        raise PrepareError("list", f"{app.title}: {said}")
    if warnings.strip():
        logger.warning("%s --backup-list: %s", app.title, _tail(warnings))
    try:
        listed = json.loads(output)
    except (ValueError, RecursionError):
        listed = None
    if not _is_list(listed):
        raise PrepareError("list", f"{app.title}: not a list of what must be saved: "
                                   f"{_tail(output)}")
    return listed


def _is_list(listed: object) -> bool:
    """Whether `listed` has the form of backup_list."""
    return (isinstance(listed, dict) and listed.get("version") == FORMAT
            and isinstance(listed.get("build", 0), str | None)
            and all(isinstance(listed.get(key), list)
                    and all(isinstance(path, str) and os.path.isabs(path) for path in listed[key])
                    for key in ("databases", "files", "folders")))


def _one_build(updates: Path, builds: dict[str, str | None]) -> str:
    """The build all three apps and the kept installer have. Were they mixed, the way back would
    install something else than what was there."""
    kept = _kept_build(updates)
    if kept is None:
        raise PrepareError("builds", f"The installer of this version is missing: "
                                     f"{updates / INSTALLER}")
    if set(builds.values()) != {kept}:
        each = ", ".join(f"{TITLES[app]} {build}" for app, build in builds.items())
        raise PrepareError("builds", f"{each}, the kept installer {kept}")
    _check_package(updates / INSTALLER, "builds")
    return kept


def _check_overlap(updates: Path, lists: dict[str, dict]) -> None:
    """The helper refuses a path that overlaps its own folder, but only once Spine is gone."""
    for listed in lists.values():
        for path in _paths(listed):
            try:
                update_data._refuse_overlap(path, updates)
            except StepFailed as exc:
                raise PrepareError("list", str(exc)) from exc


def _paths(listed: dict) -> list[Path]:
    return [Path(path) for key in ("databases", "files", "folders") for path in listed[key]]


def _check_space(updates: Path, lists: dict[str, dict]) -> None:
    """Room for the data twice: the backup, and a second copy when it is put back beside what is
    there then."""
    size = 0
    for listed in lists.values():
        size += sum(map(_size, _paths(listed)))
        for path in listed["databases"]:
            for side in SIDE_FILES:
                with suppress(FileNotFoundError):       # they come and go while the app runs
                    size += os.lstat(path + side).st_size
    need = 2 * size + SPARE
    try:
        free = shutil.disk_usage(updates).free
    except OSError as exc:
        raise PrepareError("space", f"{updates}: {_reason(exc)}") from exc
    if free < need:
        raise PrepareError("space", f"{need / MB:.0f} MB needed, {free / MB:.0f} MB free "
                                    f"({updates})")


def _size(path: Path) -> int:
    """The bytes of a file, or of all in a folder; links are not followed. The apps still run, so a
    file may go meanwhile; only `path` itself must be there."""
    def failed(exc: OSError) -> None:
        if not isinstance(exc, FileNotFoundError):
            raise exc

    try:
        status = path.lstat()
        if not stat.S_ISDIR(status.st_mode):
            return status.st_size
        size = 0
        for top, _, files in os.walk(path, onerror=failed):
            for name in files:
                try:
                    size += os.lstat(os.path.join(top, name)).st_size
                except FileNotFoundError:
                    pass
        return size
    except OSError as exc:
        raise PrepareError("list", f"{path} cannot be saved: {_reason(exc)}") from exc


# --- the new version ---

def _download(release: Release, target: Path, urlopen: Callable | None) -> None:
    """The zip of `release` as `target`, of the size and with the checksum GitHub names."""
    digest, size = hashlib.sha256(), 0
    try:
        with target.open("xb") as file:
            for block in _fetch(release, urlopen):
                size += len(block)
                digest.update(block)
                file.write(block)
    except OSError as exc:          # of the file: _fetch raises none
        raise _unwritable(target, exc) from exc
    if size != release.size:
        raise PrepareError("download", f"{size} of {release.size} bytes came")
    if digest.hexdigest() != release.sha256:
        raise PrepareError("checksum", f"{digest.hexdigest()}, not {release.sha256}")


def _fetch(release: Release, urlopen: Callable | None) -> Iterator[bytes]:
    """The zip from GitHub in blocks, at most release.size bytes; PrepareError when that fails."""
    request = urllib.request.Request(release.zip_url, headers={"User-Agent": "drthimble"})
    left, end = release.size, time.monotonic() + DOWNLOAD_LIMIT
    try:
        urlopen = urlopen or urllib.request.build_opener(HttpsOnly).open
        with urlopen(request, timeout=DOWNLOAD_TIMEOUT) as answer:
            # One byte more than there should be is asked for, and never handed on. read1 takes what
            # is there: read would wait for a whole block, however slowly it comes.
            while block := answer.read1(min(_BLOCK, left + 1)):
                if time.monotonic() >= end:
                    raise PrepareError("download", f"Not done after {DOWNLOAD_LIMIT:g} seconds")
                left -= len(block)
                if left < 0:
                    raise PrepareError("download", f"More than the {release.size} bytes that "
                                                   "GitHub names")
                yield block
    except urllib.error.HTTPError as exc:
        exc.close()
        raise PrepareError("download", f"HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        reason = exc.reason
        raise PrepareError("download", os_reason(reason) if isinstance(reason, BaseException)
                           else str(reason)) from exc
    except (OSError, http.client.HTTPException, ValueError) as exc:
        # A ValueError: a proxy in the environment, or a redirect, that is no address.
        raise PrepareError("download", os_reason(exc)) from exc


def _unpack(package: Path, folder: Path, name: str) -> None:
    """Unpack `package` into `folder`, where it makes the one folder `name`. Every entry is looked
    at before the first is written."""
    try:
        with zipfile.ZipFile(package) as zipped:
            entries = zipped.infolist()
            _check_entries(entries, name)
            for entry in entries:
                # The name as it stands in the zip, which was checked, not as zipfile mends it.
                target = folder / entry.orig_filename
                if entry.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zipped.open(entry) as source, target.open("xb") as file:
                    while block := source.read(_BLOCK):     # never more than the size it names
                        file.write(block)
    except PrepareError:
        raise
    except OSError as exc:
        raise _unwritable(folder, exc) from exc
    except Exception as exc:        # zipfile raises what its decompressors do
        raise PrepareError("zip", typed_text(exc)) from exc


def _check_entries(entries: list[zipfile.ZipInfo], name: str) -> None:
    seen = set()
    for entry in entries:
        path = entry.orig_filename
        parts = path.removesuffix("/").split("/")
        kind = stat.S_IFMT(entry.external_attr >> 16)       # 0: made on a system without modes
        if (parts[0] != name or len(parts) == 1 and not path.endswith("/")
                or any(part in ("", ".", "..") for part in parts)
                or any(char in '\\:' or char < " " for char in path)
                or kind not in (0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG)):
            raise PrepareError("zip", f"An entry that does not belong there: {path!r}")
        key = "/".join(parts).casefold()
        if key in seen:
            raise PrepareError("zip", f"An entry that is there twice: {path!r}")
        seen.add(key)
    size = sum(entry.file_size for entry in entries)
    if size > MAX_UNPACKED:
        raise PrepareError("zip", f"{size / MB:.0f} MB unpacked")


def _check_package(folder: Path, code: str) -> None:
    """`folder` holds all that the installer of this system needs: itself, of each app one wheel and
    the versions of its dependencies, and the icons of the shortcut; else a PrepareError of `code`.
    The installer would miss some of it only after it has changed something."""
    icons = {"darwin": "icns", "win32": "ico"}.get(sys.platform)
    names = [Path(installer_command(folder)[-1]).name,
             *(f"{app}-constraints.txt" for app in TITLES),
             *(f"{name}.{icons}" for name in ("drthimble", "drthimble-night") if icons)]
    for name in names:
        if not (folder / name).is_file():
            raise PrepareError(code, f"{name} is missing in {folder}")
    for app, title in TITLES.items():
        wheels = list(folder.glob(f"drthimble_{app}-*-py3-none-any.whl"))
        if len(wheels) != 1:
            raise PrepareError(code, f"{len(wheels)} wheels of {title} in {folder}, not one")
