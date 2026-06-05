# tests/test_log_append.py
from spine.log import EventLog
from spine.schema import finalize, RawEvent

def _ev(seq, content, doc="perplexity:abc"):
    return finalize(RawEvent("perplexity", doc, seq, "user", content, None, "ingest",
                             {"k": "v"}), ingested_at="2026-06-05T10:00:00+00:00")

def test_append_returns_count_of_new_rows(tmp_path):
    log = EventLog(tmp_path / "db")
    assert log.append([_ev(0, "a"), _ev(1, "b")]) == 2
    log.close()

def test_append_is_idempotent_on_id(tmp_path):
    log = EventLog(tmp_path / "db")
    log.append([_ev(0, "a")])
    assert log.append([_ev(0, "a")]) == 0          # duplicate id ignored
    assert log.stats()["count"] == 1
    log.close()

def test_meta_roundtrips_as_dict(tmp_path):
    log = EventLog(tmp_path / "db")
    log.append([_ev(0, "a")])
    ev = next(iter(log.read()))
    assert ev.meta == {"k": "v"}
    log.close()
