# spine/backup_zip.py
"""The format of a backup (`spine backup`, `spine restore`): a zip with its stamp `backup.json`
first and up to three parts, the SSOT file (`db`: `spine.db`), the home wiki's files (`wiki`:
`home/<path>`) and the config (`config`: `config/spine.toml` and the files it names,
`config/<path>`). A backup may come from anyone's hand, so open_backup checks every entry and the
stamp before a byte of it is unpacked: an entry that would land outside its part's folder, or in a
`.git` (which would take over the home wiki's repo), refuses the whole zip."""
from __future__ import annotations

import json
import os
import re
import shutil
import zipfile
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from spine.export import write_output
from spine.fsio import _NO_MODES
from spine.messages import CodedError

# The parts of a backup, in the order they are listed (and chosen with --only).
PARTS: tuple[str, ...] = ("db", "wiki", "config")
# The version of the format in the stamp: a backup of another format is refused, not guessed at.
FORMAT = 1
# The most a backup may unpack to, all entries together: a zip bomb is refused before unpacking.
MAX_UNPACKED = 8 * 1024**3

_STAMP = "backup.json"
_DB = "spine.db"
_CONFIG_TOML = "spine.toml"
# The folder of a part with files, in the zip.
_FOLDERS = {"wiki": "home/", "config": "config/"}
# The most the stamp may unpack to: it is read before the sizes of the entries are checked.
_MAX_STAMP = 64 * 1024
_S_IFMT, _S_IFLNK = 0o170000, 0o120000
# The compressions a backup may use (write_backup_zip deflates; a zip tool may store).
_COMPRESSIONS = frozenset({zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED})
# What reading an entry raises for damaged data: a wrong CRC, a cut-off or broken stream.
_DAMAGED = (zipfile.BadZipFile, zlib.error, EOFError)


class BackupError(CodedError):
    """A backup that is not made or not read: a coded message (`backup.*` when making one,
    `restore.*` for a backup to restore), whose text says why."""


def parse_parts(value: str | None) -> tuple[str, ...]:
    """The parts `--only` names (`"db,config"`), in the order of PARTS, each once; all of them
    without `--only` (None). An unknown or empty name raises BackupError
    `backup.unknown_part`."""
    if value is None:
        return PARTS
    names = value.split(",")
    for name in names:
        if name not in PARTS:
            raise BackupError("backup.unknown_part", part=name, parts=", ".join(PARTS))
    return tuple(part for part in PARTS if part in names)


@dataclass(frozen=True)
class Stamp:
    """The stamp `backup.json`: the format, when the backup was made (UTC ISO), its parts (in the
    order of PARTS) and the number of files of `wiki` and `config` (0 for a part it lacks)."""
    format: int
    created: str
    parts: tuple[str, ...]
    files: dict[str, int]


def write_backup_zip(out: Path, *, created: str, db_file: Path | None,
                     wiki: Sequence[tuple[str, Path]],
                     config: Sequence[tuple[str, Path]]) -> Stamp:
    """Write the backup `out`: the stamp first, then `db_file` (the copy of the SSOT file) as
    `spine.db`, each (name, source) of `wiki` as `home/<name>` and of `config` as
    `config/<name>` (a name relative, with `/`). A part is in it only when it is given (`db_file`
    not None, `wiki` or `config` not empty); `config` holds `spine.toml`. Returns the stamp.

    Written through write_output (atomic: a failure leaves an earlier backup as it was) and
    private (0600, an earlier file's mode notwithstanding: the config names internal addresses
    and paths). A name open_backup would refuse, or `config` without `spine.toml`, raises
    ValueError before anything is written: a backup that cannot be restored is never made."""
    if config and _CONFIG_TOML not in {name for name, _ in config}:
        raise ValueError(f"the part config has no {_CONFIG_TOML}")
    entries = [(_DB, db_file)] if db_file is not None else []
    entries += [(_FOLDERS["wiki"] + name, src) for name, src in wiki]
    entries += [(_FOLDERS["config"] + name, src) for name, src in config]
    bad = _first_unsafe([name for name, _ in entries])
    if bad is not None:
        raise ValueError(f"cannot back up {bad!r}: a restore would refuse the name")
    given = {"db": db_file is not None, "wiki": bool(wiki), "config": bool(config)}
    stamp = Stamp(format=FORMAT, created=created,
                  parts=tuple(part for part in PARTS if given[part]),
                  files={"wiki": len(wiki), "config": len(config)})

    def fill(temp: Path) -> None:
        if os.name != "nt":
            try:
                os.chmod(temp, 0o600)
            except OSError as exc:
                if exc.errno not in _NO_MODES:      # a file system without modes: no mode
                    raise
        # strict_timestamps=False: a file older than 1980 gets 1980, not a ValueError.
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as zf:
            zf.writestr(_STAMP, json.dumps(
                {"format": stamp.format, "created": stamp.created, "parts": list(stamp.parts),
                 "files": stamp.files}, ensure_ascii=False, indent=2) + "\n")
            for name, src in entries:
                zf.write(src, name)

    write_output(out, fill)
    return stamp


class BackupZip:
    """A backup open_backup opened and checked (a context manager; it closes the zip): its
    stamp, and the names and contents of its parts."""

    def __init__(self, zf: zipfile.ZipFile, path: Path, stamp: Stamp) -> None:
        self._zip = zf
        self._path = path
        self.stamp = stamp
        names = zf.namelist()
        self._names = {"db": [_DB] if _DB in names else []}
        for part, folder in _FOLDERS.items():
            self._names[part] = sorted(name.removeprefix(folder) for name in names
                                       if name.startswith(folder))

    def __enter__(self) -> BackupZip:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self._zip.close()

    def names(self, part: str) -> list[str]:
        """The names in the part `part` (one of PARTS), without its folder, sorted; `db` has
        `spine.db` or none."""
        return list(self._names[part])

    def read(self, part: str, name: str) -> bytes:
        """The content of `name` in the part `part`. Raises BackupError: `restore.no_entry` for
        a name it lacks, `restore.unreadable` for damaged data (open_backup reads only the
        zip's directory, not the entries)."""
        entry = self._entry(part, name)
        try:
            return self._zip.read(entry)
        except _DAMAGED as exc:
            raise BackupError("restore.unreadable", path=self._path, why=exc) from exc

    def extract_db(self, dest: Path) -> None:
        """Unpack `spine.db` into the file `dest`, made private (0600, it is a whole SSOT) or
        overwritten; raises BackupError as read does (damaged data may leave `dest` written in
        part: the caller's temp file)."""
        entry = self._entry("db", _DB)
        fd = os.open(dest, os.O_CREAT | os.O_WRONLY | os.O_TRUNC | getattr(os, "O_BINARY", 0),
                     0o600)
        try:
            with self._zip.open(entry) as src, open(fd, "wb", closefd=False) as fh:
                shutil.copyfileobj(src, fh)
        except _DAMAGED as exc:
            raise BackupError("restore.unreadable", path=self._path, why=exc) from exc
        finally:
            os.close(fd)

    def _entry(self, part: str, name: str) -> str:
        if name not in self._names[part]:
            raise BackupError("restore.no_entry", path=self._path, part=part, name=name)
        return _DB if part == "db" else _FOLDERS[part] + name


def open_backup(src: Path) -> BackupZip:
    """Open the backup `src` and check it whole before it is returned (a refused zip is closed
    again); an OSError of opening it goes on as it is. Raises BackupError:

    - `restore.not_a_backup`: no zip (a bare .db, a backup from before 2026-11-19), or no stamp;
    - `restore.unknown_format`: a stamp of another format;
    - `restore.bad_stamp`: a stamp that is broken or does not match the entries (a part it lists
      without entries, entries of a part it does not list, a wrong number of files);
    - `restore.unsafe_entry`: an entry other than `backup.json`, `spine.db`, `home/<rel>` and
      `config/<rel>`, a `<rel>` that is not plainly relative (an empty, `.` or `..` part, a `\\`
      or `:`), a `.git` at any depth (also `.GIT`, `.git.` and the short name `GIT~1`), a
      symlink, an encrypted entry or one of another compression than stored or deflated, or a
      name twice (also but for case: on a file system that ignores case the second would
      overwrite the first);
    - `restore.too_large`: more than MAX_UNPACKED unpacked;
    - `restore.unreadable`: a stamp that cannot be read (damaged, encrypted, compressed
      otherwise). The other entries are read later: BackupZip.read and extract_db."""
    try:
        zf = zipfile.ZipFile(src)
    except zipfile.BadZipFile:
        raise BackupError("restore.not_a_backup", path=src) from None
    try:
        return BackupZip(zf, src, _checked_stamp(zf, src))
    except BaseException:
        zf.close()
        raise


def _checked_stamp(zf: zipfile.ZipFile, src: Path) -> Stamp:
    """The stamp of `zf`, checked with every entry (open_backup). The format is checked before
    the entries: another format may have other ones."""
    stamp = _read_stamp(zf, src)
    infos = zf.infolist()
    bad = _first_unsafe([info.filename for info in infos])
    if bad is None:
        bad = next((info.filename for info in infos
                    if (info.external_attr >> 16) & _S_IFMT == _S_IFLNK
                    or info.flag_bits & 0x1 or info.compress_type not in _COMPRESSIONS), None)
    if bad is not None:
        raise BackupError("restore.unsafe_entry", path=src, name=bad)
    if sum(info.file_size for info in infos) > MAX_UNPACKED:
        raise BackupError("restore.too_large", path=src, limit=MAX_UNPACKED)
    names = set(zf.namelist())
    in_folder = {part: [n for n in names if n.startswith(folder)]
                 for part, folder in _FOLDERS.items()}
    present = {"db": _DB in names, "wiki": bool(in_folder["wiki"]),
               "config": _FOLDERS["config"] + _CONFIG_TOML in names}
    if (any((part in stamp.parts) != present[part] for part in PARTS)
            or (in_folder["config"] and not present["config"])
            or any(stamp.files[part] != len(in_folder[part]) for part in _FOLDERS)):
        raise BackupError("restore.bad_stamp", path=src)
    return stamp


def _read_stamp(zf: zipfile.ZipFile, src: Path) -> Stamp:
    try:
        info = zf.getinfo(_STAMP)
    except KeyError:
        raise BackupError("restore.not_a_backup", path=src) from None
    if info.file_size > _MAX_STAMP:
        raise BackupError("restore.bad_stamp", path=src)
    try:
        data = zf.read(info)
    except (*_DAMAGED, RuntimeError, NotImplementedError) as exc:     # encrypted, compression
        raise BackupError("restore.unreadable", path=src, why=exc) from exc
    try:
        raw = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise BackupError("restore.bad_stamp", path=src) from None
    fmt = raw.get("format") if isinstance(raw, dict) else None
    if type(fmt) is not int:
        raise BackupError("restore.bad_stamp", path=src)
    if fmt != FORMAT:
        raise BackupError("restore.unknown_format", path=src, format=fmt, known=FORMAT)
    created, parts, files = raw.get("created"), raw.get("parts"), raw.get("files")
    if (set(raw) != {"format", "created", "parts", "files"}
            or not _is_iso_time(created)
            or not isinstance(parts, list) or not all(isinstance(p, str) for p in parts)
            or len(set(parts)) != len(parts) or not set(parts) <= set(PARTS)
            or not isinstance(files, dict) or set(files) != set(_FOLDERS)
            or any(type(n) is not int or n < 0 for n in files.values())):
        raise BackupError("restore.bad_stamp", path=src)
    return Stamp(format=fmt, created=created,
                 parts=tuple(part for part in PARTS if part in parts), files=dict(files))


def _is_iso_time(value: object) -> bool:
    """Whether `value` is a time in ISO format (the stamp's `created`, which the restore names
    in the home wiki's commit, so no text of anyone's choosing gets there)."""
    if not isinstance(value, str):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def first_unsafe_name(part: str, names: Sequence[str]) -> str | None:
    """The first of the `names` of the part `part` (`wiki` or `config`, without its folder)
    that write_backup_zip would refuse, as open_backup would (not plainly relative, a `.git`, a
    twin but for case), or None: so a caller names it with its own coded error first."""
    folder = _FOLDERS[part]
    bad = _first_unsafe([folder + name for name in names])
    return None if bad is None else bad.removeprefix(folder)


def _first_unsafe(names: list[str]) -> str | None:
    """The first of the entry names `names` a backup may not hold (open_backup; a symlink is
    checked apart), or None."""
    seen: set[str] = set()
    for name in names:
        folder = next((f for f in _FOLDERS.values() if name.startswith(f)), None)
        safe = name in (_STAMP, _DB) or (folder is not None
                                         and _plain_relative(name.removeprefix(folder)))
        if not safe or name.casefold() in seen:
            return name
        seen.add(name.casefold())
    return None


def _plain_relative(rel: str) -> bool:
    """Whether `rel` is a plain relative path with `/`: no empty, `.` or `..` part, no `\\` or
    `:` (a Windows separator, a drive, a stream), and no part that is, or on Windows stands
    for, `.git`."""
    if "\\" in rel or ":" in rel:
        return False
    return all(part not in ("", ".", "..") and not _is_git(part) for part in rel.split("/"))


def _is_git(part: str) -> bool:
    """Whether the name `part` is `.git` to some file system: in any case, with the dots and
    spaces Windows drops at the end, or as its short name (`GIT~1`)."""
    folded = part.casefold()
    return folded.rstrip(". ") == ".git" or re.fullmatch(r"git~\d+", folded) is not None
