"""The two LLM calls of a wiki's facts step: which page a fact belongs on, and which exact text
edits put the facts of one page on it. The prompts are package files; the message layout and the
response schemas are mechanics."""
from __future__ import annotations

import re
from pathlib import Path

from spine.enrich.llm import (AnswerCutOff, InvalidAnswer, LLMCallError, LLMTally, ask_json,
                              strict_object)
from spine.facts.edits import Edit, PageInfo, check_edits, fit_old, pages_for, valid_edits
from spine.facts.store import Fact

ROUTE_BATCH = 60                       # facts per routing call
REASON_LIMIT = 300                     # characters of a reason kept (short_reason)
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")   # 30010, 1.7.1, 256, 8.5

_PROMPTS = Path(__file__).parent / "prompts"


class FactsLLMError(Exception):
    """An LLM call of the facts step failed; the message is the reason. `invalid`: the model's
    answer stayed invalid after the repair round (else the request failed or was cut off, which
    may work next time)."""

    def __init__(self, message: str, *, invalid: bool = False) -> None:
        super().__init__(message)
        self.invalid = invalid


def _prompt(name: str) -> str:
    return (_PROMPTS / name).read_text(encoding="utf-8")


def _format(name: str, schema: dict) -> dict:
    return {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}}


def _facts_text(facts: list[Fact]) -> str:
    return "\n".join(f"{i}. {f.topic} / {f.key}: {f.value} (scope: {f.scope or '-'}, "
                     f"chat of {f.chat_date})" for i, f in enumerate(facts))


def _index_text(index: list[PageInfo]) -> str:
    blocks = []
    for page in index:
        lines = [f"- {page.path}: {page.title}"]
        if page.template:
            lines.append(f"  template: {page.template}")
        if page.description:
            lines.append(f"  description: {page.description}")
        if page.tags:
            lines.append("  tags: " + ", ".join(page.tags))
        if page.headings:
            lines.append("  headings: " + " | ".join(page.headings))
        blocks.append("\n".join(lines))
    return "\n".join(blocks)


def _ask(client, system: str, user: str, response_format: dict, validate, tally, what: str):
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    try:
        return ask_json(client, messages, response_format, validate, tally, what=what)
    except AnswerCutOff as exc:
        raise FactsLLMError(f"{what}: {exc}") from exc
    except InvalidAnswer as exc:
        raise FactsLLMError(str(exc), invalid=True) from exc
    except LLMCallError as exc:
        raise FactsLLMError(str(exc)) from exc


def _check_values(edits: list[Edit], facts: list[Fact]) -> None:
    """Raise ValueError if a `change` leaves out a number of the value of a fact it names: the
    LLM must copy values exactly, not invent or alter them (a port 30012 for 30010)."""
    for number, edit in enumerate(edits):
        error = _value_error(number, edit, facts)
        if error is not None:
            raise ValueError(error)


def _value_error(number: int, edit: Edit, facts: list[Fact]) -> str | None:
    """What _check_values says of the edit `number`, or None. A number counts only in a line of
    `new` the edit changes or adds (one that is not a line of `old`, spaces at line ends not
    counted): a row the edit keeps as it is does not carry the fact (30010 of another service, kept,
    beside a new row with 30012)."""
    if edit.kind != "change":
        return None
    kept = {line.rstrip() for line in edit.old.split("\n")}    # spaces at the end: no change
    changed = "\n".join(line for line in edit.new.split("\n") if line.rstrip() not in kept)
    for index in edit.entries:
        for found in _NUMBER.findall(facts[index].value):
            # A decimal comma and point are one (a German "1,5" is "1.5" on an English page).
            digits = r"[.,]".join(re.escape(part) for part in re.split(r"[.,]", found))
            if not re.search(rf"(?<!\d){digits}(?!\d)", changed):
                return (f"edit {number}: fact {index} has the value {facts[index].value!r}, but "
                        f"no line that the edit changes or adds has the number {found}; values, "
                        f"numbers above all, must be copied exactly from the fact")
    return None


def short_reason(reason: str) -> str:
    """`reason` on one line (runs of whitespace made one space); longer than REASON_LIMIT, cut
    at the last sentence end within it, else at the limit, with "…" after it. The LLM is asked
    for one short sentence, but at times thinks aloud there."""
    reason = " ".join(reason.split())
    if len(reason) <= REASON_LIMIT:
        return reason
    cut = reason[:REASON_LIMIT]
    end = max(cut.rfind(mark) for mark in (". ", "! ", "? "))
    return cut[:end + 1] + " …" if end > 0 else cut + "…"


def route(client, index: list[PageInfo], facts: list[Fact], tally: LLMTally) -> list[str | None]:
    """For each fact the path of its page in `index`, or None if no page fits. More than
    ROUTE_BATCH facts take several calls. Raises FactsLLMError."""
    paths = {page.path for page in index}
    schema = strict_object({"routes": {"type": "array", "items": strict_object({
        "index": {"type": "integer"}, "path": {"type": ["string", "null"]}})}})
    response_format = _format("fact_routes", schema)
    system = _prompt("route.md")
    result: list[str | None] = []
    for start in range(0, len(facts), ROUTE_BATCH):
        batch = facts[start:start + ROUTE_BATCH]

        def validate(data: object, n: int = len(batch)) -> list[str | None]:
            routes = data.get("routes") if isinstance(data, dict) else None
            if not isinstance(routes, list):
                raise ValueError("the answer needs a list `routes`")
            found: dict[int, str | None] = {}
            for item in routes:
                if (not isinstance(item, dict) or type(item.get("index")) is not int
                        or "path" not in item):
                    raise ValueError(f"bad route {item!r}: needs an integer `index` and a `path` "
                                     "(a path of the index or null)")
                number, path = item["index"], item["path"]
                if not 0 <= number < n:
                    raise ValueError(f"fact {number} is out of range (0 to {n - 1})")
                if number in found:
                    raise ValueError(f"fact {number} is answered more than once")
                if path is not None and path not in paths:
                    raise ValueError(f"fact {number}: path {path!r} is not in the index; use "
                                     "a path of the index exactly or null")
                found[number] = path
            missing = [i for i in range(n) if i not in found]
            if missing:
                raise ValueError(f"fact {missing[0]} has no answer")
            return [found[i] for i in range(n)]

        user = (f"Index of the wiki:\n{_index_text(index)}\n\nFacts:\n{_facts_text(batch)}")
        result.extend(_ask(client, system, user, response_format, validate, tally,
                           "fact routing"))
    return result


def route_by_tags(client, index: list[PageInfo], facts: list[Fact],
                  tally: LLMTally) -> list[str | None]:
    """For each fact the path of its page, or None: only pages of `index` whose tags match the
    fact's (pages_for) are offered. The facts with the same matching pages go to route together,
    with only those pages as the index (ROUTE_BATCH facts per call); a fact no page matches gets
    None without a call. In the order of `facts`. Raises FactsLLMError."""
    groups: dict[tuple[str, ...], list[int]] = {}
    for number, fact in enumerate(facts):
        groups.setdefault(pages_for(fact.tags, index), []).append(number)
    result: list[str | None] = [None] * len(facts)
    for paths, numbers in groups.items():
        if not paths:
            continue
        pages = [page for page in index if page.path in paths]
        routes = route(client, pages, [facts[n] for n in numbers], tally)
        for number, path in zip(numbers, routes, strict=True):
            result[number] = path
    return result


def page_edits(client, path: str, text: str, facts: list[Fact], tally: LLMTally, *,
               dropped: list[str] | None = None) -> list[Edit]:
    """The edits that put `facts` on the page `path` with the full `text`, checked with
    check_edits and the value check, an `old` that differs from the page only in spaces at line
    ends taken as the page has it (fit_old). Raises FactsLLMError. With `dropped` (a list), an
    answer still invalid after the repair round keeps the edits that hold on their own
    (valid_edits and the value check, each edit alone) and `dropped` gets why each other one
    went: its facts are named by no edit and wait for the next run. Nothing kept: FactsLLMError
    as without."""
    answered: list[list[Edit]] = []         # the edits of the latest answer that parsed
    edit = strict_object({"kind": {"type": "string", "enum": ["change", "same"]},
                          "entries": {"type": "array", "items": {"type": "integer"}},
                          "old": {"type": "string"}, "new": {"type": "string"},
                          "reason": {"type": "string"}})
    response_format = _format("fact_edits",
                              strict_object({"edits": {"type": "array", "items": edit}}))

    def validate(data: object) -> list[Edit]:
        items = data.get("edits") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise ValueError("the answer needs a list `edits`")
        edits = []
        for number, item in enumerate(items):
            entries = item.get("entries") if isinstance(item, dict) else None
            if (not isinstance(entries, list)
                    or any(type(i) is not int for i in entries)
                    or any(not isinstance(item.get(k), str)
                           for k in ("kind", "old", "new", "reason"))):
                raise ValueError(f"edit {number} needs kind, entries (integers), old, new, "
                                 "reason as strings")
            edits.append(fit_old(text, Edit(item["kind"], tuple(entries), item["old"],
                                            item["new"], short_reason(item["reason"]))))
        answered[:] = [edits]
        check_edits(text, edits, len(facts))
        _check_values(edits, facts)
        return edits

    user = (f"Page {path}:\n<<<PAGE\n{text}\nPAGE>>>\n\nFacts:\n{_facts_text(facts)}")
    try:
        return _ask(client, _prompt("page.md"), user, response_format, validate, tally,
                    f"edits for {path}")
    except FactsLLMError:
        if dropped is None or not answered:
            raise
        edits = answered[0]
        fitting, reasons = valid_edits(text, edits, len(facts))
        kept = []
        for number, edit in enumerate(edits):
            if not any(edit is fit for fit in fitting):
                continue
            error = _value_error(number, edit, facts)
            if error is None:
                kept.append(edit)
            else:
                reasons.append(error)
        if not kept:
            raise
        dropped.extend(reasons)
        return kept
