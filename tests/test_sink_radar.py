import io
import json
import urllib.error
from pathlib import Path

import pytest

from spine.branches import Branch
from spine.config import SinkConfig
from spine.ingest import ingest_path
from spine.log import EventLog
from spine.schema import RawEvent, finalize
from spine.sink import SINK_BUILDERS, ResolvedSink, radar
from spine.sink.cursor import CursorStore
from spine.sink.runner import SinkRunner

FIX_CHATGPT = Path(__file__).parent / "fixtures" / "chatgpt"
FIX_CLAUDE_CHAT = Path(__file__).parent / "fixtures" / "claude_chat"
ING = "2026-06-06T00:00:00+00:00"


def _ev(content, prev_id, role, ts="2026-01-01T10:00:00+00:00", meta=None):
    return finalize(RawEvent(source="claude-code", document_id="claude-code:abc", role=role,
                             content=content, ts=ts, ts_source="original",
                             meta={"title": "T", **(meta or {})}),
                    prev_id=prev_id, ingested_at=ING)


class _Resp:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def posted(monkeypatch):
    """Stub urlopen in the radar module; record (url, headers, body, timeout) per request."""
    calls = []

    def fake_urlopen(req, timeout):
        calls.append({"url": req.full_url, "method": req.get_method(),
                      "auth": req.get_header("Authorization"),
                      "ctype": req.get_header("Content-type"),
                      "body": json.loads(req.data), "timeout": timeout})
        return _Resp()

    monkeypatch.setattr(radar.urllib.request, "urlopen", fake_urlopen)
    return calls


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


def test_sync_delivers_no_attachment_from_a_real_export(tmp_path, posted):
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_path(FIX_CLAUDE_CHAT / "attachments.json", source="claude-chat",
                log=log, now=ING)
    attachments = {e.id for e in log.read(0) if e.meta.get("attachment")}
    assert attachments                                       # the fixture has some
    SinkRunner(log, CursorStore(db), radar.RadarSink("http://mini:8765", "radar", api_key="k"),
               sink_name="radar").sync()
    sent = {t["id"] for call in posted for t in call["body"]["turns"]}
    own = {e.id for e in log.read(0) if e.role == "user" and not e.meta.get("attachment")}
    assert sent == own and not sent & attachments
    log.close()


def test_upsert_posts_turns_to_intake_with_bearer(posted):
    sink = radar.RadarSink("http://mini:8765/", "radar", api_key="secret", timeout=7.0)
    turns = [{"id": "a" * 64, "role": "user", "content": "hi", "ts": ING}]
    sink.upsert(turns)
    assert posted == [{"url": "http://mini:8765/intake", "method": "POST",
                       "auth": "Bearer secret", "ctype": "application/json",
                       "body": {"turns": turns}, "timeout": 7.0}]


def test_upsert_skips_a_branch_without_user_turns(posted):
    radar.RadarSink("http://mini:8765", "radar", api_key="k").upsert([])
    assert posted == []


def test_upsert_raises_when_the_radar_refuses(monkeypatch):
    def refuse(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 500, "Internal Server Error", {},
                                     io.BytesIO(b'{"error": "store unavailable"}'))

    monkeypatch.setattr(radar.urllib.request, "urlopen", refuse)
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


def test_sync_delivers_every_user_turn_and_nothing_else(tmp_path, posted):
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_path(FIX_CHATGPT / "forks.json", source="chatgpt", log=log, now=ING)
    SinkRunner(log, CursorStore(db), radar.RadarSink("http://mini:8765", "radar", api_key="k"),
               sink_name="radar").sync()
    sent = [t for call in posted for t in call["body"]["turns"]]
    users = {e.id: e for e in log.read(0) if e.role == "user"}
    assert {t["role"] for t in sent} == {"user"}
    assert {t["id"] for t in sent} == set(users)             # every user turn, by content hash
    assert all(t["content"] == users[t["id"]].content and t["ts"] == users[t["id"]].ts
               for t in sent)
    log.close()


def test_refused_delivery_is_retried_next_sync(tmp_path, monkeypatch):
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_path(FIX_CHATGPT / "linear.json", source="chatgpt", log=log, now=ING)
    (doc_id,) = {e.document_id for e in log.read(0)}
    cur = CursorStore(db)
    sink = radar.RadarSink("http://mini:8765", "radar", api_key="k")

    def refuse(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 500, "Internal Server Error", {},
                                     io.BytesIO(b""))

    monkeypatch.setattr(radar.urllib.request, "urlopen", refuse)
    s1 = SinkRunner(log, cur, sink, sink_name="radar").sync()
    assert s1.n_failed == 1 and cur.failures_get("radar", "radar") == {doc_id}

    delivered = []
    monkeypatch.setattr(radar.urllib.request, "urlopen",
                        lambda req, timeout: delivered.append(req) or _Resp())
    s2 = SinkRunner(log, cur, sink, sink_name="radar").sync()
    assert s2.n_new_events == 0 and s2.n_failed == 0 and len(delivered) == 1
    assert cur.failures_get("radar", "radar") == set()
    log.close(); cur.close()
