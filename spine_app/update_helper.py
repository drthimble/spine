"""The helper that updates Dr.Thimble while Spine, Thalamus and Colliculus are stopped.

Spine copies this one file beside the download and runs it with uv's own Python, so it imports
nothing but the standard library, and nothing of Spine, which it replaces. A copy of it lies in
each backup, for the way back later.

A backup is complete once it has its manifest.json, which is written last. It saves what the apps
listed (`--backup-list`) and nothing else, and a restore touches nothing else."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import stat
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, suppress
from pathlib import Path

MANIFEST = "manifest.json"
HELPER = "update_helper.py"
# Beside an SQLite file: its WAL, its shared memory and its rollback journal. SQLite would apply
# those of another database to the one it finds beside them.
SIDE_FILES = ("-wal", "-shm", "-journal")
# What a restore appends to the name of what it replaces. ASIDE is the original as long as not
# everything is back; DONE is only waiting to be removed.
ASIDE = ".update-aside"
DONE = ".update-done"
# In the backup, while a restore is under way: what was not there before it (_look), and, once
# everything is back, that only the removing is left. Renaming the one to the other is the moment
# from which the backup's state counts and no longer the former one.
RUNNING = "restore-running.json"
FINISHED = "restore-finished.json"
# Seconds to wait for a database another program still holds.
BUSY_WAIT = 10.0
# Seconds to try again while a file is still open, which keeps Windows from renaming it.
RENAME_WAIT = 10.0 if os.name == "nt" else 0.0


class StepFailed(Exception):
    """A step of the update failed; the message tells the user why and names the file."""


# --- the backup ---

def back_up(plan: dict, folder: Path) -> None:
    """Save the installer of the present version, this helper and all that the apps listed in
    `folder`, which starts empty. Only reads the data. StepFailed when anything cannot be saved;
    the half-made backup is removed then, as it may have filled the disk."""
    updates = Path(plan["updates"])
    installer = updates / "installer"
    if not installer.is_dir():
        raise StepFailed(f"The installer of the present version is missing: {installer}")
    entries = _entries(plan["lists"])
    for entry in entries:
        for ours in (updates, folder):
            _refuse_overlap(Path(entry["path"]), ours)
        for place in _places(entry):
            if os.path.lexists(_aside(place)):
                raise StepFailed(f"An earlier restore was not finished, {_aside(place)} is left "
                                 "of it: run that restore again first")
    with _private_files():
        try:
            _remove_backup(folder)
            folder.mkdir(parents=True)
        except OSError as exc:
            raise StepFailed(f"Could not empty the folder {folder}: {_reason(exc)}") from exc
        try:
            _fill(plan, folder, installer, entries)
        except BaseException:
            with suppress(OSError):
                _remove_backup(folder)
            raise


def _entries(lists: dict) -> list[dict]:
    """What to save, as the manifest keeps it: {"kind", "path", "copy"}, each path once. Folders
    come first: a restore puts a database within a listed folder into the folder it has just put
    back. Files and folders within a listed folder come with that folder."""
    entries: list[dict] = []
    saved: list[Path] = []
    folders = [Path(path) for listed in lists.values() for path in listed["folders"]]
    for kind, key in (("folder", "folders"), ("database", "databases"), ("file", "files")):
        for app, listed in lists.items():
            for path in map(Path, listed[key]):
                if any(_same(path, other) for other in saved):
                    continue
                if kind != "database" and any(
                        _within(path, other) and not _same(path, other) for other in folders):
                    continue
                saved.append(path)
                entries.append({"kind": kind, "path": str(path),
                                "copy": f"{app}/{len(entries) + 1}-{path.name}"})
    return entries


def _refuse_overlap(path: Path, ours: Path) -> None:
    """A backup within a folder it saves would copy itself, and a restore would move it away."""
    ours = ours.resolve()
    if _within(ours, path) or _within(path, ours):
        raise StepFailed(f"{path} cannot be saved or put back, as it overlaps {ours}, a folder "
                         "of the updates")


def _fill(plan: dict, folder: Path, installer: Path, entries: list[dict]) -> None:
    _save(installer, folder / "installer")
    _save(Path(__file__), folder / HELPER)
    databases = [Path(entry["path"]) for entry in entries if entry["kind"] == "database"]
    apart = [_beside(path, side) for path in databases for side in ("", *SIDE_FILES)]
    for entry in entries:
        source, target = Path(entry["path"]), folder / entry["copy"]
        target.parent.mkdir(exist_ok=True)
        if entry["kind"] == "database":
            _save_database(source, target)
        else:
            _save(source, target, apart)
        try:
            entry |= _measure(target)
        except OSError as exc:
            raise StepFailed(f"Could not save {source}: {_reason(exc)}") from exc
    manifest = {key: plan[key] for key in ("version", "from", "programs", "updates")}
    manifest["entries"] = entries
    try:
        _write_json(folder / MANIFEST, manifest)
    except OSError as exc:
        raise StepFailed(f"Could not write {folder / MANIFEST}: {_reason(exc)}") from exc


def _save(source: Path, target: Path, apart: list[Path] | None = None) -> None:
    try:
        _copy(source, target, apart or [])
    except OSError as exc:
        raise StepFailed(f"Could not save {source}: {_reason(exc)}") from exc


def _save_database(source: Path, target: Path) -> None:
    """A copy by SQLite itself, which takes in what is still in the WAL, as one file without side
    files, and checked."""
    try:
        # mode=rw: never makes a missing database, but may roll back what a killed app left in
        # its journal, as the app's next start would.
        with closing(sqlite3.connect(source.as_uri() + "?mode=rw", uri=True, timeout=BUSY_WAIT,
                                     isolation_level=None)) as con, \
                closing(sqlite3.connect(target)) as copy:
            # Read first: Connection.backup would wait for a locked database without end.
            con.execute("BEGIN")
            con.execute("SELECT count(*) FROM sqlite_master").fetchone()
            con.backup(copy)
            copy.execute("PRAGMA journal_mode=DELETE")
            (result,) = copy.execute("PRAGMA quick_check(1)").fetchone()
        if result != "ok":
            raise StepFailed(f"The database {source} is damaged: {result}")
        _flush(target)
        shutil.copystat(source, target)
    except OSError as exc:
        raise StepFailed(f"Could not save the database {source}: {_reason(exc)}") from exc
    except sqlite3.Error as exc:
        raise StepFailed(f"Could not save the database {source}: {exc}") from exc


def _remove_backup(folder: Path) -> None:
    """The manifest goes first: what is left when this is cut off does not pass for a backup."""
    (folder / MANIFEST).unlink(missing_ok=True)
    _remove(folder)


# --- the way back ---

def restore_data(folder: Path) -> list[Path]:
    """Put back what the backup in `folder` holds. What is there now is renamed first and removed
    only once everything is back, so a failure (StepFailed) leaves it as it was. A restore that
    was cut off is simply run again; should that fail, what was there before the first one comes
    back. Returns what could not be removed at the end, which may hold keys."""
    entries = _read_entries(folder)
    places = [place for entry in entries for place in _places(entry)]
    running = folder / RUNNING
    with _private_files():
        if (folder / FINISHED).exists():        # cut off when only the removing was left
            left = _clean_up(folder, places)
            if (folder / FINISHED).exists():
                raise StepFailed("Could not remove what an earlier restore replaced: "
                                 + ", ".join(map(str, left)))
        before = _read_before(running) or _look(entries, places)
        # {place: whether its original lies aside; False: nothing was there}. What an earlier run
        # did counts from the start, so that a failure undoes that as well.
        moved = {place: False for place in places if str(place) in before["absent"]}
        moved |= {place: True for place in places if os.path.lexists(_aside(place))}
        try:
            if not running.exists():
                _write_json(running, before)
            for entry in entries:
                _put_back(entry, folder, moved)
            _sync(running)
            os.replace(running, folder / FINISHED)
        except BaseException as exc:
            stuck = _undo(places, moved, before["parents"])
            if stuck:
                raise StepFailed(f"{_failure(exc)} These could not be undone, and what was there "
                                 f"is kept beside them: {', '.join(stuck)}") from exc
            with suppress(OSError):
                running.unlink(missing_ok=True)
            if isinstance(exc, OSError):
                raise StepFailed(_failure(exc)) from exc
            raise
        return _clean_up(folder, places)


def _read_entries(folder: Path) -> list[dict]:
    """The manifest's entries. StepFailed unless the backup is complete and each copy is what was
    saved: a power cut or a full disk may have spoilt it since. Writes nothing."""
    path = folder / MANIFEST
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))["entries"]
        named = [(entry["kind"], Path(entry["path"]), folder / entry["copy"],
                  {"files": entry["files"], "size": entry["size"]}) for entry in entries]
    except OSError as exc:
        raise StepFailed(f"The backup is not complete, {path} cannot be read: "
                         f"{_reason(exc)}") from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise StepFailed(f"The backup cannot be used, {path} is damaged") from exc
    for kind, target, copy, measured in named:
        _refuse_overlap(target, folder)
        try:
            if _measure(copy) != measured:
                raise StepFailed(f"The backup cannot be used, {copy} is not what was saved")
            if kind == "database":
                _check_database(copy)
        except OSError as exc:
            raise StepFailed(f"The backup cannot be used, {copy} cannot be read: "
                             f"{_reason(exc)}") from exc
    return entries


def _check_database(copy: Path) -> None:
    try:
        # immutable: SQLite makes no side files beside it.
        with closing(sqlite3.connect(copy.resolve().as_uri() + "?mode=ro&immutable=1",
                                     uri=True)) as con:
            (result,) = con.execute("PRAGMA quick_check(1)").fetchone()
    except sqlite3.Error as exc:
        result = exc
    if result != "ok":
        raise StepFailed(f"The backup cannot be used, the database {copy} is damaged: {result}")


def _places(entry: dict) -> list[Path]:
    """The path of an entry; a database's side files go with it."""
    path = Path(entry["path"])
    if entry["kind"] != "database":
        return [path]
    return [path, *(_beside(path, side) for side in SIDE_FILES)]


def _look(entries: list[dict], places: list[Path]) -> dict:
    """What is not there before a restore: {"absent": places, "parents": folders above them, the
    outermost first}. Kept in RUNNING, as a later run could not tell a place that was empty from
    one the cut-off run had not come to."""
    absent = [str(place) for place in places
              if not os.path.lexists(place) and not os.path.lexists(_aside(place))]
    parents: list[str] = []
    for entry in entries:
        for parent in reversed(Path(entry["path"]).parents):
            if not os.path.lexists(parent) and parent not in places and str(parent) not in parents:
                parents.append(str(parent))
    return {"absent": absent, "parents": parents}


def _read_before(running: Path) -> dict | None:
    """What _look found before a run that was cut off; None without one."""
    try:
        before = json.loads(running.read_text(encoding="utf-8"))
        return {"absent": before["absent"], "parents": before["parents"]}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise StepFailed(f"Could not read {running}, left by an earlier attempt: {exc}") from exc


def _put_back(entry: dict, folder: Path, moved: dict[Path, bool]) -> None:
    for place in _places(entry):
        if place in moved:                  # at most the copy of a run that was cut off
            _remove(place)
        elif os.path.lexists(place):
            _retry(os.rename, place, _aside(place))
            moved[place] = True
        else:
            moved[place] = False
    path = Path(entry["path"])
    path.parent.mkdir(parents=True, exist_ok=True)
    _copy(folder / entry["copy"], path, [])


def _undo(places: list[Path], moved: dict[Path, bool], parents: list[str]) -> list[str]:
    """Take back what a failed restore did, the last first. Returns what could not be taken back:
    the names under which it is kept."""
    stuck = []
    for place in reversed(places):
        if place not in moved:
            continue
        try:
            _remove(place)
            if moved[place]:
                _retry(os.rename, _aside(place), place)
        except OSError:
            stuck.append(str(_aside(place) if moved[place] else place))
    for parent in reversed(parents):
        with suppress(OSError):
            os.rmdir(parent)
    return stuck


def _clean_up(folder: Path, places: list[Path]) -> list[Path]:
    """Remove what a finished restore replaced. Returns what could not be removed. FINISHED stays
    while anything is still named like an original."""
    for place in places:
        with suppress(OSError):
            _remove(_done(place))           # of an earlier restore
            if os.path.lexists(_aside(place)):
                _retry(os.rename, _aside(place), _done(place))
    for place in places:
        with suppress(OSError):
            _remove(_done(place))
    if not any(os.path.lexists(_aside(place)) for place in places):
        with suppress(OSError):
            (folder / FINISHED).unlink(missing_ok=True)
    return [left for place in places for left in (_aside(place), _done(place))
            if os.path.lexists(left)]


def _failure(exc: BaseException) -> str:
    why = _reason(exc) if isinstance(exc, OSError) else repr(exc)
    return f"Could not put the data back: {why}."


# --- files ---

def _copy(source: Path, target: Path, apart: list[Path]) -> None:
    """Copy a file or a folder with its modes and times. Links within a folder stay links and are
    never followed; `apart` and what holds no data (sockets, pipes) are left out of it."""
    def left_out(folder: str, names: list[str]) -> set[str]:
        out = set()
        for name in names:
            path = Path(folder, name)
            if os.path.isjunction(path):        # copytree would copy what it points to
                raise StepFailed(f"{path} is a junction, which cannot be saved")
            mode = path.lstat().st_mode
            if stat.S_ISSOCK(mode) or stat.S_ISFIFO(mode) or any(_same(path, x) for x in apart):
                out.add(name)
        return out

    if source.is_dir():
        shutil.copytree(source, target, symlinks=True, ignore=left_out, copy_function=_copy_file)
    else:
        _copy_file(source, target)


def _copy_file(source: str | Path, target: str | Path) -> None:
    """shutil.copy2, with the content on the disk before the mode, which may forbid writing."""
    shutil.copyfile(source, target)
    _flush(target)
    shutil.copystat(source, target)


def _measure(path: Path) -> dict:
    """{"files", "size"}: how many files and links `path` is or holds, and the bytes in them."""
    def failed(exc: OSError) -> None:
        raise exc

    if not path.is_dir(follow_symlinks=False):
        return {"files": 1, "size": path.lstat().st_size}
    sizes = []
    for top, folders, files in os.walk(path, onerror=failed):
        links = [name for name in folders if Path(top, name).is_symlink()]
        sizes += [Path(top, name).lstat().st_size for name in files + links]
    return {"files": len(sizes), "size": sum(sizes)}


def _remove(path: Path) -> None:
    """Remove a file, a link or a folder, if it is there, also one that may not be written or is
    locked (in the Finder, say)."""
    if path.is_dir(follow_symlinks=False) and not os.path.isjunction(path):
        try:
            shutil.rmtree(path)
        except PermissionError:
            _make_writable(path)
            _retry(shutil.rmtree, path)
    else:
        _retry(_unlink, path)


def _unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except PermissionError:
        _unlock(path)
        if os.name == "nt" and not path.is_symlink():
            path.chmod(stat.S_IWRITE)       # Windows deletes no read-only file
        path.unlink(missing_ok=True)


def _make_writable(folder: Path) -> None:
    """What rmtree needs: nothing locked, folders that may be written, on Windows files too. Not
    elsewhere, where a file may be a hard link to one that stays."""
    _unlock(folder)
    folder.chmod(0o700)
    for top, folders, files in os.walk(folder):
        for name in folders + files:
            path = Path(top, name)
            _unlock(path)
            if (name in folders or os.name == "nt") and not path.is_symlink() \
                    and not os.path.isjunction(path):
                path.chmod(0o700)


def _unlock(path: Path) -> None:
    """Take away the flags of macOS and BSD that forbid changing a file; copies get them too."""
    if hasattr(os, "chflags"):
        flags = path.lstat().st_flags
        if flags & (stat.UF_IMMUTABLE | stat.UF_APPEND):
            os.chflags(path, flags & ~(stat.UF_IMMUTABLE | stat.UF_APPEND), follow_symlinks=False)


def _retry(action: Callable[..., object], *args: Path) -> None:
    """`action`, again for RENAME_WAIT seconds while a file is still open."""
    end = time.monotonic() + RENAME_WAIT
    while True:
        try:
            action(*args)
            return
        except PermissionError:
            if time.monotonic() >= end:
                raise
        time.sleep(0.2)


@contextmanager
def _private_files() -> Iterator[None]:
    """New files and folders are the user's alone until they get the mode of what they copy: keys
    are among them."""
    before = os.umask(0o077)
    try:
        yield
    finally:
        os.umask(before)


def _write_json(path: Path, content: dict) -> None:
    """Under another name first, and after all that was written before: one that is there is whole,
    and so is what it speaks of."""
    temp = _beside(path, ".tmp")
    temp.write_text(json.dumps(content, indent=2), encoding="utf-8")
    _sync(temp)
    os.replace(temp, path)


def _flush(path: str | Path) -> None:
    """Hand the content of a file that was just written to the disk."""
    with open(path, "rb+") as file:
        os.fsync(file.fileno())


def _sync(path: Path) -> None:
    """Have all that was written so far on the disk, also after a power cut. `path` is any file
    there: macOS empties the disk's own cache only when asked through one."""
    if hasattr(os, "sync"):                 # the folders too; Windows has no call for that
        os.sync()
    _flush(path)
    if sys.platform == "darwin":
        import fcntl
        with path.open("rb") as file, suppress(OSError):        # not every file system can
            fcntl.fcntl(file.fileno(), fcntl.F_FULLFSYNC)


def _beside(path: Path, suffix: str) -> Path:
    return path.with_name(path.name + suffix)


def _aside(path: Path) -> Path:
    return _beside(path, ASIDE)


def _done(path: Path) -> Path:
    return _beside(path, DONE)


def _same(one: Path, other: Path) -> bool:
    """Whether both name the same file, also where upper and lower case are one. (samefile alone
    would take two hard links for one.)"""
    if one == other:
        return True
    if str(one).casefold() != str(other).casefold():
        return False
    try:
        return os.path.samefile(one, other)
    except OSError:
        return False


def _within(path: Path, folder: Path) -> bool:
    """Whether `path` is `folder` or lies in it."""
    return any(_same(each, folder) for each in (path, *path.parents))


def _reason(exc: OSError) -> str:
    """Why a file could not be used, with its name. copytree collects an error for each file; the
    first one tells enough."""
    if isinstance(exc, shutil.Error) and exc.args and isinstance(exc.args[0], list):
        source, _, why = exc.args[0][0]
        return f"{why} ({source})"
    why = exc.strerror or str(exc)
    return f"{why} ({exc.filename})" if exc.filename else why
