# tests/test_sink_hindsight.py
import io
import json
import urllib.error
import urllib.parse

import pytest

from spine.branches import Branch
from spine.config import SinkConfig
from spine.schema import RawEvent, finalize
from spine.sink import SINK_BUILDERS, ResolvedSink, hindsight
from spine.sink.base import SinkDocument
from spine.sink.hindsight import HindsightSink
from spine.sink.render import author_context, render_branch

ING = "2026-06-06T00:00:00+00:00"


class _Resp:
    def __init__(self, status=200):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _JsonResp(_Resp):
    def __init__(self, payload):
        super().__init__(200)
        self._body = json.dumps(payload).encode("utf-8")

    def read(self, *args):
        return self._body


# --- upsert and the registered builder ---

@pytest.fixture
def posted(monkeypatch):
    """Stub urlopen in the hindsight module; record (url, headers, body, timeout) per request."""
    calls = []

    def fake_urlopen(req, timeout):
        calls.append({"url": req.full_url, "method": req.get_method(),
                      "auth": req.get_header("Authorization"),
                      "ctype": req.get_header("Content-type"),
                      "body": json.loads(req.data), "timeout": timeout})
        return _Resp(200)

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    return calls


def test_upsert_posts_one_item_to_the_banks_memories_with_bearer(posted):
    sink = HindsightSink("http://h:8888/", "kb", api_key="secret", timeout=7.0)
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
    HindsightSink("http://h", "kb").upsert(SinkDocument("perplexity:a", "t", None, None))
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
        HindsightSink("http://h", "kb").upsert(SinkDocument("perplexity:a", "t", None, None))


def test_registered_builder_passes_every_resolved_value(posted):
    resolved = ResolvedSink(SinkConfig(name="h", provider="hindsight", base_url="http://h",
                                       bank="kb", api_key="k", timeout=30.0),
                            author="Ada Example")
    sink = SINK_BUILDERS["hindsight"](resolved, {})
    assert sink.namespace == "kb"
    sink.upsert(SinkDocument("perplexity:a", "t", None, None))
    assert (posted[0]["url"], posted[0]["auth"], posted[0]["timeout"]) == \
        ("http://h/v1/default/banks/kb/memories", "Bearer k", 30.0)
    event = finalize(RawEvent(source="perplexity", document_id="perplexity:a", role="user",
                              content="hi", ts="2026-01-01T10:00:00+00:00",
                              ts_source="original", meta={"title": "T"}),
                     prev_id=None, ingested_at=ING)
    branch = Branch(fork_doc_id="perplexity:a", turns=[event])
    assert sink.render(branch).context == \
        author_context("Ada Example", render_branch(branch).context)


def _no_open_operations(fake_urlopen):
    """Wrap a DELETE double: GET .../operations answers with an empty queue (nothing extracting)."""
    def wrapped(req, timeout):
        if req.get_method() == "GET" and "/operations?" in req.full_url:
            return _JsonResp({"bank_id": "kb", "total": 0, "limit": 100, "offset": 0,
                              "operations": []})
        return fake_urlopen(req, timeout)
    return wrapped


def test_hindsight_delete_encodes_ids_and_tolerates_404(monkeypatch):
    seen = []

    def fake_urlopen(req, timeout):
        seen.append((req.get_method(), req.full_url))
        if req.full_url.endswith("%23" + "0" * 16):
            raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)
        return _Resp(200)

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", _no_open_operations(fake_urlopen))
    HindsightSink("http://h:1", "kb").delete(["perplexity:abc", "perplexity:abc#" + "0" * 16])
    assert [m for m, _ in seen] == ["DELETE", "DELETE"]
    assert seen[0][1] == "http://h:1/v1/default/banks/kb/documents/perplexity%3Aabc"
    assert seen[1][1].endswith("/documents/perplexity%3Aabc%23" + "0" * 16)


def test_hindsight_delete_closes_the_error_response(monkeypatch):
    # Keep the errors alive: a garbage-collected HTTPError closes its body on its own, which
    # would hide a missing close().
    errors = []

    def fake_urlopen(req, timeout):
        errors.append(urllib.error.HTTPError(req.full_url, 404, "nf", {},
                                             io.BytesIO(b"not found")))
        raise errors[-1]

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", _no_open_operations(fake_urlopen))
    HindsightSink("http://h:1", "kb").delete(["perplexity:abc", "perplexity:def"])
    assert len(errors) == 2 and all(err.fp.closed for err in errors)


def test_hindsight_delete_raises_on_server_error(monkeypatch):
    def fake_urlopen(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 500, "err", {}, None)

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", _no_open_operations(fake_urlopen))
    with pytest.raises(RuntimeError, match=r"delete failed for perplexity:abc: HTTP 500"):
        HindsightSink("http://h:1", "kb").delete(["perplexity:abc"])


def test_hindsight_delete_sends_the_api_key(monkeypatch):
    # Both the open-operations check and the DELETE need it (Hindsight answers 401 without).
    headers = []

    def fake_urlopen(req, timeout):
        headers.append((req.get_method(), req.get_header("Authorization")))
        return _Resp(204)

    def recording(req, timeout):
        if req.get_method() == "GET":
            headers.append((req.get_method(), req.get_header("Authorization")))
        return _no_open_operations(fake_urlopen)(req, timeout)

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", recording)
    HindsightSink("http://h:1", "kb", api_key="k").delete(["perplexity:abc"])
    assert headers == [("GET", "Bearer k"), ("GET", "Bearer k"), ("DELETE", "Bearer k")]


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
            return _JsonResp({"bank_id": "kb", "total": len(ops) if total is None else total,
                              "limit": limit, "offset": offset,
                              "operations": ops[offset:offset + limit]})
        assert req.get_method() == "DELETE", req.full_url
        return _Resp(200)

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
        HindsightSink("http://h:1", "kb").delete([_DOC, branch])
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
    HindsightSink("http://h:1", "kb").delete([_DOC])
    assert [u for m, u in seen if m == "DELETE"] == [
        "http://h:1/v1/default/banks/kb/documents/claude-code%3Ac81dc3d0ae1c14802c53985db4884a15"]


def test_hindsight_delete_ignores_finished_operations_even_if_the_filter_is_ignored(monkeypatch):
    # Break caught: trusting the server-side status filter; a completed retain must not block.
    fake, seen = _fake_hindsight({"pending": [_op("completed", _DOC)],
                                  "processing": [_op("failed", _DOC)]})
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake)
    HindsightSink("http://h:1", "kb").delete([_DOC])
    assert [m for m, _ in seen if m == "DELETE"] == ["DELETE"]


def test_hindsight_delete_finds_an_open_retain_on_a_later_page(monkeypatch):
    # Break caught: reading only the first page of a long queue.
    queue = [_op("pending", f"claude-code:other{i}") for i in range(5)] + [_op("pending", _DOC)]
    fake, seen = _fake_hindsight({"pending": queue}, page_size=2)
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake)
    with pytest.raises(RuntimeError, match="open operations for"):
        HindsightSink("http://h:1", "kb").delete([_DOC])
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
        HindsightSink("http://h:1", "kb").delete([_DOC])
    assert "DELETE" not in seen
    assert errors and all(err.fp.closed for err in errors)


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
        resp = _JsonResp(None)
        resp._body = body
        return resp

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(RuntimeError, match=r"cannot list open operations: unexpected response"):
        HindsightSink("http://h:1", "kb").delete([_DOC])
    assert "DELETE" not in seen


def test_hindsight_delete_stops_paging_on_an_empty_page_when_total_is_stale(monkeypatch):
    # Break caught: looping forever when operations finished between pages and `total` still
    # counts them (the server serves fewer than it announced).
    fake, seen = _fake_hindsight({"pending": [_op("pending", "claude-code:other")]}, total=5)
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake)
    HindsightSink("http://h:1", "kb").delete([_DOC])
    assert [m for m, _ in seen].count("GET") <= 4 and [m for m, _ in seen][-1] == "DELETE"
