# tests/test_sink_base.py
from spine.sink.base import SinkDocument
from tests.fakes import FakeSink


def test_fake_sink_has_replace_semantics():
    s = FakeSink()
    s.upsert(SinkDocument("doc1", "v1", None, None))
    s.upsert(SinkDocument("doc2", "other", None, None))
    s.upsert(SinkDocument("doc1", "v2", None, None))   # replace doc1
    assert s.docs == {"doc1": "v2", "doc2": "other"}
    assert s.calls == 3


# --- FakeSink records the tags it was handed ---

def test_fake_sink_records_tags():
    from spine.sink.base import SinkDocument
    from tests.fakes import FakeSink
    s = FakeSink()
    s.upsert(SinkDocument(document_id="s:x", content="c", context=None,
                          timestamp=None, tags=("Medical",)))
    assert s.tags_by_doc["s:x"] == ("Medical",)
