"""The LLM seam of the enrichment, which the wiki shares: a ChatClient sends one chat completion
request and returns the answer as a Completion. LLM_PROVIDERS builds the client named by
`[enrich] provider`. On top of it, ask_json is the JSON call with one repair round that the
enrichment and the wiki's page and split calls make."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Protocol, TypeVar

from spine.config import EnrichConfig
from spine.probe import Notice, ProbeError, probe_get

# The mechanics of ask_json, so they stay in code. REPAIR is part of the enrichment's message
# layout and so under ENRICH_VERSION (spine/enrich/schema.py). The wiki's page and split calls
# share it, so a wiki-specific text needs its own parameter, not an edit of REPAIR.
# Per call: the answer plus one repair round.
MAX_ATTEMPTS = 2
REPAIR = "Your reply was not valid: {error}. Reply with the corrected JSON object only."
# `limit` is " (<n>)" when the client names the max_tokens it sent, else "". Keep
# "raise [enrich] max_output_tokens" in it: the app recognizes the failure by it (and no line of
# `spine check` has it).
LENGTH_ERROR = ("output cut off at max_output_tokens{limit}: run spine check --enrich (it finds "
                "what turns the model's thinking off, or says what is left), or raise [enrich] "
                "max_output_tokens")

# At most one fence around the whole reply: ``` or ```json.
_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)
# A <think> block at the start of a reply, closed or (cut off) not: its text is group 1.
_THINK_BLOCK = re.compile(r"\s*<think>(.*?)(?:</think>|\Z)", re.DOTALL)
# The text up to the first </think> of a reply without the opening tag, which the chat template
# put into the prompt (e.g. Qwen3-*-Thinking-2507): group 1.
_THINK_END = re.compile(r"(.*?)</think>", re.DOTALL)


@dataclass(frozen=True)
class Completion:
    """One answer. `content` is the reply text ("" when the endpoint sent none); `finish_reason`
    is "stop", "length" (cut off at max_tokens), ... or None; the token counts are the endpoint's
    usage figures, None when it reports none or no integer. `thinking` is True when the answer
    shows that the model thought first (_thought says how it tells); ask_json reads only
    `content`."""
    content: str
    finish_reason: str | None
    input_tokens: int | None
    output_tokens: int | None
    thinking: bool = False


class ChatClient(Protocol):
    """Sends one chat completion request. `response_format` is an OpenAI-style structured-output
    spec (or None). Raises on any failure; never returns an empty Completion for an error.
    Optional, outside the Protocol: `max_output_tokens`, the max_tokens it sends, which the
    message of a cut-off answer names (ask_json)."""
    model: str

    def complete(self, messages: list[dict], response_format: dict | None) -> Completion: ...


class EndpointError(RuntimeError):
    """The endpoint answered a request with an HTTP error: `status` is its code, the message
    "LLM endpoint: HTTP <status>: <reason>", the reason (the answer's body) cut to 500
    characters. A RuntimeError like every other failure of a request."""

    def __init__(self, status: int, reason: str):
        super().__init__(f"LLM endpoint: HTTP {status}: {reason[:500]}")
        self.status = status


class OpenAIChatClient:
    """Any OpenAI-compatible /chat/completions endpoint (a LiteLLM proxy, vLLM, Ollama, ...) over
    urllib, so the runtime stays stdlib-only. `extra_body` is merged into every request and wins
    over the default fields. `transport` is injectable for tests: it takes the request body and
    returns the parsed response (default: a real HTTP POST, sent once more when the connection
    dropped; an injected transport is not retried). `probe` checks the endpoint over HTTP, also
    with an injected transport."""

    def __init__(self, base_url: str, model: str, *, api_key: str | None = None,
                 timeout: float = EnrichConfig.timeout,
                 max_output_tokens: int = EnrichConfig.max_output_tokens,
                 extra_body: dict | None = None,
                 transport: Callable[[dict], dict] | None = None):
        self.model = model
        self._base_url = base_url.rstrip("/")
        self._url = f"{self._base_url}/chat/completions"
        self._api_key = api_key
        self._timeout = timeout
        self.max_output_tokens = max_output_tokens
        self._extra_body = dict(extra_body or {})
        self._transport = transport or self._http

    def _http(self, payload: dict) -> dict:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self._url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        if self._api_key:
            req.add_unredirected_header("Authorization", f"Bearer {self._api_key}")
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
            raise EndpointError(exc.code, reason) from None

    def probe(self) -> str:
        """The optional probe hook (spine/probe.py): GET <base_url>/models with the key, once,
        within PROBE_TIMEOUT. "reachable; model <model> listed", or the Notice "… not listed",
        from an OpenAI-style model list, "reachable (no /models)" on a 404 (not every endpoint has
        one; a base_url with a wrong path prefix answers 404 too, which cannot be told apart).
        Raises ProbeError "the endpoint refused the key (HTTP 401|403)", "the endpoint answered
        HTTP <code>", "the endpoint's /models answer is no model list", INVALID_URL, or the
        reason it could not be reached."""
        status, body = probe_get(f"{self._base_url}/models", self._api_key)
        if status == 404:
            return "reachable (no /models)"
        if status in (401, 403):
            raise ProbeError(f"the endpoint refused the key (HTTP {status})")
        if not 200 <= status < 300:
            raise ProbeError(f"the endpoint answered HTTP {status}")
        try:
            data = json.loads(body.decode("utf-8")).get("data")
        except (ValueError, AttributeError):          # not JSON, or JSON but not an object
            data = None
        if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
            raise ProbeError("the endpoint's /models answer is no model list")
        if any(item.get("id") == self.model for item in data):
            return f"reachable; model {self.model} listed"
        return Notice(f"reachable; model {self.model} not listed")    # the calls would fail

    def complete(self, messages: list[dict], response_format: dict | None) -> Completion:
        payload = {"model": self.model, "messages": messages, "temperature": 0,
                   "max_tokens": self.max_output_tokens}
        if response_format is not None:
            payload["response_format"] = response_format
        payload.update(self._extra_body)
        data = self._transport(payload)
        # A 200 with JSON of another shape is a RuntimeError too, like every failed request.
        if not isinstance(data, dict):
            raise RuntimeError("LLM response is not an object")
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise RuntimeError("LLM response has no choices")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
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
                          output_tokens=_token_count(usage.get("completion_tokens")),
                          thinking=_thought(message, usage))


def _thought(message: dict, usage: dict) -> bool:
    """Whether an answer shows that the model thought first, by any of: reasoning text in the
    message (`reasoning_content`, as SGLang, LiteLLM and older vLLM send it, or `reasoning`, as
    vLLM and Ollama do now; blank text is none), reasoning tokens in the usage
    (`completion_tokens_details.reasoning_tokens` above 0, as OpenAI counts them), or a
    `content` that starts with a <think> block with text in it, closed or not, or that has text
    before a </think> without the opening tag (a server that does not take the reasoning apart;
    an empty block is no thinking)."""
    if any(isinstance(text, str) and text.strip()
           for text in (message.get("reasoning_content"), message.get("reasoning"))):
        return True
    details = usage.get("completion_tokens_details")
    if isinstance(details, dict) and (_token_count(details.get("reasoning_tokens")) or 0) > 0:
        return True
    content = message.get("content")
    if not isinstance(content, str):
        return False
    block = _THINK_BLOCK.match(content) or _THINK_END.match(content)
    return bool(block and block.group(1).strip())


def _token_count(value: object) -> int | None:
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

    def probe(self) -> str:
        """The probe hook (spine/probe.py) without an endpoint to check."""
        return "fake client (no endpoint)"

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


class LLMCallError(Exception):
    """A JSON call failed: the request failed, the output was cut off, or the answer stayed
    invalid after the repair round. The message is the reason."""


@dataclass
class LLMTally:
    """What the calls of one job (a chat's enrichment, a wiki run's pages) have spent: the
    requests sent, the repair rounds, and the tokens the endpoint reported, summed. A token count
    stays None until a reply reports one; after that, a reply without one adds 0."""
    calls: int = 0
    repairs: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None

    def count(self, reply: Completion) -> None:
        """Add the usage of `reply`."""
        self.input_tokens = _add(self.input_tokens, reply.input_tokens)
        self.output_tokens = _add(self.output_tokens, reply.output_tokens)


def _add(total: int | None, n: int | None) -> int | None:
    return total if n is None else (total or 0) + n


def strict_object(properties: dict) -> dict:
    """The JSON schema of an object in a strict `response_format`: every key of `properties`
    required, no other allowed."""
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


_T = TypeVar("_T")


def ask_json(client: ChatClient, messages: list[dict], response_format: dict,
             validate: Callable[[object], _T], tally: LLMTally, *, what: str,
             repaired: list[str] | None = None) -> _T:
    """One call with up to MAX_ATTEMPTS attempts: `messages` go to `client` with
    `response_format`, the reply is parsed (surrounding whitespace and at most one enclosing
    fence removed) and `validate`d, which raises ValueError on an invalid answer; an invalid
    answer gets the repair round (the reply and REPAIR with the error, after a copy of
    `messages`; the caller's list stays as it is). Returns what `validate` returns. `tally`
    counts every request, repair round and token.

    `repaired` gets the error of every repair round, and a failure names every error in it: a
    caller that passes one list to several calls (the parts of one chat) has a failure name the
    repairs of all of them; None is a new list, so the failure names this call's repairs only.

    Raises LLMCallError when the request fails (not repeated; the message is the error's text,
    or its type's name without one), the output is cut off (LENGTH_ERROR, with the client's
    `max_output_tokens` if it has one), or the answer stays invalid
    (`invalid <what> after <MAX_ATTEMPTS> attempts: <error> (repaired: <error> | …)`)."""
    if repaired is None:
        repaired = []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        tally.calls += 1
        try:
            reply = client.complete(messages, response_format)
        except Exception as exc:                 # a failed request is not repeated
            raise LLMCallError(str(exc) or type(exc).__name__) from exc
        tally.count(reply)
        if reply.finish_reason == "length":
            limit = getattr(client, "max_output_tokens", None)
            raise LLMCallError(LENGTH_ERROR.format(limit="" if limit is None else f" ({limit})"))
        try:
            return validate(_parse_reply(reply.content))
        # ValueError covers JSONDecodeError, the validator's errors and an integer above the
        # digit limit; RecursionError is nesting too deep for json.loads.
        except (ValueError, RecursionError) as exc:
            error = exc
        if attempt < MAX_ATTEMPTS:
            tally.repairs += 1
            repaired.append(str(error))
            messages = [*messages, {"role": "assistant", "content": reply.content},
                        {"role": "user", "content": REPAIR.format(error=error)}]
    message = f"invalid {what} after {MAX_ATTEMPTS} attempts: {error}"
    if repaired:
        message += f" (repaired: {' | '.join(repaired)})"
    raise LLMCallError(message)


def _parse_reply(content: str) -> object:
    """The JSON of a reply: surrounding whitespace and at most one enclosing fence removed."""
    text = content.strip()
    fenced = _FENCE.fullmatch(text)
    return json.loads(fenced.group(1) if fenced else text)
