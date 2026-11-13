"""The LLM seam of the enrichment: a ChatClient sends one chat completion request and returns the
answer as a Completion. LLM_PROVIDERS builds the client named by `[enrich] provider`."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Protocol

from spine.config import EnrichConfig


@dataclass(frozen=True)
class Completion:
    """One answer. `content` is the reply text ("" when the endpoint sent none); `finish_reason`
    is "stop", "length" (cut off at max_tokens), ... or None; the token counts are the endpoint's
    usage figures, None when it reports none or no integer."""
    content: str
    finish_reason: str | None
    input_tokens: int | None
    output_tokens: int | None


class ChatClient(Protocol):
    """Sends one chat completion request. `response_format` is an OpenAI-style structured-output
    spec (or None). Raises on any failure; never returns an empty Completion for an error."""
    model: str

    def complete(self, messages: list[dict], response_format: dict | None) -> Completion: ...


class OpenAIChatClient:
    """Any OpenAI-compatible /chat/completions endpoint (a LiteLLM proxy, vLLM, Ollama, ...) over
    urllib, so the runtime stays stdlib-only. `extra_body` is merged into every request and wins
    over the default fields. `transport` is injectable for tests: it takes the request body and
    returns the parsed response (default: a real HTTP POST, sent once more when the connection
    dropped; an injected transport is not retried)."""

    def __init__(self, base_url: str, model: str, *, api_key: str | None = None,
                 timeout: float = 900.0, max_output_tokens: int = 8192,
                 extra_body: dict | None = None,
                 transport: Callable[[dict], dict] | None = None):
        self.model = model
        self._url = f"{base_url.rstrip('/')}/chat/completions"
        self._api_key = api_key
        self._timeout = timeout
        self._max_output_tokens = max_output_tokens
        self._extra_body = dict(extra_body or {})
        self._transport = transport or self._http

    def _http(self, payload: dict) -> dict:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self._url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        if self._api_key:
            req.add_header("Authorization", f"Bearer {self._api_key}")
        try:
            return self._post(req)
        except (ConnectionError, urllib.error.URLError) as exc:
            # urllib wraps an error while sending in a URLError, but not one while reading.
            cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            if not isinstance(cause, ConnectionError):
                raise    # a timeout (a hanging endpoint must not cost twice), SSL, DNS, ...
        # The connection dropped (reset, aborted, refused, broken pipe): the same request once
        # more, at once. A second failure is raised.
        return self._post(req)

    def _post(self, req: urllib.request.Request) -> dict:
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            # The body says why, e.g. a 400 for a request above the model's context length.
            reason = exc.read().decode("utf-8", errors="replace")
            exc.close()                    # the error carries the open response body
            raise RuntimeError(f"LLM endpoint: HTTP {exc.code}: {reason[:500]}") from None

    def complete(self, messages: list[dict], response_format: dict | None) -> Completion:
        payload = {"model": self.model, "messages": messages, "temperature": 0,
                   "max_tokens": self._max_output_tokens}
        if response_format is not None:
            payload["response_format"] = response_format
        payload.update(self._extra_body)
        data = self._transport(payload)
        choices = data.get("choices")
        if not choices:
            raise RuntimeError("LLM response has no choices")
        # Only `content` is read: a thinking model also sends `reasoning_content`.
        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise RuntimeError("LLM response has no message")
        content = message.get("content")
        if not isinstance(content, (str, type(None))):    # e.g. a list of content parts
            raise RuntimeError(f"LLM response content is not text ({type(content).__name__})")
        usage = data.get("usage")
        if not isinstance(usage, dict):
            usage = {}
        return Completion(content=content or "",
                          finish_reason=choices[0].get("finish_reason"),
                          input_tokens=_token_count(usage.get("prompt_tokens")),
                          output_tokens=_token_count(usage.get("completion_tokens")))


def _token_count(value) -> int | None:
    """A usage figure if it is an integer, else None: the counts are summed up. A bool is no
    count, although Python makes it an int."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


class FakeChatClient:
    """In-memory ChatClient for tests. Each call takes the next of `replies`: a str becomes
    Completion(s, "stop", 100, 10), a Completion is returned as is, an Exception is raised.
    `calls` records (a copy of messages, response_format) per call, since the caller may extend
    the list afterwards (the repair round)."""

    def __init__(self, replies: list, model: str = "fake-model"):
        self.model = model
        self._replies = list(replies)
        self.calls: list[tuple[list[dict], dict | None]] = []

    def complete(self, messages: list[dict], response_format: dict | None) -> Completion:
        self.calls.append((list(messages), response_format))
        if not self._replies:
            raise AssertionError("FakeChatClient: no reply left")
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, str):
            return Completion(reply, "stop", 100, 10)
        if isinstance(reply, Completion):
            return reply
        raise TypeError(f"FakeChatClient: unsupported reply {reply!r}")


def _openai(cfg: EnrichConfig) -> ChatClient:
    return OpenAIChatClient(cfg.base_url, cfg.model, api_key=cfg.api_key, timeout=cfg.timeout,
                            max_output_tokens=cfg.max_output_tokens, extra_body=cfg.extra_body)


# `[enrich] provider` names the entry. The rest of EnrichConfig (areas, language,
# max_input_tokens) belongs to the enricher, not the client.
LLM_PROVIDERS: dict[str, Callable[[EnrichConfig], ChatClient]] = {"openai": _openai}
