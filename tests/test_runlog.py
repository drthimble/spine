# tests/test_runlog.py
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
