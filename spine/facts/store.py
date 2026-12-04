from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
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
    tags: tuple[str, ...] = ()       # the tags of its chat
    user: str = ""                   # evidence: who said it (the name of their facts file)
    title: str = ""                  # evidence: the title of its chat
    chat_path: str | None = None     # evidence: its chat's file in the wiki, None when none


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
               "tags, user, title, chat_path, proposal")


def _entry(row) -> Entry:
    return Entry(row[0], Fact(*row[1:10], tuple(json.loads(row[10])), *row[11:14]), row[14])


def fact_key(fact: Fact) -> tuple[str, str]:
    """The basket's key of `fact`: its normalized topic + key, and scope."""
    return norm(f"{fact.topic} {fact.key}"), norm(fact.scope)


# The columns a fact fills (_values), in order.
_FACT_COLS = ("topic, kind, key, value, scope, status, origin, document_id, chat_date, user, "
              "title, chat_path, tags")


def _values(fact: Fact) -> tuple:
    return (fact.topic, fact.kind, fact.key, fact.value, fact.scope, fact.status, fact.origin,
            fact.document_id, fact.chat_date, fact.user, fact.title, fact.chat_path,
            json.dumps(list(fact.tags), ensure_ascii=False))


# Why an entry is settled (fact_inbox.settled): its proposal was confirmed or rejected, the
# facts wiki says so already, no page fits it (a new page re-opens it: note_pages), or the LLM's
# edit for it stayed invalid ("failed": only another value re-opens it).
SETTLED = ("confirmed", "rejected", "same", "unrouted", "failed")


class FactStore:
    """The facts inbox (the basket) and the open proposals of a wiki sink, in the SSOT file
    (mutable tables, like ApprovalStore; the events table stays append-only). One inbox entry
    per (sink, norm(topic + " " + key), norm(scope)), with its evidence (chat, date, user,
    title, chat file) and its chat's tags; take sets it from the users' facts files. An open entry
    belongs to at most one proposal, an edit of a facts wiki page a human confirms or rejects
    later. An entry that is done with (decided, `same`, unrouted: SETTLED) stays as a tombstone,
    settled, until it ages out (expire): the same fact delivered again neither comes back nor
    costs an LLM call; only another value re-opens it. No method but put and take sees a
    settled entry:
    they are not unassigned, not counted, never on a proposal. Every method that writes is one
    transaction."""

    def __init__(self, db_path: str | Path, *, readonly: bool = False):
        """The inbox in the SSOT file `db_path`. `readonly` is for readers (see
        spine.log.connect: nothing is created, every write fails)."""
        self._con = connect(db_path, readonly=readonly)

    # --- inbox -----------------------------------------------------------------------------

    def put(self, sink: str, fact: Fact) -> bool:
        """Store `fact` under its normalized topic + key and scope. A new one is added (True). A
        fact whose chat_date is older than the stored one's (ISO dates, compared as strings, by
        the day only) changes nothing (False). One not older with the same value, exactly (the same chat
        delivered again, or a later chat that repeats it), only takes its document_id and
        chat_date, so an open entry ages from the newest chat; its proposal stays, and a settled
        entry stays settled (False) and still ages from its decision (`settled_from`, expire). One not older with another value replaces the entry (on a
        tie of dates the later-processed chat wins): it keeps its id, is open again (no longer
        settled), its proposal is deleted and that proposal's other entries become unassigned
        (True). True means the entry needs routing again."""
        with self._con:
            row = self._con.execute(
                "SELECT id, chat_date, proposal, value FROM fact_inbox "
                "WHERE sink = ? AND norm_key = ? AND norm_scope = ?",
                (sink, *fact_key(fact))).fetchone()
            if row is None:
                self._insert(sink, fact)
                return True
            entry_id, chat_date, proposal, value = row
            if fact.chat_date[:10] < chat_date[:10]:         # by the day, as newest compares
                return False
            if fact.value == value:
                self._con.execute(
                    "UPDATE fact_inbox SET document_id = ?, chat_date = ? WHERE id = ?",
                    (fact.document_id, fact.chat_date, entry_id))
                return False
            self._overwrite(entry_id, proposal, fact)
            return True

    def take(self, sink: str, facts: Sequence[Fact]) -> tuple[int, int]:
        """Set the basket of `sink` from `facts`, the newest fact per key and scope of all the
        users' facts files (at most one per norm(topic + " " + key) and norm(scope), else
        ValueError): the files are the truth, whatever the dates. A fact without an entry is
        added, open. One with the same value, exactly, only takes the evidence (chat, date,
        user, title, chat file, tags, kind, status, origin): its proposal stays, and a settled
        entry stays settled, aging from its decision; only an `unrouted` one whose tags changed
        (as a set) is open again, as a page may match them now (not counted as new). One with
        another value overwrites the
        entry as put does: open again, its proposal deleted, that proposal's other entries
        unassigned. Then every open entry of `sink` whose key is in none of `facts` is deleted,
        with its proposal (whose other entries become unassigned); settled entries (tombstones)
        stay until they age out (expire). Returns (new: added or overwritten, gone: open entries
        deleted). One transaction."""
        by_key: dict[tuple[str, str], Fact] = {}
        for fact in facts:
            if fact_key(fact) in by_key:
                raise ValueError(f"fact {fact.topic} {fact.key!r} ({fact.scope}) given twice")
            by_key[fact_key(fact)] = fact
        new = 0
        with self._con:
            rows = {(norm_key, norm_scope): (entry_id, proposal, value, settled, tags)
                    for entry_id, norm_key, norm_scope, proposal, value, settled, tags
                    in self._con.execute(
                        "SELECT id, norm_key, norm_scope, proposal, value, settled, tags "
                        "FROM fact_inbox WHERE sink = ?", (sink,))}
            for key, fact in by_key.items():
                if key not in rows:
                    self._insert(sink, fact)
                    new += 1
                    continue
                entry_id, proposal, value, settled, tags = rows[key]
                if fact.value == value:
                    reopen = settled == "unrouted" and set(json.loads(tags)) != set(fact.tags)
                    self._con.execute(
                        "UPDATE fact_inbox SET document_id = ?, chat_date = ?, user = ?, "
                        "title = ?, chat_path = ?, tags = ?, kind = ?, status = ?, origin = ? "
                        + (", settled = NULL, settled_from = NULL " if reopen else "")
                        + "WHERE id = ?",
                        (fact.document_id, fact.chat_date, fact.user, fact.title,
                         fact.chat_path, _values(fact)[-1], fact.kind, fact.status,
                         fact.origin, entry_id))
                else:
                    self._overwrite(entry_id, proposal, fact)
                    new += 1
            gone = [(entry_id, proposal)
                    for key, (entry_id, proposal, _, settled, _) in rows.items()
                    if key not in by_key and settled is None]
            self._delete_proposals([p for _, p in gone if p is not None])
            self._con.executemany("DELETE FROM fact_inbox WHERE id = ?",
                                  [(entry_id,) for entry_id, _ in gone])
            return new, len(gone)

    def unassigned(self, sink: str) -> list[Entry]:
        """The open entries without a proposal (not settled): what a run routes."""
        return self._entries("WHERE sink = ? AND proposal IS NULL AND settled IS NULL", (sink,))

    def entries_of_page(self, sink: str, page: str) -> list[Entry]:
        return self._entries(
            "WHERE sink = ? AND proposal IN (SELECT id FROM fact_proposals "
            "WHERE sink = ? AND page = ?)", (sink, sink, page))

    def settle(self, sink: str, ids: Iterable[int], why: str) -> None:
        """Mark the entries `ids` settled, `why` one of SETTLED ("same": the facts wiki says so
        already; "unrouted": no page fits; "failed": the LLM's edit for it stayed invalid):
        kept, never routed again, until they age out (an unrouted one until a new page comes,
        note_pages)."""
        if why not in SETTLED:
            raise ValueError(f"settled must be one of {', '.join(SETTLED)}, not {why!r}")
        with self._con:
            self._con.executemany(
                "UPDATE fact_inbox SET settled = ?, settled_from = chat_date, proposal = NULL "
                "WHERE sink = ? AND id = ?", [(why, sink, i) for i in ids])

    def expire(self, sink: str, before: str) -> int:
        """Delete the entries older than `before` and the proposals that had one of them (their
        other entries become unassigned): an open entry by its chat_date (the newest chat that
        named it), a settled one by `settled_from` (the chat_date when it was settled: it ages
        from its decision, however often chats repeat it). The number of open entries deleted
        (settled ones go silently, as inbox_count does not count them)."""
        age = "COALESCE(settled_from, chat_date)"
        with self._con:
            proposals = [p for (p,) in self._con.execute(
                "SELECT DISTINCT proposal FROM fact_inbox "
                "WHERE sink = ? AND chat_date < ? AND proposal IS NOT NULL", (sink, before))]
            self._delete_proposals(proposals)
            expired = self._con.execute(
                "SELECT COUNT(*) FROM fact_inbox WHERE sink = ? AND chat_date < ? "
                "AND settled IS NULL", (sink, before)).fetchone()[0]
            self._con.execute(f"DELETE FROM fact_inbox WHERE sink = ? AND {age} < ?",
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

    def note_pages(self, sink: str, pages: Mapping[str, Sequence[str]]) -> int:
        """Keep `pages` (path -> tags) as the pages of the wiki of `sink` at this run; when one
        of them was not there at the last run, or its tags changed (as a set), re-open every
        unrouted entry of `sink` (it may fit that page now). Returns how many were re-opened:
        none for a page gone or the same pages with the same tags. On the first run of a sink
        nothing is unrouted yet (entries are settled `unrouted` only after it), so a wiki whose
        first page comes later re-opens them then."""
        tags = {path: json.dumps(sorted(set(page_tags)), ensure_ascii=False)
                for path, page_tags in pages.items()}
        reopened = 0
        with self._con:
            known = dict(self._con.execute(
                "SELECT page, tags FROM fact_pages WHERE sink = ?", (sink,)).fetchall())
            if any(known.get(path) != page_tags for path, page_tags in tags.items()):
                reopened = self._con.execute(
                    "UPDATE fact_inbox SET settled = NULL, settled_from = NULL "
                    "WHERE sink = ? AND settled = 'unrouted'", (sink,)).rowcount
            if tags != known:
                self._con.execute("DELETE FROM fact_pages WHERE sink = ?", (sink,))
                self._con.executemany(
                    "INSERT INTO fact_pages (sink, page, tags) VALUES (?, ?, ?)",
                    [(sink, path, page_tags) for path, page_tags in sorted(tags.items())])
            return reopened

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
                "UPDATE fact_inbox SET settled = ?, settled_from = chat_date, proposal = NULL "
                "WHERE sink = ? AND proposal = ? "
                "AND proposal IN (SELECT id FROM fact_proposals WHERE sink = ?)",
                (outcome, sink, proposal_id, sink))
            self._delete_proposals([proposal_id], sink)

    def reject_facts(self, sink: str, proposal_id: int, entry_ids: Iterable[int]) -> None:
        """No for some facts of a proposal: the entries `entry_ids` settled as "rejected" (as
        resolve settles them), the proposal deleted, its other entries unassigned (as release
        leaves them): the next run matches them anew, without the rejected ones."""
        with self._con:
            self._con.executemany(
                "UPDATE fact_inbox SET settled = 'rejected', settled_from = chat_date, "
                "proposal = NULL WHERE sink = ? AND proposal = ? AND id = ? "
                "AND proposal IN (SELECT id FROM fact_proposals WHERE sink = ?)",
                [(sink, proposal_id, entry_id, sink) for entry_id in entry_ids])
            self._delete_proposals([proposal_id], sink)

    def count(self, sink: str) -> int:
        return self._con.execute("SELECT COUNT(*) FROM fact_proposals WHERE sink = ?",
                                 (sink,)).fetchone()[0]

    def close(self) -> None:
        self._con.close()

    # --- internals -------------------------------------------------------------------------

    def _insert(self, sink: str, fact: Fact) -> None:
        """Inside a transaction: a new open entry for `fact`."""
        self._con.execute(
            f"INSERT INTO fact_inbox (sink, norm_key, norm_scope, {_FACT_COLS}) "
            f"VALUES (?, ?, ?, {', '.join('?' * len(_values(fact)))})",
            (sink, *fact_key(fact), *_values(fact)))

    def _overwrite(self, entry_id: int, proposal: int | None, fact: Fact) -> None:
        """Inside a transaction: `fact` replaces the entry `entry_id` (another value): it keeps
        its id, is open again, its proposal is deleted (that proposal's other entries become
        unassigned)."""
        if proposal is not None:
            self._delete_proposals([proposal])
        assignments = ", ".join(f"{col} = ?" for col in _FACT_COLS.split(", "))
        self._con.execute(
            f"UPDATE fact_inbox SET {assignments}, proposal = NULL, settled = NULL, "
            "settled_from = NULL WHERE id = ?", (*_values(fact), entry_id))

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
