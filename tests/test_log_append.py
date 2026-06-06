# tests/test_log_append.py
from spine.log import EventLog
from spine.schema import RawEvent, finalize, validate_event

ING = "2026-06-06T00:00:00+00:00"


def _chain(*contents):
    """Build a linear chain of user/assistant turns under one document_id."""
    evs, prev = [], None
    for i, c in enumerate(contents):
        raw = RawEvent(source="perplexity", document_id="perplexity:abc",
                       role="user" if i % 2 == 0 else "assistant",
                       content=c, ts=None, ts_source="ingest", meta={})
        ev = finalize(raw, prev_id=prev, ingested_at=ING)
        validate_event(ev)
        evs.append(ev)
        prev = ev.id
    return evs


def test_append_and_read_roundtrip(tmp_path):
    log = EventLog(tmp_path / "t.db")
    evs = _chain("Q1", "A1")
    assert log.append(evs) == 2
    read = list(log.read(0))
    assert [e.id for e in read] == [e.id for e in evs]
    assert read[1].prev_id == read[0].id
    assert read[0].prev_id is None
    log.close()


def test_append_is_idempotent_on_id(tmp_path):
    log = EventLog(tmp_path / "t.db")
    evs = _chain("Q1", "A1")
    assert log.append(evs) == 2
    assert log.append(evs) == 0          # re-append = no-op
    log.close()


def test_fork_siblings_coexist_under_same_prev(tmp_path):
    log = EventLog(tmp_path / "t.db")
    base = _chain("Q1", "A1")            # root Q1, child A1
    log.append(base)
    sib = finalize(RawEvent(source="perplexity", document_id="perplexity:abc",
                            role="assistant", content="A1-fork", ts=None,
                            ts_source="ingest", meta={}),
                   prev_id=base[0].id, ingested_at=ING)
    assert log.append([sib]) == 1
    kids = [e for e in log.read(0) if e.prev_id == base[0].id]
    assert len(kids) == 2                # both children of Q1 present
    log.close()


def test_events_for_document_ordered_by_offset(tmp_path):
    log = EventLog(tmp_path / "t.db")
    evs = _chain("Q1", "A1", "Q2")
    log.append(evs)
    got = log.events_for_document("perplexity:abc")
    assert [e.id for e in got] == [e.id for e in evs]
    log.close()
