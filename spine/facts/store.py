from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from spine.log import connect


@dataclass(frozen=True)
class Fact:
    document_id: str
    chat_date: str
    topic: str
    kind: str
    key: str
    value: str
    scope: str
    status: str
    origin: str


@dataclass(frozen=True)
class Entry:
    id: int
    fact: Fact
    proposal: int | None


@dataclass(frozen=True)
class Proposal:
    id: int
    sink: str
    page: str
    kind: str          # "change"; an older database may hold an "add": its place counts as changed
    old: str
    new: str
    reason: str
    created_at: str
    entries: tuple[Entry, ...]


def norm(s: str) -> str:
    """Casefolded, whitespace collapsed to single spaces, trimmed: how keys and scopes are
    compared."""
    return " ".join(s.casefold().split())


_ENTRY_COLS = ("id, document_id, chat_date, topic, kind, key, value, scope, status, origin, "
               "proposal")


def _entry(row) -> Entry:
    return Entry(row[0], Fact(*row[1:10]), row[10])


# Why an entry is settled (fact_inbox.settled): its proposal was confirmed or rejected, the
# facts wiki says so already, or no page fits it.
SETTLED = ("confirmed", "rejected", "same", "unrouted")


class FactStore:
    """The facts inbox and the open proposals of a facts sink, in the SSOT file (mutable tables,
    like ApprovalStore; the events table stays append-only). One inbox entry per
    (sink, norm(topic + " " + key), norm(scope)); a newer chat overwrites it. An open entry
    belongs to at most one proposal, an edit of a facts wiki page a human confirms or rejects
    later. An entry that is done with (decided, `same`, unrouted: SETTLED) stays as a tombstone,
    settled, until it ages out (expire): the same fact delivered again neither comes back nor
    costs an LLM call; only another value re-opens it. No method but put sees a settled entry:
    they are not unassigned, not counted, never on a proposal. Every method that writes is one
    transaction."""

    def __init__(self, db_path: str | Path, *, readonly: bool = False):
        """The inbox in the SSOT file `db_path`. `readonly` is for readers (see
        spine.log.connect: nothing is created, every write fails)."""
        self._con = connect(db_path, readonly=readonly)

    # --- inbox -----------------------------------------------------------------------------

    def put(self, sink: str, fact: Fact) -> bool:
        """Store `fact` under its normalized topic + key and scope. A new one is added (True). A
        fact whose chat_date is older than the stored one's (ISO dates, compared as strings)
        changes nothing (False). One not older with the same value, exactly (the same chat
        delivered again, or a later chat that repeats it), only takes its document_id and
        chat_date, so the entry ages from the newest chat; its proposal stays, and a settled
        entry stays settled (False). One not older with another value replaces the entry (on a
        tie of dates the later-processed chat wins): it keeps its id, is open again (no longer
        settled), its proposal is deleted and that proposal's other entries become unassigned
        (True). True means the entry needs routing again."""
        norm_key, norm_scope = norm(f"{fact.topic} {fact.key}"), norm(fact.scope)
        with self._con:
            row = self._con.execute(
                "SELECT id, chat_date, proposal, value FROM fact_inbox "
                "WHERE sink = ? AND norm_key = ? AND norm_scope = ?",
                (sink, norm_key, norm_scope)).fetchone()
            values = (fact.topic, fact.kind, fact.key, fact.value, fact.scope, fact.status,
                      fact.origin, fact.document_id, fact.chat_date)
            if row is None:
                self._con.execute(
                    "INSERT INTO fact_inbox (sink, norm_key, norm_scope, topic, kind, key, "
                    "value, scope, status, origin, document_id, chat_date) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (sink, norm_key, norm_scope, *values))
                return True
            entry_id, chat_date, proposal, value = row
            if fact.chat_date < chat_date:
                return False
            if fact.value == value:
                self._con.execute(
                    "UPDATE fact_inbox SET document_id = ?, chat_date = ? WHERE id = ?",
                    (fact.document_id, fact.chat_date, entry_id))
                return False
            if proposal is not None:
                self._delete_proposals([proposal])
            self._con.execute(
                "UPDATE fact_inbox SET topic = ?, kind = ?, key = ?, value = ?, scope = ?, "
                "status = ?, origin = ?, document_id = ?, chat_date = ?, proposal = NULL, "
                "settled = NULL WHERE id = ?", (*values, entry_id))
            return True

    def unassigned(self, sink: str) -> list[Entry]:
        """The open entries without a proposal (not settled): what a run routes."""
        return self._entries("WHERE sink = ? AND proposal IS NULL AND settled IS NULL", (sink,))

    def entries_of_page(self, sink: str, page: str) -> list[Entry]:
        return self._entries(
            "WHERE sink = ? AND proposal IN (SELECT id FROM fact_proposals "
            "WHERE sink = ? AND page = ?)", (sink, sink, page))

    def settle(self, sink: str, ids: Iterable[int], why: str) -> None:
        """Mark the entries `ids` settled, `why` one of SETTLED ("same": the facts wiki says so
        already; "unrouted": no page fits): kept, never routed again, until they age out."""
        if why not in SETTLED:
            raise ValueError(f"settled must be one of {', '.join(SETTLED)}, not {why!r}")
        with self._con:
            self._con.executemany(
                "UPDATE fact_inbox SET settled = ?, proposal = NULL WHERE sink = ? AND id = ?",
                [(why, sink, i) for i in ids])

    def expire(self, sink: str, before: str) -> int:
        """Delete the entries with chat_date < `before`, settled or not, and the proposals that
        had one of them (their other entries become unassigned). The number of open entries
        deleted (settled ones go silently, as inbox_count does not count them)."""
        with self._con:
            proposals = [p for (p,) in self._con.execute(
                "SELECT DISTINCT proposal FROM fact_inbox "
                "WHERE sink = ? AND chat_date < ? AND proposal IS NOT NULL", (sink, before))]
            self._delete_proposals(proposals)
            expired = self._con.execute(
                "SELECT COUNT(*) FROM fact_inbox WHERE sink = ? AND chat_date < ? "
                "AND settled IS NULL", (sink, before)).fetchone()[0]
            self._con.execute("DELETE FROM fact_inbox WHERE sink = ? AND chat_date < ?",
                              (sink, before))
            return expired

    def forget(self, document_id: str) -> None:
        """A deleted chat (spine delete): delete its entries in every sink, settled or not, and
        the proposals that had one of them; their other entries become unassigned."""
        with self._con:
            self._delete_proposals([p for (p,) in self._con.execute(
                "SELECT DISTINCT proposal FROM fact_inbox "
                "WHERE document_id = ? AND proposal IS NOT NULL", (document_id,))])
            self._con.execute("DELETE FROM fact_inbox WHERE document_id = ?", (document_id,))

    def inbox_count(self, sink: str) -> int:
        """The open entries (not settled), with a proposal or without."""
        return self._con.execute(
            "SELECT COUNT(*) FROM fact_inbox WHERE sink = ? AND settled IS NULL",
            (sink,)).fetchone()[0]

    # --- proposals -------------------------------------------------------------------------

    def add_proposal(self, sink: str, page: str, kind: str, old: str, new: str, reason: str,
                     entry_ids: Iterable[int], *, when: str) -> int:
        with self._con:
            proposal = self._con.execute(
                "INSERT INTO fact_proposals (sink, page, kind, old, new, reason, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)", (sink, page, kind, old, new, reason, when)
            ).lastrowid
            self._con.executemany(
                "UPDATE fact_inbox SET proposal = ? WHERE sink = ? AND id = ?",
                [(proposal, sink, i) for i in entry_ids])
            return proposal

    def drop_page_proposals(self, sink: str, page: str) -> None:
        """Delete the proposals of `page`; their entries become unassigned."""
        with self._con:
            self._delete_proposals([p for (p,) in self._con.execute(
                "SELECT id FROM fact_proposals WHERE sink = ? AND page = ?", (sink, page))])

    def open(self, sink: str) -> list[Proposal]:
        """The open proposals by page, then by the newest chat_date of their entries, descending."""
        rows = self._con.execute(
            "SELECT p.id, p.sink, p.page, p.kind, p.old, p.new, p.reason, p.created_at "
            "FROM fact_proposals p WHERE p.sink = ? "
            "ORDER BY p.page, (SELECT MAX(chat_date) FROM fact_inbox WHERE proposal = p.id) DESC, "
            "p.id", (sink,)).fetchall()
        return [self._proposal(row) for row in rows]

    def get(self, sink: str, proposal_id: int) -> Proposal | None:
        row = self._con.execute(
            "SELECT id, sink, page, kind, old, new, reason, created_at FROM fact_proposals "
            "WHERE sink = ? AND id = ?", (sink, proposal_id)).fetchone()
        return self._proposal(row) if row else None

    def release(self, sink: str, proposal_id: int) -> None:
        """Delete the proposal; its entries stay in the inbox, unassigned."""
        with self._con:
            self._delete_proposals([proposal_id], sink)

    def resolve(self, sink: str, proposal_id: int, outcome: str) -> None:
        """Delete the proposal, decided: `outcome` "confirmed" (applied) or "rejected". Its
        entries stay settled with that outcome (settle) until they age out."""
        if outcome not in ("confirmed", "rejected"):
            raise ValueError(f"outcome must be confirmed or rejected, not {outcome!r}")
        with self._con:
            self._con.execute(
                "UPDATE fact_inbox SET settled = ?, proposal = NULL WHERE sink = ? AND proposal = ? "
                "AND proposal IN (SELECT id FROM fact_proposals WHERE sink = ?)",
                (outcome, sink, proposal_id, sink))
            self._delete_proposals([proposal_id], sink)

    def reject_facts(self, sink: str, proposal_id: int, entry_ids: Iterable[int]) -> None:
        """No for some facts of a proposal: the entries `entry_ids` settled as "rejected" (as
        resolve settles them), the proposal deleted, its other entries unassigned (as release
        leaves them): the next run matches them anew, without the rejected ones."""
        with self._con:
            self._con.executemany(
                "UPDATE fact_inbox SET settled = 'rejected', proposal = NULL "
                "WHERE sink = ? AND proposal = ? AND id = ? "
                "AND proposal IN (SELECT id FROM fact_proposals WHERE sink = ?)",
                [(sink, proposal_id, entry_id, sink) for entry_id in entry_ids])
            self._delete_proposals([proposal_id], sink)

    def count(self, sink: str) -> int:
        return self._con.execute("SELECT COUNT(*) FROM fact_proposals WHERE sink = ?",
                                 (sink,)).fetchone()[0]

    def close(self) -> None:
        self._con.close()

    # --- internals -------------------------------------------------------------------------

    def _entries(self, where: str, params: tuple) -> list[Entry]:
        return [_entry(row) for row in self._con.execute(
            f"SELECT {_ENTRY_COLS} FROM fact_inbox {where} ORDER BY id", params)]

    def _proposal(self, row) -> Proposal:
        entries = self._entries("WHERE proposal = ?", (row[0],))
        return Proposal(*row, tuple(entries))

    def _delete_proposals(self, ids: list[int], sink: str | None = None) -> None:
        """Inside a transaction: delete the proposals (of `sink`, if given: one of another sink
        is left as it is) and unassign their entries."""
        for proposal_id in ids:
            if sink is not None and self._con.execute(
                    "SELECT 1 FROM fact_proposals WHERE id = ? AND sink = ?",
                    (proposal_id, sink)).fetchone() is None:
                continue
            self._con.execute("UPDATE fact_inbox SET proposal = NULL WHERE proposal = ?",
                              (proposal_id,))
            self._con.execute("DELETE FROM fact_proposals WHERE id = ?", (proposal_id,))
