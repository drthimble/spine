# spine/enrich/store.py
"""The stored enrichments: one row per chat in the `enrichments` table of the SSOT file. It is
derived state, rebuilt by re-enriching, and not part of `spine export`."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from spine.enrich.schema import ENRICH_VERSION
from spine.log import connect, no_such_table

_DDL = """
CREATE TABLE IF NOT EXISTS enrichments (
  document_id    TEXT PRIMARY KEY,
  content_fp     TEXT NOT NULL,     -- content_fingerprint the result was made from
  enrich_version INTEGER NOT NULL,  -- the code version (ENRICH_VERSION) of the result
  chat_date      TEXT NOT NULL,     -- ts of the last turn of the enriched branch
  model          TEXT NOT NULL,
  enriched_at    TEXT NOT NULL,
  parts          INTEGER NOT NULL,  -- 1, or the number of parts of a split chat
  input_tokens   INTEGER,           -- summed over every call; NULL if the endpoint reports none
  output_tokens  INTEGER,
  seconds        REAL NOT NULL,     -- wall time of the calls for this chat
  result         TEXT NOT NULL      -- the validated result (v2-wiki-team-app-design §5.2) as JSON
);
"""

_COLUMNS = ("document_id", "content_fp", "enrich_version", "chat_date", "model", "enriched_at",
            "parts", "input_tokens", "output_tokens", "seconds", "result")


@dataclass(frozen=True)
class Enrichment:
    """The enrichment of one chat: the validated result and what it was made from and cost."""
    document_id: str
    content_fp: str
    enrich_version: int
    chat_date: str
    model: str
    enriched_at: str
    parts: int
    input_tokens: int | None
    output_tokens: int | None
    seconds: float
    result: dict

    @property
    def areas(self) -> tuple[str, ...]:
        return tuple(self.result["areas"])

    @property
    def title(self) -> str:
        return self.result["title"]


def is_current(e: Enrichment | None, content_fp: str) -> bool:
    """True when `e` exists and was made from this content (`content_fp`) with the current code
    version (ENRICH_VERSION: what the code decides). A different model does not make it stale,
    nor does a changed prompt file (configuration: that needs `spine enrich --all`)."""
    return e is not None and e.content_fp == content_fp and e.enrich_version == ENRICH_VERSION


def enriched_before(e: Enrichment | None, before: datetime) -> bool:
    """True when the chat has no enrichment `e` or it was made before `before` (a time with a
    time zone), compared as times, so `Z` and `+00:00` are the same instant. An `enriched_at`
    without a time zone, or one that cannot be read, counts as before: the chat is redone
    rather than left out."""
    if e is None:
        return True
    try:
        made = datetime.fromisoformat(e.enriched_at)
    except ValueError:
        return True
    return made.tzinfo is None or made < before


class EnrichStore:
    """The enrichments, keyed by document_id, in a separate, MUTABLE table of the SSOT file (the
    CursorStore pattern; the events table stays append-only). A new enrichment replaces the
    old one."""

    def __init__(self, db_path: str | Path, *, readonly: bool = False):
        """The enrichments in the SSOT file `db_path`, their table created when missing.
        `readonly` is for readers (spine.approval_view): the file is opened read-only
        (spine.log.connect: nothing is created or altered, every write fails, a missing file is
        an sqlite3.OperationalError), and while it has no enrichments table (a file never
        enriched) it reads as a store without enrichments."""
        self._con = connect(db_path, _DDL, readonly=readonly)
        self._readonly = readonly

    def _rows(self, sql: str, params: tuple = ()) -> list:
        """The rows of a read; none from a read-only store whose file has no enrichments
        table."""
        try:
            return self._con.execute(sql, params).fetchall()
        except sqlite3.OperationalError as exc:
            if not (self._readonly and no_such_table(exc, "enrichments")):
                raise
            return []

    def get(self, document_id: str) -> Enrichment | None:
        rows = self._rows(f"SELECT {', '.join(_COLUMNS)} FROM enrichments WHERE document_id = ?",
                          (document_id,))
        return _row_to_enrichment(rows[0]) if rows else None

    def put(self, e: Enrichment) -> None:
        self._con.execute(
            f"INSERT OR REPLACE INTO enrichments ({', '.join(_COLUMNS)}) "
            f"VALUES ({', '.join('?' * len(_COLUMNS))})",
            (e.document_id, e.content_fp, e.enrich_version, e.chat_date, e.model, e.enriched_at,
             e.parts, e.input_tokens, e.output_tokens, e.seconds,
             json.dumps(e.result, ensure_ascii=False)))
        self._con.commit()

    def areas(self, document_id: str) -> tuple[str, ...]:
        """The areas of the chat's stored enrichment, current or not; () without one."""
        e = self.get(document_id)
        return () if e is None else e.areas

    def forget(self, document_id: str) -> int:
        """Drop the chat's enrichment (it was deleted); returns the number of rows removed."""
        cur = self._con.execute("DELETE FROM enrichments WHERE document_id = ?", (document_id,))
        self._con.commit()
        return cur.rowcount

    def close(self) -> None:
        self._con.close()


def _row_to_enrichment(row) -> Enrichment:
    d = dict(zip(_COLUMNS, row))
    d["result"] = json.loads(d["result"])
    return Enrichment(**d)
