"""The part of an update of Dr.Thimble that Spine does itself, while all three apps still run: it
checks that git and uv are there, asks each app what must be saved, checks that there is room for
that, downloads the new version and lays all of it with a plan.json into updates/new/. So what
usually fails does so before anything is touched. Then it starts the helper (update_helper)
detached, which quits Spine and does the rest. What came of that stands in updates/state.json
(read_result). No Flask here."""
from __future__ import annotations

import hashlib
import http.client
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
import zipfile
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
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
from spine_app.update_data import HELPERS
from spine_app.update_helper import (NEW, RESTORE_PAGE, SAVING, STATE, TITLES, UNTOUCHED,
                                     helper_runs)

MB = 1024 * 1024
SPARE = 200 * MB                # free beside two copies of the data
LIST_TIMEOUT = 30.0             # seconds an app may take to say what must be saved
DOWNLOAD_TIMEOUT = 30.0         # seconds per connect and read
_BLOCK = 256 * 1024
_MAX_DETAIL = 2000              # characters kept of a program's output, the last ones
INSTALLER = "installer"         # in updates/: the installer of the version that runs, kept by itself
PLAN = "plan.json"
LOG_NAME = "update.log"         # in logs/: the helper's
# The oldest uv the installer works with, and where it looks for one that is not on PATH: an app
# started from the shortcut has only the system's short PATH (find_uv in Dr.Thimble's install.sh).
UV_MIN = (0, 13)
UV_FOLDERS = (("UV_INSTALL_DIR", ""), ("UV_INSTALL_DIR", "bin"), ("XDG_BIN_HOME", ""),
              ("XDG_DATA_HOME", os.path.join("..", "bin")))
HOMEBREW = ("/opt/homebrew/bin", "/usr/local/bin", "/home/linuxbrew/.linuxbrew/bin")

logger = logging.getLogger(__name__)


class PrepareError(Exception):
    """An update ended before anything was changed: `code` (a key of
    web.release.ERRORS) says at what, `detail` why, in English or in the words of a program."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code, self.detail = code, detail
        super().__init__(f"{code}: {detail}")


# --- what came of an update ---

@dataclass(frozen=True)
class Result:
    """state.json as the helper left it. `status` is one of its own ("running" only while a helper
    is at work) or "interrupted": it died after the install had begun. `new` is the build, `restore`
    the parts of the command that brings the former version back (None: there is nothing to bring
    back)."""
    status: str
    step: str | None = None
    error: str | None = None
    restore: list[str] | None = None
    new: str | None = None
    at: datetime | None = None


def read_result(updates: Path) -> Result | None:
    """What the last update came to, or how far it is; None when there is nothing to tell."""
    runs = helper_runs(updates)     # before the state: it may come to its end between the two
    try:
        state = json.loads((updates / STATE).read_text(encoding="utf-8"))
        status, step = state["status"], state["step"]
        if status == "running" and not runs:
            status = "aborted" if step in UNTOUCHED else "interrupted"
        return Result(status, step, state["error"], state["restore"], state["to"],
                      datetime.fromisoformat(state["at"]))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("cannot use %s: %s", updates / STATE, typed_text(exc))
        return None


def clear_result(updates: Path) -> None:
    """Forget the result, once the user has seen it."""
    _discard(updates, STATE)


def remove_new(updates: Path) -> None:
    """Remove the download: after an update that failed, and as Spine starts, for a quit in the
    middle of a download leaves it."""
    _discard(updates, NEW)


def _discard(updates: Path, name: str) -> None:
    """Not while a helper uses it. One that stays is logged."""
    if helper_runs(updates):
        return
    try:
        update_data.remove(updates / name)
    except OSError as exc:
        logger.warning("cannot remove %s: %s", updates / name, os_reason(exc))


def saving(instance: Instance) -> bool:
    """Whether the helper stops the apps, copies their data or puts them back just now: a Spine
    started meanwhile would write into them."""
    result = read_result(instance.updates_dir)
    return result is not None and result.status == "running" and result.step in SAVING


# --- whether an update can be offered ---

def can_update(instance: Instance, build: str, release: Release) -> bool:
    """Whether Spine, of the installed `build`, can update to `release` by itself: it runs on the
    user's own instance, the only one the installer and the other apps know; GitHub names a checksum;
    the installer of this very build is kept, for the way back; and no other update is at work.
    Calls no program, as a page asks it."""
    updates = instance.updates_dir
    return (_is_default(instance) and release.sha256 is not None
            and _kept_build(updates) == build and not helper_runs(updates))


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


# --- the update ---

class Update:
    """The update of one running Spine, to `release` with its backup in the folder `backup`. `error`
    says why the last one ended, None when it did not fail here (then read_result tells). The
    update's thread sets `error`, then `running`; the pages read them the other way round."""

    def __init__(self, instance: Instance, runner: Runner, *, urlopen: Callable | None = None,
                 spawn: Callable[..., subprocess.Popen] = _spawn_detached) -> None:
        self._instance, self._runner = instance, runner
        self._urlopen, self._spawn = urlopen, spawn
        # Absolute: plan.json is read by a process with another working folder.
        self._updates = Path(os.path.abspath(instance.updates_dir))
        self.running = False
        self.error: PrepareError | None = None
        self.release: Release | None = None
        self.backup: Path | None = None

    def start(self, release: Release, backup: Path, page: str) -> None:
        """Prepare the update to `release`, whose backup goes into the folder `backup`
        (update_helper.backup_folder) with `page` as its RESTORE.html, in a thread of its own and
        start the helper. The thread holds the runner (Runner.hold) until Spine ends or the update
        is over, so no run begins that the helper would cut off. Busy while a run is at work; Held
        while an update, a restore or another short action is."""
        hold = ExitStack()
        hold.enter_context(self._runner.hold("an update of Dr.Thimble"))
        if helper_runs(self._updates):
            hold.close()
            raise Held("an update is at work")
        self.release, self.backup, self.error, self.running = release, backup, None, True
        threading.Thread(target=self._work, args=(hold, release, backup, page),
                         name="spine-update", daemon=True).start()

    def _work(self, hold: ExitStack, release: Release, backup: Path, page: str) -> None:
        with hold:
            error = None
            try:
                self._run_helper(self._prepare(release, backup, page))
            except PrepareError as exc:
                logger.warning("the update to %s did not begin: %s", release.build, exc)
                error = exc
            except Exception as exc:
                logger.exception("the update to %s did not begin", release.build)
                error = PrepareError("write", typed_text(exc))
            remove_new(self._updates)
            self.error = error
            self.running = False

    def _prepare(self, release: Release, backup: Path, page: str) -> list[str]:
        """Everything up to the command that starts the helper. What costs nothing comes first."""
        _check_tools()
        programs = _programs()
        try:
            own = backup_list(self._instance)
        except ListError as exc:
            raise PrepareError("list", f"Spine: {exc}") from exc
        lists = {"spine": own,
                 **{app.key: _listed_by(app, programs[app.key]) for app in COMPANIONS}}
        build = _one_build(self._updates, {app: lists[app]["build"] for app in TITLES})
        _check_space(self._updates, lists)
        new = self._updates / NEW
        installer = new / f"DrThimble-{release.build}"
        plan = {"version": 1, "from": dict.fromkeys(TITLES, build), "to": release.build,
                "updates": str(self._updates), "backup": str(backup), "installer": str(installer),
                "programs": {app: str(path) for app, path in programs.items()}, "lists": lists}
        if os.name != "nt":
            self._updates.chmod(0o700)
        update_data.remove(new)
        new.mkdir(mode=0o700)
        for helper in HELPERS:
            shutil.copyfile(Path(update_data.__file__).with_name(helper), new / helper)
        (new / PLAN).write_text(json.dumps(plan, indent=2), encoding="utf-8")
        (new / RESTORE_PAGE).write_text(page, encoding="utf-8")
        package = new / "DrThimble.zip"
        _download(release, package, self._urlopen)
        try:
            with zipfile.ZipFile(package) as zipped:
                zipped.extractall(new)          # its checksum is GitHub's
        except (OSError, zipfile.BadZipFile) as exc:
            raise PrepareError("zip", typed_text(exc)) from exc
        if not installer.is_dir():
            raise PrepareError("zip", f"{installer.name} is missing in it")
        # uv's own Python, not the one in Spine's environment, which the installer replaces.
        return [sys._base_executable, "-I", str(new / HELPERS[0]), "update", str(new / PLAN)]

    def _run_helper(self, command: list[str]) -> None:
        """Start the helper and wait for it. It stops Spine, so this returns only when it gave up
        before. Then state.json says why; PrepareError when it ended without a word there."""
        clear_result(self._updates)
        path = self._instance.logs_dir / LOG_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        # The helper writes its log itself; here goes what it says when it cannot.
        with path.open("ab") as log:
            code = self._spawn(command, log, "The update").wait()
        if read_result(self._updates) is None:
            raise PrepareError("write", f"The update ended at once (exit code {code}): {path}")


# --- what is installed ---

def _check_tools() -> None:
    """git and uv, as Dr.Thimble's installer looks for them: what it would miss is told before
    anything is quit."""
    git = shutil.which("git")
    # On macOS /usr/bin/git only opens a dialog until the Command Line Tools are installed.
    if git is None or sys.platform == "darwin" and git == "/usr/bin/git" and subprocess.run(
            ["xcode-select", "-p"], capture_output=True, check=False).returncode != 0:
        raise PrepareError("tools", "git is missing.")
    env, home = os.environ, Path.home()
    folders = [os.path.join(env[name], within) for name, within in UV_FOLDERS if env.get(name)]
    folders += [str(home / ".local" / "bin"), str(home / ".cargo" / "bin"), *HOMEBREW]
    uv = shutil.which("uv") or shutil.which("uv", path=os.pathsep.join(folders))
    if uv is None:
        raise PrepareError("tools", "uv is missing.")
    said = subprocess.run([uv, "--version"], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=False, **no_window()).stdout
    version = re.match(r"uv\D*(\d+)\.(\d+)", said)
    if version and tuple(map(int, version.groups())) < UV_MIN:
        raise PrepareError("tools", f"{uv} is too old: {said.strip()}. "
                                    f"{'.'.join(map(str, UV_MIN))} or newer is needed.")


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
    try:
        done = subprocess.run([str(program), "app", "--backup-list"], stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=LIST_TIMEOUT, check=False, **no_window())
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PrepareError("list", f"{app.title}: {typed_text(exc)}") from exc
    output, warnings = (said.decode("utf-8", "replace").strip()
                        for said in (done.stdout, done.stderr))
    if warnings:
        logger.warning("%s --backup-list: %s", app.title, warnings)
    try:
        listed = json.loads(output)
        if done.returncode == 0 and listed["version"] == FORMAT:
            return listed
    except (ValueError, KeyError, TypeError):
        pass
    said = f"{output}\n{warnings}".strip()[-_MAX_DETAIL:]
    raise PrepareError("list", f"{app.title} (exit code {done.returncode}): {said}")


def _one_build(updates: Path, builds: dict[str, str | None]) -> str:
    """The build all three apps and the kept installer have. Were they mixed, the way back would
    install something else than what was there."""
    kept = _kept_build(updates)
    if kept is None or set(builds.values()) != {kept}:
        each = ", ".join(f"{TITLES[app]} {build}" for app, build in builds.items())
        raise PrepareError("builds", f"{each}, the kept installer {kept}")
    return kept


def _check_space(updates: Path, lists: dict[str, dict]) -> None:
    """Room for the data twice: the backup, and a second copy when it is put back beside what is
    there then."""
    size = sum(_size(path) for listed in lists.values()
               for key in ("databases", "files", "folders") for path in listed[key])
    need, free = 2 * size + SPARE, shutil.disk_usage(updates).free
    if free < need:
        raise PrepareError("space", f"{need / MB:.0f} MB needed, {free / MB:.0f} MB free "
                                    f"({updates})")


def _size(path: str) -> int:
    """The bytes of a file, or of all in a folder. What is gone counts nothing: the apps still
    run."""
    size = 0
    files = [os.path.join(top, name) for top, _, names in os.walk(path) for name in names]
    for file in files if os.path.isdir(path) else [path]:
        if os.path.lexists(file):
            size += os.lstat(file).st_size
    return size


# --- the new version ---

def _download(release: Release, target: Path, urlopen: Callable | None) -> None:
    """The zip of `release` as `target`, of the size and with the checksum GitHub names."""
    request = urllib.request.Request(release.zip_url, headers={"User-Agent": "drthimble"})
    digest, size = hashlib.sha256(), 0
    try:
        urlopen = urlopen or urllib.request.build_opener(HttpsOnly).open
        with urlopen(request, timeout=DOWNLOAD_TIMEOUT) as answer, target.open("xb") as file:
            while size <= release.size and (block := answer.read(_BLOCK)):
                size += len(block)
                digest.update(block)
                file.write(block)
    except (OSError, http.client.HTTPException, ValueError) as exc:
        # A ValueError: a proxy in the environment, or a redirect, that is no address.
        raise PrepareError("download", os_reason(exc)) from exc
    if size != release.size:
        raise PrepareError("download", f"{size} of {release.size} bytes came")
    if digest.hexdigest() != release.sha256:
        raise PrepareError("checksum", f"{digest.hexdigest()}, not {release.sha256}")
