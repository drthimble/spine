# tests/test_log_init.py
from spine.log import EventLog

def test_init_creates_table_triggers_index_and_wal(tmp_path):
    log = EventLog(tmp_path / "spine.db")
    con = log._con  # internal handle for test introspection
    tables = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert "events" in tables
    triggers = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()}
    assert {"events_no_update", "events_no_delete"} <= triggers
    indexes = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
    assert "idx_slot" in indexes
    assert con.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    log.close()

def test_init_is_idempotent(tmp_path):
    p = tmp_path / "spine.db"
    EventLog(p).close()
    EventLog(p).close()  # second open must not raise
