# src/spine/log.py
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Iterable, Iterator

from spine.schema import Event

_DDL = """
CREATE TABLE IF NOT EXISTS events (
  offset         INTEGER PRIMARY KEY,
  id             TEXT    NOT NULL UNIQUE,
  source         TEXT    NOT NULL,
  document_id    TEXT    NOT NULL,
  seq            INTEGER NOT NULL,
  role           TEXT,
  content        TEXT    NOT NULL,
  ts             TEXT    NOT NULL,
  ts_source      TEXT    NOT NULL CHECK(ts_source IN ('original','ingest')),
  ingested_at    TEXT    NOT NULL,
  meta           TEXT    NOT NULL DEFAULT '{}',
  schema_version INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_slot ON events(source, document_id, seq, offset);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
  BEGIN SELECT RAISE(ABORT, 'events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
  BEGIN SELECT RAISE(ABORT, 'events is append-only'); END;
"""

_COLUMNS = ("offset", "id", "source", "document_id", "seq", "role", "content",
            "ts", "ts_source", "ingested_at", "meta", "schema_version")


class EventLog:
    def __init__(self, db_path: str | Path):
        self._con = sqlite3.connect(str(db_path))
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.executescript(_DDL)
        self._con.commit()

    def close(self) -> None:
        self._con.close()
