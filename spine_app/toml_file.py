"""Changing a TOML file a person also edits: comments keep their place, line ends stay, and the file is replaced as a
whole or not at all.

tomlkit counts the blank lines and comments between the last key of a table and the next header to that table, although
they belong to what follows. So a new key goes before them (set_keys), a new table takes them over from the table it is
put behind (add_table), and a table about to be removed leaves them there (keep_comments).

The same file, byte for byte, in Spine, Thalamus and Colliculus: a change goes to all three (Dr.Thimble's build_zip.py
compares them)."""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import tomlkit
from tomlkit.items import AoT, Comment, Table, Whitespace


def read_document(path: Path) -> tomlkit.TOMLDocument:
    """The document at `path`. An OSError, a UnicodeDecodeError or tomlkit's TOMLKitError when there is none."""
    # Bytes, decoded: a text read would turn CRLF line ends into LF.
    return tomlkit.parse(path.read_bytes().decode("utf-8"))


def write_document(path: Path, document: tomlkit.TOMLDocument, check: Callable[[Path], object] | None = None) -> None:
    """Put `document` in the place of the file at `path`, or of the file a link there points to, whose mode it keeps; a
    new file is the user's alone. It is written to a draft beside that file first, which `check` looks at; an error of
    `check`, or one writing, leaves the file as it was and no draft."""
    path = path.resolve()
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    draft = Path(name)
    try:
        with open(fd, "wb") as file:
            file.write(tomlkit.dumps(document).encode("utf-8"))
            file.flush()
            os.fsync(file.fileno())  # after a crash the new name never holds an empty file
        if check is not None:
            check(draft)
        if path.exists():
            shutil.copymode(path, draft)
        os.replace(draft, path)
    finally:
        draft.unlink(missing_ok=True)  # gone after os.replace; left by an error


def set_keys(table: Any, values: Mapping[str, Any]) -> None:
    """Set `values` in `table`; its other keys, their layout and comments stay. (A new key of a table that has tables
    of its own goes where tomlkit puts it, before the first of them.)"""
    trailing = take_trailing(table) if isinstance(table, Table) else []
    for key, value in values.items():
        table[key] = value
    if trailing:
        table.value.body.extend(trailing)


def add_table(document: tomlkit.TOMLDocument, key: str, name: str) -> Any:
    """A new, empty table `[key.<name>]` in `document`: behind the last one of `[key]`, else at the end; a blank line
    stands before it and between it and what follows."""
    if key not in document:
        text = tomlkit.dumps(document)
        if text and not text.endswith("\n\n"):
            document.add(tomlkit.nl())
        document.append(key, tomlkit.table(is_super_table=True))
    # The last one where [key.<name>] tables stand in several places of the file, others between them.
    at = max(at for at, (item_key, _) in enumerate(document.body) if item_key is not None and item_key.key == key)
    tables = document.body[at][1]
    before = next((table for table in reversed(list(tables.values())) if isinstance(table, Table)), None)
    while before is not None and before.value.body and isinstance(before.value.body[-1][1], Table):
        before = before.value.body[-1][1]  # [key.a.b] is the end of [key.a]
    trailing = [] if before is None else take_trailing(before)
    if before is not None:
        before.add(tomlkit.nl())
        while trailing and isinstance(trailing[0][1], Whitespace):
            trailing.pop(0)
    after = document.body[at + 1][1] if at + 1 < len(document.body) else None
    table = tomlkit.table()
    if trailing or (after is not None and not isinstance(after, Whitespace)):
        table.add(tomlkit.nl())
    table.value.body.extend(trailing)
    tables[name] = table
    return tables[name]


def keep_comments(document: tomlkit.TOMLDocument, table: Any) -> None:
    """Call it before `table` is removed from `document`: the comments behind its last key go behind the table before
    it, or above the one after it when it is the first."""
    if not isinstance(table, Table):
        return
    tables = list(_tables(document))
    own = [at for at, each in enumerate(tables) if any(each is part for part in (table, *_tables(table.value)))]
    trailing = take_trailing(tables[own[-1]]) if own else []
    if not any(isinstance(item, Comment) for _, item in trailing):
        return
    if own[0]:
        tables[own[0] - 1].value.body.extend(trailing)
    elif own[-1] + 1 < len(tables):
        header = tables[own[-1] + 1].trivia
        header.indent = "".join(item.as_string() for _, item in trailing) + header.indent
    else:
        document.body.extend(trailing)


def _tables(container: Any) -> Iterator[Table]:
    """Every table in `container` that has a header of its own, in the order of the file."""
    for _, item in container.body:
        for table in item if isinstance(item, AoT) else [item] if isinstance(item, Table) else []:
            if not table.is_super_table():
                yield table
            yield from _tables(table.value)


def take_trailing(table: Table) -> list:
    """Take the blank lines and comments after the last key of `table` out of it. From the end only: the positions of
    its keys stay as tomlkit indexed them."""
    body = table.value.body
    start = len(body)
    while start and body[start - 1][0] is None and isinstance(body[start - 1][1], (Whitespace, Comment)):
        start -= 1
    trailing = body[start:]
    del body[start:]
    return trailing
