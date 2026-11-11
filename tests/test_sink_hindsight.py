# tests/test_sink_hindsight.py
import io
import urllib.error

import pytest

from spine.sink import hindsight
from spine.sink.hindsight import HindsightSink


class _Resp:
    def __init__(self, status=200):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_hindsight_delete_encodes_ids_and_tolerates_404(monkeypatch):
    seen = []

    def fake_urlopen(req, timeout):
        seen.append((req.get_method(), req.full_url))
        if req.full_url.endswith("%23" + "0" * 16):
            raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)
        return _Resp(200)

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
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

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    HindsightSink("http://h:1", "kb").delete(["perplexity:abc", "perplexity:def"])
    assert len(errors) == 2 and all(err.fp.closed for err in errors)


def test_hindsight_delete_raises_on_server_error(monkeypatch):
    def fake_urlopen(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 500, "err", {}, None)

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(RuntimeError, match=r"delete failed for perplexity:abc: HTTP 500"):
        HindsightSink("http://h:1", "kb").delete(["perplexity:abc"])


def test_hindsight_delete_sends_the_api_key(monkeypatch):
    headers = []

    def fake_urlopen(req, timeout):
        headers.append(req.get_header("Authorization"))
        return _Resp(204)

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    HindsightSink("http://h:1", "kb", api_key="k").delete(["perplexity:abc"])
    assert headers == ["Bearer k"]
