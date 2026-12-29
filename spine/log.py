# spine/log.py
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from collections.abc import Iterable, Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from spine.schema import Event
from spine.tables import DDL, TABLES

_COLUMNS = ("offset", "id", "source", "document_id", "prev_id", "role", "content",
            "ts", "ts_source", "ingested_at", "meta", "schema_version")


@dataclass(frozen=True)
class DeletedDocument:
    document_id: str
    branch_ids: tuple[str, ...]
    deleted_at: str


@dataclass(frozen=True)
class DocumentInfo:
    """One chat in the overview `spine docs` prints (to find a document_id)."""
    document_id: str
    source: str
    title: str
    n_events: int
    last_ts: str

    def matches(self, text: str) -> bool:
        """Whether the title or the document_id contains `text`, in any case (the `--match` of
        `spine docs` and `spine approvals`)."""
        needle = text.casefold()
        return needle in self.title.casefold() or needle in self.document_id.casefold()


# How long a connection waits for a lock another connection holds before SQLite gives up with
# "database is locked" (seconds; sqlite3's own default).
BUSY_TIMEOUT = 5.0


def connect(db_path: str | Path, *, readonly: bool = False) -> sqlite3.Connection:
    """A connection to the SSOT file `db_path` in WAL mode, with every table of the file created
    (spine.tables.DDL: every store keeps its tables in that one file, and every connection that
    writes creates all of them). When that fails (a file that is no database, a read-only or
    locked one, ...) the connection is closed again before the error goes on, so a store that
    cannot use its database leaves none open.
    With `readonly` the file is opened read-only (SQLite's mode=ro) and nothing is created in
    it: the connection never creates the file and never alters it (no table, no journal mode),
    takes no write lock and refuses every write; beside a WAL database SQLite may leave its -shm
    and an empty -wal file. A missing file is an sqlite3.OperationalError. A table the file does
    not have (one no connection of this version has written yet) is an empty TEMP table of the
    connection, so a read finds none of its rows. That stand-in hides a table of the same name a
    writer creates later for the whole life of the connection: keep read-only connections
    short."""
    if readonly:
        # as_uri percent-encodes what a URI cannot hold as it is (a space, "?", "#", "%").
        # Autocommit: a write tried by mistake opens no transaction that would keep the
        # connection on an old snapshot.
        con = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True,
                              timeout=BUSY_TIMEOUT, isolation_level=None)
        try:
            present = {name for (name,) in con.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            for name, create in TABLES.items():
                if name not in present:
                    con.execute(create.replace("CREATE TABLE IF NOT EXISTS", "CREATE TEMP TABLE"))
            con.execute("PRAGMA query_only = ON")   # its TEMP tables refuse a write too
        except BaseException:
            con.close()
            raise
        return con
    with suppress(OSError):     # a new file is the user's alone; its -wal and -shm take its mode
        os.close(os.open(db_path, os.O_CREAT | os.O_EXCL, 0o600))
    con = sqlite3.connect(str(db_path), timeout=BUSY_TIMEOUT)
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(DDL)
        con.commit()
    except BaseException:
        con.close()
        raise
    return con


def content_fingerprint(event_ids: list[str]) -> str:
    """Replay-stable fingerprint of a conversation's content: a hash of its ordered event-ids.
    Event-ids are themselves content-hashes, so any edit/new turn changes this; it survives
    export/import round-trips and DB rebuilds (unlike offsets or timestamps)."""
    return hashlib.sha256("\n".join(event_ids).encode("utf-8")).hexdigest()


_LEADING_REMINDER = re.compile(r"\s*<system-reminder\b[^>]*>.*?</system-reminder>", re.DOTALL)


def document_title(meta: dict, content: str) -> str:
    """A chat's display title from its first event: meta["title"], else the first 60 characters
    of the content without its leading `<system-reminder>` blocks. Claude Code puts injected
    notices in front of the operator's first message; they are scaffolding, not the chat, and
    the normalizer keeps them on purpose (spine/normalizer/claude_code.py), so the title skips
    them here. A content that is nothing but such blocks is taken as it is. Whitespace runs
    collapse to one space so the title fits on one line."""
    title = " ".join(str(meta.get("title") or "").split())
    if title:
        return title
    rest = content
    while (m := _LEADING_REMINDER.match(rest)) is not None:
        rest = rest[m.end():]
    return " ".join((rest if rest.strip() else content).split())[:60]


class EventLog:
    def __init__(self, db_path: str | Path, *, readonly: bool = False):
        """The event log in the SSOT file `db_path`, created with its folder when missing.
        `readonly` is for readers: it never creates anything (no folder, no file, no table) and
        never alters the file; a missing file is an sqlite3.OperationalError, and every write
        fails (see connect)."""
        db_path = Path(db_path)
        if not readonly:
            try:
                db_path.parent.mkdir(parents=True, exist_ok=True)  # default DB lives in knowledge/
            except OSError as exc:  # a file in the way, no permission: the database is unusable
                raise sqlite3.OperationalError(str(exc)) from exc
        self._con = connect(db_path, readonly=readonly)

    def close(self) -> None:
        self._con.close()

    def append(self, events: Iterable[Event]) -> int:
        new = 0
        for ev in events:
            if self.is_deleted(ev.document_id):
                continue  # a deleted chat stays deleted, even when a later export brings it back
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

    def mark_deleted(self, document_id: str, branch_ids: list[str], deleted_at: str) -> None:
        """Put a chat on the delete list. Idempotent: an existing entry stays unchanged, so a
        resumed deletion keeps the branch ids recorded while the events still existed."""
        self._con.execute(
            "INSERT OR IGNORE INTO deleted_documents (document_id, branch_ids, deleted_at) "
            "VALUES (?,?,?)",
            (document_id, json.dumps(list(branch_ids)), deleted_at),
        )
        self._con.commit()

    def get_deleted(self, document_id: str) -> DeletedDocument | None:
        row = self._con.execute(
            "SELECT document_id, branch_ids, deleted_at FROM deleted_documents "
            "WHERE document_id = ?", (document_id,)).fetchone()
        return None if row is None else _row_to_deleted(row)

    def is_deleted(self, document_id: str) -> bool:
        row = self._con.execute(
            "SELECT 1 FROM deleted_documents WHERE document_id = ?", (document_id,)).fetchone()
        return row is not None

    def knows(self, document_id: str) -> bool:
        """Whether this SSOT knows the chat `document_id`: it has an event of it, or it is on
        the delete list."""
        row = self._con.execute(
            "SELECT 1 FROM events WHERE document_id = ? LIMIT 1", (document_id,)).fetchone()
        return row is not None or self.is_deleted(document_id)

    def deleted_documents(self) -> list[DeletedDocument]:
        """The delete list, oldest first."""
        cur = self._con.execute(
            "SELECT document_id, branch_ids, deleted_at FROM deleted_documents "
            "ORDER BY deleted_at, document_id")
        return [_row_to_deleted(row) for row in cur]

    def has_v1_delete_trigger(self) -> bool:
        """True for a V1 SSOT opened directly: it still carries V1's unconditional DELETE
        trigger next to the V2 one, so no chat can be purged from it."""
        return self._con.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'trigger' AND name = 'events_no_delete'"
        ).fetchone() is not None

    def purge_document(self, document_id: str) -> int:
        """Delete all events of a listed chat; returns how many. For an unlisted chat the
        trigger raises sqlite3.IntegrityError and nothing is deleted."""
        # `with` rolls back on failure; a failed DELETE would otherwise keep the write lock.
        with self._con:
            cur = self._con.execute("DELETE FROM events WHERE document_id = ?", (document_id,))
        return cur.rowcount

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

    def document_overview(self, match: str | None = None,
                          source: str | None = None) -> list[DocumentInfo]:
        """One DocumentInfo per chat, newest activity (last_ts) first. `match` keeps the chats
        whose title or document_id contains it (case-insensitive); `source` keeps one source."""
        sql = ("SELECT e.document_id, e.source, e.meta, e.content, d.n, d.last_ts "
               "FROM (SELECT document_id, MIN(offset) AS first_offset, COUNT(*) AS n, "
               "             MAX(ts) AS last_ts FROM events GROUP BY document_id) AS d "
               "JOIN events AS e ON e.offset = d.first_offset")
        params: list = []
        if source is not None:
            sql += " WHERE e.source = ?"
            params.append(source)
        infos = [DocumentInfo(document_id, src, document_title(json.loads(meta), content),
                              n, last_ts)
                 for document_id, src, meta, content, n, last_ts in
                 self._con.execute(sql, params)]
        if match is not None:
            infos = [i for i in infos if i.matches(match)]
        infos.sort(key=lambda i: i.document_id)               # stable tie-break for equal last_ts
        infos.sort(key=lambda i: i.last_ts, reverse=True)
        return infos

    def event_ids_for_document(self, document_id: str) -> list[str]:
        cur = self._con.execute(
            "SELECT id FROM events WHERE document_id = ? ORDER BY offset", (document_id,))
        return [r[0] for r in cur]

    def read_with_offsets(self, from_offset: int = 0) -> Iterator[tuple[int, Event]]:
        """The events after `from_offset` in offset order, each with its offset."""
        cur = self._con.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM events WHERE offset > ? ORDER BY offset",
            (from_offset,),
        )
        for row in cur:
            yield row[0], self._row_to_event(row)

    def note_fetched(self, source: str, versions: Mapping[str, str]) -> None:
        """Note the state (`versions`: the provider's chat id -> its state there) in which a file
        of `source` brought its chats, over what was noted before: a fetch that chooses its
        chats (claude.ai's console script) leaves out those in the same state."""
        self._con.executemany("INSERT OR REPLACE INTO fetched_chats (source, chat_id, version)"
                              " VALUES (?,?,?)", [(source, *chat) for chat in versions.items()])
        self._con.commit()

    def fetched(self, source: str) -> dict[str, str]:
        """The state of each chat of `source` as note_fetched noted it last, by chat id."""
        return dict(self._con.execute("SELECT chat_id, version FROM fetched_chats"
                                      " WHERE source = ? ORDER BY chat_id", (source,)))

    def max_offset(self) -> int:
        """The offset of the last event, 0 without any."""
        return self._con.execute("SELECT COALESCE(MAX(offset), 0) FROM events").fetchone()[0]

    def touched_since(self, from_offset: int) -> tuple[int, set[str]]:
        """The number of events after `from_offset` and the document_ids they belong to, without
        reading the events themselves (a replay from 0 touches every chat). `NOT INDEXED` keeps
        it a range scan on the primary key: left alone, SQLite reads all of `idx_document` for
        the GROUP BY, which costs the whole log when only a few events are new."""
        counts = dict(self._con.execute(
            "SELECT document_id, COUNT(*) FROM events NOT INDEXED WHERE offset > ?"
            " GROUP BY document_id",
            (from_offset,)))
        return sum(counts.values()), set(counts)

    def stats(self) -> dict:
        count, max_off = self._con.execute(
            "SELECT COUNT(*), COALESCE(MAX(offset), 0) FROM events").fetchone()
        sources = {r[0]: r[1] for r in self._con.execute(
            "SELECT source, COUNT(*) FROM events GROUP BY source").fetchall()}
        return {"count": count, "max_offset": max_off, "sources": sources}


def _row_to_deleted(row) -> DeletedDocument:
    document_id, branch_ids, deleted_at = row
    return DeletedDocument(document_id, tuple(json.loads(branch_ids)), deleted_at)
