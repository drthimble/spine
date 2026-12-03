# tests/test_sink_hindsight.py
import hashlib
import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import replace
from pathlib import Path

import pytest

from spine.branches import Branch, enumerate_branches
from spine import probe
from spine.config import SinkConfig
from spine.log import content_fingerprint
from spine.messages import messages_of
from spine.probe import INVALID_URL, Notice, ProbeError
from spine.schema import RawEvent, finalize
from spine.sink import SINK_BUILDERS, ResolvedSink, hindsight
from spine.sink.base import SinkDocument
from spine.sink.hindsight import BankMissing, HindsightSink, HindsightSummarySink
from spine.sink.render import author_context, render_branch, summary_context
from spine.wiki.chatfile import ChatNotDeliverable, chat_file_body, chat_paths, home_chat_file
from tests.cli_helpers import fake_bank
from tests.helpers import (FakeResponse, answer_probes, auth_follows_redirect, capture_posts,
                           make_event, silent_endpoint)

ING = "2026-06-06T00:00:00+00:00"


# --- upsert and the registered builder ---

@pytest.fixture
def posted(monkeypatch):
    return capture_posts(monkeypatch)


def test_upsert_posts_one_item_to_the_banks_memories_with_bearer(posted):
    sink = HindsightSink("http://h:8888/", "kb", namespace="c/kb", api_key="secret", timeout=7.0)
    sink.upsert(SinkDocument("perplexity:a", "transcript", "Title", "2026-01-01T10:00:00+00:00",
                             ("ai", "homelab")), async_=True)
    assert posted == [{"url": "http://h:8888/v1/default/banks/kb/memories", "method": "POST",
                       "auth": "Bearer secret", "ctype": "application/json",
                       "body": {"async": True, "items": [{
                           "content": "transcript", "document_id": "perplexity:a",
                           "context": "Title", "timestamp": "2026-01-01T10:00:00+00:00",
                           "tags": ["ai", "homelab"]}]},
                       "timeout": 7.0}]


def test_upsert_leaves_out_what_is_empty(posted):
    HindsightSink("http://h", "kb", namespace="c/kb").upsert(
        SinkDocument("perplexity:a", "t", None, None))
    (call,) = posted
    assert call["auth"] is None
    assert call["body"] == {"async": False,
                            "items": [{"content": "t", "document_id": "perplexity:a"}]}
    assert call["timeout"] == 120.0


def test_upsert_raises_when_hindsight_refuses(monkeypatch):
    def refuse(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 500, "Internal Server Error", {},
                                     io.BytesIO(b'{"detail": "store unavailable"}'))

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", refuse)
    with pytest.raises(urllib.error.HTTPError):
        HindsightSink("http://h", "kb", namespace="c/kb").upsert(
            SinkDocument("perplexity:a", "t", None, None))


def test_registered_builder_passes_every_resolved_value(posted):
    resolved = ResolvedSink(SinkConfig(name="h", provider="hindsight", base_url="http://h",
                                       bank="kb", connection="mini", api_key="k", timeout=30.0),
                            author="Ada Example")
    sink = SINK_BUILDERS["hindsight"](resolved, {})
    assert sink.namespace == "mini/kb"          # the cursor's; the API takes the bare bank
    sink.upsert(SinkDocument("perplexity:a", "t", None, None))
    assert (posted[0]["url"], posted[0]["auth"], posted[0]["timeout"]) == \
        ("http://h/v1/default/banks/kb/memories", "Bearer k", 30.0)
    event = finalize(RawEvent(source="perplexity", document_id="perplexity:a", role="user",
                              content="hi", ts="2026-01-01T10:00:00+00:00",
                              ts_source="original", meta={"title": "T"}),
                     prev_id=None, ingested_at=ING)
    branch = Branch(fork_doc_id="perplexity:a", turns=[event])
    (doc,) = sink.render_chat("perplexity:a", [event])
    assert doc.context == author_context("Ada Example", render_branch(branch).context)


def _no_open_operations(fake_urlopen):
    """Wrap a DELETE double: GET .../operations answers with an empty queue (nothing extracting)."""
    def wrapped(req, timeout):
        if req.get_method() == "GET" and "/operations?" in req.full_url:
            return FakeResponse(body=json.dumps({"bank_id": "kb", "total": 0, "limit": 100,
                                                 "offset": 0, "operations": []}).encode("utf-8"))
        return fake_urlopen(req, timeout)
    return wrapped


def test_hindsight_delete_encodes_ids_and_tolerates_404(monkeypatch):
    seen = []

    def fake_urlopen(req, timeout):
        seen.append((req.get_method(), req.full_url))
        if req.full_url.endswith("%23" + "0" * 16):
            raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)
        return FakeResponse()

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", _no_open_operations(fake_urlopen))
    HindsightSink("http://h:1", "kb", namespace="c/kb").delete(
        ["perplexity:abc", "perplexity:abc#" + "0" * 16])
    assert [m for m, _ in seen] == ["DELETE", "DELETE", "DELETE"]
    assert seen[0][1] == "http://h:1/v1/default/banks/kb/documents/perplexity%3Aabc"
    assert seen[1][1].endswith("/documents/perplexity%3Aabc%23" + "0" * 16)
    assert seen[2][1].endswith("/documents/perplexity%3Aabc%23summary")


def test_hindsight_delete_closes_the_error_response(monkeypatch):
    # Keep the errors alive: a garbage-collected HTTPError closes its body on its own, which
    # would hide a missing close().
    errors = []

    def fake_urlopen(req, timeout):
        errors.append(urllib.error.HTTPError(req.full_url, 404, "nf", {},
                                             io.BytesIO(b"not found")))
        raise errors[-1]

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", _no_open_operations(fake_urlopen))
    HindsightSink("http://h:1", "kb", namespace="c/kb").delete(["perplexity:abc", "perplexity:def"])
    assert len(errors) == 4 and all(err.fp.closed for err in errors)    # and both summaries


def test_hindsight_delete_raises_on_server_error(monkeypatch):
    def fake_urlopen(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 500, "err", {}, None)

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", _no_open_operations(fake_urlopen))
    with pytest.raises(RuntimeError, match=r"delete failed for perplexity:abc: HTTP 500"):
        HindsightSink("http://h:1", "kb", namespace="c/kb").delete(["perplexity:abc"])


def test_hindsight_delete_sends_the_api_key(monkeypatch):
    # Both the open-operations check and the DELETE need it (Hindsight answers 401 without).
    headers = []

    def fake_urlopen(req, timeout):
        headers.append((req.get_method(), req.get_header("Authorization")))
        return FakeResponse(204)

    def recording(req, timeout):
        if req.get_method() == "GET":
            headers.append((req.get_method(), req.get_header("Authorization")))
        return _no_open_operations(fake_urlopen)(req, timeout)

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", recording)
    HindsightSink("http://h:1", "kb", namespace="c/kb", api_key="k").delete(["perplexity:abc"])
    assert headers == [("GET", "Bearer k"), ("GET", "Bearer k"), ("DELETE", "Bearer k"),
                       ("DELETE", "Bearer k")]                     # the chat, then its summary


# --- delete waits for open async retains (a retain still running would re-create the document) ---

_DOC = "claude-code:c81dc3d0ae1c14802c53985db4884a15"


def _op(status, document_id, task_type="retain", op_id="f68b7e56-0000-0000-0000-000000000000"):
    # Mirrors one item of Hindsight 1.2.0's OperationsListResponse.operations (OperationResponse).
    return {"id": op_id, "task_type": task_type, "operation_id": op_id,
            "operation_type": task_type, "items_count": 1, "document_id": document_id,
            "filename": None, "mental_model_id": None, "details": None,
            "created_at": "2026-11-11T11:43:24.908739+00:00",
            "updated_at": "2026-11-11T11:43:25.000000+00:00", "status": status,
            "error_message": None, "retry_count": 0, "next_retry_at": None, "progress": None}


def _fake_hindsight(open_ops_by_status, *, page_size=None, total=None, seen=None):
    """urlopen double: GET .../operations?status=S answers with open_ops_by_status[S] (paged by
    `limit`/`offset` like the server), DELETE .../documents/<id> answers 200. Records each call."""
    seen = [] if seen is None else seen

    def fake_urlopen(req, timeout):
        url = urllib.parse.urlsplit(req.full_url)
        seen.append((req.get_method(), req.full_url))
        if req.get_method() == "GET" and url.path.endswith("/operations"):
            q = urllib.parse.parse_qs(url.query)
            ops = open_ops_by_status.get(q["status"][0], [])
            limit = page_size or int(q["limit"][0])
            offset = int(q.get("offset", ["0"])[0])
            return FakeResponse(body=json.dumps({
                "bank_id": "kb", "total": len(ops) if total is None else total, "limit": limit,
                "offset": offset, "operations": ops[offset:offset + limit]}).encode("utf-8"))
        assert req.get_method() == "DELETE", req.full_url
        return FakeResponse()

    return fake_urlopen, seen


@pytest.mark.parametrize("status", ["pending", "processing"])
def test_hindsight_delete_refuses_while_a_retain_for_a_branch_is_open(monkeypatch, status):
    # Break caught: deleting before Hindsight finished extracting -> 404 now, document back later.
    # An async retain shows up as a batch_retain parent and a retain child (seen live).
    branch = _DOC + "#aab0ab865de2e386"
    fake, seen = _fake_hindsight({status: [
        _op(status, branch, task_type="batch_retain", op_id="c31f0db6-0000-0000-0000-000000000000"),
        _op(status, branch, task_type="retain", op_id="f68b7e56-0000-0000-0000-000000000000")]})
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake)
    with pytest.raises(RuntimeError) as err:
        HindsightSink("http://h:1", "kb", namespace="c/kb").delete([_DOC, branch])
    message = str(err.value)
    assert message.startswith(f"Hindsight still has open operations for {branch} (")
    assert f"retain f68b7e56-0000-0000-0000-000000000000 {status}" in message   # cancellable by hand
    assert f"batch_retain c31f0db6-0000-0000-0000-000000000000 {status}" in message
    assert [m for m, _ in seen if m == "DELETE"] == []          # nothing deleted, the re-run does it


def test_hindsight_delete_proceeds_when_open_operations_concern_other_documents(monkeypatch):
    # Break caught: any open operation in the bank (another chat, a consolidation) blocks deletes.
    fake, seen = _fake_hindsight({
        "pending": [_op("pending", "claude-code:other")],
        "processing": [_op("processing", None, task_type="consolidation")]})
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake)
    HindsightSink("http://h:1", "kb", namespace="c/kb").delete([_DOC])
    assert [u for m, u in seen if m == "DELETE"] == [
        "http://h:1/v1/default/banks/kb/documents/claude-code%3Ac81dc3d0ae1c14802c53985db4884a15",
        "http://h:1/v1/default/banks/kb/documents/claude-code%3Ac81dc3d0ae1c14802c53985db4884a15"
        "%23summary"]


def test_hindsight_delete_ignores_finished_operations_even_if_the_filter_is_ignored(monkeypatch):
    # Break caught: trusting the server-side status filter; a completed retain must not block.
    fake, seen = _fake_hindsight({"pending": [_op("completed", _DOC)],
                                  "processing": [_op("failed", _DOC)]})
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake)
    HindsightSink("http://h:1", "kb", namespace="c/kb").delete([_DOC])
    assert [m for m, _ in seen if m == "DELETE"] == ["DELETE", "DELETE"]


def test_hindsight_delete_finds_an_open_retain_on_a_later_page(monkeypatch):
    # Break caught: reading only the first page of a long queue.
    queue = [_op("pending", f"claude-code:other{i}") for i in range(5)] + [_op("pending", _DOC)]
    fake, seen = _fake_hindsight({"pending": queue}, page_size=2)
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake)
    with pytest.raises(RuntimeError, match="open operations for"):
        HindsightSink("http://h:1", "kb", namespace="c/kb").delete([_DOC])
    assert [m for m, _ in seen if m == "DELETE"] == []


def test_hindsight_delete_fails_loud_when_operations_cannot_be_listed(monkeypatch):
    # Break caught: swallowing the error and deleting blind (the async race comes back silently).
    # The error is kept alive so a missing close() is not hidden by garbage collection.
    seen, errors = [], []

    def fake_urlopen(req, timeout):
        seen.append(req.get_method())
        errors.append(urllib.error.HTTPError(req.full_url, 500, "err", {}, io.BytesIO(b"boom")))
        raise errors[-1]

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(RuntimeError, match=r"cannot list open operations: HTTP 500"):
        HindsightSink("http://h:1", "kb", namespace="c/kb").delete([_DOC])
    assert "DELETE" not in seen
    assert errors and all(err.fp.closed for err in errors)


def test_hindsight_delete_before_the_bank_exists_is_done(monkeypatch):
    """Hindsight answers 404 "Bank '<bank>' not found" to the operations listing of a bank it
    has not created yet (its first retain does): nothing is open, so the DELETEs run (and their
    404s count as done). The user-reported bug: `spine reject` before the first delivery ended
    with rc 2 "cannot list open operations: HTTP 404"."""
    seen, errors = [], []

    def fake_urlopen(req, timeout):
        seen.append(req.get_method())
        errors.append(urllib.error.HTTPError(req.full_url, 404, "Not Found", {},
                                             io.BytesIO(b'{"detail": "Bank \'kb\' not found"}')))
        raise errors[-1]

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    HindsightSink("http://h:1", "kb", namespace="c/kb").delete([_DOC])
    assert seen == ["GET", "DELETE", "DELETE"]      # pending ends it: the bank is not there
    assert all(err.fp.closed for err in errors)


@pytest.mark.parametrize("body", [b'{"detail": "Not Found"}', b"not found", b"", None],
                         ids=["route", "text", "empty", "no-body"])
def test_hindsight_delete_fails_loud_on_another_404_of_the_operations(monkeypatch, body):
    # Break caught: a wrong base_url (FastAPI's {"detail": "Not Found"} for a path it has no
    # route for) read as "no bank yet", so the delete would run blind.
    seen, errors = [], []

    def fake_urlopen(req, timeout):
        seen.append(req.get_method())
        errors.append(urllib.error.HTTPError(req.full_url, 404, "Not Found", {},
                                             None if body is None else io.BytesIO(body)))
        raise errors[-1]

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(RuntimeError, match=r"^cannot list open operations: HTTP 404$"):
        HindsightSink("http://h:1", "kb", namespace="c/kb").delete([_DOC])
    assert seen == ["GET"]
    assert all(err.fp is None or err.fp.closed for err in errors)


@pytest.mark.parametrize("body", [
    b'{"bank_id": "kb", "total": 1, "limit": 100, "offset": 0, "operations": null}',
    b'{"bank_id": "kb", "total": 1, "limit": 100, "offset": 0}',
    b'{"bank_id": "kb", "total": null, "limit": 100, "offset": 0, "operations": []}',
    b'{"bank_id": "kb", "limit": 100, "offset": 0, "operations": []}',
    b'[]',
    b'<html>proxy error</html>',
])
def test_hindsight_delete_fails_loud_on_an_unexpected_operations_response(monkeypatch, body):
    # Break caught: reading a renamed/missing field as "nothing open" and deleting blind
    # (e.g. after a Hindsight upgrade), or a crash message that does not say where it came from.
    seen = []

    def fake_urlopen(req, timeout):
        seen.append(req.get_method())
        return FakeResponse(body=body)

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(RuntimeError, match=r"cannot list open operations: unexpected response"):
        HindsightSink("http://h:1", "kb", namespace="c/kb").delete([_DOC])
    assert "DELETE" not in seen


def test_hindsight_delete_stops_paging_on_an_empty_page_when_total_is_stale(monkeypatch):
    # Break caught: looping forever when operations finished between pages and `total` still
    # counts them (the server serves fewer than it announced).
    fake, seen = _fake_hindsight({"pending": [_op("pending", "claude-code:other")]}, total=5)
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake)
    HindsightSink("http://h:1", "kb", namespace="c/kb").delete([_DOC])
    assert [m for m, _ in seen].count("GET") <= 4 and [m for m, _ in seen][-1] == "DELETE"


def test_hindsight_delete_also_removes_each_chats_summary_once(monkeypatch):
    # Break caught: a bank switched from content = "summary" to "chat" keeps `<chat>#summary`
    # readable after `spine delete`/`spine reject` reported success. The given ids come first,
    # then one summary per chat (the part before the first `#`), each id once.
    fake, seen = _fake_hindsight({})
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake)
    HindsightSink("http://h:1", "kb", namespace="c/kb").delete(
        ["a:1", "a:1#0123456789abcdef", "b:2", "b:2#summary", "a:1#fedcba9876543210"])
    assert [urllib.parse.unquote(u.rsplit("/", 1)[1]) for m, u in seen if m == "DELETE"] == [
        "a:1", "a:1#0123456789abcdef", "b:2", "b:2#summary", "a:1#fedcba9876543210",
        "a:1#summary"]


def test_hindsight_delete_waits_for_an_open_retain_of_a_chats_summary(monkeypatch):
    # The open-operations check covers the summary ids too: a retain of `<chat>#summary` still
    # running would write it back after the DELETE.
    fake, seen = _fake_hindsight({"processing": [_op("processing", _DOC + "#summary")]})
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake)
    with pytest.raises(RuntimeError, match=rf"open operations for {_DOC}#summary "):
        HindsightSink("http://h:1", "kb", namespace="c/kb").delete([_DOC])
    assert [m for m, _ in seen if m == "DELETE"] == []


# --- content = "summary": one document per chat, the home wiki's chat file without front matter ---

_CHAT = "claude-chat:abc"
_TITLE = "the chat's title"


def _chat_events():
    """A chat with two branches (the assistant's answer has two follow-ups), titled _TITLE."""
    q = make_event(_CHAT, "Wie richte ich Caddy ein?", ts="2026-03-01T10:00:00+00:00",
                   meta={"title": _TITLE}, source="claude-chat")
    a = make_event(_CHAT, "So.", q.id, role="assistant", ts="2026-03-01T10:01:00+00:00",
                   source="claude-chat")
    b1 = make_event(_CHAT, "Und mit TLS?", a.id, ts="2026-03-02T09:00:00+00:00",
                    source="claude-chat")
    b2 = make_event(_CHAT, "Und ohne?", a.id, ts="2026-03-01T11:00:00+00:00",
                    source="claude-chat")
    events = [q, a, b1, b2]
    assert len(enumerate_branches(events)) == 2
    return events


def _home_file(home, events, *, content_fp=None, body="# Caddy\r\n\r\nSummary text.  \r\n",
               author="spine:Ada"):
    """Write the home wiki's chat file of the chat of `events` (for their current state unless
    `content_fp` says otherwise; spine's, `author`, unless that names a person) under its first
    name; returns its text."""
    if content_fp is None:
        content_fp = content_fingerprint([event.id for event in events])
    text = (f'---\r\nauthor: "{author}"\r\nchat_id: "{_CHAT}"\r\nchat_date: "2026-03-01"\r\n'
            f'content_fingerprint: "{content_fp}"\r\ntopics: []\r\n---\r\n\r\n{body}')
    path = home / chat_paths(_CHAT, min(event.ts for event in events))[0]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return text


def test_summary_render_chat_sends_the_home_files_body_once_per_chat(tmp_path):
    events = _chat_events()
    home_text = _home_file(tmp_path, events)
    sink = HindsightSummarySink("http://h", "team", namespace="c/team", home=tmp_path)
    (doc,) = sink.render_chat(_CHAT, events, ("garden",))
    assert doc == SinkDocument("claude-chat:abc#summary", chat_file_body(home_text),
                               summary_context(None, _TITLE),
                               max(e.ts for e in events), ("garden",))
    assert doc.content == "# Caddy\n\nSummary text.\n"
    assert doc.timestamp == "2026-03-02T09:00:00+00:00"


def test_summary_render_chat_names_the_author_in_the_context(tmp_path):
    events = _chat_events()
    _home_file(tmp_path, events)
    sink = HindsightSummarySink("http://h", "team", namespace="c/team", home=str(tmp_path),
                                author="Ada")
    (doc,) = sink.render_chat(_CHAT, events)
    assert doc.context == summary_context("Ada", _TITLE) and doc.tags == ()


@pytest.mark.parametrize("state", ["missing", "older", "unreadable"])
def test_summary_render_chat_raises_while_the_home_wiki_lacks_the_current_file(tmp_path, state):
    events = _chat_events()
    if state == "older":
        _home_file(tmp_path, events, content_fp="0" * 16)
    elif state == "unreadable":
        _home_file(tmp_path, events)
        path = tmp_path / chat_paths(_CHAT, min(event.ts for event in events))[0]
        path.write_bytes(b"no front matter\n")
    sink = HindsightSummarySink("http://h", "team", namespace="c/team", home=tmp_path)
    with pytest.raises(RuntimeError, match=r"^claude-chat:abc: ") as err:
        sink.render_chat("claude-chat:abc", events)
    reason = home_chat_file(tmp_path, _CHAT, events)[1]
    assert str(err.value) == f"{_CHAT}: {reason}"
    assert messages_of(err.value) == reason.messages         # the runner keeps the code


def test_summary_render_chat_never_sends_a_home_file_a_person_adopted(tmp_path):
    """The home wiki's chat file is a person's: the summary sink never sends it
    (ChatNotDeliverable, which the runner names once instead of retrying)."""
    events = _chat_events()
    _home_file(tmp_path, events, author="Ada Example")
    sink = HindsightSummarySink("http://h", "team", namespace="c/team", home=tmp_path)
    with pytest.raises(ChatNotDeliverable) as err:
        sink.render_chat(_CHAT, events)
    assert [m.code for m in messages_of(err.value)] == ["chat_file.not_spines"]


def test_summary_render_chat_of_no_events_is_empty(tmp_path):
    sink = HindsightSummarySink("http://h", "team", namespace="c/team", home=tmp_path)
    assert sink.render_chat(_CHAT, []) == []


def test_summary_sink_requires_the_enrichment_and_takes_the_constructors_defaults(tmp_path,
                                                                                   posted):
    sink = HindsightSummarySink("http://h", "team", namespace="c/team", home=tmp_path)
    assert sink.enrichment == "required" and sink.home == tmp_path
    assert sink.namespace == "c/team"
    sink.upsert(SinkDocument("x:1#summary", "s", None, None))
    assert (posted[0]["url"], posted[0]["auth"], posted[0]["timeout"]) == \
        ("http://h/v1/default/banks/team/memories", None, 120.0)


def test_summary_delete_removes_the_chats_branch_documents_and_its_summary_once(monkeypatch):
    # Break caught: a bank switched from content = "chat" to "summary" keeps the chat's
    # transcripts readable after `spine delete`/`spine reject` reported success.
    seen = []

    def fake_urlopen(req, timeout):
        seen.append((req.get_method(), req.full_url))
        if req.full_url.endswith("%23summary"):          # never delivered: done all the same
            raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)
        return FakeResponse()

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", _no_open_operations(fake_urlopen))
    HindsightSummarySink("http://h:1", "team", namespace="c/team", home="/w").delete(
        ["claude-chat:abc", "claude-chat:abc#0123456789abcdef"])
    base = "http://h:1/v1/default/banks/team/documents/claude-chat%3Aabc"
    assert seen == [("DELETE", base), ("DELETE", base + "%230123456789abcdef"),
                    ("DELETE", base + "%23summary")]


@pytest.mark.parametrize("open_id", ["claude-chat:abc#summary", "claude-chat:abc"])
def test_summary_delete_waits_for_an_open_retain_of_any_of_the_chats_documents(monkeypatch,
                                                                               open_id):
    # The check for open operations is HindsightSink's, for the summary and the transcripts.
    fake, seen = _fake_hindsight({"pending": [_op("pending", open_id)]})
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake)
    with pytest.raises(RuntimeError, match=rf"open operations for {open_id} "):
        HindsightSummarySink("http://h:1", "team", namespace="c/team", home="/w").delete(
            ["claude-chat:abc"])
    assert [m for m, _ in seen if m == "DELETE"] == []


def test_extracting_lists_the_documents_of_open_operations_across_pages(monkeypatch):
    # Break caught: an async summary showed its old hash while Hindsight extracted it, so the
    # correction pass sent it again, run after run.
    fake, seen = _fake_hindsight({
        "pending": [_op("pending", f"x:{i}#summary", op_id=f"p{i}") for i in range(3)],
        "processing": [_op("processing", "y:1#summary", op_id="q1"),
                       _op("completed", "z:1#summary", op_id="q2"),   # a server ignoring status
                       _op("processing", None, op_id="q3")]},        # no document: left out
        page_size=2)
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake)
    sink = HindsightSink("http://h:1", "team", namespace="c/team")
    assert sink.extracting() == {"x:0#summary", "x:1#summary", "x:2#summary", "y:1#summary"}
    assert [m for m, _ in seen] == ["GET"] * 4
    assert seen[0][1].startswith("http://h:1/v1/default/banks/team/operations?status=pending")


def test_extracting_of_a_bank_not_created_yet_is_empty(monkeypatch):
    def fake_urlopen(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {},
                                     io.BytesIO(b'{"detail": "Bank \'team\' not found"}'))

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    assert _summary_sink().extracting() == set()


def test_extracting_fails_loud_on_another_error(monkeypatch):
    def fake_urlopen(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 500, "boom", {}, io.BytesIO(b"x"))

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(RuntimeError, match=r"^cannot list open operations: HTTP 500$"):
        _summary_sink().extracting()


def _fake_documents(items, *, total=None, seen=None):
    """urlopen double: GET .../documents?limit&offset answers with that page of `items` (paged
    like the server), `total` their number unless given. Records each URL in `seen`."""
    seen = [] if seen is None else seen

    def fake_urlopen(req, timeout):
        url = urllib.parse.urlsplit(req.full_url)
        seen.append(req.full_url)
        assert req.get_method() == "GET" and url.path.endswith("/documents"), req.full_url
        q = urllib.parse.parse_qs(url.query)
        limit, offset = int(q["limit"][0]), int(q["offset"][0])
        return FakeResponse(body=json.dumps({
            "items": items[offset:offset + limit],
            "total": len(items) if total is None else total}).encode("utf-8"))

    return fake_urlopen, seen


def _summary_sink(**kwargs):
    return HindsightSummarySink("http://h:1", "team", namespace="c/team", home="/w", **kwargs)


def test_delivered_lists_the_summary_documents_with_their_hash_across_pages(monkeypatch):
    others = [{"id": f"y:{i}#summary", "content_hash": f"h{i}"} for i in range(150)]
    items = others[:120] + [
        {"id": "x:1#summary", "content_hash": "abc", "text_length": 12},
        {"id": "x:1", "content_hash": "transcript"},
        {"id": "x:1#0123456789abcdef", "content_hash": "branch"},
        {"id": "x:2#summary", "content_hash": None}] + others[120:]
    fake, seen = _fake_documents(items)
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake)
    delivered = _summary_sink().delivered()
    assert delivered == {"x:1": "abc", "x:2": ""} | {f"y:{i}": f"h{i}" for i in range(150)}
    assert seen == [f"http://h:1/v1/default/banks/team/documents?limit=100&offset={offset}"
                    for offset in (0, 100)]


def test_delivered_sends_the_api_key(monkeypatch):
    headers = []

    def fake_urlopen(req, timeout):
        headers.append((req.get_header("Authorization"), timeout))
        return FakeResponse(body=b'{"items": [], "total": 0}')

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    assert _summary_sink(api_key="k", timeout=9.0).delivered() == {}
    assert headers == [("Bearer k", 9.0)]


def test_the_api_key_does_not_follow_a_redirect(monkeypatch):
    seen = []

    def fake_urlopen(req, timeout):
        seen.append(req)
        return FakeResponse(body=b'{"items": [], "total": 0}')

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    assert _summary_sink(api_key="k").delivered() == {}
    assert seen[0].get_header("Authorization") == "Bearer k"
    assert not auth_follows_redirect(seen[0])


def test_delivered_stops_on_an_empty_page_when_total_is_stale(monkeypatch):
    fake, seen = _fake_documents([{"id": "x:1#summary", "content_hash": "abc"}], total=5)
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake)
    assert _summary_sink().delivered() == {"x:1": "abc"}
    assert len(seen) == 2


def test_delivered_of_a_bank_not_created_yet_is_empty(monkeypatch):
    errors = []

    def fake_urlopen(req, timeout):
        errors.append(urllib.error.HTTPError(req.full_url, 404, "Not Found", {},
                                             io.BytesIO(b'{"detail": "Bank \'team\' not found"}')))
        raise errors[-1]

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    assert _summary_sink().delivered() == {}
    assert len(errors) == 1 and errors[0].fp.closed


@pytest.mark.parametrize("body", [b'{"detail": "Not Found"}', b"not found", b"", None],
                         ids=["route", "text", "empty", "no-body"])
def test_delivered_fails_loud_on_another_404(monkeypatch, body):
    # Break caught: a wrong base_url read as an empty bank, so every summary is sent again.
    errors = []

    def fake_urlopen(req, timeout):
        errors.append(urllib.error.HTTPError(req.full_url, 404, "Not Found", {},
                                             None if body is None else io.BytesIO(body)))
        raise errors[-1]

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(RuntimeError, match=r"^cannot list the bank's documents: HTTP 404$"):
        _summary_sink().delivered()
    assert len(errors) == 1 and (errors[0].fp is None or errors[0].fp.closed)


def test_delivered_of_a_bank_deleted_while_it_is_listed_is_empty(monkeypatch):
    """A 404 on a later page: the bank was deleted meanwhile, and a deleted bank holds nothing."""
    first = json.dumps({"items": [{"id": f"y:{i}#summary", "content_hash": "h"}
                                  for i in range(100)], "total": 150}).encode("utf-8")
    seen = []

    def fake_urlopen(req, timeout):
        seen.append(req.full_url)
        if len(seen) == 1:
            return FakeResponse(body=first)
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {},
                                     io.BytesIO(b'{"detail": "Bank \'team\' not found"}'))

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    assert _summary_sink().delivered() == {}
    assert len(seen) == 2 and seen[1].endswith("offset=100")


@pytest.mark.parametrize("body", [
    b"<html>proxy</html>",
    b'{"items": "x", "total": 1}',
    b'{"items": []}',
    b'{"items": [], "total": true}',
    b'{"items": [{"content_hash": "abc"}], "total": 1}',
    b'{"items": [{"id": 1, "content_hash": "abc"}], "total": 1}',
    b'{"items": ["x:1#summary"], "total": 1}',
    b'[]',
])
def test_delivered_fails_loud_on_unexpected_response(monkeypatch, body):
    monkeypatch.setattr(hindsight.urllib.request, "urlopen",
                        lambda req, timeout: FakeResponse(body=body))
    with pytest.raises(RuntimeError,
                       match=r"^cannot list the bank's documents: unexpected response$"):
        _summary_sink().delivered()


def test_delivered_fails_loud_on_http_error(monkeypatch):
    errors = []

    def fake_urlopen(req, timeout):
        errors.append(urllib.error.HTTPError(req.full_url, 500, "err", {}, io.BytesIO(b"boom")))
        raise errors[-1]

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(RuntimeError, match=r"^cannot list the bank's documents: HTTP 500$"):
        _summary_sink().delivered()
    assert len(errors) == 1 and errors[0].fp.closed


_SUMMARY_DOC = SinkDocument("claude-chat:abc#summary", "# Caddy\n\nSummary text.\n",
                            "Summary of …", "2026-03-02T09:00:00+00:00", ("garden",))


def _fake_document(status=200, body=None, *, seen):
    """urlopen double: GET .../documents/<id> answers `body` (JSON) with `status`, a 404 or
    another error status as HTTPError. Records (method, url, auth) in `seen`."""
    def fake_urlopen(req, timeout):
        seen.append((req.get_method(), req.full_url, req.get_header("Authorization")))
        raw = json.dumps(body).encode("utf-8") if not isinstance(body, bytes) else body
        if status != 200:
            raise urllib.error.HTTPError(req.full_url, status, "err", {}, io.BytesIO(raw))
        return FakeResponse(body=raw)
    return fake_urlopen


def test_outdated_is_false_for_the_same_hash_without_a_request(monkeypatch):
    requests = []
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", _fake_document(seen=requests))
    doc = _SUMMARY_DOC
    assert _summary_sink().outdated(doc, hashlib.sha256(doc.content.encode()).hexdigest()) is False
    assert requests == []


def test_outdated_compares_original_text_when_hash_differs(monkeypatch):
    doc, seen = _SUMMARY_DOC, []
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", _fake_document(
        body={"id": doc.document_id, "original_text": doc.content.rstrip("\n")}, seen=seen))
    assert _summary_sink(api_key="k").outdated(doc, "other") is False
    assert seen == [("GET", "http://h:1/v1/default/banks/team/documents/"
                            "claude-chat%3Aabc%23summary", "Bearer k")]
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", _fake_document(
        body={"original_text": doc.content.replace("\n", "\r\n") + "  \r\n"}, seen=seen))
    assert _summary_sink().outdated(doc, "other") is False      # CRLF and trimmed: the same
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", _fake_document(
        body={"original_text": "# Caddy\n\nAnother summary.\n"}, seen=seen))
    assert _summary_sink().outdated(doc, "other") is True


def test_outdated_ignores_the_control_characters_hindsight_drops(monkeypatch):
    """Hindsight stores a document without its control characters (a form feed a chat quoted:
    seen on the Mac Mini, 2026-11-28): the copy that lacks them is the same, or the correction
    pass would send the summary again on every run. Line breaks and tabs still count, and so
    does any other change."""
    doc = replace(_SUMMARY_DOC, content="# Caddy\n\nForm feed `\x0c` and a NUL \x00 here.\n")
    seen = []
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", _fake_document(
        body={"original_text": "# Caddy\n\nForm feed `` and a NUL  here.\n"}, seen=seen))
    assert _summary_sink().outdated(doc, "other") is False
    for stored in ("# Caddy\n\nForm feed `` and a NUL  there.\n",       # another word
                   "# Caddy Form feed `` and a NUL  here.\n"):           # the line breaks gone
        monkeypatch.setattr(hindsight.urllib.request, "urlopen", _fake_document(
            body={"original_text": stored}, seen=seen))
        assert _summary_sink().outdated(doc, "other") is True
    tabbed = replace(_SUMMARY_DOC, content="# Caddy\n\na\tb\n")
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", _fake_document(
        body={"original_text": "# Caddy\n\nab\n"}, seen=seen))
    assert _summary_sink().outdated(tabbed, "other") is True              # a tab is text


def test_outdated_knows_hindsights_hash_of_a_text_with_control_characters(monkeypatch):
    """Hindsight hashes the text it stores (its sanitize_text: C0 controls but tab, LF and CR,
    DEL, lone surrogates removed): that hash matches without a request."""
    requests = []
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", _fake_document(seen=requests))
    doc = replace(_SUMMARY_DOC, content="# Caddy\n\nA\x0c B\x7f C\x01\ud800 D\tE\r\n")
    stored = "# Caddy\n\nA B C D\tE\r\n"
    assert _summary_sink().outdated(doc, hashlib.sha256(stored.encode()).hexdigest()) is False
    assert requests == []


def test_outdated_is_true_for_a_document_gone_meanwhile(monkeypatch):
    seen = []
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", _fake_document(
        404, {"detail": "Document not found"}, seen=seen))
    assert _summary_sink().outdated(_SUMMARY_DOC, "other") is True


@pytest.mark.parametrize("body", [{"id": "x"}, {"original_text": None}, {"original_text": 1}])
def test_outdated_is_true_without_an_original_text(monkeypatch, body):
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", _fake_document(body=body, seen=[]))
    assert _summary_sink().outdated(_SUMMARY_DOC, "other") is True


@pytest.mark.parametrize("body", [b"<html>proxy</html>", [], "text", None])
def test_outdated_fails_loud_on_unexpected_response(monkeypatch, body):
    """A 200 that is not a JSON object (a proxy's page): a broken path to Hindsight must not
    send the document again on every run, so it raises (the runner retries the chat)."""
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", _fake_document(body=body, seen=[]))
    with pytest.raises(RuntimeError, match=r"^cannot read claude-chat:abc#summary from the "
                                           r"bank: unexpected response$"):
        _summary_sink().outdated(_SUMMARY_DOC, "other")


def test_outdated_fails_loud_on_http_error(monkeypatch):
    errors = []

    def fake_urlopen(req, timeout):
        errors.append(urllib.error.HTTPError(req.full_url, 502, "err", {}, io.BytesIO(b"bad")))
        raise errors[-1]

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(RuntimeError,
                       match=r"^cannot read claude-chat:abc#summary from the bank: HTTP 502$"):
        _summary_sink().outdated(_SUMMARY_DOC, "other")
    assert errors[0].fp.closed


def test_builder_builds_the_summary_sink_for_content_summary():
    resolved = ResolvedSink(SinkConfig(name="team", provider="hindsight", base_url="http://h",
                                       bank="team", connection="mini", content="summary"),
                            author="Ada", home=SinkConfig(name="wiki", provider="wiki", repo="/w"))
    sink = SINK_BUILDERS["hindsight"](resolved, {})
    assert isinstance(sink, HindsightSummarySink) and sink.home == Path("/w")
    assert sink.namespace == "mini/team" and sink._author == "Ada"
    for content in (None, "chat"):
        plain = SINK_BUILDERS["hindsight"](ResolvedSink(replace(resolved.config, content=content),
                                                        author="Ada"), {})
        assert type(plain) is HindsightSink and getattr(plain, "home", None) is None


# --- probe: a read-only, bounded check of the bank ---

KEY = "hs-very-secret-key"
LISTING = json.dumps({"items": [{"id": "x:1#summary"}], "total": 42}).encode("utf-8")
NO_BANK = b'{"detail": "Bank \'team\' not found"}'


@pytest.fixture
def short_probe(monkeypatch):
    monkeypatch.setattr(probe, "PROBE_TIMEOUT", 0.2)


@pytest.mark.parametrize("make", [
    lambda: HindsightSink("http://h:8888/", "team", namespace="c/team", api_key=KEY,
                          timeout=120.0),
    lambda: HindsightSummarySink("http://h:8888/", "team", namespace="c/team", home="/w",
                                 api_key=KEY),
], ids=["chat", "summary"])
def test_probe_lists_one_document_with_the_key_and_the_probe_timeout(monkeypatch, short_probe,
                                                                     make):
    calls = answer_probes(monkeypatch, 200, LISTING)
    finding = make().probe()
    assert finding == "bank reachable (42 documents)" and not isinstance(finding, Notice)
    assert [(c["method"], c["url"], c["auth"], c["timeout"]) for c in calls] == \
        [("GET", "http://h:8888/v1/default/banks/team/documents?limit=1&offset=0",
          f"Bearer {KEY}", 0.2)]


def test_probe_of_a_bank_not_created_yet(monkeypatch, short_probe):
    calls = answer_probes(monkeypatch, 404, NO_BANK)
    finding = HindsightSink("http://h", "team", namespace="c/team").probe()
    assert finding == ("bank team does not exist yet: the first delivery creates it with "
                       "Hindsight's default settings (no missions, entity labels or directives); "
                       "import its template first, or set create_bank = false")
    assert isinstance(finding, Notice)                 # spine check shows it as warn
    assert calls[0]["auth"] is None and calls[0]["error"].fp.closed


def test_probe_of_a_missing_bank_fails_when_the_sink_may_not_create_it(monkeypatch, short_probe):
    answer_probes(monkeypatch, 404, NO_BANK)
    sink = HindsightSink("http://h", "team", namespace="c/team", create_bank=False)
    with pytest.raises(ProbeError, match=r"^bank team does not exist \(create_bank = false\): "
                                         r"every sync skips this sink until it is created$"):
        sink.probe()


# -- ready: before a sync writes, a sink that may not create its bank checks that it exists ----

def test_ready_asks_nothing_when_the_sink_may_create_its_bank(monkeypatch):
    bank = fake_bank(monkeypatch)
    HindsightSink("http://h", "team", namespace="c/team").ready()
    assert bank.requests == []


def test_ready_passes_when_the_bank_exists(monkeypatch):
    bank = fake_bank(monkeypatch)
    bank.docs["team"] = {}
    HindsightSink("http://h", "team", namespace="c/team", create_bank=False).ready()
    assert bank.requests == [("GET", "http://h/v1/default/banks/team/documents?limit=1&offset=0")]


def test_ready_refuses_a_missing_bank_the_sink_may_not_create(monkeypatch):
    bank = fake_bank(monkeypatch)
    sink = HindsightSink("http://h", "team", namespace="c/team", create_bank=False)
    with pytest.raises(BankMissing, match=r"^bank team does not exist \(create_bank = false\): "
                                          r"create it in Hindsight first, e.g. import its "
                                          r"template$"):
        sink.ready()
    assert [method for method, _ in bank.requests] == ["GET"]     # nothing posted


def test_ready_raises_when_the_bank_cannot_be_listed(monkeypatch):
    def refuse(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b""))

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    sink = HindsightSink("http://h", "team", namespace="c/team", create_bank=False)
    with pytest.raises(RuntimeError, match=r"^cannot list the bank's documents: HTTP 401$"):
        sink.ready()


@pytest.mark.parametrize("body", [b'{"detail": "Not Found"}', b"not found", b""],
                         ids=["route", "text", "empty"])
def test_probe_fails_on_another_404(monkeypatch, short_probe, body):
    """A 404 that is not Hindsight's missing bank, e.g. from a wrong base_url."""
    calls = answer_probes(monkeypatch, 404, body)
    with pytest.raises(ProbeError, match=r"^Hindsight answered HTTP 404$"):
        HindsightSink("http://h", "team", namespace="c/team").probe()
    assert calls[0]["error"].fp.closed


@pytest.mark.parametrize("status", [401, 403])
def test_probe_fails_when_hindsight_refuses_the_key(monkeypatch, short_probe, status):
    calls = answer_probes(monkeypatch, status, b'{"detail": "invalid token"}')
    with pytest.raises(ProbeError, match=rf"^Hindsight refused the key \(HTTP {status}\)$"):
        HindsightSink("http://h", "team", namespace="c/team", api_key=KEY).probe()
    assert calls[0]["error"].fp.closed


def test_probe_fails_on_another_http_status(monkeypatch, short_probe):
    calls = answer_probes(monkeypatch, 500, b"store unavailable")
    with pytest.raises(ProbeError, match=r"^Hindsight answered HTTP 500$"):
        HindsightSink("http://h", "team", namespace="c/team").probe()
    assert calls[0]["error"].fp.closed


@pytest.mark.parametrize("body", [b"<html>proxy</html>", b'{"items": []}', b'{"total": true}',
                                  b"[]"], ids=["html", "no-total", "bool-total", "list"])
def test_probe_fails_on_an_answer_that_is_no_document_listing(monkeypatch, short_probe, body):
    answer_probes(monkeypatch, 200, body)
    with pytest.raises(ProbeError, match=r"^Hindsight's answer is no document listing$"):
        HindsightSink("http://h", "team", namespace="c/team").probe()


def test_probe_fails_with_the_reason_when_hindsight_cannot_be_reached(monkeypatch, short_probe):
    def fake_urlopen(req, timeout):
        raise urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(ProbeError, match=r"^\[Errno 61\] Connection refused$"):
        HindsightSink("http://h", "team", namespace="c/team").probe()


@pytest.mark.parametrize("base_url", ["h:8888", "http://user:s3cret@h:8888"],
                         ids=["no-scheme", "userinfo"])
def test_probe_fails_on_an_invalid_base_url_without_repeating_it(monkeypatch, short_probe,
                                                                  base_url):
    calls = answer_probes(monkeypatch, 200, LISTING)
    with pytest.raises(ProbeError) as exc_info:
        HindsightSink(base_url, "team", namespace="c/team", api_key=KEY).probe()
    assert str(exc_info.value) == INVALID_URL and calls == []
    assert "s3cret" not in str(exc_info.value)


def test_probe_times_out_on_a_silent_endpoint(short_probe):
    with silent_endpoint() as base_url:
        start = time.monotonic()
        with pytest.raises(ProbeError, match="timed out"):
            HindsightSink(base_url, "team", namespace="c/team", api_key=KEY).probe()
        assert time.monotonic() - start < 2


@pytest.mark.parametrize("status, body", [
    (200, LISTING), (200, b"not json"), (404, NO_BANK), (404, b""), (401, b""), (403, b""),
    (500, f"echo: Authorization: Bearer {KEY}".encode()),
], ids=["listing", "no-listing", "no-bank", "other-404", "401", "403", "500-echoing-the-key"])
def test_probe_messages_hold_no_key(monkeypatch, short_probe, status, body):
    answer_probes(monkeypatch, status, body)
    try:
        message = HindsightSink("http://h", "team", namespace="c/team", api_key=KEY).probe()
    except ProbeError as exc:
        message = str(exc)
    assert KEY not in message and "Bearer" not in message and "Authorization" not in message


def test_error_body_reads_at_most_the_limit():
    """A 404 page of a proxy in front of a wrong base_url can be large: only the start of it is
    read, enough for Hindsight's `detail`."""
    from spine.sink import hindsight
    body = io.BytesIO(b"x" * (hindsight._ERROR_BODY_LIMIT + 1000))
    exc = urllib.error.HTTPError("http://h/x", 404, "Not Found", {}, body)
    assert len(hindsight._error_body(exc)) == hindsight._ERROR_BODY_LIMIT
    assert body.closed
