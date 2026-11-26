# spine/backup.py
"""The backup of the whole SSOT file (every table: events, delete list, approvals,
enrichments, sink cursors, run log), unlike `spine export`, which dumps only the events and the
delete list, and its restore."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
from contextlib import ExitStack, closing, suppress
from dataclasses import dataclass
from pathlib import Path

from spine.approvals import ApprovalStore
from spine.backup_zip import BackupError
from spine.config import Config
from spine.delete import V1Database, refuse_v1_database
from spine.enrich.store import EnrichStore
from spine.export import write_output
from spine.log import DeletedDocument, EventLog, connect, no_such_table
from spine.messages import CodedError, Message

# Beside an SQLite file: its WAL, its shared memory and its rollback journal. None of the old
# database's may end up beside the restored one, where SQLite would apply them to it.
SIDE_FILES = ("-wal", "-shm", "-journal")
# What a restore appends to the SSOT file's name to keep the database it replaced (the last one).
REPLACED_SUFFIX = ".before-restore"
# What a restore appends to the SSOT file's name for its copy of the backup while it restores
# (restore_database); the app's start removes one a killed restore left.
COPY_SUFFIX = ".restore-tmp"
# The name of the database a restore unpacks from a backup zip beside the SSOT file:
# `.<db-name>` + UNPACKED_PREFIX + a random part + UNPACKED_SUFFIX (spine.backup_run._unpacked_db);
# the app's start removes one a killed restore left.
UNPACKED_PREFIX, UNPACKED_SUFFIX = ".restore-zip.", ".tmp"
# The question that ends the preview of `spine restore` without --yes, its last line: the app
# knows the preview by its code (in the messages of the run), not by its text.
RESTORE_ASK = Message("restore.ask", {})


@dataclass(frozen=True)
class SsotCounts:
    chats: int
    events: int
    approvals: int
    newest_ts: str | None        # the newest turn's ts; None without events


def backup_database(db: str | Path, out: str | Path) -> SsotCounts:
    """Copy the whole SSOT file `db` to `out` with SQLite's backup API, a consistent copy even
    while another process reads or writes `db`; returns what the copy holds.

    The copy is made in the temp file of write_output (so a failed backup leaves an
    earlier one as it was, and `out` gets that file's mode) and switched to the rollback journal,
    so it is one self-contained file without a -wal beside it. A failure to write raises OSError
    `cannot write <out>: …`; an SQLite error raises its sqlite3.Error, which may come from
    `db` or from the copy (the backup API does not tell them apart). (That `db` exists and
    `out` is not `db` is the CLI's check.)"""
    counts = None

    def fill(temp: Path) -> None:
        nonlocal counts
        with closing(connect(db, "", readonly=True)) as src, \
                closing(sqlite3.connect(temp)) as dst:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")
            counts = _counts(dst)

    write_output(out, fill)
    return counts


@dataclass(frozen=True)
class RestorePreview:
    """What a restore of a backup over the SSOT file does (spine restore prints it)."""
    backup: SsotCounts
    current: SsotCounts | None          # None: the current database is missing or unreadable
    current_missing: bool               # there is no current database
    current_error: str | None           # an unreadable one: the error's text
    redelete: tuple[str, ...]           # on the current delete list, not on the backup's
    incomplete: tuple[str, ...]         # on the current delete list, with events still there
    only_current: tuple[str, ...]       # chats with events only in the current database
    unknown_sinks: tuple[str, ...]      # sinks the backup knows and the config does not


class RestoreRefused(CodedError):
    """A backup that is not restored: a coded message (`restore.*`), whose text says why."""


def check_backup(src: str | Path, db: str | Path, *, shown_as: str | None = None) -> None:
    """Raise RestoreRefused unless `src` is a backup that may replace the SSOT file `db`: a file,
    not `db` itself (also through a symlink), a readable SQLite database that passes PRAGMA
    integrity_check, with an events table and without V1's trigger. `src` is only read. A
    message names `src` as `shown_as` when it is given (the backup zip `src` was unpacked
    from)."""
    shown = src if shown_as is None else shown_as
    if not os.path.isfile(src):                 # never raises
        raise RestoreRefused("restore.no_backup", path=shown)
    try:
        same = os.path.samefile(src, db)
    except OSError:                             # no database yet
        same = False
    if same:
        raise RestoreRefused("restore.is_database", path=shown, db=db)
    try:
        with closing(connect(src, "", readonly=True)) as con:
            (result,) = con.execute("PRAGMA integrity_check").fetchone()
            has_events = con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' "
                                     "AND name = 'events'").fetchone() is not None
    except sqlite3.DatabaseError as exc:
        if type(exc) is sqlite3.DatabaseError:  # "file is not a database"
            raise RestoreRefused("restore.not_sqlite", path=shown) from exc
        raise RestoreRefused("restore.unreadable", path=shown, why=exc) from exc
    if result != "ok":
        raise RestoreRefused("restore.integrity", path=shown, result=result)
    if not has_events:
        raise RestoreRefused("restore.no_events", path=shown)
    with closing(EventLog(src, readonly=True)) as log:
        try:
            refuse_v1_database(log)
        except V1Database:
            # From None: its own code says it all; delete.v1_database would be a second.
            raise RestoreRefused("restore.v1_database", path=shown) from None


@dataclass(frozen=True)
class _Current:
    """What the current SSOT file holds that a restore needs (all empty when it is missing or
    unreadable)."""
    counts: SsotCounts | None
    missing: bool
    error: str | None                   # why an existing file is unreadable
    deleted: tuple[DeletedDocument, ...]
    document_ids: frozenset[str]


def restore_preview(src: str | Path, db: str | Path, cfg: Config | None) -> RestorePreview:
    """What restore_database would do, read-only. `src` must have passed check_backup."""
    return _preview(src, _current(db), cfg)


def deleted_ids(db: str | Path, *, refuse_unreadable: bool = False) -> frozenset[str]:
    """The chats on the delete list of the SSOT file `db`, read-only: none when it is missing
    or unreadable; RestoreRefused `restore.in_use` when it is in use (_current). With
    `refuse_unreadable` a file there that cannot be read (no SQLite database, malformed) raises
    BackupError `restore.no_delete_list` instead: the home wiki restored without the part db
    would bring its deleted chats back as files."""
    current = _current(db)
    if refuse_unreadable and current.error is not None:
        raise BackupError("restore.no_delete_list", db=db, why=current.error)
    return frozenset(deleted.document_id for deleted in current.deleted)


def restore_database(src: str | Path, db: str | Path, cfg: Config | None, *,
                     shown_as: str | None = None) -> RestorePreview:
    """Replace the SSOT file `db` with the backup `src` (checked by check_backup first, whose
    messages name it as `shown_as` when given; it is only read) and return the preview it acted
    on (spine.backup_run.record_restore then records it):

    1. `src` is copied with SQLite's backup API (backup_database) to `<db>.restore-tmp`, with
       the mode of `db`; a copy an earlier restore left there is removed first.
    2. The delete list is caught up in the copy: every chat on the current delete list is
       listed there too (mark_deleted keeps an entry the copy has already), with the current
       branch_ids and deleted_at; if the current database has no events of it left, its
       events, enrichment and approvals are removed from the copy as well. A chat whose
       deletion is incomplete (its events still there, some sink has not deleted it) stays
       incomplete, and a later `spine delete` finishes it.
    3. The current `db` (if there is one) is checkpointed (PRAGMA wal_checkpoint(TRUNCATE), if
       it is readable) and moved to `<db>` + REPLACED_SUFFIX (an earlier one is replaced),
       its -wal, -shm and -journal with it; then the copy becomes `db`.

    A failure before `db` is moved aside leaves it as it was and removes the copy; a failure
    once it is moved aside moves it back (with its side files) and removes the copy. Either
    way the error is raised as it was: RestoreRefused (also for a current database that is in
    use or cannot be opened, see _current), OSError (`cannot write <db>.restore-tmp: …` from
    the copy) or sqlite3.Error. If moving it back fails as well, that error is raised instead:
    the database then stays at `<db>` + REPLACED_SUFFIX and the copy at `<db>.restore-tmp`."""
    check_backup(src, db, shown_as=shown_as)
    current = _current(db)
    preview = _preview(src, current, cfg)
    db = Path(db)
    tmp = Path(f"{db}{COPY_SUFFIX}")
    old = Path(f"{db}{REPLACED_SUFFIX}")
    moved = False
    try:
        _discard(tmp)
        backup_database(src, tmp)
        if os.path.isfile(db):
            with suppress(OSError):             # a file system without modes
                shutil.copymode(db, tmp)
        _catch_up_deletions(tmp, current)
        if not current.missing:
            _checkpoint(db)
            _remove_side_files(old)
            os.replace(db, old)
            moved = True
            _move_side_files(db, old)
        else:
            _remove_side_files(db)              # orphans without a database
        os.replace(tmp, db)
    except BaseException:
        if moved:
            _move_side_files(old, db)
            os.replace(old, db)
        _discard(tmp)
        raise
    return preview


def _current(db: str | Path) -> _Current:
    """The current SSOT file `db`, read-only. A file that is no SQLite database or is malformed
    (a plain sqlite3.DatabaseError) is unreadable: the restore goes on without it. One that is
    in use or cannot be opened (an OperationalError: locked, busy) raises RestoreRefused, since
    restoring over it would skip catching up its delete list."""
    if not os.path.isfile(db):
        return _Current(None, True, None, (), frozenset())
    try:
        with closing(connect(db, "", readonly=True)) as con:
            counts = _counts(con)
            deleted = tuple(DeletedDocument(document_id, tuple(json.loads(branch_ids)),
                                            deleted_at)
                            for document_id, branch_ids, deleted_at in _all(
                                con, "deleted_documents",
                                "SELECT document_id, branch_ids, deleted_at "
                                "FROM deleted_documents ORDER BY deleted_at, document_id"))
            document_ids = frozenset(_document_ids(con))
    except sqlite3.OperationalError as exc:
        raise RestoreRefused("restore.in_use", db=db, why=exc) from exc
    except sqlite3.DatabaseError as exc:
        if type(exc) is not sqlite3.DatabaseError:   # a subclass (IntegrityError, ...): a bug
            raise
        return _Current(None, False, str(exc), (), frozenset())
    return _Current(counts, False, None, deleted, document_ids)


def _preview(src: str | Path, current: _Current, cfg: Config | None) -> RestorePreview:
    with closing(connect(src, "", readonly=True)) as con:
        counts = _counts(con)
        listed = {r[0] for r in _all(con, "deleted_documents",
                                     "SELECT document_id FROM deleted_documents")}
        backup_ids = set(_document_ids(con))
        unknown = _unknown_sinks(con, cfg)
    current_listed = {d.document_id for d in current.deleted}
    return RestorePreview(
        backup=counts, current=current.counts, current_missing=current.missing,
        current_error=current.error,
        redelete=tuple(d.document_id for d in current.deleted if d.document_id not in listed),
        incomplete=tuple(d.document_id for d in current.deleted
                         if d.document_id in current.document_ids),
        only_current=tuple(sorted(current.document_ids - backup_ids - current_listed)),
        unknown_sinks=unknown)


def _unknown_sinks(con: sqlite3.Connection, cfg: Config | None) -> tuple[str, ...]:
    """The sinks the backup `con` knows and `cfg` does not: the sink names of its approvals
    and the provider/namespace of its sink cursors (keyed as a SinkRunner keys them: the bank,
    a wiki's resolved repo path; a sink whose bank the config leaves open matches every bank
    of its provider). Empty without a config."""
    if cfg is None:
        return ()
    names = set(cfg.sinks)
    keys = {(s.provider, str(Path(s.repo).resolve()) if s.provider == "wiki" else s.bank)
            for s in cfg.sinks.values()}
    unknown = {sink for (sink,) in _all(con, "approvals", "SELECT DISTINCT sink FROM approvals")
               if sink not in names}
    for provider, namespace in _all(con, "sink_cursors",
                                    "SELECT provider, namespace FROM sink_cursors"):
        if (provider, namespace) not in keys and (provider, None) not in keys:
            unknown.add(f"{provider}/{namespace}" if namespace else provider)
    return tuple(sorted(unknown))


def _catch_up_deletions(copy: Path, current: _Current) -> None:
    """Step 2 of restore_database, in the copy; leaves it in rollback-journal mode, so no -wal
    of it is left beside it."""
    with ExitStack() as stack:
        log = stack.enter_context(closing(EventLog(copy)))
        enrichments = stack.enter_context(closing(EnrichStore(copy)))
        approvals = stack.enter_context(closing(ApprovalStore(copy)))
        for deleted in current.deleted:
            log.mark_deleted(deleted.document_id, list(deleted.branch_ids), deleted.deleted_at)
            if deleted.document_id not in current.document_ids:
                log.purge_document(deleted.document_id)
                enrichments.forget(deleted.document_id)
                approvals.forget(deleted.document_id)
    with closing(sqlite3.connect(copy)) as con:
        con.execute("PRAGMA journal_mode=DELETE")


def _checkpoint(db: Path) -> None:
    """Move what the -wal of `db` holds into the file, as far as SQLite can (a connection of
    another process may keep it from finishing; the -wal then moves along with the file). An
    unreadable file is left as it is."""
    with suppress(sqlite3.Error), closing(sqlite3.connect(db)) as con:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()


def _move_side_files(path: Path, to: Path) -> None:
    """Move the -wal, -shm and -journal of the SQLite file `path` beside `to`."""
    for side in SIDE_FILES:
        with suppress(FileNotFoundError):
            os.replace(f"{path}{side}", f"{to}{side}")


def _discard(tmp: Path) -> None:
    with suppress(FileNotFoundError):
        tmp.unlink()
    _remove_side_files(tmp)


def _remove_side_files(path: Path) -> None:
    for side in SIDE_FILES:
        with suppress(FileNotFoundError):
            os.remove(f"{path}{side}")


def _counts(con: sqlite3.Connection) -> SsotCounts:
    chats, events, newest_ts = _query(
        con, "events", "SELECT COUNT(DISTINCT document_id), COUNT(*), MAX(ts) FROM events",
        (0, 0, None))
    (approvals,) = _query(con, "approvals", "SELECT COUNT(*) FROM approvals", (0,))
    return SsotCounts(chats=chats, events=events, approvals=approvals, newest_ts=newest_ts)


def _document_ids(con: sqlite3.Connection) -> list[str]:
    return [r[0] for r in _all(con, "events", "SELECT DISTINCT document_id FROM events")]


def _query(con: sqlite3.Connection, table: str, sql: str, missing: tuple) -> tuple:
    """The one row of `sql` on `table`; `missing` when the database has no such table."""
    return (_all(con, table, sql) or [missing])[0]


def _all(con: sqlite3.Connection, table: str, sql: str) -> list[tuple]:
    """The rows of `sql` on `table`; none when the database has no such table."""
    try:
        return con.execute(sql).fetchall()
    except sqlite3.OperationalError as exc:
        if not no_such_table(exc, table):
            raise
        return []
