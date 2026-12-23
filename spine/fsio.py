# spine/fsio.py
"""The file writes the core shares: the process umask and the atomic replace of a file (the
export, the backup, the wiki's files and the raw archive write through it), and what they look at
before: whether anything is at a path, the folders a write below one makes."""
from __future__ import annotations

import errno
import os
import shutil
import stat
import tempfile
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

# What chmod raises on a file system that keeps no Unix modes (a vfat USB stick): there is no
# mode to give the file, so it is written without one.
NO_MODES = frozenset({errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP})


def nothing_at(path: str | Path) -> bool:
    """Whether nothing is at `path` (not even a broken link). A place that cannot be looked at
    (another OSError) counts as there: using it tells why it cannot be used."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def missing_folders(folder: Path) -> list[Path]:
    """`folder` and the folders above it that are not there yet, deepest first: what writing
    below it makes."""
    missing = []
    while not os.path.lexists(folder) and folder.parent != folder:
        missing.append(folder)
        folder = folder.parent
    return missing


def remove_tree(path: str | Path) -> None:
    """Remove the folder `path` with what is in it, read-only files included: git's objects are,
    and Windows deletes such a file only once it may be written. What still cannot be removed
    stays, without an error."""
    def writable_again(remove: Callable[[str], object], name: str, _exc: BaseException) -> None:
        if remove not in (os.unlink, os.rmdir):     # os.open of a folder without rights, say
            return
        with suppress(OSError):
            mode = os.lstat(name).st_mode
            if not stat.S_ISLNK(mode):              # chmod would go through a link
                os.chmod(name, stat.S_IMODE(mode) | stat.S_IWRITE)
            remove(name)

    shutil.rmtree(path, onexc=writable_again)


def umask() -> int:
    """The process's umask (reading it means setting it; spine runs no threads)."""
    mask = os.umask(0o022)
    os.umask(mask)
    return mask


def replace_atomically(path: str | Path, fill: Callable[[Path], None], *,
                       follow_symlinks: bool = True) -> None:
    """Write `path` through `fill`, which writes the whole content into the temp file it is given
    (an empty, closed file that already has the mode below; `fill` opens it itself).

    The output file is `path`, or for a symlink the file it points to, which the content replaces
    (the link stays): right for a file the user names. With `follow_symlinks=False` the output
    file is `path` as it is, and a symlink there is replaced by the new file, never written
    through: for a file inside a folder Spine owns, where a link may point outside it. The temp
    file lies next to the output file (`.<name>.<random>.tmp`, so no glob of the output's suffix
    sees it) and replaces it only once `fill` returned. Its mode is an earlier file's (not a
    replaced symlink's), else the one the umask gives a new file, set before `fill` writes a
    byte (mkstemp's own 0600 would survive the rename); on a file system that keeps no modes,
    which refuses chmod with EPERM, ENOTSUP or EOPNOTSUPP, the file is written without one, and
    any other error of chmod fails. A folder as `path` fails before anything is written. Whatever
    fails, `fill` included, leaves an earlier file as it was and no temp file, and the error goes
    on as it is."""
    temp = None
    try:
        if follow_symlinks:
            # Through a symlink: the file it points to. resolve is not strict, so a symlink loop
            # is left unresolved here and fails below.
            target = Path(path).resolve()
        else:
            target = Path(path)
        try:
            st = target.stat() if follow_symlinks else os.lstat(target)
        except FileNotFoundError:
            st = None
        if st is not None and stat.S_ISDIR(st.st_mode):     # `.`, `/`, `""`: before a write
            raise OSError(errno.EISDIR, os.strerror(errno.EISDIR), str(path))
        if st is None or stat.S_ISLNK(st.st_mode):
            mode = 0o666 & ~umask()             # no earlier file: what the umask gives a file
        else:
            mode = stat.S_IMODE(st.st_mode)
        # mkstemp: O_EXCL and a name nobody can guess, so two writers never share a temp file.
        fd, name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
        temp = Path(name)
        try:
            _set_mode(fd, mode)                 # before a byte of the private (0600) file
        finally:
            os.close(fd)
        fill(temp)
        os.replace(temp, target)
        temp = None
    finally:
        if temp is not None:
            with suppress(OSError):
                temp.unlink(missing_ok=True)


def _set_mode(fd: int, mode: int) -> None:
    """Give the open temp file `mode`. A file system without modes is no error (NO_MODES)."""
    try:
        os.fchmod(fd, mode)
    except OSError as exc:
        if exc.errno not in NO_MODES:
            raise
