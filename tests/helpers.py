# tests/helpers.py
"""Shared helpers for the tests of several modules."""
from __future__ import annotations

import shutil
from pathlib import Path

# The rejection reason of `latin1.md` from dir_with_a_latin1_file.
LATIN1_REASON = "UnicodeDecodeError: 'utf-8' codec can't decode byte 0xc4 in position 2: invalid continuation byte"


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
