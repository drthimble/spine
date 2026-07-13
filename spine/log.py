# spine/log.py
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Iterable, Iterator

from spine.schema import Event

_DDL = """
CREATE TABLE IF NOT EXISTS events (
  offset         INTEGER PRIMARY KEY AUTOINCREMENT,
  id             TEXT    NOT NULL UNIQUE,
  source         TEXT    NOT NULL,
  document_id    TEXT    NOT NULL,
  prev_id        TEXT,
  role           TEXT,
  content        TEXT    NOT NULL,
  ts             TEXT    NOT NULL,
  ts_source      TEXT    NOT NULL CHECK(ts_source IN ('original','ingest')),
  ingested_at    TEXT    NOT NULL,
  meta           TEXT    NOT NULL DEFAULT '{}',
  schema_version INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_document ON events(document_id, offset);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
  BEGIN SELECT RAISE(ABORT, 'events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
  BEGIN SELECT RAISE(ABORT, 'events is append-only'); END;
"""

_COLUMNS = ("offset", "id", "source", "document_id", "prev_id", "role", "content",
            "ts", "ts_source", "ingested_at", "meta", "schema_version")


class EventLog:
    def __init__(self, db_path: str | Path):
        db_path = Path(db_path)
        db_path.parent.mkdir(parents=True, exist_ok=True)  # default DB lives in knowledge/
        self._con = sqlite3.connect(str(db_path))
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.executescript(_DDL)
        self._con.commit()

    def close(self) -> None:
        self._con.close()

    def append(self, events: Iterable[Event]) -> int:
        new = 0
        for ev in events:
            cur = self._con.execute(
                "INSERT OR IGNORE INTO events "
                "(id, source, document_id, prev_id, role, content, ts, ts_source, "
                " ingested_at, meta, schema_version) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (ev.id, ev.source, ev.document_id, ev.prev_id, ev.role, ev.content,
                 ev.ts, ev.ts_source, ev.ingested_at, json.dumps(ev.meta), ev.schema_version),
            )
            new += cur.rowcount  # 1 if inserted, 0 if ignored
        self._con.commit()
        return new

    def _row_to_event(self, row) -> Event:
        d = dict(zip(_COLUMNS, row))
        return Event(
            id=d["id"], source=d["source"], document_id=d["document_id"],
            prev_id=d["prev_id"], role=d["role"], content=d["content"], ts=d["ts"],
            ts_source=d["ts_source"], ingested_at=d["ingested_at"],
            meta=json.loads(d["meta"]), schema_version=d["schema_version"],
        )

    def events_for_document(self, document_id: str) -> list[Event]:
        cur = self._con.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM events WHERE document_id = ? ORDER BY offset",
            (document_id,),
        )
        return [self._row_to_event(row) for row in cur]

    def document_ids(self) -> list[str]:
        cur = self._con.execute(
            "SELECT DISTINCT document_id FROM events ORDER BY document_id")
        return [r[0] for r in cur]

    def event_ids_for_document(self, document_id: str) -> list[str]:
        cur = self._con.execute(
            "SELECT id FROM events WHERE document_id = ? ORDER BY offset", (document_id,))
        return [r[0] for r in cur]

    def read(self, from_offset: int = 0) -> Iterator[Event]:
        cur = self._con.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM events WHERE offset > ? ORDER BY offset",
            (from_offset,),
        )
        for row in cur:
            yield self._row_to_event(row)

    def stats(self) -> dict:
        count, max_off = self._con.execute(
            "SELECT COUNT(*), COALESCE(MAX(offset), 0) FROM events").fetchone()
        sources = {r[0]: r[1] for r in self._con.execute(
            "SELECT source, COUNT(*) FROM events GROUP BY source").fetchall()}
        return {"count": count, "max_offset": max_off, "sources": sources}
