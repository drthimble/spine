# tests/test_sink_client.py
from spine.sink.client import FakeHindsightClient
from spine.sink.render import RetainItem


def test_fake_client_has_replace_semantics():
    c = FakeHindsightClient()
    c.retain(RetainItem("doc1", "v1", None, None))
    c.retain(RetainItem("doc2", "other", None, None))
    c.retain(RetainItem("doc1", "v2", None, None))   # replace doc1
    assert c.docs == {"doc1": "v2", "doc2": "other"}
    assert c.calls == 3
