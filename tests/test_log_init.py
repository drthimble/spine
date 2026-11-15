# tests/test_log_init.py
import sqlite3
from contextlib import closing

import pytest

from spine.log import EventLog
from spine.runlog import RunLog
from tests.helpers import make_event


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


def _tables(db) -> set[str]:
    with closing(sqlite3.connect(db)) as con:
        return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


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
    assert _tables(db) == {"other"}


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
