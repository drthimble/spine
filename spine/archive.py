# spine/archive.py
"""The raw-file archive: a plain folder of xz-packed copies of what Spine read.

Spine ingests events into the SSOT and, for upload formats (`consume`), deletes the upload
afterwards. The archive keeps the raw input so it can be read again later — by Spine (unpack and
re-ingest) or by hand: it is only folders and `.xz` files (lzma FORMAT_XZ), any unpacker opens
them, no index or database belongs to it.

Layout, one folder per format under the archive root:

    <root>/<format>/<sha12>-<file name>.xz      an upload, kept by `Archive.keep`

`<sha12>` is the first 12 hex characters of the SHA-256 of the file's content, so the same content
lies there once whatever its name, and two uploads with the same name but different content both
stay. Every archive file ends in `.xz`, also already packed inputs (zip, images): one uniform
format matters more than the few percent saved.

Spine never deletes a file in the archive. Writing is atomic (a temporary file in the target
folder, fsync, rename), so a crash or a full disk leaves either the whole archive file or none.
Errors (OSError, lzma.LZMAError) go to the caller, which reports them and keeps the source.
"""
from __future__ import annotations

import hashlib
import lzma
import os
import tempfile
from pathlib import Path

_CHUNK = 1 << 20                     # 1 MiB: hash and pack in a stream, never the whole file


class Archive:
    """The archive under `root`, packing with xz preset `level` (0-9, default 6).

    Creating an Archive touches nothing on disk; a format's folder is created when the first
    file is written into it."""

    def __init__(self, root: Path, level: int = 6) -> None:
        self.root = Path(root)
        self.level = level

    def keep(self, fmt: str, file: Path) -> bool:
        """Pack `file` into `<root>/<fmt>/<sha12>-<file.name>.xz` and return True; return False
        without writing when a file `<sha12>-*.xz` already lies in that folder (the same content
        is archived already, under whatever name). The source is never removed: deleting the
        upload stays with the caller, and only after this returned. Raises OSError or
        lzma.LZMAError on failure, with no temporary file left behind."""
        sha12 = _sha256(file)[:12]
        folder = self.root / fmt
        folder.mkdir(parents=True, exist_ok=True)
        if any(folder.glob(f"{sha12}-*.xz")):
            return False
        _write_xz(file, folder / f"{sha12}-{file.name}.xz", self.level, None)
        return True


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
    """Pack `src` into `dest` atomically: stream it in 1 MiB blocks through xz (preset `level`)
    into a temporary file next to `dest` (`.<dest name>.<random>.tmp`, so no `*.xz` glob sees
    it), flush and fsync, then `os.replace` onto `dest`. With `mtime_ns`, `dest` then gets that
    modification time (ns precision). On any failure the temporary file is removed and the error
    raised again; `dest` is then untouched. After the rename the folder itself is fsynced too, so
    the new name survives a power loss before the caller deletes the source."""
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as raw:
            with lzma.open(raw, "wb", format=lzma.FORMAT_XZ, preset=level) as packed, \
                    src.open("rb") as source:
                while block := source.read(_CHUNK):
                    packed.write(block)
            raw.flush()
            os.fsync(raw.fileno())
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    _fsync_dir(dest.parent)
    if mtime_ns is not None:
        os.utime(dest, ns=(mtime_ns, mtime_ns))
