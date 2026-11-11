# tests/test_log_init.py
from spine.log import EventLog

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
