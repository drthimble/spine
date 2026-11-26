import io
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from spine.branches import Branch
from spine.config import SinkConfig
from spine.ingest import ingest_path
from spine.log import EventLog
from spine.sink import SINK_BUILDERS, ResolvedSink, radar
from spine.sink.cursor import CursorStore
from spine.sink.runner import SinkRunner
from tests.helpers import (FakeResponse, auth_follows_redirect, capture_posts, copy_to, ingest_copy,
                           make_event, read_events)

FIX_CHATGPT = Path(__file__).parent / "fixtures" / "chatgpt"
FIX_CLAUDE_CHAT = Path(__file__).parent / "fixtures" / "claude_chat"
ING = "2026-06-06T00:00:00+00:00"


def _ev(content, prev_id, role, ts="2026-01-01T10:00:00+00:00", meta=None):
    return make_event("claude-code:abc", content, prev_id, role=role, ts=ts,
                      meta={"title": "T", **(meta or {})}, source="claude-code", ingested_at=ING)


@pytest.fixture
def posted(monkeypatch):
    return capture_posts(monkeypatch)


def test_render_keeps_only_user_turns_in_branch_order():
    q1 = _ev("Wie geht X?", None, "user", ts="2026-01-01T10:00:00+00:00")
    a1 = _ev("So geht X.", q1.id, "assistant")
    note = _ev("# artifact", a1.id, None)
    q2 = _ev("Und Y?", note.id, "user", ts="2026-01-01T10:05:00Z")
    sink = radar.RadarSink("http://mini:8765", "radar", api_key="k")
    turns = sink.render(Branch(fork_doc_id="claude-code:abc", turns=[q1, a1, note, q2]),
                        tags=("IT",))
    assert turns == [
        {"id": q1.id, "role": "user", "content": "Wie geht X?", "ts": "2026-01-01T10:00:00+00:00"},
        {"id": q2.id, "role": "user", "content": "Und Y?", "ts": "2026-01-01T10:05:00Z"},
    ]


def test_render_leaves_out_attachments():
    """An attachment is a role "user" event (claude-chat, claude-code) but not his own words."""
    q = _ev("Fass das zusammen.", None, "user")
    att = _ev("<file text>", q.id, "user", meta={"attachment": True, "file_name": "a.txt"})
    a = _ev("Zusammenfassung.", att.id, "assistant")
    sink = radar.RadarSink("http://mini:8765", "radar", api_key="k")
    turns = sink.render(Branch(fork_doc_id="claude-code:abc", turns=[q, att, a]))
    assert [t["id"] for t in turns] == [q.id]


def test_sync_delivers_no_attachment_from_a_real_export(tmp_path, posted, close_after):
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_path(copy_to(tmp_path, FIX_CLAUDE_CHAT / "attachments.json"), source="claude-chat",
                log=log, now=ING)
    attachments = {e.id for e in read_events(log) if e.meta.get("attachment")}
    assert attachments                                       # the fixture has some
    SinkRunner(log, close_after(CursorStore(db)),
               radar.RadarSink("http://mini:8765", "radar", api_key="k"), provider="radar").sync()
    sent = {t["id"] for call in posted for t in call["body"]["turns"]}
    own = {e.id for e in read_events(log) if e.role == "user" and not e.meta.get("attachment")}
    assert sent == own and not sent & attachments
    log.close()


def test_upsert_posts_turns_to_intake_with_bearer(posted):
    sink = radar.RadarSink("http://mini:8765/", "radar", api_key="secret", timeout=7.0)
    turns = [{"id": "a" * 64, "role": "user", "content": "hi", "ts": ING}]
    sink.upsert(turns)
    assert posted == [{"url": "http://mini:8765/intake", "method": "POST",
                       "auth": "Bearer secret", "ctype": "application/json",
                       "body": {"turns": turns}, "timeout": 7.0}]


def test_upsert_key_does_not_follow_a_redirect(monkeypatch):
    seen = []

    def fake_urlopen(req, timeout):
        seen.append(req)
        return FakeResponse()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    turns = [{"id": "a" * 64, "role": "user", "content": "hi", "ts": ING}]
    radar.RadarSink("http://mini:8765", "radar", api_key="secret").upsert(turns)
    assert seen[0].get_header("Authorization") == "Bearer secret"
    assert not auth_follows_redirect(seen[0])


def test_upsert_skips_a_branch_without_user_turns(posted):
    radar.RadarSink("http://mini:8765", "radar", api_key="k").upsert([])
    assert posted == []


def test_upsert_raises_when_the_radar_refuses(monkeypatch):
    def refuse(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 500, "Internal Server Error", {},
                                     io.BytesIO(b'{"error": "store unavailable"}'))

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    sink = radar.RadarSink("http://mini:8765", "radar", api_key="k")
    with pytest.raises(urllib.error.HTTPError):
        sink.upsert([{"id": "a" * 64, "role": "user", "content": "hi", "ts": ING}])


def test_namespace_is_the_bank():
    assert radar.RadarSink("http://mini:8765", "radar").namespace == "radar"


def test_registered_builder_uses_the_resolved_values(posted):
    resolved = ResolvedSink(SinkConfig(name="news", provider="radar", base_url="http://mini:8765",
                                       bank="radar", api_key="k", timeout=30.0))
    sink = SINK_BUILDERS["radar"](resolved, {})
    sink.upsert([{"id": "a" * 64, "role": "user", "content": "hi", "ts": ING}])
    assert sink.namespace == "radar"
    assert (posted[0]["url"], posted[0]["auth"], posted[0]["timeout"]) == \
        ("http://mini:8765/intake", "Bearer k", 30.0)


def test_sync_delivers_every_user_turn_and_nothing_else(tmp_path, posted, close_after):
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX_CHATGPT / "forks.json", source="chatgpt", log=log, now=ING)
    SinkRunner(log, close_after(CursorStore(db)),
               radar.RadarSink("http://mini:8765", "radar", api_key="k"), provider="radar").sync()
    sent = [t for call in posted for t in call["body"]["turns"]]
    users = {e.id: e for e in read_events(log) if e.role == "user"}
    assert {t["role"] for t in sent} == {"user"}
    assert {t["id"] for t in sent} == set(users)             # every user turn, by content hash
    assert all(t["content"] == users[t["id"]].content and t["ts"] == users[t["id"]].ts
               for t in sent)
    log.close()


def test_refused_delivery_is_retried_next_sync(tmp_path, monkeypatch, close_after):
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX_CHATGPT / "linear.json", source="chatgpt", log=log, now=ING)
    (doc_id,) = {e.document_id for e in read_events(log)}
    cur = close_after(CursorStore(db))
    sink = radar.RadarSink("http://mini:8765", "radar", api_key="k")

    def refuse(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 500, "Internal Server Error", {},
                                     io.BytesIO(b""))

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    s1 = SinkRunner(log, cur, sink, provider="radar").sync()
    assert s1.n_failed == 1 and cur.pending_get("radar", "radar") == {doc_id}

    delivered = []
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout: delivered.append(req) or FakeResponse())
    s2 = SinkRunner(log, cur, sink, provider="radar").sync()
    assert s2.n_new_events == 0 and s2.n_failed == 0 and len(delivered) == 1
    assert cur.pending_get("radar", "radar") == set()
    log.close()
