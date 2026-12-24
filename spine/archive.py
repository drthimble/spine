# spine/archive.py
"""The raw-file archive: a plain folder of xz-packed copies of what Spine read.

Spine ingests events into the SSOT and, for upload formats (`consume`), deletes the upload
afterwards. The archive keeps the raw input so it can be read again later — by Spine (unpack and
re-ingest) or by hand: it is only folders and `.xz` files (lzma FORMAT_XZ), any unpacker opens
them, no index or database belongs to it.

Layout, one folder per format under the archive root, in it one per source name for uploads:

    <root>/<format>/<source name>/<sha12>-<file name>.xz   an upload, kept by `Archive.keep`
    <root>/<format>/<anchor path>.xz             a file of a folder read in place, `Archive.mirror`
    <root>/<format>/<anchor path>.<YYYYMMDDTHHMMSS>.xz   an older, different version of it
    <root>/<format>/<source name>/chat-export.json.xz   the newest download, `Archive.keep_latest`
    <root>/<format>/<source name>/chat-export.json.<YYYYMMDDTHHMMSS>.xz   one it did not cover

`<sha12>` is the first 12 hex characters of the SHA-256 of the file's content, so the same content
lies there once per source whatever its name, and two uploads with the same name but different
content both stay. (Up to Spine 2.1.0 uploads lay in the format's folder itself; those stay.)
A folder read in place (Claude Code: Spine reads it, Claude Code keeps writing it) is mirrored file
by file under its anchor path (see `anchor`), so the same session has the same archive path under
every configured entry; versions keep what a rewrite would otherwise lose (see `Archive.mirror`). A
format whose every download holds the whole account (OpenWebUI) keeps only the newest per source
name, and a dated backup of the one before when the new download lost something of it (see
`Archive.keep_latest`). Every archive file ends in `.xz`, also already packed inputs (zip, images):
one uniform format matters more than the few percent saved.

Spine never deletes a file in the archive. Writing is atomic (a temporary file in the target
folder, fsync, rename), so a crash or a full disk leaves either the whole archive file or none.
Errors (OSError, lzma.LZMAError) go to the caller, which reports them and keeps the source.
"""
from __future__ import annotations

import hashlib
import lzma
import ntpath
import os
import re
import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path

from spine.errtext import typed_text
from spine.fsio import replace_atomically

_CHUNK = 1 << 20                     # 1 MiB: hash and pack in a stream, never the whole file

# Errors one archive file can raise: OSError (unreadable, disk full), lzma.LZMAError (an archive
# file that is no xz) and EOFError (an xz file cut short: lzma raises that, not LZMAError).
_FILE_ERRORS = (OSError, lzma.LZMAError, EOFError)

# On Windows without LongPathsEnabled a path over 260 characters raises FileNotFoundError, and
# `os.path.lexists` says False for it; `_gone` looks again past that limit (`_extended_length`).
_WINDOWS = os.name == "nt"


class _BrokenVersion(Exception):
    """An archive file `path` that cannot be unpacked (`error`), raised by `_relation` so that a
    broken version is told apart from an unreadable source."""

    def __init__(self, path: Path, error: BaseException) -> None:
        super().__init__(path, error)
        self.path, self.error = path, error


@dataclass
class MirrorResult:
    """What one `Archive.mirror` run did: `n_files` regular files found under the root,
    `n_archived` of them written or replaced, and `failed` as `(str(path), reason)` for each file
    (or folder) that could not be mirrored."""
    n_files: int = 0
    n_archived: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)


class Archive:
    """The archive under `root`, packing with xz preset `level` (0-9, default 6). `ignore` are
    glob patterns of names `mirror` never archives ([archive] ignore; `keep` and `keep_latest`
    archive whatever they are given).

    Creating an Archive touches nothing on disk; a format's folder is created when the first
    file is written into it."""

    def __init__(self, root: Path, level: int = 6, ignore: tuple[str, ...] = ()) -> None:
        self.root = Path(root)
        self.level = level
        self.ignore = tuple(pattern.casefold() for pattern in ignore)

    def keep(self, fmt: str, name: str, file: Path) -> None:
        """Pack `file` into `<root>/<fmt>/<name>/<sha12>-<file.name>.xz` (`name` the source
        name, so the files of two accounts of one format stay apart); write nothing when a file
        `<sha12>-*.xz` already lies in that folder (the same content is archived already, under
        whatever name). The source is never removed: deleting the
        upload stays with the caller, and only after this returned. Raises OSError or
        lzma.LZMAError on failure, with no temporary file left behind."""
        sha12 = _sha256(file)[:12]
        folder = self.root / fmt / name
        folder.mkdir(parents=True, exist_ok=True)
        if not any(folder.glob(f"{sha12}-*.xz")):
            _write_xz(file, folder / f"{sha12}-{file.name}.xz", self.level, None)

    def keep_latest(self, fmt: str, name: str, file: Path,
                    covers: Callable[[str, str], bool]) -> None:
        """Pack `file` as the newest download `<root>/<fmt>/<name>/chat-export.json.xz` (`name`
        the source name, so two instances of one format never share a main file). When there is
        no main file yet, `file` becomes it. Else the main file is unpacked and read whole
        (UTF-8), and `file` too: when `covers(old main text, file text)` says the new download
        still holds everything of the old one, `file` replaces the main file and no backup is
        made; otherwise the main file is first renamed to a dated backup
        `chat-export.json.<YYYYMMDDTHHMMSS>.xz` (its own modification time, UTC; `-2`, `-3` ...
        before `.xz` when that name is taken), then `file` becomes the main file. A main file
        that cannot be unpacked or read (OSError, lzma.LZMAError, EOFError, UnicodeDecodeError)
        counts as not covered, so it is kept as a backup as it is, like a broken version in
        `mirror`.

        Nothing is ever deleted, and the source is never removed. Raises OSError or
        lzma.LZMAError on failure (also when `file` cannot be read), with no temporary file left
        behind; a backup renamed before a failed write stays, so the main file may then be
        missing until the next download, never lost."""
        folder = self.root / fmt / name
        folder.mkdir(parents=True, exist_ok=True)
        main = folder / "chat-export.json.xz"
        if main.exists():
            try:
                with lzma.open(main, "rb") as packed:
                    old = packed.read().decode("utf-8")
            except (*_FILE_ERRORS, UnicodeDecodeError):
                old = None                       # unreadable: kept as a backup, as it is
            new = file.read_text("utf-8")
            if old is None or not covers(old, new):
                os.replace(main, _dated_name(main, "chat-export.json"))
        _write_xz(file, main, self.level, None)  # also fsyncs the rename's folder

    def mirror(self, fmt: str, root: Path,
               progress: Callable[[int, int, str], None] | None = None) -> MirrorResult:
        """Mirror every regular file under `root` into `<archive>/<fmt>/<anchor path>.xz`, where
        the anchor path is the file's path relative to `anchor(root)`. Files are handled one by
        one, sorted by anchor path; `progress(i, n, anchor path)` is called for each file that was
        written or replaced (`i` its 1-based position among all `n` files), and `n_archived`
        counts these files.

        Each anchor path has a main file `<name>.xz` and maybe older, different versions
        `<name>.<YYYYMMDDTHHMMSS>.xz`; an archive file carries its source's modification time.
        The source's `os.lstat` is taken before it is read, and that time is written, so a session
        that grows while it is packed is compared again next time. For each file, in this order:

        1. the main file has the source's modification time: nothing to do (no unpacking);
        2. there is no version: pack it as the main file;
        3. the source equals a version or is its beginning (an older copy, e.g. from a second
           entry): nothing to do;
        4. a version is the beginning of the source (the session grew): that version is replaced
           in place (the first such, main first, then dated versions in name order). A rewrite
           of the source between the comparison and the write could put content that does not
           extend the version in its place; Claude Code only appends to a session, so that
           window is accepted;
        5. else (rewritten, or diverged): the main file is renamed to a dated version (its own
           modification time, UTC; `-2`, `-3` ... before `.xz` when that name is taken), and the
           source becomes the new main file.

        An archive version that cannot be unpacked (OSError, lzma.LZMAError, EOFError) is an
        entry in `failed` naming that archive file, and counts as diverged: the rules go on, so a
        broken main file is renamed to a dated version like any other and the source becomes the
        new main file; the broken file itself is kept.

        A file or folder below `root` whose name matches a pattern of `ignore` (fnmatch, any
        case: `.DS_Store`, `*~`) is left out, a folder with all it holds; it is not counted in
        `n_files`, and what the archive has of it stays. `root` itself is never compared.

        Nothing in the archive is ever deleted; a file gone from the source stays. Symlinks are
        skipped, never followed. When the archive lies under `root`, its folder (and with it its
        temporary files) is skipped, so the archive never archives itself; when `root` is the
        archive folder or lies inside it, nothing is archived and `failed` holds that one entry
        `(str(root), reason)` (it would archive the archive). Folders are compared by identity
        (device and inode), not by name, so a different spelling (case on a case-insensitive
        volume, a symlink) is caught too. A source file or folder that is gone by the time it is
        read (Claude Code removes and renames files while it runs) is skipped without a word;
        "gone" is a FileNotFoundError on a path that no longer exists (`_gone`), so a path that
        is still there (on Windows, one over 260 characters) goes into `failed`. Any other error
        with one file (OSError, lzma.LZMAError, EOFError) goes into `failed` with a reason
        `<type>: <message>`, and the other files go on; a folder that cannot be listed is one
        entry in `failed`, so a `root` that cannot be read is the only entry."""
        result = MirrorResult()
        # Absolute and with `.`/`..` folded lexically: `anchor` takes `root.parent`, which is
        # lexical too (`Path("..").parent` is `.`), and an anchor path must never climb out of
        # `<archive>/<fmt>/`. Symlinks are kept as spelled, which `_walk` relies on.
        root = Path(os.path.abspath(root))
        try:
            archive_st = os.stat(self.root)
        except OSError:
            archive_st = None           # no archive folder yet: it cannot be `root` or above it
        root_real = root.resolve()
        if archive_st is not None and any(
                _same_folder(folder, archive_st) for folder in (root_real, *root_real.parents)):
            result.failed.append(
                (str(root), f"is the archive folder {self.root} or lies inside it"))
            return result
        try:
            base = anchor(root)
        except OSError as exc:
            result.failed.append((str(root), typed_text(exc)))
            return result
        files = sorted(_walk(root, base, archive_st, self.ignore, result.failed),
                       key=lambda f: f[1])
        result.n_files = len(files)
        for i, (path, rel) in enumerate(files, 1):
            try:
                written = self._mirror_file(fmt, path, Path(rel), result.failed)
            except FileNotFoundError as exc:
                if not _gone(path):     # missing in the archive, or past Windows' 260 limit
                    result.failed.append((str(path), typed_text(exc)))
                continue                        # the source is gone: the archive keeps its copy
            except _FILE_ERRORS as exc:
                result.failed.append((str(path), typed_text(exc)))
                continue
            if written:
                result.n_archived += 1
                if progress is not None:
                    progress(i, result.n_files, rel)
        return result

    def _mirror_file(self, fmt: str, src: Path, rel: Path,
                     failed: list[tuple[str, str]]) -> bool:
        """Apply the rules of `mirror` to one source file; True when something was written. A
        version that cannot be unpacked goes into `failed` and counts as diverged."""
        st = os.lstat(src)                       # before reading: the time the content had then
        if not stat.S_ISREG(st.st_mode):         # replaced by a symlink or else since the walk
            return False
        main = self.root / fmt / rel.parent / f"{rel.name}.xz"
        try:
            if main.stat().st_mtime_ns == st.st_mtime_ns:
                return False                                                   # rule 1
        except FileNotFoundError:
            pass
        versions = _versions(main, rel.name)
        if not versions:                                                       # rule 2
            main.parent.mkdir(parents=True, exist_ok=True)
            _write_xz(src, main, self.level, st.st_mtime_ns)
            return True
        relations = []
        for version in versions:
            try:
                relations.append((version, _relation(src, version)))
            except _BrokenVersion as exc:
                failed.append((str(exc.path), typed_text(exc.error)))
                relations.append((version, "diverged"))
        if any(r in ("same", "src_is_prefix") for _, r in relations):          # rule 3
            return False
        for version, r in relations:                                           # rule 4
            if r == "packed_is_prefix":
                _write_xz(src, version, self.level, st.st_mtime_ns)
                return True
        if main.exists():                                                      # rule 5
            os.rename(main, _dated_name(main, rel.name))
        _write_xz(src, main, self.level, st.st_mtime_ns)    # also fsyncs the rename's folder
        return True


def anchor(root: Path) -> Path:
    """The folder anchor paths are relative to: `root.parent` when `root` holds a `*.jsonl`
    directly (a single Claude Code project folder, so its name comes first in the anchor path),
    else `root` (a folder of project folders, like `~/.claude/projects`). Raises OSError when
    `root` cannot be listed."""
    with os.scandir(root) as entries:
        if any(e.name.endswith(".jsonl") and e.is_file(follow_symlinks=False) for e in entries):
            return Path(root).parent
    return Path(root)


def _walk(root: Path, base: Path, archive_st: os.stat_result | None, ignore: tuple[str, ...],
          failed: list[tuple[str, str]]) -> list[tuple[Path, str]]:
    """The regular files under `root` as `(path, path relative to base as posix string)`,
    without following or listing symlinks. A folder that is the archive folder (`archive_st`,
    its stat, compared by identity) is left out, with its temporary files; so is a file or
    folder whose name matches a pattern of `ignore` (casefolded already, `_ignored`), a folder
    with all below it, before it is looked at. A file or folder that is gone by the time it is
    looked at (FileNotFoundError and `_gone`) is left out too; any other folder that cannot be
    listed or file that cannot be looked at goes into `failed` as `(str(path), reason)`."""
    files = []

    def report(exc: OSError) -> None:
        path = exc.filename if exc.filename is not None else str(root)
        if not (isinstance(exc, FileNotFoundError) and _gone(path)):
            failed.append((path, typed_text(exc)))

    for dirpath, dirnames, filenames in os.walk(root, onerror=report, followlinks=False):
        folder = Path(dirpath)
        if ignore:
            dirnames[:] = [d for d in dirnames if not _ignored(d, ignore)]
            filenames = [f for f in filenames if not _ignored(f, ignore)]
        if archive_st is not None:
            dirnames[:] = [d for d in dirnames if not _same_folder(folder / d, archive_st)]
        for name in filenames:
            path = folder / name
            try:
                mode = os.lstat(path).st_mode
            except OSError as exc:
                if not (isinstance(exc, FileNotFoundError) and _gone(path)):
                    failed.append((str(path), typed_text(exc)))
                continue
            if stat.S_ISREG(mode):
                files.append((path, path.relative_to(base).as_posix()))
    return files


def _ignored(name: str, ignore: tuple[str, ...]) -> bool:
    """Whether the file or folder name `name` matches one of the glob patterns `ignore`
    (casefolded already), in any case."""
    name = name.casefold()
    return any(fnmatchcase(name, pattern) for pattern in ignore)


def _gone(path: str | os.PathLike[str]) -> bool:
    """Whether `path` (not followed when a symlink) no longer exists, asked after a
    FileNotFoundError: only when looking at it again says so (FileNotFoundError, or
    NotADirectoryError for a folder replaced by a file); any other error (access denied) is not
    gone, so the path is reported. On Windows the path is looked at in its extended-length form,
    as the plain form also says "not found" for an existing path over 260 characters (without
    LongPathsEnabled); elsewhere a too long path is a different error."""
    path = os.fspath(path)
    if _WINDOWS:
        path = _extended_length(path)
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return False
    return False


def _extended_length(path: str) -> str:
    r"""The extended-length form of the Windows path `path`, which is not bound to 260
    characters: `\\?\` before the absolute path (`/` turned into `\`, `.` and `..` folded), or
    `\\?\UNC\` instead of the leading `\\` of a `\\server\share` path; a path in that form
    already, or a device path `\\.\`, is returned as it is. Uses `ntpath`, so it is the same on
    every system."""
    if path.startswith(("\\\\?\\", "\\\\.\\")):
        return path
    path = ntpath.abspath(path)
    if path.startswith("\\\\"):
        return "\\\\?\\UNC\\" + path[2:]
    return "\\\\?\\" + path


def _same_folder(path: Path, other: os.stat_result) -> bool:
    """Whether `path` (not followed when a symlink) is the folder `other` was taken of; False
    when `path` cannot be looked at."""
    try:
        return os.path.samestat(os.lstat(path), other)
    except OSError:
        return False


def _versions(main: Path, name: str) -> list[Path]:
    """The archive files of one anchor path: `main` (`<name>.xz`) first when it exists, then
    the dated versions `<name>.<YYYYMMDDTHHMMSS>[-<n>].xz` in name order."""
    pattern = re.compile(re.escape(name) + r"\.\d{8}T\d{6}(-\d+)?\.xz")
    try:
        with os.scandir(main.parent) as entries:
            dated = sorted(e.name for e in entries if pattern.fullmatch(e.name))
    except FileNotFoundError:
        return []
    return ([main] if main.exists() else []) + [main.parent / n for n in dated]


def _dated_name(main: Path, name: str) -> Path:
    """A free name for the main file as a dated version: `<name>.<YYYYMMDDTHHMMSS>.xz` from its
    modification time (UTC), with `-2`, `-3` ... before `.xz` when that name is taken."""
    mtime = datetime.fromtimestamp(main.stat().st_mtime_ns // 1_000_000_000, UTC)
    stem = f"{name}.{mtime.strftime('%Y%m%dT%H%M%S')}"
    candidate, n = main.parent / f"{stem}.xz", 1
    while candidate.exists():
        n += 1
        candidate = main.parent / f"{stem}-{n}.xz"
    return candidate


def _relation(src: Path, packed: Path) -> str:
    """How `src` relates to the content of the xz file `packed`, read in lockstep in blocks
    (never unpacking the whole file into memory): "same", "src_is_prefix" (`src` is the
    beginning of the packed content), "packed_is_prefix" (the packed content is the beginning of
    `src`) or "diverged". Raises OSError for an unreadable `src`, and `_BrokenVersion` when
    `packed` cannot be opened or unpacked (OSError, lzma.LZMAError, EOFError)."""
    with src.open("rb") as a:
        try:
            # opened apart from the `with` below to tell its errors from those of reading
            b = lzma.open(packed, "rb")  # noqa: SIM115
        except _FILE_ERRORS as exc:
            raise _BrokenVersion(packed, exc) from exc
        with b:
            while True:
                block_a = _read_full(a)
                try:
                    block_b = _read_full(b)
                except _FILE_ERRORS as exc:
                    raise _BrokenVersion(packed, exc) from exc
                if block_a == block_b:
                    if not block_a:
                        return "same"
                    continue
                common = min(len(block_a), len(block_b))
                if block_a[:common] != block_b[:common] or len(block_a) == len(block_b):
                    return "diverged"
                # One side ended inside this block (a short read means its end); the rest is
                # whether the other side has more.
                return "src_is_prefix" if len(block_a) < len(block_b) else "packed_is_prefix"


def _read_full(f) -> bytes:
    """Read `_CHUNK` bytes from `f`, fewer only at its end."""
    parts, size = [], 0
    while size < _CHUNK:
        part = f.read(_CHUNK - size)
        if not part:
            break
        parts.append(part)
        size += len(part)
    return b"".join(parts)


def _sha256(path: Path) -> str:
    """The hex SHA-256 of `path`'s content, read in 1 MiB blocks."""
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(_CHUNK):
            digest.update(block)
    return digest.hexdigest()


def _fsync_dir(folder: Path) -> None:
    """Make a rename in `folder` durable by fsyncing the folder. Where a folder cannot be opened
    (Windows refuses `os.open` on a directory), skip it: there the rename is as durable as the OS
    makes it. A failing fsync of an opened folder is raised like any other write error."""
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_xz(src: Path, dest: Path, level: int, mtime_ns: int | None) -> None:
    """Pack `src` into `dest` atomically (fsio.replace_atomically): stream it in 1 MiB blocks
    through xz (preset `level`) into the temp file next to `dest` (`.<dest name>.<random>.tmp`,
    so no `*.xz` glob sees it), flush and fsync, then replace `dest` with it. With `mtime_ns`,
    `dest` then gets that modification time (ns precision). On any failure the temp file is
    removed and the error raised again; `dest` is then untouched. After the rename the folder
    itself is fsynced too, so the new name survives a power loss before the caller deletes the
    source. A new `dest` gets the mode the umask gives a new file, a replaced one keeps its. A
    symlink at `dest` is replaced, never written through: the archive writes only inside itself."""

    def fill(temp: Path) -> None:
        with open(temp, "wb") as raw:
            with lzma.open(raw, "wb", format=lzma.FORMAT_XZ, preset=level) as packed, \
                    src.open("rb") as source:
                while block := source.read(_CHUNK):
                    packed.write(block)
            raw.flush()
            os.fsync(raw.fileno())

    replace_atomically(dest, fill, follow_symlinks=False)
    _fsync_dir(dest.parent)
    if mtime_ns is not None:
        os.utime(dest, ns=(mtime_ns, mtime_ns))
