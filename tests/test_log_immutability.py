# tests/test_log_immutability.py
import sqlite3
import pytest
from spine.log import EventLog
from spine.schema import finalize, RawEvent

def _ev():
    return finalize(RawEvent("perplexity", "perplexity:abc", "user", "a", None, "ingest", {}),
                    prev_id=None, ingested_at="2026-06-05T10:00:00+00:00")

def test_update_is_blocked(tmp_path):
    log = EventLog(tmp_path / "db")
    log.append([_ev()])
    with pytest.raises(sqlite3.IntegrityError):
        log._con.execute("UPDATE events SET content='x' WHERE offset=1")
    log.close()

def test_delete_is_blocked(tmp_path):
    log = EventLog(tmp_path / "db")
    log.append([_ev()])
    with pytest.raises(sqlite3.IntegrityError):
        log._con.execute("DELETE FROM events WHERE offset=1")
    log.close()
