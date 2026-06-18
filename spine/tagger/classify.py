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


_SYSTEM = ("You are a strict text classifier. Choose zero or more tags from the provided list "
           "that describe the conversation's domain. Reply ONLY with a JSON array of objects "
           '{"tag": <one of the listed tags>, "confidence": <0..1>}. No prose, no other tags.')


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
                "messages": [{"role": "system", "content": _SYSTEM},
                             {"role": "user", "content": user}]}

    def classify(self, text: str, taxonomy: Taxonomy) -> list[tuple[str, float]]:
        payload = self._payload(text, taxonomy)
        for _ in range(2):                       # one parse-failure retry
            parsed = _parse_response(self._transport(payload), set(taxonomy.tags))
            if parsed is not None:
                return parsed
        return []                                # unparseable twice -> record empty, never wedge


def _parse_response(raw: str, valid_tags: set[str]) -> list[tuple[str, float]] | None:
    """Returns the (tag, clamped-confidence) pairs limited to valid_tags, or None if the
    payload is not a parseable JSON array of objects."""
    m = re.search(r"\[.*\]", raw, re.DOTALL)     # tolerate ```json fences / surrounding prose
    if not m:
        return None
    try:
        items = json.loads(m.group(0))
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(items, list):
        return None
    out: list[tuple[str, float]] = []
    for it in items:
        if not isinstance(it, dict) or "tag" not in it:
            continue
        tag = it["tag"]
        if tag not in valid_tags:
            continue
        try:
            conf = float(it.get("confidence", 0.0))
        except (TypeError, ValueError):
            conf = 0.0
        out.append((tag, max(0.0, min(1.0, conf))))
    return out
