# tests/test_sink_render.py
from dataclasses import replace
from pathlib import Path

from spine.branches import Branch, enumerate_branches
from spine.log import EventLog
from spine.sink.hindsight import HindsightSink
from spine.sink.render import author_context, render_branch, summary_context
from tests.helpers import ingest_copy, make_event

ING = "2026-06-06T00:00:00+00:00"


def _ev(content, prev_id, role):
    return make_event("perplexity:abc", content, prev_id, role=role, meta={"title": "My Chat"},
                      ingested_at=ING)


def test_render_produces_role_labeled_transcript():
    q = _ev("Was ist X?", None, "user")
    a = _ev("X ist Y.", q.id, "assistant")
    item = render_branch(Branch(fork_doc_id="perplexity:abc", turns=[q, a]))
    assert item.document_id == "perplexity:abc"
    assert item.content == "User: Was ist X?\n\nAssistant: X ist Y."
    assert item.context == "My Chat"
    assert item.timestamp == a.ts


# --- tags flow through render and are attached to the SinkDocument ---

def test_render_branch_attaches_tags():
    from spine.sink.render import render_branch
    from spine.branches import enumerate_branches
    from spine.schema import finalize, RawEvent
    e = finalize(RawEvent(source="s", document_id="s:x", role="user", content="hi",
                          ts="2026-01-01T00:00:00+00:00", ts_source="original",
                          meta={"title": "T"}), None, "2026-01-01T00:00:00+00:00")
    branch = enumerate_branches([e])[0]
    doc = render_branch(branch, tags=("IT", "AI"))
    assert doc.tags == ("IT", "AI")
    assert render_branch(branch).tags == ()      # default empty (backward compatible)


# --- with_author: HindsightSink.render_chat names the instance author in the context, nothing else ---

FIX = Path(__file__).parent / "fixtures" / "perplexity"


def _forked_chat(tmp_path):
    """A chat that forked (BASE, grown (-2), then forked (-3)): its id and events."""
    log = EventLog(tmp_path / "t.db")
    for name in ("Wie kann ich aus Perplexity meine Chats exportiere.md",
                 "Wie kann ich aus Perplexity meine Chats exportiere-2.md",
                 "Wie kann ich aus Perplexity meine Chats exportiere-3.md"):
        ingest_copy(FIX / name, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    events = log.events_for_document(doc)
    log.close()
    assert len(enumerate_branches(events)) > 1
    return doc, events


def test_author_context_with_and_without_title():
    assert author_context("Ada Example", "Backup plan") == \
        'Conversation between Ada Example ("User") and an AI assistant: Backup plan'
    assert author_context("Ada Example", None) == \
        'Conversation between Ada Example ("User") and an AI assistant'


def test_summary_context_names_the_author_and_the_title():
    assert summary_context("Ada", "Caddy") == ('Summary of a conversation between Ada ("User") '
                                              'and an AI assistant: Caddy')
    assert summary_context(None, None) == ("Summary of a conversation between a user and an AI "
                                           "assistant")
    assert summary_context(None, "Caddy").endswith("assistant: Caddy")


def test_hindsight_render_without_author_is_render_branch(tmp_path):
    sink = HindsightSink("http://h", "knowledge", namespace="c/knowledge")
    doc, events = _forked_chat(tmp_path)
    branches = enumerate_branches(events)
    assert sink.render_chat(doc, events, ("IT",)) == [render_branch(b, ("IT",)) for b in branches]
    assert sink.render_chat(doc, events) == [render_branch(b) for b in branches]


def test_hindsight_render_with_author_changes_only_the_context(tmp_path):
    sink = HindsightSink("http://h", "team", namespace="c/team", author="Ada Example")
    chat, events = _forked_chat(tmp_path)
    for branch, doc in zip(enumerate_branches(events), sink.render_chat(chat, events, ("IT",)),
                           strict=True):
        plain = render_branch(branch, ("IT",))
        assert plain.context                        # the chat has a title: it stays in the context
        assert doc.context == author_context("Ada Example", plain.context)
        # document_id, content, timestamp and tags are render_branch's
        assert replace(doc, context=plain.context) == plain
