# spine/sink/cursor.py
from __future__ import annotations

import sqlite3
from pathlib import Path

_DDL = """
CREATE TABLE IF NOT EXISTS sink_cursors (
  provider  TEXT NOT NULL,
  namespace TEXT NOT NULL DEFAULT '',
  offset    INTEGER NOT NULL,
  PRIMARY KEY (provider, namespace)
);
CREATE TABLE IF NOT EXISTS sink_failures (
  provider    TEXT NOT NULL,
  namespace   TEXT NOT NULL DEFAULT '',
  document_id TEXT NOT NULL,
  PRIMARY KEY (provider, namespace, document_id)
);
"""


class CursorStore:
    """Per-(provider, namespace) offset cursor, plus a per-(provider, namespace) pending list
    (the retry list, the table `sink_failures`): chats whose upsert failed, chats that wait for
    a precondition, and chats an approval put back. Both live in a separate, MUTABLE table (the
    events table is append-only); never store derived sink state in events. The cursor advances
    on every run; a pending chat is tracked by id and looked at again on every run until it
    leaves the list, so a single bad document can't wedge the read window and re-send healthy
    ones. `namespace` is the provider's sub-target (e.g. a Hindsight bank); '' for sinks without
    one."""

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

    def pending_get(self, provider: str, namespace: str = "") -> set[str]:
        rows = self._con.execute(
            "SELECT document_id FROM sink_failures WHERE provider = ? AND namespace = ?",
            (provider, namespace)).fetchall()
        return {r[0] for r in rows}

    def pending_add(self, provider: str, namespace: str, document_id: str) -> None:
        self._con.execute(
            "INSERT OR IGNORE INTO sink_failures (provider, namespace, document_id) "
            "VALUES (?, ?, ?)", (provider, namespace, document_id))
        self._con.commit()

    def pending_remove(self, provider: str, namespace: str, document_id: str) -> None:
        self._con.execute(
            "DELETE FROM sink_failures WHERE provider = ? AND namespace = ? AND document_id = ?",
            (provider, namespace, document_id))
        self._con.commit()

    def pending_clear(self, provider: str, namespace: str = "") -> None:
        self._con.execute(
            "DELETE FROM sink_failures WHERE provider = ? AND namespace = ?",
            (provider, namespace))
        self._con.commit()

    def close(self) -> None:
        self._con.close()
