# tests/test_sink_render.py
from spine.sink.branches import Branch
from spine.sink.render import render_branch
from spine.schema import RawEvent, finalize

ING = "2026-06-06T00:00:00+00:00"


def _ev(content, prev_id, role):
    return finalize(RawEvent(source="perplexity", document_id="perplexity:abc", role=role,
                             content=content, ts=None, ts_source="ingest",
                             meta={"title": "My Chat"}),
                    prev_id=prev_id, ingested_at=ING)


def test_render_produces_role_labeled_transcript():
    q = _ev("Was ist X?", None, "user")
    a = _ev("X ist Y.", q.id, "assistant")
    item = render_branch(Branch(fork_doc_id="perplexity:abc", turns=[q, a]))
    assert item.document_id == "perplexity:abc"
    assert item.content == "User: Was ist X?\n\nAssistant: X ist Y."
    assert item.context == "My Chat"
    assert item.timestamp == a.ts
