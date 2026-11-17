# tests/test_runlog.py
import sqlite3
from contextlib import closing

import pytest

from spine.log import EventLog
from spine.runlog import RunLog


def test_runlog_roundtrip(tmp_path):
    rl = RunLog(tmp_path / "db")
    rid = rl.start("sync", "2026-11-11T06:00:00+00:00")
    rl.finish(rid, "2026-11-11T06:05:00+00:00", 0, {"sinks": {"main": {"n_items": 3}}})
    (r,) = rl.last()
    assert (r.command, r.rc, r.details["sinks"]["main"]["n_items"]) == ("sync", 0, 3)
    assert (r.run_id, r.started_at, r.finished_at) == (
        rid, "2026-11-11T06:00:00+00:00", "2026-11-11T06:05:00+00:00")
    rl.close()


def test_last_returns_newest_first(tmp_path):
    rl = RunLog(tmp_path / "db")
    first = rl.start("ingest", "2026-11-11T06:00:00+00:00")
    rl.finish(first, "2026-11-11T06:01:00+00:00", 0, {})
    second = rl.start("sync", "2026-11-11T07:00:00+00:00")
    rl.finish(second, "2026-11-11T07:01:00+00:00", 2, {})
    third = rl.start("run", "2026-11-11T08:00:00+00:00")       # still running: no end, no rc
    assert [r.run_id for r in rl.last(3)] == [third, second, first]
    assert [r.command for r in rl.last(2)] == ["run", "sync"]
    (unfinished,) = rl.last()
    assert (unfinished.finished_at, unfinished.rc, unfinished.details) == (None, None, {})
    rl.close()


def test_last_filters_by_command(tmp_path):
    rl = RunLog(tmp_path / "db")
    first = rl.start("delete", "2026-11-11T06:00:00+00:00")
    rl.start("sync", "2026-11-11T07:00:00+00:00")
    third = rl.start("delete", "2026-11-11T08:00:00+00:00")
    rl.start("run", "2026-11-11T09:00:00+00:00")
    assert [r.run_id for r in rl.last(5, command="delete")] == [third, first]
    assert [r.run_id for r in rl.last(command="delete")] == [third]
    assert rl.last(5, command="backup") == []
    assert len(rl.last(5)) == 4
    rl.close()


def test_last_on_an_empty_log_is_empty(tmp_path):
    rl = RunLog(tmp_path / "db")
    assert rl.last() == []
    rl.close()


def test_finish_of_an_unknown_run_fails(tmp_path):
    rl = RunLog(tmp_path / "db")
    with pytest.raises(LookupError):
        rl.finish(42, "2026-11-11T06:05:00+00:00", 0, {})
    rl.close()


def test_runlog_shares_the_ssot_file_with_the_event_log(tmp_path):
    db = tmp_path / "sub" / "spine.db"          # the parent is created, like EventLog does
    rl = RunLog(db)
    rl.start("ingest", "2026-11-11T06:00:00+00:00")
    rl.close()
    log = EventLog(db)
    assert log.stats()["count"] == 0
    log.close()
    rl = RunLog(db)
    assert [r.command for r in rl.last()] == ["ingest"]
    rl.close()


def test_readonly_runlog_does_not_add_the_runs_table(tmp_path):
    db = tmp_path / "spine.db"
    EventLog(db).close()                # an SSOT from before the run log: no runs table
    with closing(RunLog(db, readonly=True)) as rl:
        with pytest.raises(sqlite3.OperationalError, match="^no such table: runs"):
            rl.last()
    with closing(sqlite3.connect(db)) as con:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "runs" not in tables and "events" in tables


def test_readonly_read_while_a_writer_holds_a_transaction(tmp_path):
    db = tmp_path / "spine.db"
    with closing(RunLog(db)) as rl:
        rl.start("ingest", "2026-11-11T06:00:00+00:00")
    writer = sqlite3.connect(db, isolation_level=None)
    try:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("INSERT INTO runs (command, started_at) "
                       "VALUES ('sync', '2026-11-11T07:00:00+00:00')")
        with closing(RunLog(db, readonly=True)) as rl:      # sees only what is committed
            assert [r.command for r in rl.last(5)] == ["ingest"]
    finally:
        writer.close()
