# spine/enrich/enricher.py
"""The enricher: one LLM call per chat, on the branch with the newest leaf. Every answer is
validated; an invalid one gets one repair round. A chat above the input budget is split into parts
at turn boundaries, each part is described on its own, and one more call merges the results."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from string import Template

from spine.enrich.areas import AreaList
from spine.enrich.llm import ChatClient, Completion
from spine.enrich.schema import response_format, validate_result
from spine.enrich.vocabulary import Vocabulary
from spine.schema import Event
from spine.sink.branches import Branch, enumerate_branches
from spine.sink.render import label_turn

# Per call: the answer plus one repair round.
MAX_ATTEMPTS = 2

# The system prompts are configuration: `[enrich] prompt` (each chat, or each part of a split
# one) and `merge_prompt` (merges the parts) name files that replace these shipped defaults.
# ENRICH_VERSION does not cover their text (see its comment in spine/enrich/schema.py).
DEFAULT_PROMPT = Path(__file__).parent / "prompts" / "enrich.md"
DEFAULT_MERGE_PROMPT = Path(__file__).parent / "prompts" / "merge.md"
# string.Template placeholders a prompt may use.
_PLACEHOLDERS = frozenset({"areas", "language", "topics"})
# The placeholders a prompt must use: the main prompt must show the known topics, or a
# vocabulary would go unused; the merge prompt may (it merges topics the parts already chose).
PROMPT_REQUIRED = frozenset({"areas", "topics"})
MERGE_PROMPT_REQUIRED = frozenset({"areas"})
# Why a required placeholder is required, in the order a missing one is reported.
_REQUIRED_WHY = {"areas": "the model must see the area list",
                 "topics": "the model must see the known topics"}

# Mechanics, not emphasis, so they stay in code (and under ENRICH_VERSION).
PART_HINT = "This is part {i} of {n} of one chat; describe only this part."

REPAIR = "Your reply was not valid: {error}. Reply with the corrected JSON object only."

LENGTH_ERROR = "output cut off (finish_reason=length); raise [enrich] max_output_tokens"

# At most one fence around the whole reply: ``` or ```json.
_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)


@dataclass(frozen=True)
class EnrichOutcome:
    """The validated result for one chat and what it took. `chat_date` is the ts of the last turn
    of the enriched branch; `parts` is 1 unless the chat was split; `calls` counts every request
    sent; `repair_errors` holds the errors that triggered a repair round. The token counts are
    summed over all calls (None as 0) and are None only when no call reported any."""
    result: dict
    chat_date: str
    parts: int
    calls: int
    repairs: int
    repair_errors: tuple[str, ...]
    input_tokens: int | None
    output_tokens: int | None


class EnrichError(Exception):
    """The chat could not be enriched. Carries the calls and tokens spent until then, since
    failed attempts cost as much as successful ones."""

    def __init__(self, message: str, *, calls: int, input_tokens: int | None,
                 output_tokens: int | None):
        super().__init__(message)
        self.calls = calls
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


class PromptError(ValueError):
    """Raised on a prompt file whose placeholders are wrong (not on an unreadable file)."""


def load_prompt(path, *, required: frozenset[str] = frozenset({"areas"})) -> str:
    """Read a prompt file (UTF-8) and check its string.Template placeholders: `$areas`,
    `$language` and `$topics` (or `${areas}` ...) are allowed, those in `required` (a subset of
    `areas` and `topics`; PROMPT_REQUIRED for the main prompt, MERGE_PROMPT_REQUIRED for the merge
    prompt) must be used; `$$` is a literal `$`; braces need no escaping. Returns the text as
    written, placeholders not yet filled in. Raises PromptError on a `$` that starts no
    placeholder, an unknown placeholder or a missing required one (the first of `$areas`,
    `$topics`); OSError and UnicodeDecodeError from reading the file propagate as-is."""
    template = Template(Path(path).read_text(encoding="utf-8"))
    if not template.is_valid():
        raise PromptError(
            f"{path}: invalid placeholder (use $language, $areas, $topics; $$ for a literal $)")
    found = set(template.get_identifiers())
    unknown = {f"${name}" for name in found - _PLACEHOLDERS}
    if unknown:
        raise PromptError(f"{path}: unknown placeholder(s): {', '.join(sorted(unknown))}; "
                          f"allowed: $areas, $language, $topics")
    for name, why in _REQUIRED_WHY.items():
        if name in required and name not in found:
            raise PromptError(f"{path}: ${name} is missing ({why})")
    return template.template


def newest_branch(events: list[Event]) -> Branch:
    """The branch whose last turn has the largest ts (ISO strings compared as text, as everywhere
    in the log); on equal ts the later one in enumerate_branches order."""
    best = None
    for branch in enumerate_branches(events):
        if best is None or branch.turns[-1].ts >= best.turns[-1].ts:
            best = branch
    if best is None:
        raise ValueError("newest_branch: no events")
    return best


def split_parts(turns: list[str], budget_chars: int) -> list[str]:
    """Pack turns, in order and joined by a blank line, into parts of at most `budget_chars`
    characters. A turn longer than the budget is first cut into pieces of `budget_chars`
    characters (the last one shorter). Always returns at least one part."""
    pieces: list[str] = []
    for turn in turns:
        if len(turn) <= budget_chars:
            pieces.append(turn)
        else:
            pieces.extend(turn[i:i + budget_chars] for i in range(0, len(turn), budget_chars))
    groups: list[list[str]] = []
    size = 0
    for piece in pieces:
        if groups and size + 2 + len(piece) <= budget_chars:
            groups[-1].append(piece)
            size += 2 + len(piece)
        else:
            groups.append([piece])
            size = len(piece)
    return ["\n\n".join(group) for group in groups] or [""]


class Enricher:
    """Enriches one chat per `enrich` call through `client`. `max_input_tokens` bounds the
    conversation text of one call, estimated without a tokenizer at `chars_per_token` characters
    per token; a longer chat is split and merged. `prompt` and `merge_prompt` are prompt texts as
    load_prompt returns them; None means the shipped default. `vocabulary` (None: no known topics
    yet) is narrowed to the area list; it fills `$topics` and sets `known` in every result."""

    def __init__(self, client: ChatClient, areas: AreaList, *, language: str = "German",
                 max_input_tokens: int = 100_000, chars_per_token: float = 3.0,
                 prompt: str | None = None, merge_prompt: str | None = None,
                 vocabulary: Vocabulary | None = None):
        self._client = client
        self._areas = areas
        if vocabulary is None:
            vocabulary = Vocabulary()
        self._vocabulary = vocabulary.within(areas.names)
        self._budget_chars = int(max_input_tokens * chars_per_token)
        self._format = response_format(areas)
        values = {"language": language, "areas": areas.prompt_block,
                  "topics": self._vocabulary.prompt_block}
        if prompt is None:
            prompt = load_prompt(DEFAULT_PROMPT, required=PROMPT_REQUIRED)
        if merge_prompt is None:
            merge_prompt = load_prompt(DEFAULT_MERGE_PROMPT, required=MERGE_PROMPT_REQUIRED)
        self._system = Template(prompt).substitute(values)
        self._merge_system = Template(merge_prompt).substitute(values)

    @property
    def model(self) -> str:
        return self._client.model

    def enrich(self, events: list[Event]) -> EnrichOutcome:
        """Enrich the chat of `events` (all events of one document_id, in offset order). Raises
        EnrichError when a call fails or its answer stays invalid."""
        branch = newest_branch(events)
        chat_date = branch.turns[-1].ts
        title = branch.turns[0].meta.get("title")
        head = "\n".join(([f"Title: {title}"] if title else [])
                         + [f"Source: {branch.turns[0].source}", f"Date: {chat_date}"])
        parts = split_parts([label_turn(e) for e in branch.turns], self._budget_chars)
        tally = _Tally()
        if len(parts) == 1:
            result = self._ask(tally, self._system, f"{head}\n\nConversation:\n{parts[0]}")
        else:
            n = len(parts)
            partials = []
            for i, part in enumerate(parts, start=1):
                hint = PART_HINT.format(i=i, n=n)
                partials.append(self._ask(tally, self._system,
                                          f"{head}\n\n{hint}\n\nConversation:\n{part}"))
            listed = json.dumps([_merge_input(p) for p in partials], ensure_ascii=False)
            result = self._ask(tally, self._merge_system,
                               f"{head}\n\nPartial results ({n} parts, in chat order):\n{listed}")
        return EnrichOutcome(result=result, chat_date=chat_date, parts=len(parts),
                             calls=tally.calls, repairs=tally.repairs,
                             repair_errors=tuple(tally.repair_errors),
                             input_tokens=tally.input_tokens, output_tokens=tally.output_tokens)

    def _ask(self, tally: _Tally, system: str, user: str) -> dict:
        """One call with up to MAX_ATTEMPTS attempts; returns the validated result."""
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        for attempt in range(1, MAX_ATTEMPTS + 1):
            tally.calls += 1
            try:
                reply = self._client.complete(messages, self._format)
            except Exception as exc:                 # a failed request is not repeated
                raise tally.error(str(exc) or type(exc).__name__) from exc
            tally.count(reply)
            if reply.finish_reason == "length":
                raise tally.error(LENGTH_ERROR)
            try:
                return validate_result(_parse(reply.content), self._areas, self._vocabulary)
            # ValueError covers JSONDecodeError, ResultError and an integer above the digit
            # limit; RecursionError is nesting too deep for json.loads.
            except (ValueError, RecursionError) as exc:
                error = exc
            if attempt < MAX_ATTEMPTS:
                tally.repairs += 1
                tally.repair_errors.append(str(error))
                messages = [*messages, {"role": "assistant", "content": reply.content},
                            {"role": "user", "content": REPAIR.format(error=error)}]
        message = f"invalid result after {MAX_ATTEMPTS} attempts: {error}"
        if tally.repair_errors:         # every repair of the chat, earlier parts included
            message += f" (repaired: {' | '.join(tally.repair_errors)})"
        raise tally.error(message)


def _merge_input(partial: dict) -> dict:
    """A partial result as the merge call sees it: without what the code sets, not the LLM
    (`schema_version`, and `known` on every topic)."""
    out = {k: v for k, v in partial.items() if k != "schema_version"}
    out["topics"] = [{k: v for k, v in topic.items() if k != "known"}
                     for topic in partial["topics"]]
    return out


def _parse(content: str) -> object:
    """The JSON of a reply: surrounding whitespace and at most one enclosing fence removed."""
    text = content.strip()
    fenced = _FENCE.fullmatch(text)
    return json.loads(fenced.group(1) if fenced else text)


def _add(total: int | None, n: int | None) -> int | None:
    return total if n is None else (total or 0) + n


@dataclass
class _Tally:
    """What the calls for one chat have spent so far."""
    calls: int = 0
    repairs: int = 0
    repair_errors: list[str] = field(default_factory=list)
    input_tokens: int | None = None
    output_tokens: int | None = None

    def count(self, reply: Completion) -> None:
        self.input_tokens = _add(self.input_tokens, reply.input_tokens)
        self.output_tokens = _add(self.output_tokens, reply.output_tokens)

    def error(self, message: str) -> EnrichError:
        return EnrichError(message, calls=self.calls, input_tokens=self.input_tokens,
                           output_tokens=self.output_tokens)
