import http.client
import io
import json
import re
import socket
import ssl
import time
import urllib.error
import urllib.request

import pytest

from spine.config import EnrichConfig
from spine.enrich.llm import (Completion, EndpointError, LLMCallError, LLMTally,
                              OpenAIChatClient, ask_json, strict_object)
from spine import probe
from spine.probe import INVALID_URL, Notice, ProbeError
from tests.enrich_helpers import DEEP_JSON, deep_json_error, masked
from tests.fakes import FakeChatClient
from tests.helpers import (LENGTH_ERROR, REPAIR, answer_probes, auth_follows_redirect,
                           silent_endpoint)

USER = [{"role": "user", "content": "x"}]


def _ok(content, finish="stop"):
    """A chat completion response as the endpoint returns it (parsed)."""
    return {"choices": [{"message": {"content": content}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3}}


class _Resp:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, *args):
        return self._body


def test_payload_has_defaults_and_extra_body_wins():
    seen = []
    client = OpenAIChatClient("http://llm/v1/", "m", max_output_tokens=512,
                              extra_body={"chat_template_kwargs": {"enable_thinking": False},
                                          "temperature": 0.2},
                              transport=lambda p: seen.append(p) or _ok("{}"))
    client.complete([{"role": "user", "content": "x"}], {"type": "json_object"})
    assert seen[0]["model"] == "m" and seen[0]["max_tokens"] == 512
    assert seen[0]["response_format"] == {"type": "json_object"}
    assert seen[0]["temperature"] == 0.2
    assert seen[0]["chat_template_kwargs"] == {"enable_thinking": False}


def test_payload_defaults_without_extra_body():
    seen = []
    client = OpenAIChatClient("http://llm/v1", "m",
                              transport=lambda p: seen.append(p) or _ok("{}"))
    client.complete(USER, None)
    # No temperature of its own: an unset sampling parameter is the server's default.
    assert seen == [{"model": "m", "messages": USER, "max_tokens": 8192}]
    assert client.model == "m"


def test_payload_sends_the_sampling_parameters_set_and_extra_body_wins():
    seen = []
    client = OpenAIChatClient("http://llm/v1", "m",
                              sampling={"temperature": 0.7, "top_k": 20, "min_p": 0.0},
                              extra_body={"top_k": 5},
                              transport=lambda p: seen.append(p) or _ok("{}"))
    client.complete(USER, None)
    assert seen == [{"model": "m", "messages": USER, "max_tokens": 8192, "temperature": 0.7,
                     "top_k": 5, "min_p": 0.0}]


def test_completion_reads_content_finish_reason_and_usage():
    client = OpenAIChatClient("http://llm/v1", "m",
                              transport=lambda p: _ok('{"title": "t"}', finish="length"))
    assert client.complete(USER, None) == Completion('{"title": "t"}', "length", 7, 3)
    # With thinking on, the message also carries reasoning_content: the answer is `content`, the
    # reasoning only marks it as thought first.
    reply = _ok("answer")
    reply["choices"][0]["message"]["reasoning_content"] = "thinking out loud"
    reply["usage"]["total_tokens"] = 10
    client = OpenAIChatClient("http://llm/v1", "m", transport=lambda p: reply)
    assert client.complete(USER, None) == Completion("answer", "stop", 7, 3, thinking=True)
    # A null content (e.g. the whole budget went into thinking) is an empty answer.
    client = OpenAIChatClient("http://llm/v1", "m", transport=lambda p: _ok(None, "length"))
    assert client.complete(USER, None) == Completion("", "length", 7, 3)


def test_missing_usage_gives_none_tokens():
    reply = _ok("a")
    del reply["usage"]
    client = OpenAIChatClient("http://llm/v1", "m", transport=lambda p: reply)
    assert client.complete(USER, None) == Completion("a", "stop", None, None)
    reply = _ok("a")
    reply["usage"] = {"prompt_tokens": 7}
    client = OpenAIChatClient("http://llm/v1", "m", transport=lambda p: reply)
    assert client.complete(USER, None) == Completion("a", "stop", 7, None)


@pytest.mark.parametrize("usage, tokens", [
    ({"prompt_tokens": "7", "completion_tokens": 3.5}, (None, None)),
    ({"prompt_tokens": True, "completion_tokens": 3}, (None, 3)),
    ({"prompt_tokens": 7, "completion_tokens": None}, (7, None)),
    ("7 tokens", (None, None)),
    ([7, 3], (None, None)),
])
def test_usage_that_is_not_an_integer_gives_none_tokens(usage, tokens):
    reply = _ok("a")
    reply["usage"] = usage
    client = OpenAIChatClient("http://llm/v1", "m", transport=lambda p: reply)
    assert client.complete(USER, None) == Completion("a", "stop", *tokens)


@pytest.mark.parametrize("message, usage, expected", [
    ({"content": "OK"}, {}, False),
    ({"content": "OK", "reasoning_content": "hm"}, {}, True),
    ({"content": "OK", "reasoning": "hm"}, {}, True),
    ({"content": "OK"}, {"completion_tokens_details": {"reasoning_tokens": 12}}, True),
    ({"content": "  <think>x</think>OK"}, {}, True),
    ({"content": "OK", "reasoning_content": ""},
     {"completion_tokens_details": {"reasoning_tokens": 0}}, False),
    # Cut off while thinking: no content at all.
    ({"content": None, "reasoning_content": "Let me"}, {}, True),
    # Blank reasoning is none; a figure that is no count is none; <think> only at the start.
    ({"content": "OK", "reasoning_content": " \n", "reasoning": None}, {}, False),
    ({"content": "OK", "reasoning": ["hm"]}, {}, False),
    ({"content": "OK"}, {"completion_tokens_details": {"reasoning_tokens": "12"}}, False),
    ({"content": "OK"}, {"completion_tokens_details": {"reasoning_tokens": True}}, False),
    ({"content": "OK"}, {"completion_tokens_details": None}, False),
    ({"content": "OK <think>"}, {}, False),
    # A <think> block counts only with text in it; unclosed, it is an answer cut off in thought.
    ({"content": "<think>\n\n</think>\n\nOK"}, {}, False),
    ({"content": "<think>I am asked for OK.</think>\n\nOK"}, {}, True),
    ({"content": "<think>reasoning…"}, {}, True),
    ({"content": "<think>\n"}, {}, False),
    # The text up to a </think> without the opening tag (the chat template put <think> into the
    # prompt, e.g. Qwen3-*-Thinking-2507): thinking with text before it.
    ({"content": "reasoning…</think>OK"}, {}, True),
    ({"content": "\nI am asked for OK.\n</think>\n\nOK"}, {}, True),
    ({"content": "</think>OK"}, {}, False),
    ({"content": " \n</think>\n\nOK"}, {}, False),
])
def test_completion_tells_thinking(message, usage, expected):
    reply = {"choices": [{"message": message, "finish_reason": "stop"}], "usage": usage}
    client = OpenAIChatClient("http://llm/v1", "m", transport=lambda p: reply)
    assert client.complete(USER, None).thinking is expected


def test_a_completion_has_not_thought_unless_told():
    assert Completion("a", "stop", 1, 2).thinking is False
    assert FakeChatClient(["a"]).complete(USER, None).thinking is False


def test_no_response_format_key_when_none():
    seen = []
    client = OpenAIChatClient("http://llm/v1", "m",
                              transport=lambda p: seen.append(p) or _ok("{}"))
    client.complete(USER, None)
    assert "response_format" not in seen[0]


def test_response_that_is_no_object_raises():
    for reply in ([1], "OK", None):
        client = OpenAIChatClient("http://llm/v1", "m", transport=lambda p, r=reply: r)
        with pytest.raises(RuntimeError, match="^LLM response is not an object$"):
            client.complete(USER, None)


def test_response_without_choices_raises():
    # choices must be a list that is not empty: a string or an object is none.
    for reply in ({"usage": {"prompt_tokens": 7}}, {"choices": []}, {"choices": "abc"},
                  {"choices": {"a": 1}}):
        client = OpenAIChatClient("http://llm/v1", "m", transport=lambda p, r=reply: r)
        with pytest.raises(RuntimeError, match="^LLM response has no choices$"):
            client.complete(USER, None)


def test_choice_without_a_message_raises():
    for choice in ({"finish_reason": "stop"}, {"message": None}, {"message": "answer"}, 1,
                   "stop", None):
        client = OpenAIChatClient("http://llm/v1", "m",
                                  transport=lambda p, c=choice: {"choices": [c]})
        with pytest.raises(RuntimeError, match="^LLM response has no message$"):
            client.complete(USER, None)


def test_content_that_is_not_text_raises():
    # E.g. a list of content parts instead of the answer text.
    for content, name in (([{"type": "text", "text": "{}"}], "list"), (42, "int")):
        client = OpenAIChatClient("http://llm/v1", "m", transport=lambda p, c=content: _ok(c))
        with pytest.raises(RuntimeError, match=rf"^LLM response content is not text \({name}\)$"):
            client.complete(USER, None)


def test_http_posts_to_chat_completions_with_optional_bearer(monkeypatch):
    seen = []

    def fake_urlopen(req, timeout):
        seen.append((req, timeout))
        return _Resp(_ok("hi"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    client = OpenAIChatClient("http://llm/v1/", "m", api_key="k", timeout=12.5)
    assert client.complete(USER, None) == Completion("hi", "stop", 7, 3)
    req, timeout = seen[0]
    assert req.get_method() == "POST" and req.full_url == "http://llm/v1/chat/completions"
    assert req.get_header("Authorization") == "Bearer k"
    assert req.get_header("Content-type") == "application/json"
    assert json.loads(req.data) == {"model": "m", "messages": USER,
                                    "max_tokens": 8192}
    assert timeout == 12.5
    OpenAIChatClient("http://llm/v1", "m").complete(USER, None)
    assert seen[1][0].full_url == "http://llm/v1/chat/completions"
    assert not seen[1][0].has_header("Authorization")
    assert seen[1][1] == 900.0


def test_http_key_does_not_follow_a_redirect(monkeypatch):
    seen = []

    def fake_urlopen(req, timeout):
        seen.append(req)
        return _Resp(_ok("hi"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    OpenAIChatClient("http://llm/v1", "m", api_key="k").complete(USER, None)
    assert seen[0].get_header("Authorization") == "Bearer k"
    assert not auth_follows_redirect(seen[0])


def test_http_error_carries_status_and_body(monkeypatch):
    def fake_urlopen(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {},
                                     io.BytesIO(b"context length exceeded"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    client = OpenAIChatClient("http://llm/v1", "m")
    with pytest.raises(RuntimeError,
                       match=f"^{re.escape('LLM endpoint: HTTP 400: context length exceeded')}$"):
        client.complete(USER, None)

    # The body is cut to 500 characters.
    def fake_urlopen_long(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 500, "err", {}, io.BytesIO(b"x" * 600))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen_long)
    with pytest.raises(RuntimeError) as exc_info:
        client.complete(USER, None)
    assert str(exc_info.value) == "LLM endpoint: HTTP 500: " + "x" * 500


@pytest.mark.parametrize("status", [400, 422, 503])
def test_an_http_error_is_an_endpoint_error_with_its_status(monkeypatch, status):
    def fake_urlopen(req, timeout):
        raise urllib.error.HTTPError(req.full_url, status, "err", {},
                                     io.BytesIO(b"unknown parameter: think"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(EndpointError) as exc_info:
        OpenAIChatClient("http://llm/v1", "m", api_key="k").complete(USER, None)
    assert exc_info.value.status == status
    assert str(exc_info.value) == f"LLM endpoint: HTTP {status}: unknown parameter: think"
    assert isinstance(exc_info.value, RuntimeError)     # what callers catch today
    assert EndpointError(400, "x" * 600).args == ("LLM endpoint: HTTP 400: " + "x" * 500,)


def _urlopen_failing(monkeypatch, *errors):
    """Stubs urlopen: each call raises the next of `errors`; once they are used up, it answers
    "hi". Returns the requests it saw."""
    seen, errors = [], list(errors)

    def fake_urlopen(req, timeout):
        seen.append(req)
        if errors:
            raise errors.pop(0)
        return _Resp(_ok("hi"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return seen


def _reset():
    return ConnectionResetError(54, "Connection reset by peer")


@pytest.mark.parametrize("dropped", [
    _reset(),
    http.client.RemoteDisconnected("Remote end closed connection without response"),
    ConnectionAbortedError(53, "Software caused connection abort"),
    ConnectionRefusedError(61, "Connection refused"),
    BrokenPipeError(32, "Broken pipe"),
    urllib.error.URLError(_reset()),           # urllib wraps an error while sending the request
], ids=["reset", "remote-disconnected", "aborted", "refused", "broken-pipe", "urlerror-reset"])
def test_http_sends_the_request_once_more_when_the_connection_dropped(monkeypatch, dropped):
    seen = _urlopen_failing(monkeypatch, dropped)
    client = OpenAIChatClient("http://llm/v1", "m", api_key="k")
    assert client.complete(USER, None) == Completion("hi", "stop", 7, 3)
    assert len(seen) == 2
    # The same request again: URL, body and headers.
    sent = [(r.get_method(), r.full_url, json.loads(r.data), r.get_header("Authorization"),
             r.get_header("Content-type")) for r in seen]
    assert sent == [("POST", "http://llm/v1/chat/completions",
                     {"model": "m", "messages": USER, "max_tokens": 8192},
                     "Bearer k", "application/json")] * 2


def test_http_raises_when_the_connection_drops_twice(monkeypatch):
    second = _reset()
    # A third attempt would get the answer: only two are made.
    seen = _urlopen_failing(monkeypatch, _reset(), second)
    client = OpenAIChatClient("http://llm/v1", "m")
    with pytest.raises(ConnectionResetError) as exc_info:
        client.complete(USER, None)
    assert exc_info.value is second and len(seen) == 2


@pytest.mark.parametrize("error", [
    TimeoutError("timed out"),                 # socket.timeout is TimeoutError
    urllib.error.URLError(TimeoutError("timed out")),
    urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed")),
    urllib.error.URLError(socket.gaierror(8, "nodename nor servname provided, or not known")),
    urllib.error.URLError("unknown url type: llm"),
    OSError(65, "No route to host"),
], ids=["timeout", "urlerror-timeout", "ssl", "dns", "urlerror-text", "oserror"])
def test_http_does_not_retry_a_timeout_or_other_failures(monkeypatch, error):
    # A hanging endpoint must not cost twice the timeout.
    seen = _urlopen_failing(monkeypatch, error)
    client = OpenAIChatClient("http://llm/v1", "m")
    with pytest.raises(type(error)) as exc_info:
        client.complete(USER, None)
    assert exc_info.value is error and len(seen) == 1


def test_http_error_is_not_retried(monkeypatch):
    seen = _urlopen_failing(monkeypatch, urllib.error.HTTPError(
        "http://llm/v1/chat/completions", 502, "Bad Gateway", {}, io.BytesIO(b"upstream reset")))
    client = OpenAIChatClient("http://llm/v1", "m")
    with pytest.raises(RuntimeError, match="^LLM endpoint: HTTP 502: upstream reset$"):
        client.complete(USER, None)
    assert len(seen) == 1


def test_injected_transport_is_not_retried():
    calls = []

    def transport(payload):
        calls.append(payload)
        raise _reset()

    client = OpenAIChatClient("http://llm/v1", "m", transport=transport)
    with pytest.raises(ConnectionResetError):
        client.complete(USER, None)
    assert len(calls) == 1


def test_fake_client_replays_strings_completions_and_exceptions():
    done = Completion("cut", "length", 50, 8192)
    client = FakeChatClient(["{}", done, ValueError("boom")])
    assert client.model == "fake-model"
    messages = [{"role": "user", "content": "x"}]
    assert client.complete(messages, {"type": "json_object"}) == Completion("{}", "stop", 100, 10)
    messages.append({"role": "assistant", "content": "{}"})   # the enricher extends the list
    assert client.complete(messages, None) is done
    with pytest.raises(ValueError, match="^boom$"):
        client.complete(messages, None)
    # .calls holds a copy of the messages of each call, as they were at that call.
    assert client.calls == [([{"role": "user", "content": "x"}], {"type": "json_object"}),
                            ([{"role": "user", "content": "x"},
                              {"role": "assistant", "content": "{}"}], None),
                            ([{"role": "user", "content": "x"},
                              {"role": "assistant", "content": "{}"}], None)]
    with pytest.raises(AssertionError, match="^FakeChatClient: no reply left$"):
        client.complete(messages, None)
    assert FakeChatClient([], model="other").model == "other"
    with pytest.raises(TypeError, match="^FakeChatClient: unsupported reply"):
        FakeChatClient([{"content": "x"}]).complete(messages, None)


def test_build_llm_client_builds_the_openai_client(monkeypatch):
    from spine.wiring import build_llm_client
    cfg = EnrichConfig(base_url="http://llm/v1/", model="m", tags="tags.txt", api_key="k",
                       timeout=30.0, max_output_tokens=256,
                       extra_body={"chat_template_kwargs": {"enable_thinking": False}})
    client = build_llm_client(cfg)
    assert isinstance(client, OpenAIChatClient)
    assert client.model == "m"
    # The builder passes the client's fields through (the request shows each of them).
    seen = []

    def fake_urlopen(req, timeout):
        seen.append((req, timeout))
        return _Resp(_ok("{}"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    client.complete(USER, None)
    req, timeout = seen[0]
    assert req.full_url == "http://llm/v1/chat/completions"
    assert req.get_header("Authorization") == "Bearer k" and timeout == 30.0
    body = json.loads(req.data)
    assert body["max_tokens"] == 256
    assert body["chat_template_kwargs"] == {"enable_thinking": False}


# --- probe: a read-only, bounded check of the endpoint ---

KEY = "sk-very-secret-key"
MODELS = json.dumps({"object": "list", "data": [{"id": "other"}, {"id": "m"}]}).encode("utf-8")


@pytest.fixture
def short_probe(monkeypatch):
    monkeypatch.setattr(probe, "PROBE_TIMEOUT", 0.2)


def test_probe_gets_models_with_the_key_and_the_probe_timeout(monkeypatch, short_probe):
    calls = answer_probes(monkeypatch, 200, MODELS)
    assert OpenAIChatClient("http://llm/v1/", "m", api_key=KEY).probe() == \
        "reachable; model m listed"
    assert [(c["method"], c["url"], c["auth"], c["timeout"]) for c in calls] == \
        [("GET", "http://llm/v1/models", f"Bearer {KEY}", 0.2)]
    OpenAIChatClient("http://llm/v1", "m").probe()
    assert calls[1]["url"] == "http://llm/v1/models" and calls[1]["auth"] is None


def test_probe_names_a_model_the_endpoint_does_not_list(monkeypatch, short_probe):
    answer_probes(monkeypatch, 200, MODELS)
    finding = OpenAIChatClient("http://llm/v1", "missing").probe()
    assert finding == "reachable; model missing not listed"
    assert isinstance(finding, Notice)                 # spine check shows it as warn


def test_probe_of_an_endpoint_without_models(monkeypatch, short_probe):
    calls = answer_probes(monkeypatch, 404, b"Not Found")
    assert OpenAIChatClient("http://llm/v1", "m").probe() == "reachable (no /models)"
    assert calls[0]["error"].fp.closed


@pytest.mark.parametrize("status", [401, 403])
def test_probe_fails_when_the_endpoint_refuses_the_key(monkeypatch, short_probe, status):
    calls = answer_probes(monkeypatch, status, b'{"error": "invalid key"}')
    with pytest.raises(ProbeError,
                       match=rf"^the endpoint refused the key \(HTTP {status}\)$"):
        OpenAIChatClient("http://llm/v1", "m", api_key=KEY).probe()
    assert calls[0]["error"].fp.closed


def test_probe_fails_on_another_http_status(monkeypatch, short_probe):
    calls = answer_probes(monkeypatch, 502, b"upstream down")
    with pytest.raises(ProbeError, match=r"^the endpoint answered HTTP 502$"):
        OpenAIChatClient("http://llm/v1", "m").probe()
    assert calls[0]["error"].fp.closed


@pytest.mark.parametrize("body", [b"<html>proxy</html>", b'{"data": "x"}', b"[]",
                                  b'{"data": ["m"]}'], ids=["html", "data-text", "list",
                                                           "ids-bare"])
def test_probe_fails_on_a_models_answer_that_is_no_model_list(monkeypatch, short_probe, body):
    answer_probes(monkeypatch, 200, body)
    with pytest.raises(ProbeError, match=r"^the endpoint's /models answer is no model list$"):
        OpenAIChatClient("http://llm/v1", "m").probe()


@pytest.mark.parametrize("error, reason", [
    (urllib.error.URLError(ConnectionRefusedError(61, "Connection refused")),
     "[Errno 61] Connection refused"),
    (urllib.error.URLError(socket.gaierror(8, "nodename nor servname provided, or not known")),
     "[Errno 8] nodename nor servname provided, or not known"),
    (urllib.error.URLError("unknown url type: llm"), "unknown url type: llm"),
    (TimeoutError("timed out"), "timed out"),
    (http.client.RemoteDisconnected("Remote end closed connection without response"),
     "Remote end closed connection without response"),
    (http.client.BadStatusLine(""), "BadStatusLine: ''"),
], ids=["refused", "dns", "urlerror-text", "timeout", "remote-disconnected", "bad-status"])
def test_probe_fails_with_the_reason_when_the_endpoint_cannot_be_reached(
        monkeypatch, short_probe, error, reason):
    def fake_urlopen(req, timeout):
        raise error

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(ProbeError, match=f"^{re.escape(reason)}$"):
        OpenAIChatClient("http://llm/v1", "m").probe()


@pytest.mark.parametrize("base_url", ["localhost/v1", "http://user:s3cret@llm/v1"],
                         ids=["no-scheme", "userinfo"])
def test_probe_fails_on_an_invalid_base_url_without_repeating_it(monkeypatch, short_probe,
                                                                  base_url):
    calls = answer_probes(monkeypatch, 200, MODELS)
    with pytest.raises(ProbeError) as exc_info:
        OpenAIChatClient(base_url, "m", api_key=KEY).probe()
    assert str(exc_info.value) == INVALID_URL and calls == []
    assert "s3cret" not in str(exc_info.value)


@pytest.mark.parametrize("status, body", [(200, MODELS), (404, b"")], ids=["listed", "no-models"])
def test_probe_findings_but_not_listed_are_no_notices(monkeypatch, short_probe, status, body):
    answer_probes(monkeypatch, status, body)
    assert not isinstance(OpenAIChatClient("http://llm/v1", "m").probe(), Notice)


def test_probe_times_out_on_a_silent_endpoint(short_probe):
    with silent_endpoint() as base_url:
        start = time.monotonic()
        with pytest.raises(ProbeError, match="timed out"):
            OpenAIChatClient(f"{base_url}/v1", "m", api_key=KEY).probe()
        assert time.monotonic() - start < 2


@pytest.mark.parametrize("status, body", [
    (200, MODELS), (200, b"not json"), (404, b""), (401, b""), (403, b""),
    (500, f"echo: Authorization: Bearer {KEY}".encode()),
], ids=["listed", "no-list", "no-models", "401", "403", "500-echoing-the-key"])
def test_probe_messages_hold_no_key(monkeypatch, short_probe, status, body):
    answer_probes(monkeypatch, status, body)
    try:
        message = OpenAIChatClient("http://llm/v1", "m", api_key=KEY).probe()
    except ProbeError as exc:
        message = str(exc)
    assert KEY not in message and "Bearer" not in message and "Authorization" not in message


def test_fake_client_probe_needs_no_endpoint():
    assert FakeChatClient([]).probe() == "fake client (no endpoint)"


# --- ask_json: one call with a repair round ---

MESSAGES = [{"role": "system", "content": "Answer in JSON."}, {"role": "user", "content": "Go."}]
FORMAT = {"type": "json_object"}
OK = '{"ok": 1}'
NOT_JSON = "Expecting value: line 1 column 1 (char 0)"
# JSON that json.loads rejects with something other than a JSONDecodeError.
HUGE_INT = '{"title": ' + "1" * 5000 + "}"         # ValueError: above int's digit limit


def _needs_ok(data):
    """A validator: the answer must be an object with `ok`; returns its value."""
    if not isinstance(data, dict) or "ok" not in data:
        raise ValueError("no ok")
    return data["ok"]


def _ask(replies, repaired=None):
    """ask_json over `replies` with _needs_ok; returns (what it returned or the LLMCallError it
    raised, the client, the tally)."""
    client, tally = FakeChatClient(replies), LLMTally()
    try:
        result = ask_json(client, MESSAGES, FORMAT, _needs_ok, tally, what="thing",
                          repaired=repaired)
    except LLMCallError as exc:
        result = exc
    return result, client, tally


def test_ask_json_returns_what_validate_returns():
    result, client, tally = _ask([OK])
    assert result == 1
    assert client.calls == [(MESSAGES, FORMAT)]
    assert (tally.calls, tally.repairs, tally.input_tokens, tally.output_tokens) == (1, 0, 100, 10)


def test_an_invalid_answer_gets_one_repair_round():
    repaired = []
    result, client, tally = _ask(["not json", OK], repaired)
    assert result == 1
    assert client.calls[1] == ([*MESSAGES, {"role": "assistant", "content": "not json"},
                                {"role": "user", "content": REPAIR.format(error=NOT_JSON)}],
                               FORMAT)
    assert (tally.calls, tally.repairs, tally.input_tokens, tally.output_tokens) == (2, 1, 200, 20)
    assert repaired == [NOT_JSON]
    assert len(MESSAGES) == 2                       # the caller's list is not extended


def test_an_answer_invalid_twice_names_the_last_error_and_the_repairs():
    err, client, tally = _ask(["not json", '{"no": 1}', OK])
    assert isinstance(err, LLMCallError)
    assert str(err) == f"invalid thing after 2 attempts: no ok (repaired: {NOT_JSON})"
    assert (tally.calls, tally.repairs, len(client.calls)) == (2, 1, 2)


def test_repairs_already_in_the_list_are_named_too():
    repaired = ["earlier"]
    err, _, _ = _ask(["not json", "[]"], repaired)
    assert str(err) == f"invalid thing after 2 attempts: no ok (repaired: earlier | {NOT_JSON})"
    assert repaired == ["earlier", NOT_JSON]


def test_a_cut_off_answer_fails_without_a_repair():
    err, client, tally = _ask([Completion('{"ok": ', "length", 100, 8192), OK])
    assert isinstance(err, LLMCallError) and str(err) == LENGTH_ERROR.format(limit="")
    assert (tally.calls, tally.repairs) == (1, 0)
    assert (tally.input_tokens, tally.output_tokens) == (100, 8192)
    assert len(client.calls) == 1


def test_a_cut_off_answer_names_the_max_tokens_the_client_sent():
    # FakeChatClient knows no limit (above); OpenAIChatClient names the one it sent.
    seen = []
    client = OpenAIChatClient("http://llm/v1", "m", max_output_tokens=512,
                              transport=lambda p: seen.append(p) or _ok('{"ok": ', "length"))
    with pytest.raises(LLMCallError) as err:
        ask_json(client, MESSAGES, FORMAT, _needs_ok, LLMTally(), what="thing")
    assert str(err.value) == LENGTH_ERROR.format(limit=" (512)")
    assert "raise [enrich] max_output_tokens" in str(err.value)    # the app's hint matches it
    assert [p["max_tokens"] for p in seen] == [512]


def test_a_failed_request_is_not_repeated():
    boom = RuntimeError("LLM endpoint: HTTP 400: x")
    err, client, tally = _ask([boom, OK])
    assert isinstance(err, LLMCallError) and str(err) == "LLM endpoint: HTTP 400: x"
    assert err.__cause__ is boom
    assert (tally.calls, tally.repairs) == (1, 0)
    assert (tally.input_tokens, tally.output_tokens) == (None, None)
    assert len(client.calls) == 1
    # An error without a text is named by its type.
    err, client, _ = _ask([TimeoutError(), OK])
    assert str(err) == "TimeoutError" and len(client.calls) == 1


@pytest.mark.parametrize("reply", [
    "```json\n" + OK + "\n```",
    "```\n" + OK + "\n```",
    "\n  ```json\n" + OK + "\n```\n ",
    "  " + OK + "\n",
], ids=["json-fence", "bare-fence", "whitespace-around-fence", "no-fence"])
def test_fenced_json_is_accepted(reply):
    result, _, tally = _ask([reply])
    assert result == 1 and (tally.calls, tally.repairs) == (1, 0)


@pytest.mark.parametrize("reply", [
    "<think>\n\n</think>\n\n" + OK,
    "\n<think>Is it {1}?</think>```json\n" + OK + "\n```",
    "Let me see.\n</think>\n\n" + OK,              # the opening tag stood in the prompt
], ids=["empty-block", "block-and-fence", "no-opening-tag"])
def test_the_thinking_before_the_json_is_no_part_of_it(reply):
    result, _, tally = _ask([reply])
    assert result == 1 and (tally.calls, tally.repairs) == (1, 0)


@pytest.mark.parametrize("fence", ["%s", "```json\n%s\n```"])
def test_a_think_tag_within_the_json_stays(fence):
    reply = fence % json.dumps({"ok": "The tag </think> ends a <think> block."})
    result, _, tally = _ask([reply])
    assert result == "The tag </think> ends a <think> block." and tally.repairs == 0


def test_only_one_fence_is_removed():
    repaired = []
    result, _, tally = _ask(["```json\n```json\n" + OK + "\n```\n```", OK], repaired)
    assert result == 1 and tally.repairs == 1
    assert repaired == [NOT_JSON]


@pytest.mark.parametrize("reply, error", [
    (HUGE_INT, "integer string conversion"),
    (DEEP_JSON, deep_json_error()),
], ids=["huge-int", "deep"])
def test_unparsable_json_counts_as_invalid(reply, error):
    repaired = []
    result, _, tally = _ask([reply, OK], repaired)
    assert result == 1 and tally.repairs == 1
    (repair,) = repaired
    assert error in masked(repair)


def test_tally_keeps_none_until_a_reply_reports_usage():
    tally = LLMTally()
    tally.count(Completion("", "stop", None, None))
    assert (tally.input_tokens, tally.output_tokens) == (None, None)
    tally.count(Completion("", "stop", None, 7))
    tally.count(Completion("", "stop", 50, None))
    assert (tally.input_tokens, tally.output_tokens) == (50, 7)


def test_strict_object_requires_every_key_and_no_other():
    assert strict_object({"a": {"type": "string"}}) == {
        "type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"],
        "additionalProperties": False}
