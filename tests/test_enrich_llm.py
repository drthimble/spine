import io
import json
import re
import urllib.error
import urllib.request

import pytest

from spine.config import EnrichConfig
from spine.enrich.llm import (LLM_PROVIDERS, Completion, FakeChatClient, OpenAIChatClient)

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
    assert seen == [{"model": "m", "messages": USER, "temperature": 0, "max_tokens": 8192}]
    assert client.model == "m"


def test_completion_reads_content_finish_reason_and_usage():
    client = OpenAIChatClient("http://llm/v1", "m",
                              transport=lambda p: _ok('{"title": "t"}', finish="length"))
    assert client.complete(USER, None) == Completion('{"title": "t"}', "length", 7, 3)
    # With thinking on, the message also carries reasoning_content: only `content` is read.
    reply = _ok("answer")
    reply["choices"][0]["message"]["reasoning_content"] = "thinking out loud"
    reply["usage"]["total_tokens"] = 10
    client = OpenAIChatClient("http://llm/v1", "m", transport=lambda p: reply)
    assert client.complete(USER, None) == Completion("answer", "stop", 7, 3)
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


def test_no_response_format_key_when_none():
    seen = []
    client = OpenAIChatClient("http://llm/v1", "m",
                              transport=lambda p: seen.append(p) or _ok("{}"))
    client.complete(USER, None)
    assert "response_format" not in seen[0]


def test_response_without_choices_raises():
    for reply in ({"usage": {"prompt_tokens": 7}}, {"choices": []}):
        client = OpenAIChatClient("http://llm/v1", "m", transport=lambda p, r=reply: r)
        with pytest.raises(RuntimeError, match="^LLM response has no choices$"):
            client.complete(USER, None)


def test_choice_without_a_message_raises():
    for choice in ({"finish_reason": "stop"}, {"message": None}, {"message": "answer"}):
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
    assert json.loads(req.data) == {"model": "m", "messages": USER, "temperature": 0,
                                    "max_tokens": 8192}
    assert timeout == 12.5
    OpenAIChatClient("http://llm/v1", "m").complete(USER, None)
    assert seen[1][0].full_url == "http://llm/v1/chat/completions"
    assert not seen[1][0].has_header("Authorization")
    assert seen[1][1] == 900.0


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


def test_openai_provider_is_registered(monkeypatch):
    cfg = EnrichConfig(base_url="http://llm/v1/", model="m", areas="areas.txt", api_key="k",
                       timeout=30.0, max_output_tokens=256,
                       extra_body={"chat_template_kwargs": {"enable_thinking": False}})
    client = LLM_PROVIDERS["openai"](cfg)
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
