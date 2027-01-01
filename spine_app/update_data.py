"""What an update of Dr.Thimble saves of Spine, Thalamus and Colliculus, and how it is put back.

Spine copies this file beside the download, where its helper runs it with uv's own Python while the
apps are stopped, so it imports nothing but the standard library, and nothing of Spine, which the
update replaces. A copy of it lies in each backup, for the way back later.

A backup is complete once it has its manifest.json, which is written last. It saves what the apps
listed (`--backup-list`) and nothing else, and a restore touches nothing else."""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import stat
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, suppress
from pathlib import Path

MANIFEST = "manifest.json"
# The helper, which each backup holds for the way back: the sequence, and this file.
HELPERS = ("update_helper.py", "update_data.py")
# Beside an SQLite file: its WAL, its shared memory and its rollback journal. SQLite would apply
# those of another database to the one it finds beside them.
SIDE_FILES = ("-wal", "-shm", "-journal")
# What a restore appends to the name of what it replaces; `-2`, `-3`, ... follow where earlier runs
# left something under that name.
ASIDE = ".update-aside"
# What the Finder and the Explorer write into a folder someone looks into: no part of the data.
FILE_MANAGERS = (".DS_Store", "Thumbs.db", "desktop.ini")
# Seconds to wait for a database another program still holds.
BUSY_WAIT = 10.0
# Seconds to try again while a file is still open, which keeps Windows from renaming it.
RENAME_WAIT = 10.0 if os.name == "nt" else 0.0


class StepFailed(Exception):
    """A step of the update failed; the message tells the user why and names the file."""


class UndoFailed(StepFailed):
    """A restore failed and could not take back all it had done: the data are neither the former
    ones nor those it found, and the message names where the rest is kept."""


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
    with _private_files():
        try:
            remove_backup(folder)
            folder.mkdir(parents=True)
        except OSError as exc:
            raise StepFailed(f"Could not empty the folder {folder}: {_reason(exc)}") from exc
        try:
            _fill(plan, folder, installer, entries)
        except BaseException:
            with suppress(OSError):
                remove_backup(folder)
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
    for name in HELPERS:
        _save(Path(__file__).with_name(name), folder / name)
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
            entry["sizes"] = _sizes(target)
        except OSError as exc:
            raise StepFailed(f"Could not save {source}: {_reason(exc)}") from exc
    manifest = {key: plan[key] for key in ("version", "from", "programs", "updates")}
    manifest["entries"] = entries
    try:
        # Under another name first, and after all else: one that is there is whole, and so are the
        # copies it names.
        temp = folder / f"{MANIFEST}.tmp"
        temp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        flush(temp)
        sync(temp)
        os.replace(temp, folder / MANIFEST)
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
        flush(target)
        shutil.copystat(source, target)
    except OSError as exc:
        raise StepFailed(f"Could not save the database {source}: {_reason(exc)}") from exc
    except sqlite3.Error as exc:
        raise StepFailed(f"Could not save the database {source}: {exc}") from exc


def remove_backup(folder: Path) -> None:
    """The manifest goes first: what is left when this is cut off does not pass for a backup."""
    (folder / MANIFEST).unlink(missing_ok=True)
    remove(folder)


# --- the way back ---

def restore_data(folder: Path) -> list[Path]:
    """Put back what the backup in `folder` holds. What is there now is put aside first, under a
    name of its own, and removed only once everything is back, so a failure (StepFailed) leaves
    everything as this run found it, except UndoFailed. What an earlier run left that was cut off is not judged and
    not touched until this one succeeds: the data may have changed since. Returns what could not
    be removed at the end, which may hold keys."""
    entries = _read_entries(folder)
    done: list[tuple[Path, Path | None]] = []       # (place, where its content is now, if any)
    made: list[Path] = []                           # folders that were gone
    with _private_files():
        try:
            for entry in entries:
                _put_back(entry, folder, done, made)
            sync(folder / MANIFEST)
        except BaseException as exc:
            stuck = _undo(done, made)
            if stuck:
                raise UndoFailed(f"{_failure(exc)} These could not be undone, and what was there "
                                 f"is kept beside them: {', '.join(stuck)}") from exc
            if isinstance(exc, OSError):
                raise StepFailed(_failure(exc)) from exc
            raise
        places = [place for entry in entries for place in _places(entry)]
        for aside in _asides(places):
            with suppress(OSError):
                remove(aside)
        return _asides(places)


def _read_entries(folder: Path) -> list[dict]:
    """The manifest's entries. StepFailed unless the backup is complete and each copy is what was
    saved: a power cut or a full disk may have spoilt it since. Writes nothing."""
    path = folder / MANIFEST
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))["entries"]
        named = [(entry["kind"], Path(entry["path"]), folder / entry["copy"],
                  dict(entry["sizes"])) for entry in entries]
    except OSError as exc:
        raise StepFailed(f"The backup is not complete, {path} cannot be read: "
                         f"{_reason(exc)}") from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise StepFailed(f"The backup cannot be used, {path} is damaged") from exc
    for kind, target, copy, sizes in named:
        _refuse_overlap(target, folder)
        try:
            found = _sizes(copy)        # more may be there
            for name, size in sizes.items():
                if name.rpartition("/")[2] not in FILE_MANAGERS and found.get(name) != size:
                    raise StepFailed(f"The backup cannot be used, {copy / name} is missing or not "
                                     "what was saved")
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


def _put_back(entry: dict, folder: Path, done: list[tuple[Path, Path | None]],
              made: list[Path]) -> None:
    places, number = _places(entry), 1
    while any(os.path.lexists(_aside(place, number)) for place in places):
        number += 1                 # one for all of them: a database stays with its WAL
    for place in places:
        aside = None
        if os.path.lexists(place):
            aside = _aside(place, number)
            retry(os.rename, place, aside)
        done.append((place, aside))
    path = Path(entry["path"])
    missing = [parent for parent in path.parents if not os.path.lexists(parent)]
    for parent in reversed(missing):
        parent.mkdir()
        made.append(parent)
    _copy(folder / entry["copy"], path, [])


def _undo(done: list[tuple[Path, Path | None]], made: list[Path]) -> list[str]:
    """Take back what a failed restore did, the last first. Returns what could not be taken back:
    the names under which it is kept."""
    stuck = []
    for place, aside in reversed(done):
        try:
            remove(place)
            if aside is not None:
                retry(os.rename, aside, place)
        except OSError:
            stuck.append(str(aside or place))
    for parent in reversed(made):
        with suppress(OSError):
            parent.rmdir()
    return stuck


def _asides(places: list[Path]) -> list[Path]:
    """All that restores have put aside of `places`, this one and earlier ones."""
    found = []
    for place in places:
        name = re.compile(re.escape(place.name + ASIDE) + r"(-\d+)?")
        with suppress(OSError):
            found += [path for path in place.parent.iterdir() if name.fullmatch(path.name)]
    return found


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
    flush(target)
    shutil.copystat(source, target)


def _sizes(path: Path) -> dict[str, int]:
    """{name within `path`: size} of the files and links in a folder; of a file itself as "."."""
    def failed(exc: OSError) -> None:
        raise exc

    if not path.is_dir(follow_symlinks=False):
        return {".": path.lstat().st_size}
    sizes = {}
    for top, folders, files in os.walk(path, onerror=failed):
        links = [name for name in folders if Path(top, name).is_symlink()]
        for each in (Path(top, name) for name in files + links):
            sizes[each.relative_to(path).as_posix()] = each.lstat().st_size
    return sizes


def remove(path: Path) -> None:
    """Remove a file, a link or a folder, if it is there, also one that may not be written or is
    locked (in the Finder, say)."""
    if path.is_dir(follow_symlinks=False) and not os.path.isjunction(path):
        try:
            shutil.rmtree(path)
        except PermissionError:
            _make_writable(path)
            retry(shutil.rmtree, path)
    else:
        retry(_unlink, path)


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


def retry(action: Callable[..., object], *args: Path) -> None:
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


def flush(path: str | Path) -> None:
    """Hand the content of a file that was just written to the disk."""
    with open(path, "rb+") as file:
        os.fsync(file.fileno())


def sync(path: Path) -> None:
    """Have all that was written so far on the disk, also after a power cut. `path` is any file
    there: macOS empties the disk's own cache only when asked through one."""
    if hasattr(os, "sync"):                 # the folders too; Windows has no call for that
        os.sync()
    if sys.platform == "darwin":
        import fcntl
        with path.open("rb") as file, suppress(OSError):        # not every file system can
            fcntl.fcntl(file.fileno(), fcntl.F_FULLFSYNC)


def _beside(path: Path, suffix: str) -> Path:
    return path.with_name(path.name + suffix)


def _aside(path: Path, number: int) -> Path:
    return _beside(path, ASIDE if number == 1 else f"{ASIDE}-{number}")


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
