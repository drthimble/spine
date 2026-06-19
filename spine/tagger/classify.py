# spine/tagger/classify.py
from __future__ import annotations

import json
import re
import urllib.request
from typing import Callable, Protocol

from spine.schema import Event
from spine.tagger.taxonomy import Taxonomy

_LABEL = {"user": "User", "assistant": "Assistant", None: "Note"}


def build_classify_text(events: list[Event], max_chars: int) -> str:
    """A bounded prefix for classification: the conversation title (if any) plus role-labelled
    turns, truncated to max_chars. Coarse domain does not need the full transcript."""
    title = events[0].meta.get("title") if events else None
    parts = [f"Title: {title}"] if title else []
    parts += [f"{_LABEL.get(e.role, 'Note')}: {e.content}" for e in events]
    return "\n".join(parts)[:max_chars]


class Classifier(Protocol):
    """Assigns 0..N taxonomy tags (with confidence) to conversation text. The analog of the
    Sink/Normalizer seams."""
    def classify(self, text: str, taxonomy: Taxonomy) -> list[tuple[str, float]]: ...


class FakeClassifier:
    """In-memory reference Classifier for tests. `fn(text, taxonomy) -> [(tag, conf), ...]`."""

    def __init__(self, fn: Callable[[str, Taxonomy], list[tuple[str, float]]]):
        self._fn = fn
        self.calls = 0

    def classify(self, text: str, taxonomy: Taxonomy) -> list[tuple[str, float]]:
        self.calls += 1
        return self._fn(text, taxonomy)


# Mirrors _tag_schema's shape so the contract is consistent whether the endpoint enforces the
# schema or (falling back) only follows the prompt. _parse_response accepts both this wrapper and
# a bare array, so either way round-trips.
_SYSTEM = ("You are a strict text classifier. Choose zero or more tags from the provided list "
           "that describe the conversation's domain. Reply ONLY with JSON of the form "
           '{"tags": [{"tag": <one of the listed tags>, "confidence": <0..1>}]}. '
           "No prose, no other tags.")


def _tag_schema(tags: tuple[str, ...]) -> dict:
    """OpenAI-style json_schema response_format constraining output to
    {"tags": [{"tag": <one of `tags`>, "confidence": <number>}]}. The enum makes off-taxonomy
    tags and malformed JSON structurally impossible on endpoints that honour structured outputs
    (Ollama, llama.cpp, ...); _parse_response still tolerates free-form output for endpoints
    that ignore it. Root is an object (some strict-mode implementations reject a root array)."""
    return {"type": "json_schema", "json_schema": {
        "name": "conversation_tags", "strict": True,
        "schema": {"type": "object", "additionalProperties": False, "required": ["tags"],
                   "properties": {"tags": {"type": "array", "items": {
                       "type": "object", "additionalProperties": False,
                       "required": ["tag", "confidence"],
                       "properties": {"tag": {"type": "string", "enum": list(tags)},
                                      "confidence": {"type": "number"}}}}}}}}


class LLMClassifier:
    """Calls a local OpenAI-compatible / litellm chat endpoint over urllib (keeps the runtime
    stdlib-only). `transport` is injectable for tests (defaults to a real HTTP POST)."""

    def __init__(self, base_url: str, model: str, api_key: str | None = None,
                 timeout: float = 60.0,
                 transport: Callable[[dict], str] | None = None):
        self._url = f"{base_url.rstrip('/')}/chat/completions"
        self._model = model
        self._api_key = api_key
        self._timeout = timeout
        self._transport = transport or self._http

    def _http(self, payload: dict) -> str:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self._url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        if self._api_key:
            req.add_header("Authorization", f"Bearer {self._api_key}")
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data["choices"][0]["message"]["content"]

    def _payload(self, text: str, taxonomy: Taxonomy) -> dict:
        user = f"Allowed tags:\n{taxonomy.prompt_block}\n\nConversation:\n{text}"
        return {"model": self._model, "temperature": 0.0,
                "response_format": _tag_schema(taxonomy.tags),
                "messages": [{"role": "system", "content": _SYSTEM},
                             {"role": "user", "content": user}]}

    def classify(self, text: str, taxonomy: Taxonomy) -> list[tuple[str, float]]:
        payload = self._payload(text, taxonomy)
        for _ in range(2):                       # one parse-failure retry
            parsed = _parse_response(self._transport(payload), set(taxonomy.tags))
            if parsed is not None:
                return parsed
        return []                                # unparseable twice -> record empty, never wedge


def _extract_items(raw: str) -> list | None:
    """The JSON array of tag objects, or None if unparseable. Prefers a clean full-document
    parse so a {"tags": [...]} structured-output wrapper is read as such (even alongside other
    keys); falls back to the first [...] for ```json fences / prose-wrapped free-form output."""
    try:
        doc = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        doc = None
    if isinstance(doc, dict) and isinstance(doc.get("tags"), list):
        return doc["tags"]
    if isinstance(doc, list):
        return doc
    m = re.search(r"\[.*\]", raw, re.DOTALL)
    if not m:
        return None
    try:
        arr = json.loads(m.group(0))
    except (json.JSONDecodeError, ValueError):
        return None
    return arr if isinstance(arr, list) else None


def _parse_response(raw: str, valid_tags: set[str]) -> list[tuple[str, float]] | None:
    """Returns the (tag, clamped-confidence) pairs limited to valid_tags, de-duplicated
    (highest confidence wins) with zero-confidence tags dropped, or None if the payload is not
    a parseable JSON array of objects. Dropping conf<=0 removes the "none apply" sentinel that
    enum-constrained models emit by enumerating every allowed tag at confidence 0 (it is sentinel
    removal, NOT a confidence floor -- min_confidence at read time is the tunable floor);
    de-duping guards document_tags' (document_id, tag) primary key."""
    items = _extract_items(raw)
    if items is None:
        return None
    best: dict[str, float] = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        tag = it.get("tag")
        if not isinstance(tag, str) or tag not in valid_tags:
            continue
        try:
            conf = float(it.get("confidence", 0.0))
        except (TypeError, ValueError):
            conf = 0.0
        conf = max(0.0, min(1.0, conf))
        if conf <= 0.0:
            continue
        if conf > best.get(tag, 0.0):
            best[tag] = conf
    return list(best.items())
