"""The ways to turn a model's thinking off. A thinking model spends its output on reasoning
before it answers, so the enrichment's answers get cut off. Each way is a piece of
`[enrich] extra_body` that some server takes as "no thinking"; `spine check --enrich` tries them
in order (probe_thinking: a tiny test question per way). The list is a file, not code:
DEFAULT_WAYS ships with the core, `[enrich] thinking_off` names one of your own. Here: loading
it, the test question, and the table work on an extra_body that the check and the app share
(laying a way over it, taking the ways out of it, telling the way it holds, writing it as a TOML
inline table)."""
from __future__ import annotations

import copy
import http.client
import json
import re
import urllib.error
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from spine.config import EnrichConfig
from spine.enrich.llm import ChatClient, EndpointError, without_thought
from spine.errtext import os_reason
from spine.probe import ProbeError

# The shipped list, in the order they are tried:
# - chat_template_kwargs.enable_thinking: vLLM and SGLang with a chat template that reads
#   enable_thinking (Qwen3 and others), also through LiteLLM.
# - chat_template_kwargs.thinking: chat templates in the style of DeepSeek-V3.1 (vLLM, SGLang).
# - reasoning_effort=none: OpenAI (gpt-5.1 and later), vLLM, LiteLLM, and Ollama's
#   /v1/chat/completions, which takes no `think`.
# - reasoning_effort=minimal: OpenAI's gpt-5 family, which knows no "none".
DEFAULT_WAYS = Path(__file__).with_name("thinking_off.json")

# The test question: enough output for "OK" without thinking, too little for a model that thinks
# first, which is cut off. Its own timeout: PROBE_TIMEOUT is too short for a model's answer.
TEST_PROMPT = "Reply with the word OK only."
TEST_MAX_TOKENS = 64
TEST_TIMEOUT = 60.0
# The max_output_tokens recommended when no way works and the configured one is lower: it leaves
# room in a 128K context next to the default max_input_tokens. Never more, never lower.
RAISE_TO = 16384

# `spine check --enrich` prints this, then the data of its [enrich] line as one line of JSON,
# after a line that has some (spine/cli.py). The app reads that line: keep the prefix.
THINKING_LINE = "thinking-setting: "

# A refusal of a test request: the request's body is wrong for this server (an unknown
# parameter, a value it does not take), so a way it holds does not work.
_REFUSED = (400, 422)

_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
_ESCAPES = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\t": "\\t", "\n": "\\n", "\f": "\\f",
            "\r": "\\r"}


@dataclass(frozen=True)
class ThinkingWay:
    """One way: `name` for the output, the path of the leaf it sets
    (`chat_template_kwargs.enable_thinking`, or `reasoning_effort=none` where two ways set one
    leaf), and `extra_body`, the piece laid over the configured extra_body."""
    name: str
    extra_body: dict


@dataclass(frozen=True)
class ThinkingFinding:
    """What probe_thinking found. `kind` is "direct" (the model answers without thinking with the
    configured extra_body), "off" (it thinks, and the way named `way` turns it off: `extra_body`
    is the whole configured extra_body with the way laid over it), "raise" (no way works: set
    max_output_tokens to `max_output_tokens`, which is RAISE_TO) or "stuck" (no way works and
    max_output_tokens is RAISE_TO or more already)."""
    kind: str
    way: str | None = None
    extra_body: dict | None = None
    max_output_tokens: int | None = None


def probe_thinking(enrich: EnrichConfig, ways: list[ThinkingWay],
                   build: Callable[[EnrichConfig], ChatClient]) -> ThinkingFinding:
    """Whether the model of `enrich` (its api_key read) thinks first, and what turns it off: the
    test question (TEST_PROMPT, no response_format) to a client that `build` makes of `enrich`
    with TEST_MAX_TOKENS, TEST_TIMEOUT and the configured extra_body, then, while the model
    thinks, with each of `ways` laid over it (merged), in order; at most one request per way and
    the first. The model answers directly when the answer is finished ("stop"), has text, and
    shows no thinking (Completion.thinking). A way the server refuses (HTTP 400 or 422) does not
    work, and the next one follows. Raises ProbeError, which ends the probe, when the server
    refuses the configured extra_body ("the endpoint refused a test request (HTTP <code>)"),
    answers with any other HTTP error ("the endpoint answered a test request with HTTP <code>":
    a 429 or a 5xx says nothing about a way), or a request fails otherwise ("a test request
    failed: <reason>", e.g. "timed out"; any other exception, e.g. one of another provider's
    client, by the name of its type only). A message never repeats the endpoint's answer (a
    server may echo the key) or the URL."""
    if _answers_directly(enrich, enrich.extra_body, build, trying_way=False):
        return ThinkingFinding("direct")
    for way in ways:
        body = merged(enrich.extra_body, way.extra_body)
        if _answers_directly(enrich, body, build, trying_way=True):
            return ThinkingFinding("off", way=way.name, extra_body=body)
    if enrich.max_output_tokens < RAISE_TO:
        return ThinkingFinding("raise", max_output_tokens=RAISE_TO)
    return ThinkingFinding("stuck")


def _answers_directly(enrich: EnrichConfig, extra_body: dict,
                      build: Callable[[EnrichConfig], ChatClient], *, trying_way: bool) -> bool:
    """One test question with `extra_body`: whether the model answered directly. A refusal is
    False while `trying_way`, else a ProbeError, as is every other failure."""
    client = build(replace(enrich, extra_body=extra_body, max_output_tokens=TEST_MAX_TOKENS,
                           timeout=TEST_TIMEOUT))
    try:
        reply = client.complete([{"role": "user", "content": TEST_PROMPT}], None)
    except EndpointError as exc:
        if exc.status not in _REFUSED:
            raise ProbeError(f"the endpoint answered a test request with HTTP {exc.status}") \
                from None
        if trying_way:
            return False
        raise ProbeError(f"the endpoint refused a test request (HTTP {exc.status})") from None
    # A timeout or a connection that failed (URLError and TimeoutError are OSErrors), a broken
    # answer (http.client), one that is no JSON (ValueError) or has no answer (RuntimeError).
    except (OSError, http.client.HTTPException, ValueError, RuntimeError) as exc:
        cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        raise ProbeError(f"a test request failed: {str(cause) or type(cause).__name__}") \
            from None
    # Any other, e.g. an exception of another provider's client: its type only, for its message
    # may repeat the endpoint's answer.
    except Exception as exc:
        raise ProbeError(f"a test request failed: {type(exc).__name__}") from None
    return (reply.finish_reason == "stop" and bool(without_thought(reply.content).strip())
            and not reply.thinking)


def load_ways(path: Path | None) -> list[ThinkingWay]:
    """The ways in the file at `path` (None: DEFAULT_WAYS): a JSON list (UTF-8) of objects with
    exactly the keys `name` (a non-empty string, each way its own: the name tells the way) and
    `extra_body` (an object, no empty object in it, every value one TOML can hold, so that
    spine.toml can take it). An empty list is no way to try. Raises ValueError "<path>:
    <reason>" on a file that cannot be read or is not such a list; the first fault is named, a
    way by its number from 1."""
    path = DEFAULT_WAYS if path is None else Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"{path}: cannot read: {os_reason(exc)}") from None
    except UnicodeDecodeError as exc:            # before ValueError, whose subclass it is
        raise ValueError(f"{path}: cannot read: {exc}") from None
    except (ValueError, RecursionError) as exc:  # JSONDecodeError, or nesting too deep
        raise ValueError(f"{path}: not JSON: {exc}") from None
    if not isinstance(data, list):
        raise ValueError(f'{path}: not a list of ways ({{"name": ..., "extra_body": {{...}}}})')
    ways = []
    numbers: dict[str, int] = {}                 # the number of the way of each name
    for number, entry in enumerate(data, 1):
        if not isinstance(entry, dict) or set(entry) != {"name", "extra_body"}:
            raise ValueError(f"{path}: way {number}: must be an object with exactly the keys "
                             f"name and extra_body")
        name, body = entry["name"], entry["extra_body"]
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{path}: way {number}: name must be a non-empty string")
        if name in numbers:
            raise ValueError(f"{path}: way {number} ({name}): name already used by way "
                             f"{numbers[name]}")
        numbers[name] = number
        # An empty table sets no leaf: holds_way would find such a way in every extra_body.
        if not isinstance(body, dict) or _has_empty_table(body):
            raise ValueError(f"{path}: way {number} ({name}): extra_body must be an object "
                             f"without an empty one in it")
        try:
            toml_inline(body)
        except TypeError as exc:
            raise ValueError(f"{path}: way {number} ({name}): extra_body cannot be written to "
                             f"TOML: {exc}") from None
        ways.append(ThinkingWay(name, body))
    return ways


def _has_empty_table(table: dict) -> bool:
    return not table or any(isinstance(value, dict) and _has_empty_table(value)
                            for value in table.values())


def merged(base: dict, piece: dict) -> dict:
    """`piece` laid over `base`, deep: a table in both is merged in turn, any other key of
    `piece` wins, the other keys of `base` stay. A new table all the way down; `base` and `piece`
    stay as they are."""
    out = copy.deepcopy(base)
    _merge_into(out, piece)
    return out


def _merge_into(table: dict, piece: dict) -> None:
    for key, value in piece.items():
        if isinstance(value, dict) and isinstance(table.get(key), dict):
            _merge_into(table[key], value)
        else:
            table[key] = copy.deepcopy(value)


def strip_ways(extra_body: dict, ways: list[ThinkingWay]) -> dict:
    """A copy of `extra_body` without every leaf that one of `ways` sets with exactly that value
    (of the same type: 0 is not false); a table that becomes empty by this goes too. Every other
    key stays, so does a leaf with another value: that is no way's setting."""
    out = copy.deepcopy(extra_body)
    for way in ways:
        for path, value in _leaves(way.extra_body):
            if _holds_leaf(out, path, value):
                _delete(out, path)
    return out


def holds_way(extra_body: dict, ways: list[ThinkingWay]) -> str | None:
    """The name of the first of `ways` whose leaves `extra_body` all holds, each with exactly
    the way's value (as strip_ways compares); None when it holds none."""
    for way in ways:
        if all(_holds_leaf(extra_body, path, value) for path, value in _leaves(way.extra_body)):
            return way.name
    return None


def _leaves(table: dict, prefix: tuple = ()):
    """(path, value) of every leaf of `table`: a value that is no table, at its key path."""
    for key, value in table.items():
        if isinstance(value, dict):
            yield from _leaves(value, prefix + (key,))
        else:
            yield prefix + (key,), value


def _holds_leaf(table: dict, path: tuple, value: object) -> bool:
    for key in path:
        if not isinstance(table, dict) or key not in table:
            return False
        table = table[key]
    return _same(table, value)


def _delete(table: dict, path: tuple) -> None:
    """Delete the leaf at `path` (it is there), then each table on the way that became empty."""
    parents = []
    for key in path[:-1]:
        parents.append(table)
        table = table[key]
    del table[path[-1]]
    for parent, key in zip(reversed(parents), reversed(path[:-1])):
        if parent[key]:
            break
        del parent[key]


def _same(a: object, b: object) -> bool:
    """Equal and of one kind all the way down: Python's == takes False for 0 and 1 for 1.0."""
    if _kind(a) is not _kind(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_same(a[key], b[key]) for key in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(map(_same, a, b))
    return a == b


def _kind(value: object) -> type:
    # bool before int, whose subclass it is.
    return next((kind for kind in (bool, int, float, str, list, dict) if isinstance(value, kind)),
                type(value))


def toml_inline(table: dict) -> str:
    """`table` as a TOML inline table, e.g. "{ chat_template_kwargs = { enable_thinking = false
    } }" ("{}" when empty), to copy into spine.toml. Values: str, bool, int, float, tables and
    lists of them. A key of only A-Z a-z 0-9 _ - stands bare, any other in quotes. Raises
    TypeError "no TOML value for <type>" or "no TOML key for <type>" on anything else (None,
    bytes, a tuple, a key that is no string)."""
    if not table:
        return "{}"
    return "{ " + ", ".join(f"{_toml_key(key)} = {_toml_value(value)}"
                            for key, value in table.items()) + " }"


def _toml_key(key: object) -> str:
    if not isinstance(key, str):
        raise TypeError(f"no TOML key for {type(key).__name__}")
    return key if _BARE_KEY.fullmatch(key) else _toml_str(key)


def _toml_value(value: object) -> str:
    if isinstance(value, bool):                  # before int, whose subclass it is
        return "true" if value else "false"
    if isinstance(value, int):
        return repr(int(value))
    if isinstance(value, float):
        return repr(float(value))     # Python's repr is TOML too: 0.2, 1e+300, inf, nan
    if isinstance(value, str):
        return _toml_str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    if isinstance(value, dict):
        return toml_inline(value)
    raise TypeError(f"no TOML value for {type(value).__name__}")


def _toml_str(text: str) -> str:
    """A TOML basic string: the quote, the backslash and the control characters escaped."""
    return '"' + "".join(
        _ESCAPES.get(char) or (f"\\u{ord(char):04X}" if ord(char) < 0x20 or ord(char) == 0x7F
                               else char)
        for char in text) + '"'
