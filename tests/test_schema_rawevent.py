# tests/test_schema_rawevent.py
from spine.schema import RawEvent


def test_rawevent_lineage_fields_default_when_omitted():
    r = RawEvent(source="perplexity", document_id="perplexity:abc", role="user",
                 content="Q", ts=None, ts_source="ingest")
    assert r.key == "" and r.parent_key is None and r.meta == {}


def test_rawevent_carries_key_and_parent():
    r = RawEvent(source="perplexity", document_id="perplexity:abc", role="assistant",
                 content="A", ts=None, ts_source="ingest", meta={}, key="1", parent_key="0")
    assert r.key == "1" and r.parent_key == "0"
