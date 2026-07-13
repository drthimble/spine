# spine/tagger/store.py
from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

_DDL = """
CREATE TABLE IF NOT EXISTS document_tag_state (
  document_id  TEXT PRIMARY KEY,
  content_fp   TEXT NOT NULL,
  taxonomy_fp  TEXT NOT NULL,
  tagged_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS document_tags (
  document_id  TEXT NOT NULL,
  tag          TEXT NOT NULL,
  confidence   REAL NOT NULL,
  PRIMARY KEY (document_id, tag)
);
"""


def content_fingerprint(event_ids: list[str]) -> str:
    """Replay-stable fingerprint of a conversation's content: a hash of its ordered event-ids.
    Event-ids are themselves content-hashes, so any edit/new turn changes this; it survives
    export/import round-trips and DB rebuilds (unlike offsets or timestamps)."""
    return hashlib.sha256("\n".join(event_ids).encode("utf-8")).hexdigest()


class TagStore:
    """Derived, MUTABLE tag projection in two sidecar tables (never in the append-only events
    table) — the CursorStore pattern. `document_tag_state` records that a conversation WAS tagged
    (at a given content/taxonomy fingerprint), separately from `document_tags` so a legitimately
    empty result is distinct from never-tagged. Keyed by base document_id."""

    def __init__(self, db_path: str | Path):
        self._con = sqlite3.connect(str(db_path))
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.executescript(_DDL)
        self._con.commit()

    def get_state(self, document_id: str) -> tuple[str, str] | None:
        row = self._con.execute(
            "SELECT content_fp, taxonomy_fp FROM document_tag_state WHERE document_id = ?",
            (document_id,)).fetchone()
        return (row[0], row[1]) if row else None

    def is_settled(self, document_id: str, content_fp: str, taxonomy_fp: str) -> bool:
        """True iff a state row exists whose content_fp AND taxonomy_fp both still match — i.e.
        the tagger would NOT re-tag this document (the inverse of TagRunner's staleness check).
        The sink uses this to gate routing: never push tags that aren't settled. A legitimately
        empty tagging (state row, zero tag rows) is settled."""
        return self.get_state(document_id) == (content_fp, taxonomy_fp)

    def set_tags(self, document_id: str, pairs: list[tuple[str, float]],
                 content_fp: str, taxonomy_fp: str, tagged_at: str) -> None:
        # Collapse duplicate tags (highest confidence wins) so the store protects its own
        # (document_id, tag) primary key regardless of what a Classifier returns -- an
        # IntegrityError here would abort the whole tagging run (set_tags runs outside the
        # runner's per-document try/except). Zero-confidence tags are noise (enum-constrained
        # models enumerate every tag at 0 to mean "none") and are not stored; the state row is
        # still written, so an all-zero result is a settled, empty tagging.
        best: dict[str, float] = {}
        for tag, conf in pairs:
            if conf <= 0.0:
                continue
            if tag not in best or conf > best[tag]:
                best[tag] = conf
        with self._con:                       # one transaction
            self._con.execute("DELETE FROM document_tags WHERE document_id = ?", (document_id,))
            self._con.execute(
                "INSERT INTO document_tag_state (document_id, content_fp, taxonomy_fp, tagged_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(document_id) DO UPDATE SET "
                "content_fp = excluded.content_fp, taxonomy_fp = excluded.taxonomy_fp, "
                "tagged_at = excluded.tagged_at",
                (document_id, content_fp, taxonomy_fp, tagged_at))
            self._con.executemany(
                "INSERT INTO document_tags (document_id, tag, confidence) VALUES (?, ?, ?)",
                [(document_id, tag, conf) for tag, conf in best.items()])

    def get_tags(self, document_id: str, min_confidence: float = 0.0,
                 max_tags: int | None = None) -> tuple[str, ...]:
        sql = ("SELECT tag FROM document_tags WHERE document_id = ? AND confidence >= ? "
               "ORDER BY confidence DESC, tag")
        params: list = [document_id, min_confidence]
        if max_tags is not None:
            sql += " LIMIT ?"
            params.append(max_tags)
        return tuple(r[0] for r in self._con.execute(sql, params))

    def prune_orphans(self, live_document_ids: set[str]) -> int:
        """Delete tag rows for documents no longer in the log — there is no FK/cascade, so
        deleted conversations leave orphan tag rows behind. Pass the current log.document_ids()
        set; returns the number of documents pruned."""
        known = {r[0] for r in self._con.execute(
            "SELECT document_id FROM document_tag_state "
            "UNION SELECT document_id FROM document_tags")}
        orphans = known - live_document_ids
        with self._con:
            for document_id in orphans:
                self._con.execute("DELETE FROM document_tags WHERE document_id = ?",
                                  (document_id,))
                self._con.execute("DELETE FROM document_tag_state WHERE document_id = ?",
                                  (document_id,))
        return len(orphans)

    def close(self) -> None:
        self._con.close()
