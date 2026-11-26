# tests/test_log_append.py
from spine.log import EventLog, content_fingerprint
from spine.schema import RawEvent, finalize, validate_event
from tests.helpers import read_events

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
    read = read_events(log)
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
    kids = [e for e in read_events(log) if e.prev_id == base[0].id]
    assert len(kids) == 2                # both children of Q1 present
    log.close()


def test_events_for_document_ordered_by_offset(tmp_path):
    log = EventLog(tmp_path / "t.db")
    evs = _chain("Q1", "A1", "Q2")
    log.append(evs)
    got = log.events_for_document("perplexity:abc")
    assert [e.id for e in got] == [e.id for e in evs]
    log.close()


# --- read helpers: distinct document ids + lightweight event-id list ---

def test_document_ids_distinct_and_sorted(tmp_path):
    from spine.schema import finalize, RawEvent
    log = EventLog(tmp_path / "t.db")
    def ev(doc, content, prev=None):
        return finalize(RawEvent(source="s", document_id=doc, role="user",
                                 content=content, ts="2026-01-01T00:00:00+00:00",
                                 ts_source="original"), prev, "2026-01-01T00:00:00+00:00")
    log.append([ev("s:bbb", "one"), ev("s:aaa", "two"), ev("s:bbb", "three")])
    assert log.document_ids() == ["s:aaa", "s:bbb"]   # distinct, sorted
    log.close()


def test_event_ids_for_document_in_offset_order(tmp_path):
    from spine.schema import finalize, RawEvent
    log = EventLog(tmp_path / "t.db")
    e1 = finalize(RawEvent(source="s", document_id="s:x", role="user", content="a",
                           ts="2026-01-01T00:00:00+00:00", ts_source="original"),
                  None, "2026-01-01T00:00:00+00:00")
    e2 = finalize(RawEvent(source="s", document_id="s:x", role="assistant", content="b",
                           ts="2026-01-01T00:00:00+00:00", ts_source="original"),
                  e1.id, "2026-01-01T00:00:00+00:00")
    log.append([e1, e2])
    assert log.event_ids_for_document("s:x") == [e1.id, e2.id]
    assert log.event_ids_for_document("s:none") == []
    log.close()


def test_content_fingerprint_order_sensitive_and_stable():
    assert content_fingerprint(["a", "b"]) == content_fingerprint(["a", "b"])
    assert content_fingerprint(["a", "b"]) != content_fingerprint(["b", "a"])
    assert content_fingerprint([]) == content_fingerprint([])


def test_read_with_offsets_gives_each_event_its_offset(tmp_path):
    log = EventLog(tmp_path / "t.db")
    e1, e2, e3 = _chain("Q1", "A1", "Q2")
    log.append([e1, e2, e3])
    assert list(log.read_with_offsets()) == [(1, e1), (2, e2), (3, e3)]
    assert list(log.read_with_offsets(1)) == [(2, e2), (3, e3)]
    log.close()


def test_touched_since_counts_new_events_and_names_their_chats(tmp_path):
    """What sync needs of the new events, without reading them: their number and their chats."""
    log = EventLog(tmp_path / "t.db")
    assert (log.max_offset(), log.touched_since(0)) == (0, (0, set()))
    log.append(_chain("Q1", "A1"))
    other = [finalize(RawEvent(source="perplexity", document_id="perplexity:other", role="user",
                               content="Q", ts=None, ts_source="ingest", meta={}),
                      prev_id=None, ingested_at=ING)]
    log.append(other)
    assert log.max_offset() == 3
    assert log.touched_since(0) == (3, {"perplexity:abc", "perplexity:other"})
    assert log.touched_since(2) == (1, {"perplexity:other"})
    assert log.touched_since(3) == (0, set())
    log.close()
