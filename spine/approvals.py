from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from spine.log import EventLog, connect, content_fingerprint, no_such_table

_DDL = """
CREATE TABLE IF NOT EXISTS approvals (
  sink        TEXT NOT NULL,      -- [[sink]] name
  document_id TEXT NOT NULL,
  decision    TEXT NOT NULL CHECK(decision IN ('approved', 'rejected')),
  content_fp  TEXT NOT NULL,      -- content_fingerprint of the chat when decided
  decided_at  TEXT NOT NULL,
  PRIMARY KEY (sink, document_id)
);
"""

_DECISIONS = ("approved", "rejected")


@dataclass(frozen=True)
class Approval:
    sink: str
    document_id: str
    decision: str
    content_fp: str
    decided_at: str


class ApprovalStore:
    """The decisions on which chats may reach a sink with approval = "manual": one row per
    (sink, document_id), in a separate, MUTABLE table of the SSOT file (the CursorStore pattern;
    the events table stays append-only). Like the cursor, it is sink-side state and not part of
    the export. A new decision replaces the old one."""

    def __init__(self, db_path: str | Path, *, readonly: bool = False):
        """The decisions in the SSOT file `db_path`, their table created when missing.
        `readonly` is for readers (spine.approval_view): the file is opened read-only
        (spine.log.connect: nothing is created or altered, every write fails, a missing file is
        an sqlite3.OperationalError), and while it has no approvals table (a file from before
        approvals, or one nobody decided on yet) it reads as a store without decisions."""
        self._con = connect(db_path, _DDL, readonly=readonly)
        self._readonly = readonly

    def get(self, sink: str, document_id: str) -> Approval | None:
        try:
            row = self._con.execute(
                "SELECT sink, document_id, decision, content_fp, decided_at FROM approvals "
                "WHERE sink = ? AND document_id = ?", (sink, document_id)).fetchone()
        except sqlite3.OperationalError as exc:
            if not (self._readonly and no_such_table(exc, "approvals")):
                raise
            row = None
        return Approval(*row) if row else None

    def set(self, approval: Approval) -> None:
        if approval.decision not in _DECISIONS:
            raise ValueError(f"decision must be 'approved' or 'rejected', "
                             f"not {approval.decision!r}")
        self._con.execute(
            "INSERT INTO approvals (sink, document_id, decision, content_fp, decided_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(sink, document_id) DO UPDATE SET "
            "decision = excluded.decision, content_fp = excluded.content_fp, "
            "decided_at = excluded.decided_at",
            (approval.sink, approval.document_id, approval.decision, approval.content_fp,
             approval.decided_at))
        self._con.commit()

    def forget(self, document_id: str) -> int:
        """Drop the decisions of every sink on this chat (it was deleted); returns the number
        of rows removed."""
        cur = self._con.execute("DELETE FROM approvals WHERE document_id = ?", (document_id,))
        self._con.commit()
        return cur.rowcount

    def close(self) -> None:
        self._con.close()


class ApprovalGate:
    """The approval state of chats for ONE sink. A decision holds for the content it was made on
    (its content_fingerprint): once the chat changes (a new turn, a fork) its status reads
    "changed" and it has to be decided again. So a rejected chat does not come back, but is
    asked about again as soon as it changes."""

    def __init__(self, log: EventLog, store: ApprovalStore, sink: str):
        self._log = log
        self._store = store
        self._sink = sink

    def _fingerprint(self, document_id: str) -> str:
        return content_fingerprint(self._log.event_ids_for_document(document_id))

    def status(self, document_id: str) -> str:
        """"new" without a decision, "changed" when the chat's content differs from the one
        decided on, else the decision ("approved" or "rejected")."""
        approval = self._store.get(self._sink, document_id)
        if approval is None:
            return "new"
        if approval.content_fp != self._fingerprint(document_id):
            return "changed"
        return approval.decision

    def approved(self, document_id: str) -> bool:
        return self.status(document_id) == "approved"

    def decide(self, document_id: str, decision: str, decided_at: str) -> Approval | None:
        """Store `decision` for the chat's current content; returns the previous decision, or
        None if there was none. An unknown decision raises ValueError and stores nothing."""
        previous = self._store.get(self._sink, document_id)
        self._store.set(Approval(self._sink, document_id, decision,
                                 self._fingerprint(document_id), decided_at))
        return previous
