# spine/enrich/enricher.py
"""The enricher: one LLM call per chat, on the branch with the newest leaf. Every answer is
validated; an invalid one gets one repair round (spine.enrich.llm.ask_json). A chat above the input
budget is split into parts at turn boundaries, each part is described on its own, and one more call
merges the results."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from string import Template

from spine.branches import Branch, enumerate_branches, label_turn
from spine.config import EnrichConfig
from spine.enrich.llm import ChatClient, LLMCallError, LLMTally, ask_json
from spine.enrich.schema import response_format, validate_result
from spine.enrich.tags import TagList
from spine.enrich.vocabulary import Vocabulary
from spine.schema import Event
from spine.template import load_template
from spine.wiki.language import DEFAULT_LLM_LANGUAGE

# The system prompts are configuration: `[enrich] prompt` (each chat, or each part of a split
# one) and `merge_prompt` (merges the parts) name files that replace these shipped defaults.
# ENRICH_VERSION does not cover their text (see its comment in spine/enrich/schema.py).
DEFAULT_PROMPT = Path(__file__).parent / "prompts" / "enrich.md"
DEFAULT_MERGE_PROMPT = Path(__file__).parent / "prompts" / "merge.md"
# The string.Template placeholders a prompt may use, in the order the error on an unknown one
# lists them.
_PLACEHOLDERS = ("tags", "language", "topics")
# The placeholders a prompt must use: the main prompt must show the known topics, or a
# vocabulary would go unused; the merge prompt may (it merges topics the parts already chose).
PROMPT_REQUIRED = frozenset({"tags", "topics"})
MERGE_PROMPT_REQUIRED = frozenset({"tags"})
# Why a required placeholder is required, in the order a missing one is reported.
_REQUIRED_WHY = {"tags": "the model must see the tag list",
                 "topics": "the model must see the known topics"}

# Mechanics, not emphasis, so it stays in code (and under ENRICH_VERSION), like the repair
# message (REPAIR in spine/enrich/llm.py).
PART_HINT = "This is part {i} of {n} of one chat; describe only this part."
# Heads the chat's previous summary, which follows between <previous_summary> tags. The rule for
# it is emphasis and lives in the prompt files; this mark is message layout, like PART_HINT.
PREVIOUS_HEAD = ("Previous summary of this chat (possibly corrected by the user; "
                 "not part of the conversation):")


@dataclass(frozen=True)
class EnrichOutcome:
    """The validated result for one chat and what it took. `chat_date` is the ts of the last turn
    of the enriched branch; `parts` is 1 unless the chat was split; `repair_errors` holds the
    errors that triggered a repair round; `warnings` what the check fixed on its own in the
    answers it took (validate_result: a dropped topic, a record filed under the primary one).
    The token counts are summed over all calls (None as 0) and are None only when no call
    reported any."""
    result: dict
    chat_date: str
    parts: int
    repairs: int
    repair_errors: tuple[str, ...]
    input_tokens: int | None
    output_tokens: int | None
    warnings: tuple[str, ...] = ()


class EnrichError(Exception):
    """The chat could not be enriched. Carries the tokens spent until then, since failed
    attempts cost as much as successful ones."""

    def __init__(self, message: str, *, input_tokens: int | None, output_tokens: int | None):
        super().__init__(message)
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


def load_prompt(path, *, required: frozenset[str] = frozenset({"tags"})) -> str:
    """Read a prompt file (UTF-8) and check its string.Template placeholders: `$tags`,
    `$language` and `$topics` (or `${tags}` ...) are allowed, those in `required` (a subset of
    `tags` and `topics`; PROMPT_REQUIRED for the main prompt, MERGE_PROMPT_REQUIRED for the merge
    prompt) must be used; `$$` is a literal `$`; braces need no escaping. Returns the text as
    written, placeholders not yet filled in. Raises TemplateFileError (spine.template) on a `$`
    that starts no placeholder, an unknown placeholder or a missing required one (the first of
    `$tags`, `$topics`); OSError and UnicodeDecodeError from reading the file propagate as-is."""
    return load_template(path, allowed=_PLACEHOLDERS, hint="$language, $tags, $topics",
                         required=[name for name in _REQUIRED_WHY if name in required],
                         why=_REQUIRED_WHY)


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
    yet) is narrowed to the tag list; it fills `$topics` and sets `known` in every result."""

    def __init__(self, client: ChatClient, tags: TagList, *,
                 language: str = DEFAULT_LLM_LANGUAGE,
                 max_input_tokens: int = EnrichConfig.max_input_tokens,
                 chars_per_token: float = EnrichConfig.chars_per_token,
                 prompt: str | None = None, merge_prompt: str | None = None,
                 vocabulary: Vocabulary | None = None):
        self._client = client
        self._tags = tags
        if vocabulary is None:
            vocabulary = Vocabulary()
        self._vocabulary = vocabulary.within(tags.names)
        self._budget_chars = int(max_input_tokens * chars_per_token)
        self._format = response_format(tags)
        values = {"language": language, "tags": tags.prompt_block,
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

    def enrich(self, events: list[Event], *, previous: str | None = None) -> EnrichOutcome:
        """Enrich the chat of `events` (all events of one document_id, in offset order).
        `previous` is the chat's previous summary; unless it is None or blank it goes, stripped
        and marked (PREVIOUS_HEAD), after the head of the one call or, for a split chat, of the
        merge call only. It does not count against `max_input_tokens`. Raises EnrichError when a
        call fails or its answer stays invalid."""
        branch = newest_branch(events)
        chat_date = branch.turns[-1].ts
        title = branch.turns[0].meta.get("title")
        head = "\n".join(([f"Title: {title}"] if title else [])
                         + [f"Source: {branch.turns[0].source}", f"Date: {chat_date}"])
        previous = (previous or "").strip()
        prior = (f"\n\n{PREVIOUS_HEAD}\n<previous_summary>\n{previous}\n</previous_summary>"
                 if previous else "")
        parts = split_parts([label_turn(e) for e in branch.turns], self._budget_chars)
        tally = LLMTally()
        repaired: list[str] = []          # the errors of every repair round of the chat
        warned: list[str] = []            # the warnings of every answer taken
        if len(parts) == 1:
            result = self._ask(tally, repaired, warned, self._system,
                               f"{head}{prior}\n\nConversation:\n{parts[0]}")
        else:
            n = len(parts)
            partials = []
            for i, part in enumerate(parts, start=1):
                hint = PART_HINT.format(i=i, n=n)
                partials.append(self._ask(tally, repaired, warned, self._system,
                                          f"{head}\n\n{hint}\n\nConversation:\n{part}"))
            listed = json.dumps([_merge_input(p) for p in partials], ensure_ascii=False)
            result = self._ask(tally, repaired, warned, self._merge_system,
                               f"{head}{prior}\n\nPartial results ({n} parts, in chat order):\n"
                               f"{listed}")
        return EnrichOutcome(result=result, chat_date=chat_date, parts=len(parts),
                             repairs=tally.repairs, repair_errors=tuple(repaired),
                             input_tokens=tally.input_tokens, output_tokens=tally.output_tokens,
                             warnings=tuple(warned))

    def _ask(self, tally: LLMTally, repaired: list[str], warned: list[str], system: str,
             user: str) -> dict:
        """One call with its repair round (ask_json); returns the validated result. `repaired`
        is the chat's list of repair errors, so a failure names every repair of the chat, earlier
        parts included; `warned` gets the warnings of the answer taken (not those of an answer
        that failed). Raises EnrichError with the tokens the chat has cost so far."""
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]

        def check(data: object) -> tuple[dict, list[str]]:
            warnings: list[str] = []
            return validate_result(data, self._tags, self._vocabulary, warnings=warnings), warnings

        try:
            result, warnings = ask_json(self._client, messages, self._format, check, tally,
                                        what="result", repaired=repaired)
        except LLMCallError as exc:
            raise EnrichError(str(exc), input_tokens=tally.input_tokens,
                              output_tokens=tally.output_tokens) from exc
        warned.extend(warnings)
        return result


def _merge_input(partial: dict) -> dict:
    """A partial result as the merge call sees it: without what the code sets, not the LLM
    (`schema_version`, and `known` on every topic)."""
    out = {k: v for k, v in partial.items() if k != "schema_version"}
    out["topics"] = [{k: v for k, v in topic.items() if k != "known"}
                     for topic in partial["topics"]]
    return out
