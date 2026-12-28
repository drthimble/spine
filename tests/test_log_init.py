# tests/test_log_init.py
import os
import sqlite3
from contextlib import closing

import pytest

from spine.approvals import ApprovalStore
from spine.enrich.store import EnrichStore
from spine.facts.store import FactStore
from spine.log import EventLog
from spine.runlog import RunLog
from spine.sink.cursor import CursorStore
from spine.tables import TABLES
from tests.helpers import make_event, table_names


def test_init_creates_table_triggers_index_and_wal(tmp_path):
    log = EventLog(tmp_path / "spine.db")
    con = log._con  # internal handle for test introspection
    tables = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert {"events", "deleted_documents"} <= tables
    triggers = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()}
    assert {"events_no_update", "events_delete_only_listed"} <= triggers
    columns = {r[1] for r in con.execute("PRAGMA table_info(events)").fetchall()}
    assert "prev_id" in columns
    indexes = {r[1] for r in con.execute("PRAGMA index_list(events)").fetchall()}
    assert "idx_document" in indexes
    assert con.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    log.close()

@pytest.mark.parametrize("store", [EventLog, RunLog, ApprovalStore, EnrichStore, CursorStore,
                                   FactStore])
def test_every_store_that_writes_creates_every_table(tmp_path, store):
    """Whichever store opens the file for writing first, the file gets all of its tables: a
    reader never meets a file without one of them that this version wrote."""
    db = tmp_path / "spine.db"
    store(db).close()
    assert table_names(db) == {*TABLES, "sqlite_sequence"}


def test_readonly_open_of_a_file_from_before_a_table_reads_it_as_empty(tmp_path):
    """A file no connection of this version has written (an old one with its events only) is
    read as if its missing tables were empty, and stays as it was: nothing is created in it,
    and every write fails."""
    db = tmp_path / "spine.db"
    with closing(sqlite3.connect(db)) as con:
        con.execute(TABLES["events"])
        con.commit()
    with closing(EventLog(db, readonly=True)) as log, \
            closing(ApprovalStore(db, readonly=True)) as approvals, \
            closing(EnrichStore(db, readonly=True)) as enrichments, \
            closing(RunLog(db, readonly=True)) as runs:
        assert log.deleted_documents() == [] and not log.is_deleted("perplexity:a")
        assert approvals.get("team", "perplexity:a") is None
        assert enrichments.get("perplexity:a") is None
        assert runs.last() == []
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            runs.start("sync", "2026-11-27T10:00:00+00:00")
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            log.mark_deleted("perplexity:a", [], "2026-11-27T10:00:00+00:00")
    assert table_names(db) == {"events", "sqlite_sequence"}


def test_init_is_idempotent(tmp_path):
    p = tmp_path / "spine.db"
    EventLog(p).close()
    EventLog(p).close()  # second open must not raise


def test_init_creates_missing_parent_dirs(tmp_path):
    # the default DB now lives in knowledge/ — opening must create a missing parent
    p = tmp_path / "knowledge" / "spine.db"
    EventLog(p).close()
    assert p.exists()


# A read-only open (readonly=True) never creates or alters the database file: no folder, no
# file, no table, no journal mode.
readonly_stores = pytest.mark.parametrize("store", [EventLog, RunLog])


@readonly_stores
def test_readonly_open_of_a_missing_file_fails_and_creates_nothing(tmp_path, store):
    for db in (tmp_path / "spine.db", tmp_path / "knowledge" / "spine.db"):
        with pytest.raises(sqlite3.OperationalError):
            store(db, readonly=True)
    assert list(tmp_path.iterdir()) == []


@readonly_stores
def test_readonly_open_leaves_an_empty_file_empty(tmp_path, store):
    db = tmp_path / "spine.db"
    db.write_bytes(b"")
    store(db, readonly=True).close()
    assert db.stat().st_size == 0


@readonly_stores
def test_readonly_open_keeps_a_rollback_journal_and_adds_no_table(tmp_path, store):
    db = tmp_path / "spine.db"
    with closing(sqlite3.connect(db)) as con:
        con.execute("CREATE TABLE other (x)")
        con.commit()
    store(db, readonly=True).close()
    with closing(sqlite3.connect(db)) as con:
        assert con.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    assert table_names(db) == {"other"}


def test_readonly_read_of_a_cleanly_closed_wal_database(tmp_path):
    db = tmp_path / "spine.db"
    with closing(EventLog(db)) as log:
        log.append([make_event("perplexity:a", "hello")])
    assert [p.name for p in tmp_path.iterdir()] == ["spine.db"]      # no -wal, no -shm beside it
    before = db.read_bytes()
    with closing(EventLog(db, readonly=True)) as log:
        assert [d.document_id for d in log.document_overview()] == ["perplexity:a"]
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            log.append([make_event("perplexity:b", "refused")])
    assert db.read_bytes() == before


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_a_new_database_is_the_users_alone_and_one_that_is_there_keeps_its_mode(tmp_path):
    path = tmp_path / "x.db"
    before = os.umask(0o022)
    try:
        for mode in (0o600, 0o640):
            with closing(EventLog(path)):
                assert path.stat().st_mode & 0o777 == mode
            path.chmod(0o640)
    finally:
        os.umask(before)
