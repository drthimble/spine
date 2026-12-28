import json
import tomllib
import urllib.error
from pathlib import Path

import pytest

from spine.config import EnrichConfig
from spine.enrich.llm import EndpointError, OpenAIChatClient
from spine.enrich.thinking import (DEFAULT_WAYS, RAISE_TO, TEST_MAX_TOKENS, TEST_PROMPT,
                                   TEST_TIMEOUT, ThinkingFinding, ThinkingWay, holds_way,
                                   load_ways, merged, probe_thinking, strip_ways, toml_inline)
from spine.probe import ProbeError

OFF = {"chat_template_kwargs": {"enable_thinking": False}}
KEY = "sekret-123"


def test_shipped_ways_load():
    ways = load_ways(None)
    assert ways and ways[0] == ThinkingWay("chat_template_kwargs.enable_thinking", OFF)
    assert [way.name for way in ways] == [
        "chat_template_kwargs.enable_thinking", "chat_template_kwargs.thinking",
        "reasoning_effort=none", "reasoning_effort=minimal"]
    assert load_ways(DEFAULT_WAYS) == ways
    for way in ways:                 # each one can be written into spine.toml
        assert tomllib.loads(f"x = {toml_inline(way.extra_body)}")["x"] == way.extra_body


def test_a_custom_ways_file_loads(tmp_path):
    path = tmp_path / "ways.json"
    path.write_text(json.dumps([{"name": "think", "extra_body": {"think": False}}]),
                    encoding="utf-8")
    assert load_ways(path) == [ThinkingWay("think", {"think": False})]
    path.write_text("[]", encoding="utf-8")            # no way to try: allowed
    assert load_ways(path) == []


@pytest.mark.parametrize("content, reason", [
    (None, "cannot read: No such file or directory"),
    (b"\xff[]", "cannot read: 'utf-8' codec can't decode byte 0xff"),
    (b"[{", "not JSON: "),
    (b'{"name": "x", "extra_body": {"a": 1}}',
     'not a list of ways ({"name": ..., "extra_body": {...}})'),
    (b'[["x"]]', "way 1: must be an object with exactly the keys name and extra_body"),
    (b'[{"name": "x"}]', "way 1: must be an object with exactly the keys name and extra_body"),
    (b'[{"name": "x", "extra_body": {"a": 1}, "note": "y"}]',
     "way 1: must be an object with exactly the keys name and extra_body"),
    (b'[{"name": "a", "extra_body": {"a": 1}}, {"name": " ", "extra_body": {"a": 1}}]',
     "way 2: name must be a non-empty string"),
    (b'[{"name": 3, "extra_body": {"a": 1}}]', "way 1: name must be a non-empty string"),
    (b'[{"name": "x", "extra_body": [1]}]',
     "way 1 (x): extra_body must be an object without an empty one in it"),
    (b'[{"name": "x", "extra_body": {}}]',
     "way 1 (x): extra_body must be an object without an empty one in it"),
    (b'[{"name": "x", "extra_body": {"a": {}}}]',
     "way 1 (x): extra_body must be an object without an empty one in it"),
    (b'[{"name": "x", "extra_body": {"a": {"b": null}}}]',
     "way 1 (x): extra_body cannot be written to TOML: no TOML value for None"),
    # The name tells the way (the check's data, the app's state line): one name, one way.
    (b'[{"name": "a", "extra_body": {"a": 1}}, {"name": "b", "extra_body": {"b": 1}}, '
     b'{"name": "a", "extra_body": {"c": 1}}]',
     "way 3 (a): name already used by way 1"),
])
def test_a_bad_ways_file_names_path_and_reason(tmp_path, content, reason):
    path = tmp_path / "ways.json"
    if content is not None:
        path.write_bytes(content)
    with pytest.raises(ValueError) as exc:
        load_ways(path)
    assert str(exc.value).startswith(f"{path}: {reason}")


def test_merged_is_deep():
    assert merged({"chat_template_kwargs": {"a": 1}, "top_k": 5},
                  {"chat_template_kwargs": {"enable_thinking": False}}) == \
        {"chat_template_kwargs": {"a": 1, "enable_thinking": False}, "top_k": 5}


def test_merged_lets_the_piece_win_and_leaves_both_unchanged():
    base = {"chat_template_kwargs": {"enable_thinking": True, "a": [1]}, "x": {"y": 1}}
    piece = {"chat_template_kwargs": {"enable_thinking": False}, "x": 2, "z": {"w": 3}}
    out = merged(base, piece)
    assert out == {"chat_template_kwargs": {"enable_thinking": False, "a": [1]}, "x": 2,
                   "z": {"w": 3}}
    # A new table all the way down: changing it changes neither base nor piece.
    out["chat_template_kwargs"]["a"].append(2)
    out["z"]["w"] = 4
    assert base == {"chat_template_kwargs": {"enable_thinking": True, "a": [1]}, "x": {"y": 1}}
    assert piece == {"chat_template_kwargs": {"enable_thinking": False}, "x": 2, "z": {"w": 3}}
    assert merged({"x": 1}, {"x": {"y": 2}}) == {"x": {"y": 2}}       # a table replaces a leaf


def test_strip_ways_keeps_other_keys():
    ways = load_ways(None)
    assert strip_ways({"chat_template_kwargs": {"enable_thinking": False, "a": 1}, "top_k": 5},
                      ways) == {"chat_template_kwargs": {"a": 1}, "top_k": 5}
    assert strip_ways({"chat_template_kwargs": {"enable_thinking": True}}, ways) == \
        {"chat_template_kwargs": {"enable_thinking": True}}          # other value: not a way


def test_strip_ways_drops_emptied_tables_and_only_exact_values():
    ways = load_ways(None)
    body = {"chat_template_kwargs": {"enable_thinking": False, "thinking": False},
            "reasoning_effort": "none", "keep": {}}
    assert strip_ways(body, ways) == {"keep": {}}          # emptied by the strip: gone
    assert body["reasoning_effort"] == "none"              # the input stays as it is
    # Exactly the way's value: 0 is not false, "None" not "none".
    odd = {"chat_template_kwargs": {"enable_thinking": 0}, "reasoning_effort": "None"}
    assert strip_ways(odd, ways) == odd
    assert strip_ways({}, ways) == {}


def test_holds_way():
    ways = load_ways(None)
    assert holds_way({"top_k": 5, **OFF}, ways) == "chat_template_kwargs.enable_thinking"
    assert holds_way({"chat_template_kwargs": {"thinking": False, "a": 1}},
                     ways) == "chat_template_kwargs.thinking"
    assert holds_way({"reasoning_effort": "minimal"}, ways) == "reasoning_effort=minimal"
    for body in ({}, {"chat_template_kwargs": {"enable_thinking": True}},
                 {"chat_template_kwargs": {"enable_thinking": 0}}, {"chat_template_kwargs": False},
                 {"reasoning_effort": "low"}):
        assert holds_way(body, ways) is None, body
    # Every leaf of a way, and the first way that matches.
    two = [ThinkingWay("both", {"a": {"x": False}, "b": 1}), ThinkingWay("b", {"b": 1})]
    assert holds_way({"a": {"x": False}, "b": 1}, two) == "both"
    assert holds_way({"a": {"x": True}, "b": 1}, two) == "b"
    assert holds_way({"a": {"x": False}}, two) is None


def test_toml_inline():
    assert toml_inline({"chat_template_kwargs": {"enable_thinking": False}}) == \
        "{ chat_template_kwargs = { enable_thinking = false } }"
    assert toml_inline({}) == "{}"
    assert toml_inline({"reasoning_effort": "none", "top_k": 5, "temperature": 0.2,
                        "stop": ["a", 1], "x": {}}) == \
        '{ reasoning_effort = "none", top_k = 5, temperature = 0.2, stop = ["a", 1], x = {} }'


def test_toml_inline_quotes_and_escapes_what_toml_needs():
    table = {"a.b": 'say "hi"\\', "": "tab\tnew\nline\x7f\x00", "ü": [[], [{"k": True}]],
             "big": 1e300, "neg": -3, "inf": float("inf")}
    text = toml_inline(table)
    assert text.startswith('{ "a.b" = "say \\"hi\\"\\\\", "" = ')
    assert tomllib.loads(f"x = {text}")["x"] == table          # TOML reads back the same table


@pytest.mark.parametrize("value", [None, b"x", (1, 2), {1: "a"}])
def test_toml_inline_refuses_what_toml_cannot_hold(value):
    with pytest.raises(TypeError, match="^no TOML (value|key) for "):
        toml_inline({"a": value})


def test_the_default_ways_file_sits_next_to_the_module():
    assert DEFAULT_WAYS == Path(__file__).parent.parent / "spine" / "enrich" / "thinking_off.json"


# -- the test question -------------------------------------------------------------------------

OK = {"choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}]}
THINKS = {"choices": [{"message": {"content": None}, "finish_reason": "length"}]}


def _cfg(**kwargs) -> EnrichConfig:
    return EnrichConfig("http://llm/v1", "m", "tags.txt", api_key=KEY, **kwargs)


def _off(payload) -> bool:
    return payload.get("chat_template_kwargs", {}).get("enable_thinking") is False


def _builder(answer=None):
    """A build for probe_thinking: an OpenAIChatClient over a transport that hands each payload
    to `answer` and returns its reply, or raises it when it is an exception. The default answer:
    "OK" once the request turns enable_thinking off, else an answer cut off in thought. Returns
    (build, the configs built, the payloads sent)."""
    answer = answer or (lambda payload: OK if _off(payload) else THINKS)
    built, sent = [], []

    def build(cfg):
        built.append(cfg)

        def transport(payload):
            sent.append(payload)
            reply = answer(payload)
            if isinstance(reply, Exception):
                raise reply
            return reply
        return OpenAIChatClient(cfg.base_url, cfg.model, api_key=cfg.api_key,
                                timeout=cfg.timeout, max_output_tokens=cfg.max_output_tokens,
                                sampling=cfg.sampling, extra_body=cfg.extra_body,
                                transport=transport)
    return build, built, sent


def test_a_direct_model_needs_nothing():
    build, built, sent = _builder(lambda payload: OK)
    assert probe_thinking(_cfg(), load_ways(None), build) == ThinkingFinding("direct")
    (cfg,) = built
    assert (cfg.max_output_tokens, cfg.timeout, cfg.api_key) == (TEST_MAX_TOKENS, TEST_TIMEOUT,
                                                                  KEY)
    (payload,) = sent                        # one request, no response_format
    assert payload == {"model": "m", "messages": [{"role": "user", "content": TEST_PROMPT}],
                       "max_tokens": TEST_MAX_TOKENS}


def test_an_empty_block_before_the_answer_is_no_thinking():
    reply = {"choices": [{"message": {"content": "<think>\n\n</think>\n\nOK"},
                          "finish_reason": "stop"}]}
    build, _, _ = _builder(lambda payload: reply)
    assert probe_thinking(_cfg(), load_ways(None), build) == ThinkingFinding("direct")


def test_the_test_values():
    assert (TEST_PROMPT, TEST_MAX_TOKENS, TEST_TIMEOUT, RAISE_TO) == (
        "Reply with the word OK only.", 64, 60.0, 16384)


@pytest.mark.parametrize("message, finish_reason", [
    ({"content": None}, "length"),                          # cut off in thought
    ({"content": "OK"}, "length"),
    ({"content": " \n"}, "stop"),                           # no answer
    ({"content": "<think>\n\n</think>\n"}, "stop"),         # nor here
    ({"content": "<think>\n"}, "stop"),
    ({"content": "OK", "reasoning_content": "Let me see."}, "stop"),
    ({"content": "<think>OK?</think>OK"}, "stop"),
    ({"content": "OK"}, None),
])
def test_only_a_finished_answer_without_thinking_is_direct(message, finish_reason):
    reply = {"choices": [{"message": message, "finish_reason": finish_reason}]}
    build, _, sent = _builder(lambda payload: OK if payload is not sent[0] else reply)
    finding = probe_thinking(_cfg(), load_ways(None), build)
    assert (finding.kind, len(sent)) == ("off", 2)


def test_the_first_working_way_is_found():
    build, built, sent = _builder()
    f = probe_thinking(_cfg(), load_ways(None), build)
    assert (f.kind, f.way) == ("off", "chat_template_kwargs.enable_thinking")
    assert f.extra_body == {"chat_template_kwargs": {"enable_thinking": False}}
    assert f.max_output_tokens is None
    assert len(sent) == 2 and "chat_template_kwargs" not in sent[0]
    assert [cfg.extra_body for cfg in built] == [{}, OFF]


def test_a_refused_way_is_skipped():
    def answer(payload):
        kwargs = payload.get("chat_template_kwargs", {})
        if "enable_thinking" in kwargs:
            return EndpointError(400, "unknown parameter")
        return OK if kwargs.get("thinking") is False else THINKS

    build, _, sent = _builder(answer)
    f = probe_thinking(_cfg(), load_ways(None), build)
    assert (f.kind, f.way, f.extra_body) == ("off", "chat_template_kwargs.thinking",
                                             {"chat_template_kwargs": {"thinking": False}})
    assert len(sent) == 3


def test_a_way_refused_with_422_is_skipped_too():
    def answer(payload):
        if _off(payload):
            return EndpointError(422, "unprocessable")
        return OK if payload.get("reasoning_effort") == "none" else THINKS

    build, _, _ = _builder(answer)
    f = probe_thinking(_cfg(), load_ways(None), build)
    assert (f.kind, f.way) == ("off", "reasoning_effort=none")


@pytest.mark.parametrize("error, reason", [
    (EndpointError(503, "busy"), "the endpoint answered a test request with HTTP 503"),
    (EndpointError(429, "slow down"), "the endpoint answered a test request with HTTP 429"),
    (EndpointError(404, "no such model"), "the endpoint answered a test request with HTTP 404"),
    (TimeoutError("timed out"), "a test request failed: timed out"),
    (urllib.error.URLError(ConnectionRefusedError(61, "Connection refused")),
     "a test request failed: [Errno 61] Connection refused"),
    (TimeoutError(), "a test request failed: TimeoutError"),
    (json.JSONDecodeError("Expecting value", "<html>", 0),
     "a test request failed: Expecting value: line 1 column 1 (char 0)"),
])
def test_a_server_error_ends_the_probe(error, reason):
    # Only a refusal (400, 422) says a way does not work; anything else says nothing about it.
    build, _, sent = _builder(lambda payload: error if _off(payload) else THINKS)
    with pytest.raises(ProbeError) as exc:
        probe_thinking(_cfg(), load_ways(None), build)
    assert str(exc.value) == reason
    assert len(sent) == 2                                    # no further way is tried


def test_an_answer_without_choices_ends_the_probe():
    build, _, _ = _builder(lambda payload: {"choices": []})
    with pytest.raises(ProbeError, match="^a test request failed: LLM response has no choices$"):
        probe_thinking(_cfg(), load_ways(None), build)


@pytest.mark.parametrize("status", [400, 422])
def test_a_refused_configured_body_is_an_error(status):
    build, _, sent = _builder(lambda payload: EndpointError(status, "unknown parameter"))
    with pytest.raises(ProbeError) as exc:
        probe_thinking(_cfg(extra_body={"bogus": 1}), load_ways(None), build)
    assert str(exc.value) == f"the endpoint refused a test request (HTTP {status})"
    assert len(sent) == 1


def test_nothing_works_recommends_16384():
    build, _, sent = _builder(lambda payload: THINKS)
    ways = load_ways(None)
    assert probe_thinking(_cfg(max_output_tokens=8192), ways, build) == ThinkingFinding(
        "raise", max_output_tokens=16384)
    assert len(sent) == 1 + len(ways)                       # the first, then one per way
    assert [payload.get("reasoning_effort") for payload in sent] == [None, None, None, "none",
                                                                    "minimal"]


@pytest.mark.parametrize("max_output_tokens", [16384, 32768])
def test_nothing_works_with_16384_is_stuck(max_output_tokens):
    build, _, _ = _builder(lambda payload: THINKS)
    assert probe_thinking(_cfg(max_output_tokens=max_output_tokens), load_ways(None),
                          build) == ThinkingFinding("stuck")


def test_no_way_to_try_goes_straight_to_the_limit():
    build, _, sent = _builder()
    assert probe_thinking(_cfg(), [], build).kind == "raise"
    assert len(sent) == 1


def test_hand_set_keys_stay_in_the_found_body():
    build, _, sent = _builder()
    body = {"top_k": 5, "chat_template_kwargs": {"a": 1}}
    f = probe_thinking(_cfg(extra_body=body), load_ways(None), build)
    assert f.extra_body == {"top_k": 5, "chat_template_kwargs": {"a": 1, "enable_thinking": False}}
    assert sent[1]["top_k"] == 5 and sent[1]["chat_template_kwargs"] == f.extra_body[
        "chat_template_kwargs"]
    assert body == {"top_k": 5, "chat_template_kwargs": {"a": 1}}       # left as it was


def test_a_hand_set_body_that_works_is_direct():
    build, _, sent = _builder()
    assert probe_thinking(_cfg(extra_body=OFF), load_ways(None), build).kind == "direct"
    assert len(sent) == 1


@pytest.mark.parametrize("first, error", [
    (True, EndpointError(400, f"bad key {KEY}")),
    (False, EndpointError(503, f"bad key {KEY}")),
    (False, EndpointError(500, f"Authorization: Bearer {KEY}")),
    (False, EndpointError(422, f"bad key {KEY}")),        # a way refused, then nothing works
])
def test_the_key_never_reaches_a_message(first, error):
    # The endpoint's answer is not repeated: a server may echo what it was sent.
    build, _, _ = _builder(lambda payload: error if first or _off(payload) else THINKS)
    try:
        finding = probe_thinking(_cfg(), load_ways(None), build)
    except ProbeError as exc:
        assert KEY not in str(exc)
    else:
        assert KEY not in repr(finding)
