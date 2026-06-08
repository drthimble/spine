# src/spine/sink/cursor.py
from __future__ import annotations

import sqlite3
from pathlib import Path

# NOTE: this schema (provider, namespace) replaced an earlier single-column (sink) layout.
# The change is intentionally UNMIGRATED: sink_cursors is derived state, so on an existing
# pre-change DB just `DROP TABLE sink_cursors` and re-sync (pre-v1, no migration shims). The
# IF NOT EXISTS below will NOT reshape an old table — a stale one yields "no such column:
# provider", which is the signal to drop it.
_DDL = """
CREATE TABLE IF NOT EXISTS sink_cursors (
  provider  TEXT NOT NULL,
  namespace TEXT NOT NULL DEFAULT '',
  offset    INTEGER NOT NULL,
  PRIMARY KEY (provider, namespace)
);
"""


class CursorStore:
    """Per-(provider, namespace) offset cursor. A separate, MUTABLE table (the events table is
    append-only); never store derived sink state in events. `namespace` is the provider's
    sub-target (e.g. a Hindsight bank); '' for sinks without one."""

    def __init__(self, db_path: str | Path):
        self._con = sqlite3.connect(str(db_path))
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.executescript(_DDL)
        self._con.commit()

    def get(self, provider: str, namespace: str = "") -> int:
        row = self._con.execute(
            "SELECT offset FROM sink_cursors WHERE provider = ? AND namespace = ?",
            (provider, namespace)).fetchone()
        return row[0] if row else 0

    def set(self, provider: str, namespace: str, offset: int) -> None:
        self._con.execute(
            "INSERT INTO sink_cursors (provider, namespace, offset) VALUES (?, ?, ?) "
            "ON CONFLICT(provider, namespace) DO UPDATE SET offset = excluded.offset",
            (provider, namespace, offset))
        self._con.commit()

    def close(self) -> None:
        self._con.close()
