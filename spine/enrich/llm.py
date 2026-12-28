"""The LLM seam of the enrichment, which the wiki shares: a ChatClient sends one chat completion
request and returns the answer as a Completion; OpenAIChatClient is the one spine builds
(spine.wiring.build_llm_client). On top of it, ask_json is the JSON call with one repair round that the
enrichment and the wiki's page and split calls make."""
# Counterpart: Colliculus' colliculus/llm.py, code of its own for the same call: how an answer is read (a <think>
# block, a fence, a content that is no text) and corrected once. What is wrong in one is mostly wrong in both.
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from spine.config import EnrichConfig
from spine.errtext import exc_text
from spine.messages import CodedError
from spine.probe import Notice, ProbeError, probe_get
from spine.request import bearer_request

# The mechanics of ask_json, so they stay in code. REPAIR is part of the enrichment's message
# layout and so under ENRICH_VERSION (spine/enrich/schema.py). The wiki's page and split calls
# share it, so a wiki-specific text needs its own parameter, not an edit of REPAIR.
# Per call: the answer plus one repair round.
MAX_ATTEMPTS = 2
REPAIR = "Your reply was not valid: {error}. Reply with the corrected JSON object only."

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
    `probe` is `spine check`'s one read-only request (spine/probe.py), before its test question.
    Optional, outside the Protocol: `max_output_tokens`, the max_tokens it sends, which the
    message of a cut-off answer names (ask_json)."""
    model: str

    def complete(self, messages: list[dict], response_format: dict | None) -> Completion: ...

    def probe(self) -> str | Notice: ...


class EndpointError(RuntimeError):
    """The endpoint answered a request with an HTTP error: `status` is its code, the message
    "LLM endpoint: HTTP <status>: <reason>", the reason (the answer's body) cut to 500
    characters. A RuntimeError like every other failure of a request."""

    def __init__(self, status: int, reason: str):
        super().__init__(f"LLM endpoint: HTTP {status}: {reason[:500]}")
        self.status = status


class OpenAIChatClient:
    """Any OpenAI-compatible /chat/completions endpoint (a LiteLLM proxy, vLLM, Ollama, ...) over
    urllib, so the runtime stays stdlib-only. `sampling` (EnrichConfig.sampling: temperature,
    top_p, ... that are set) goes top-level into every request; a parameter it lacks is not sent,
    so the server's default holds. `extra_body` is merged into every request and wins over the
    default fields and `sampling`. `transport` is injectable for tests: it takes the request
    body and returns the parsed response (default: a real HTTP POST, sent once more when the
    connection dropped; an injected transport is not retried). `probe` checks the endpoint over
    HTTP, also with an injected transport."""

    def __init__(self, base_url: str, model: str, *, api_key: str | None = None,
                 timeout: float = EnrichConfig.timeout,
                 max_output_tokens: int = EnrichConfig.max_output_tokens,
                 sampling: dict | None = None,
                 extra_body: dict | None = None,
                 transport: Callable[[dict], dict] | None = None):
        self.model = model
        self._base_url = base_url.rstrip("/")
        self._url = f"{self._base_url}/chat/completions"
        self._api_key = api_key
        self._timeout = timeout
        self.max_output_tokens = max_output_tokens
        self._sampling = dict(sampling or {})
        self._extra_body = dict(extra_body or {})
        self._transport = transport or self._http

    def _http(self, payload: dict) -> dict:
        req = bearer_request(self._url, "POST", api_key=self._api_key, payload=payload)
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

    def probe(self) -> str | Notice:
        """The probe (spine/probe.py): GET <base_url>/models with the key, once,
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
        payload = {"model": self.model, "messages": messages,
                   "max_tokens": self.max_output_tokens, **self._sampling}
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


def without_thought(content: str) -> str:
    """`content` without the thinking a server left before the answer: a <think> block at its
    start (closed or not, also an empty one), or the text up to a </think> without the opening
    tag. A reply that starts as JSON or a fence has none: the tag is then part of its text."""
    block = _THINK_BLOCK.match(content)
    if block is None and not content.lstrip().startswith(("{", "[", "`")):
        block = _THINK_END.match(content)
    return content if block is None else content[block.end():]


def _token_count(value: object) -> int | None:
    """A usage figure if it is an integer, else None: the counts are summed up. A bool is no
    count, although Python makes it an int."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


class LLMCallError(Exception):
    """A JSON call failed: the request failed, the output was cut off (AnswerCutOff), or the
    answer stayed invalid after the repair round. The message is the reason."""


class InvalidAnswer(LLMCallError):
    """The answer stayed invalid after the repair round (ask_json): the model answered, but not
    usably. A caller may tell it from a failed request, which may work next time."""


class AnswerCutOff(CodedError, LLMCallError):
    """The answer was cut off at the output limit: the coded message `enrich.answer_cut`, which
    names `max_output_tokens` (`limit`: the client's, if it has one). Coded, so the app's run
    panel can point at the language model's check wherever a failure carries it."""

    def __init__(self, limit: int | None) -> None:
        super().__init__("enrich.answer_cut", limit="" if limit is None else f" ({limit})")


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


def ask_json[T](client: ChatClient, messages: list[dict], response_format: dict,
                validate: Callable[[object], T], tally: LLMTally, *, what: str,
                repaired: list[str] | None = None) -> T:
    """One call with up to MAX_ATTEMPTS attempts: `messages` go to `client` with
    `response_format`, the reply is parsed (thinking before it, surrounding whitespace and at
    most one enclosing fence removed) and `validate`d, which raises ValueError on an invalid
    answer; an invalid answer gets the repair round (the reply and REPAIR with the error, after a
    copy of `messages`; the caller's list stays as it is). Returns what `validate` returns. `tally`
    counts every request, repair round and token.

    `repaired` gets the error of every repair round, and a failure names every error in it: a
    caller that passes one list to several calls (the parts of one chat) has a failure name the
    repairs of all of them; None is a new list, so the failure names this call's repairs only.

    Raises LLMCallError when the request fails (not repeated; the message is the error's text,
    or its type's name without one), the output is cut off (AnswerCutOff, with the client's
    `max_output_tokens` if it has one), or the answer stays invalid (InvalidAnswer)
    (`invalid <what> after <MAX_ATTEMPTS> attempts: <error> (repaired: <error> | …)`)."""
    if repaired is None:
        repaired = []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        tally.calls += 1
        try:
            reply = client.complete(messages, response_format)
        except Exception as exc:                 # a failed request is not repeated
            raise LLMCallError(exc_text(exc)) from exc
        tally.count(reply)
        if reply.finish_reason == "length":
            raise AnswerCutOff(getattr(client, "max_output_tokens", None))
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
    raise InvalidAnswer(message)


def _parse_reply(content: str) -> object:
    """The JSON of a reply: the thinking before it (without_thought), surrounding whitespace and
    at most one enclosing fence removed."""
    text = without_thought(content).strip()
    fenced = _FENCE.fullmatch(text)
    return json.loads(fenced.group(1) if fenced else text)
