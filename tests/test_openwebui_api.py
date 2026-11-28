# tests/test_openwebui_api.py
"""The OpenWebUI fetch (spine.normalizer.openwebui_api) against a local HTTP server that answers
each path with a scripted response."""
import json
import time
import traceback
import urllib.error
import urllib.request

import pytest

from spine.normalizer import NORMALIZERS
from spine.normalizer.base import FetchError
from spine.normalizer.openwebui_api import DEFAULT_TIMEOUT, FETCH_FILE, fetch
from tests.helpers import ScriptedServer, scripted_reply as reply

KEY = "sk-SECRET123"
ALL = "/api/v1/chats/all"
NDJSON = "application/x-ndjson"
JSON = "application/json"


def ndjson(chats):
    """The answer of /chats/all with `chats` as NDJSON."""
    return reply(200, "".join(json.dumps(c) + "\n" for c in chats), NDJSON)


def _chat(cid, files=None):
    """A chat whose one user message has `files` (none without)."""
    message = {"id": "m1", "parentId": None, "role": "user", "content": "hi"}
    if files is not None:
        message["files"] = files
    return {"id": cid, "title": cid, "chat": {"history": {"messages": {"m1": message}}}}


@pytest.fixture
def serve():
    """Start a ScriptedServer on `routes`; each is closed after the test."""
    servers = []

    def start(routes):
        servers.append(ScriptedServer(routes))
        return servers[-1]
    yield start
    for s in servers:
        s.close()


def _written(folder):
    return json.loads((folder / FETCH_FILE).read_text(encoding="utf-8"))


def test_fetch_is_on_the_openwebui_normalizer():
    assert NORMALIZERS["openwebui"].fetch is fetch
    assert DEFAULT_TIMEOUT == 300.0


def test_ndjson_becomes_array(serve, tmp_path):
    chats = [_chat("c1"), _chat("c2")]
    s = serve({ALL: ndjson(chats)})
    assert fetch(s.url, KEY, 5, tmp_path) == tmp_path / FETCH_FILE
    assert _written(tmp_path) == chats
    assert s.requests == [(ALL, f"Bearer {KEY}")]


def test_array_response_accepted(serve, tmp_path):
    # Older versions answer with a JSON array; the base URL may have a path and a trailing /.
    chats = [_chat("c1"), _chat("c2")]
    s = serve({"/owui" + ALL: reply(200, "\n  " + json.dumps(chats, indent=1),
                                    "application/json; charset=utf-8")})
    assert fetch(s.url + "/owui/", KEY, 5, tmp_path) == tmp_path / FETCH_FILE
    assert _written(tmp_path) == chats


def test_non_ascii_text_round_trips(serve, tmp_path):
    chats = [_chat("Grüße ✓ \ud800")]
    s = serve({ALL: ndjson(chats)})
    fetch(s.url, KEY, 5, tmp_path)
    assert _written(tmp_path) == chats


@pytest.mark.parametrize("body, ctype", [("", NDJSON), ("\n\n", NDJSON), ("[]", JSON),
                                         (" [ ]\n", JSON)])
def test_no_chats_writes_nothing(serve, tmp_path, body, ctype):
    s = serve({ALL: reply(200, body, ctype)})
    assert fetch(s.url, KEY, 5, tmp_path) is None
    assert list(tmp_path.iterdir()) == []


def _fails(s, folder, timeout=5):
    with pytest.raises(FetchError) as exc:
        fetch(s.url, KEY, timeout, folder)
    assert list(folder.iterdir()) == []          # no file, no temp file
    return str(exc.value)


@pytest.mark.parametrize("ctype, named", [("text/html; charset=utf-8", "text/html"),
                                          (None, "no content type")])
def test_html_200_fails(serve, tmp_path, ctype, named):
    s = serve({ALL: reply(200, "<html><body>Log in</body></html>", ctype)})
    assert _fails(s, tmp_path) == f"cannot fetch {s.url}: not chat data ({named})"


@pytest.mark.parametrize("status, reason", [(401, "Unauthorized"), (403, "Forbidden")])
def test_401_and_403_hint(serve, tmp_path, status, reason):
    s = serve({ALL: reply(status, {"detail": "nope"})})
    text = _fails(s, tmp_path)
    assert text.startswith(f"cannot fetch {s.url}: HTTP {status} {reason}; check ")
    for setting in ("ENABLE_API_KEYS=true", "ENABLE_API_KEYS_ENDPOINT_RESTRICTIONS",
                    "API_KEYS_ALLOWED_ENDPOINTS=/api/v1/chats,/api/v1/files"):
        assert setting in text
    assert KEY not in text


def test_500_fails(serve, tmp_path):
    s = serve({ALL: reply(500, "boom", "text/plain")})
    assert _fails(s, tmp_path) == f"cannot fetch {s.url}: HTTP 500 Internal Server Error"


@pytest.mark.parametrize("body", [json.dumps(_chat("c1")) + '\n{"id": "c2", "chat":\n',
                                  json.dumps(_chat("c1")) + "\n[1]\n",
                                  '[{"id": "c1"}, {"id"',
                                  "<html>",
                                  b"\xff\xfe{}\n"])
def test_broken_ndjson_fails(serve, tmp_path, body):
    s = serve({ALL: reply(200, body, NDJSON)})
    assert _fails(s, tmp_path).startswith(f"cannot fetch {s.url}: not chat data "
                                          f"(application/x-ndjson): ")


def test_timeout_fails(serve, tmp_path):
    s = serve({ALL: reply(200, "", NDJSON, delay=1.0)})
    started = time.monotonic()
    text = _fails(s, tmp_path, timeout=0.2)
    assert time.monotonic() - started < 0.9
    assert text.startswith(f"cannot fetch {s.url}: ") and "timed out" in text


def test_no_timeout_given_is_the_default(monkeypatch, tmp_path):
    timeouts = []

    def refuse(req, timeout):
        timeouts.append(timeout)
        raise urllib.error.URLError("refused")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    with pytest.raises(FetchError):
        fetch("http://127.0.0.1:9", KEY, None, tmp_path)
    assert timeouts == [DEFAULT_TIMEOUT]


def test_no_server_fails(tmp_path):
    with pytest.raises(FetchError, match=r"^cannot fetch http://127\.0\.0\.1:9: "):
        fetch("http://127.0.0.1:9", KEY, 5, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_attachment_text_inserted(serve, tmp_path):
    # f1 has a file record without text (as OpenWebUI exports it); f2 only the reference. f1 is
    # referred to twice and fetched once.
    files = [{"type": "file", "id": "f1", "name": "a.sh",
              "file": {"id": "f1", "data": {"status": "completed"}}},
             {"type": "file", "id": "f2"}]
    chats = [_chat("c1", files), _chat("c2", [{"type": "file", "id": "f1"}])]
    s = serve({ALL: ndjson(chats),
               "/api/v1/files/f1": reply(200, {"id": "f1", "data": {"content": "TEXT"}}),
               "/api/v1/files/f2": reply(200, {"id": "f2", "data": {"content": "TWO"}})})
    fetch(s.url, KEY, 5, tmp_path)
    got = _written(tmp_path)
    first = got[0]["chat"]["history"]["messages"]["m1"]["files"]
    assert first[0]["file"] == {"id": "f1", "data": {"status": "completed", "content": "TEXT"}}
    assert first[1]["file"] == {"data": {"content": "TWO"}}
    assert got[1]["chat"]["history"]["messages"]["m1"]["files"][0]["file"]["data"] == {
        "content": "TEXT"}
    assert sorted(s.requests) == [(ALL, f"Bearer {KEY}"),
                                  ("/api/v1/files/f1", f"Bearer {KEY}"),
                                  ("/api/v1/files/f2", f"Bearer {KEY}")]


def test_odd_file_id_is_quoted(serve, tmp_path):
    chats = [_chat("c1", [{"type": "file", "id": "a/b?c"}])]
    s = serve({ALL: ndjson(chats),
               "/api/v1/files/a%2Fb%3Fc": reply(200, {"data": {"content": "T"}})})
    fetch(s.url, KEY, 5, tmp_path)
    assert _written(tmp_path)[0]["chat"]["history"]["messages"]["m1"]["files"][0]["file"] == {
        "data": {"content": "T"}}


@pytest.mark.parametrize("answer", [
    reply(404, {"detail": "not found"}),                                  # deleted
    reply(200, {"id": "f1", "data": {"status": "pending"}}),               # still in work
    reply(200, {"id": "f1", "data": {"content": 5}}),
    reply(200, {"id": "f1", "data": None}),
    reply(200, [1]),
])
def test_attachment_404_keeps_reference(serve, tmp_path, answer):
    files = [{"type": "file", "id": "f1", "file": {"id": "f1", "data": {"status": "completed"}}}]
    chats = [_chat("c1", files)]
    s = serve({ALL: ndjson(chats), "/api/v1/files/f1": answer})
    fetch(s.url, KEY, 5, tmp_path)
    assert _written(tmp_path) == chats


@pytest.mark.parametrize("answer, why", [
    (reply(500, "boom", "text/plain"), "HTTP 500 Internal Server Error"),
    (reply(200, "<html>", "text/html"), "not file data (text/html)"),
    (reply(200, "{", JSON), "not file data (application/json): JSONDecodeError: "),
])
def test_attachment_500_fails_the_fetch(serve, tmp_path, answer, why):
    s = serve({ALL: ndjson([_chat("c1", [{"type": "file", "id": "f1"}])]),
               "/api/v1/files/f1": answer})
    assert _fails(s, tmp_path).startswith(f"cannot fetch {s.url}: file 'f1': {why}")


def test_attachment_403_hint(serve, tmp_path):
    # The files endpoint left out of API_KEYS_ALLOWED_ENDPOINTS.
    s = serve({ALL: ndjson([_chat("c1", [{"type": "file", "id": "f1"}])]),
               "/api/v1/files/f1": reply(403, {"detail": "no"})})
    assert "API_KEYS_ALLOWED_ENDPOINTS" in _fails(s, tmp_path)


def test_image_files_not_requested(serve, tmp_path):
    files = [{"type": "image", "id": "i1", "url": "data:image/png;base64,AAAA"},
             {"type": "file"}, {"type": "file", "id": ""}, {"type": "file", "id": 5}, 3]
    odd = [_chat("c1", files), 1, {"chat": None}, {"chat": {"history": {"messages": []}}},
           _chat("c2", "x"), {"chat": {"history": {"messages": {"m": 1}}}}]
    s = serve({ALL: reply(200, json.dumps(odd), JSON), "/api/v1/files/i1": reply(500)})
    fetch(s.url, KEY, 5, tmp_path)
    assert _written(tmp_path) == odd                # the normalizer judges the shape
    assert s.requests == [(ALL, f"Bearer {KEY}")]


def test_existing_fetch_file_replaced(serve, tmp_path):
    (tmp_path / FETCH_FILE).write_text('[{"rejected": true}]', encoding="utf-8")
    chats = [_chat("c1")]
    s = serve({ALL: ndjson(chats)})
    fetch(s.url, KEY, 5, tmp_path)
    assert _written(tmp_path) == chats
    assert [p.name for p in tmp_path.iterdir()] == [FETCH_FILE]


def test_failed_fetch_leaves_an_earlier_file(serve, tmp_path):
    (tmp_path / FETCH_FILE).write_text("[]", encoding="utf-8")
    s = serve({ALL: ndjson([_chat("c1", [{"type": "file", "id": "f1"}])]),
               "/api/v1/files/f1": reply(500)})
    with pytest.raises(FetchError):
        fetch(s.url, KEY, 5, tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == [FETCH_FILE]
    assert (tmp_path / FETCH_FILE).read_text(encoding="utf-8") == "[]"


def test_unwritable_folder_fails(serve, tmp_path):
    s = serve({ALL: ndjson([_chat("c1")])})
    with pytest.raises(FetchError, match=r"^cannot write .*chat-export-api\.json: "):
        fetch(s.url, KEY, 5, tmp_path / "missing")


def test_key_never_in_any_message(serve, tmp_path):
    failing = [reply(200, "<html>", "text/html"), reply(401), reply(403), reply(500),
               reply(200, '{"x":', NDJSON), reply(200, "", NDJSON, delay=1.0)]
    texts = []
    for i, answer in enumerate(failing):
        s = serve({ALL: answer})
        folder = tmp_path / str(i)
        folder.mkdir()
        with pytest.raises(FetchError) as exc:
            fetch(s.url, KEY, 0.2, folder)
        texts.append("".join(traceback.format_exception(exc.value)))
    for answer in (reply(401), reply(500), reply(200, "<html>", "text/html")):
        s = serve({ALL: ndjson([_chat("c1", [{"type": "file", "id": "f1"}])]),
                   "/api/v1/files/f1": answer})
        folder = tmp_path / f"f{len(texts)}"
        folder.mkdir()
        with pytest.raises(FetchError) as exc:
            fetch(s.url, KEY, 5, folder)
        texts.append("".join(traceback.format_exception(exc.value)))
    with pytest.raises(FetchError) as exc:
        fetch("http://127.0.0.1:9", KEY, 5, tmp_path)
    texts.append("".join(traceback.format_exception(exc.value)))
    assert len(texts) == 10
    assert [t for t in texts if KEY in t or "SECRET" in t] == []
