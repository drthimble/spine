# tests/test_sink_base.py
from spine.sink.base import FakeSink, SinkDocument


def test_fake_sink_has_replace_semantics():
    s = FakeSink()
    s.upsert(SinkDocument("doc1", "v1", None, None))
    s.upsert(SinkDocument("doc2", "other", None, None))
    s.upsert(SinkDocument("doc1", "v2", None, None))   # replace doc1
    assert s.docs == {"doc1": "v2", "doc2": "other"}
    assert s.calls == 3
