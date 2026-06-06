# src/spine/sink/cursor.py
from __future__ import annotations

import sqlite3
from pathlib import Path

_DDL = """
CREATE TABLE IF NOT EXISTS sink_cursors (
  sink   TEXT PRIMARY KEY,
  offset INTEGER NOT NULL
);
"""


class CursorStore:
    """Per-sink offset cursor. A separate, MUTABLE table (the events table is
    append-only); never store derived sink state in events."""

    def __init__(self, db_path: str | Path):
        self._con = sqlite3.connect(str(db_path))
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.executescript(_DDL)
        self._con.commit()

    def get(self, sink: str) -> int:
        row = self._con.execute("SELECT offset FROM sink_cursors WHERE sink = ?", (sink,)).fetchone()
        return row[0] if row else 0

    def set(self, sink: str, offset: int) -> None:
        self._con.execute(
            "INSERT INTO sink_cursors (sink, offset) VALUES (?, ?) "
            "ON CONFLICT(sink) DO UPDATE SET offset = excluded.offset",
            (sink, offset))
        self._con.commit()

    def close(self) -> None:
        self._con.close()
