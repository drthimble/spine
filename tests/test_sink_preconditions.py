# tests/test_sink_preconditions.py
from spine.log import EventLog
from spine.schema import RawEvent, finalize
from spine.sink.preconditions import TagsSettled
from spine.tagger.store import TagStore, content_fingerprint

TS = "2026-01-01T00:00:00+00:00"


def _turn(content, prev_id=None):
    return finalize(RawEvent(source="s", document_id="s:x", role="user", content=content, ts=TS,
                             ts_source="original", meta={"title": "T"}), prev_id, TS)


def test_tags_settled_ready_only_when_fingerprints_match(tmp_path):
    db = tmp_path / "t.db"
    log = EventLog(db)
    first = _turn("hi")
    log.append([first])
    store = TagStore(db)
    gate = TagsSettled(log, store, "TF")
    assert gate.name == "areas"
    assert gate.ready("s:x") is False                          # never tagged

    cfp = content_fingerprint(log.event_ids_for_document("s:x"))
    store.set_tags("s:x", [("IT", 0.9)], cfp, "TF", TS)
    assert gate.ready("s:x") is True                           # both fingerprints match
    assert TagsSettled(log, store, "NEW").ready("s:x") is False   # the taxonomy moved on

    log.append([_turn("more", prev_id=first.id)])              # the chat grew: content drift
    assert gate.ready("s:x") is False
    log.close(); store.close()


def test_tags_settled_ready_for_a_settled_empty_tagging(tmp_path):
    db = tmp_path / "t.db"
    log = EventLog(db)
    log.append([_turn("hi")])
    store = TagStore(db)
    store.set_tags("s:x", [], content_fingerprint(log.event_ids_for_document("s:x")), "TF", TS)
    assert TagsSettled(log, store, "TF").ready("s:x") is True   # tagged, just with no tags
    log.close(); store.close()
