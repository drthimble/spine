import json
import tomllib
from pathlib import Path

import pytest

from spine.enrich.thinking import (DEFAULT_WAYS, ThinkingWay, holds_way, load_ways, merged,
                                   strip_ways, toml_inline)

OFF = {"chat_template_kwargs": {"enable_thinking": False}}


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
