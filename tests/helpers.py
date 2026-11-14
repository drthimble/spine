# tests/helpers.py
"""Shared helpers for the tests of several modules."""
from __future__ import annotations

import os
import shutil
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import pytest

# The rejection reason of `latin1.md` from dir_with_a_latin1_file.
LATIN1_REASON = "UnicodeDecodeError: 'utf-8' codec can't decode byte 0xc4 in position 2: invalid continuation byte"

# Marks a test that needs a folder its user cannot list (root lists any folder).
needs_an_unlistable_folder = pytest.mark.skipif(
    os.name != "posix" or os.geteuid() == 0, reason="needs a folder the user cannot list")


def dir_with_a_latin1_file(tmp_path: Path, *good: Path) -> tuple[Path, Path]:
    """A folder `tmp_path / "in"` holding a copy of each `good` file and `latin1.md`, a Markdown
    file that is not UTF-8 (`# Ärger` in Latin-1); returns (folder, latin1.md)."""
    folder = tmp_path / "in"
    folder.mkdir()
    for path in good:
        shutil.copy(path, folder)
    latin1 = folder / "latin1.md"
    latin1.write_bytes("# Ärger\n".encode("latin-1"))
    return folder, latin1


def unlistable_folder(parent: Path, *files: Path, name: str = "locked"):
    """A folder `parent / name` holding a copy of each of `files`, which cannot be listed
    (mode 000) while the block runs; its mode is restored afterwards, so the test's tmp_path can
    be removed. Use with @needs_an_unlistable_folder."""
    return _folder_with_mode(parent, files, name, 0)


def unsearchable_folder(parent: Path, *files: Path, name: str = "unsearchable"):
    """Like unlistable_folder, but with mode 444: the folder can be listed, yet its files
    cannot be reached (no `stat`, no `open`)."""
    return _folder_with_mode(parent, files, name, 0o444)


@contextmanager
def _folder_with_mode(parent: Path, files: tuple[Path, ...], name: str,
                      mode: int) -> Iterator[Path]:
    folder = parent / name
    folder.mkdir()
    for path in files:
        shutil.copy(path, folder)
    folder.chmod(mode)
    try:
        yield folder
    finally:
        folder.chmod(0o755)
