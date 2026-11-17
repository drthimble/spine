# spine/backup.py
"""The backup of the whole SSOT file (every table: events, delete list, approvals,
enrichments, sink cursors, run log), unlike `spine export`, which dumps only the events and the
delete list."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from spine.export import replace_atomically
from spine.log import connect, no_such_table


@dataclass(frozen=True)
class SsotCounts:
    chats: int
    events: int
    approvals: int
    newest_ts: str | None        # the newest turn's ts; None without events


def ssot_counts(db: str | Path) -> SsotCounts:
    """What the SSOT file `db` holds, read-only (spine.log.connect: nothing is created or
    altered, a missing file is an sqlite3.OperationalError). A missing table counts 0."""
    with closing(connect(db, "", readonly=True)) as con:
        return _counts(con)


def backup_database(db: str | Path, out: str | Path) -> SsotCounts:
    """Copy the whole SSOT file `db` to `out` with SQLite's backup API, a consistent copy even
    while another process reads or writes `db`; returns what the copy holds.

    The copy is made in the temp file of replace_atomically (so a failed backup leaves an
    earlier one as it was, and `out` gets that file's mode) and switched to the rollback journal,
    so it is one self-contained file without a -wal beside it. A failure to write raises OSError
    `cannot write <out>: …`; an SQLite error raises its sqlite3.Error, which may come from
    `db` or from the copy (the backup API does not tell them apart). (That `db` exists and
    `out` is not `db` is the CLI's check.)"""
    counts = None

    def fill(temp: Path) -> None:
        nonlocal counts
        with closing(connect(db, "", readonly=True)) as src, \
                closing(sqlite3.connect(temp)) as dst:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")
            counts = _counts(dst)

    replace_atomically(out, fill)
    return counts


def _counts(con: sqlite3.Connection) -> SsotCounts:
    chats, events, newest_ts = _query(
        con, "events", "SELECT COUNT(DISTINCT document_id), COUNT(*), MAX(ts) FROM events",
        (0, 0, None))
    (approvals,) = _query(con, "approvals", "SELECT COUNT(*) FROM approvals", (0,))
    return SsotCounts(chats=chats, events=events, approvals=approvals, newest_ts=newest_ts)


def _query(con: sqlite3.Connection, table: str, sql: str, missing: tuple) -> tuple:
    """The one row of `sql` on `table`; `missing` when the database has no such table."""
    try:
        return con.execute(sql).fetchone()
    except sqlite3.OperationalError as exc:
        if not no_such_table(exc, table):
            raise
        return missing
