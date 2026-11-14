# tests/test_log_immutability.py
import sqlite3
from functools import partial

import pytest
from spine.log import EventLog
from tests.helpers import make_event

_ev = partial(make_event, "perplexity:abc", "a", ingested_at="2026-06-05T10:00:00+00:00")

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
