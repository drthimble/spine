# spine/enrich/schema.py
"""The result of one enrichment call: the JSON schema the LLM answers in and the hand-written check
that turns its answer into a normalised result (or a ResultError for the repair round)."""
from __future__ import annotations

import re

from spine.enrich.areas import AreaList
from spine.enrich.llm import strict_object
from spine.enrich.vocabulary import Vocabulary

# Covers what the code decides: the schema (response_format), the message layout (user message,
# part hint, previous summary block, repair round, merge input), the branch choice and turn
# labels, and the validation (validator normalisation). Bump on a change to any of them; that
# makes every stored enrichment stale. The prompt files are configuration and not covered, the
# shipped defaults included: a changed prompt file asks for `spine enrich --all` (then
# `spine sync --replay --sink NAME`), like a change of model, language or area list.
ENRICH_VERSION = 6
# Shape of the stored result; a change also bumps ENRICH_VERSION.
SCHEMA_VERSION = 2
# The names sinks may list in `requires`/`uses`; all of them come from the same call.
ENRICHMENT_PARTS = frozenset({"areas", "topics", "summary"})
# area/topic[/subtopic...]: an area, then one or more segments, each a lowercase slug. Any depth
# is a topic path; how deep the enrichment may go is NEW_TOPIC_SEGMENTS.
TOPIC_PATH = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*(?:/[a-z0-9]+(?:-[a-z0-9]+)*)+$")
# The most segments of a topic the enrichment names on its own. The wiki's topics may be deeper
# (topics.toml, split topic pages; v2-wiki-team-app-design §5.5.1); the enrichment may use such a
# path only as a label of the vocabulary.
NEW_TOPIC_SEGMENTS = 3

# A hard fact's status: seen in output or a file, or stated by the user as the current state
# ("confirmed"); proposed, planned or unchecked ("discussed"). The check makes a fact "discussed"
# when only the assistant said it or its scope is unclear (empty), whatever the LLM answered.
FACT_STATUS = ("confirmed", "discussed")
# Where a hard fact comes from. "recalled" (from a memory, the facts wiki or earlier notes) is
# not this chat's own finding: such facts are dropped after the check.
FACT_ORIGIN = ("observed", "user", "assistant", "recalled")

_ROLES = ("primary", "secondary")
# The lists of records and their fields, in schema order. Every field is a string, except that
# `supersedes` may be null, `text` must not be blank, `topic` must be one of the chat's topics
# and `status` and `origin` are enums (_ENUMS).
_RECORDS = {
    "decisions": ("topic", "text", "supersedes"),
    "state_changes": ("topic", "before", "after"),
    "rejected": ("topic", "option", "reason"),
    "hard_facts": ("topic", "kind", "key", "value", "scope", "status", "origin"),
}
_ENUMS = {
    "status": (FACT_STATUS, "must be 'confirmed' or 'discussed'"),
    "origin": (FACT_ORIGIN, f"must be one of {', '.join(FACT_ORIGIN)}"),
}


class ResultError(ValueError):
    """Raised on an LLM answer that does not fit the schema; the message names the field."""


def validate_result(data: object, areas: AreaList, vocabulary: Vocabulary | None = None) -> dict:
    """Check an LLM answer (parsed JSON) and return it normalised: keys in schema order, led by
    `schema_version`; unknown keys dropped at every level; duplicate areas and topics dropped
    (first wins); every topic marked `known` if its raw label is in `vocabulary` (never without
    one; a `known` from the LLM is ignored); a topic with more than NEW_TOPIC_SEGMENTS segments
    valid only if it is known; the area of every topic added to `areas`; a numeric
    `hard_facts` value turned into a string; recalled hard facts dropped once checked, and a hard
    fact only the assistant states or without a scope made "discussed" (FACT_STATUS). The
    `topic` of every record must be one of the chat's raw topics ("" if it has none). Raises
    ResultError with the first problem found. `data` is not changed."""
    if not isinstance(data, dict):
        raise ResultError("result: not a JSON object")
    labels = vocabulary.labels if vocabulary is not None else frozenset()
    out = {"schema_version": SCHEMA_VERSION}
    out["title"] = _non_empty(_get(data, "title"), "title")
    out["areas"] = _areas(_list(data, "areas"), areas)
    out["topics"] = _topics(_list(data, "topics"), areas, labels)
    # A chat without topics files its records under "".
    own = {topic["raw"] for topic in out["topics"]} or {""}
    out["summary"] = _non_empty(_get(data, "summary"), "summary")
    out["decisions"] = _records(data, "decisions", own)
    out["state_changes"] = _records(data, "state_changes", own)
    out["rejected"] = _records(data, "rejected", own)
    out["open_questions"] = _strings(data, "open_questions")
    out["hard_facts"] = [_fact_status(fact) for fact in _records(data, "hard_facts", own)
                         if fact["origin"] != "recalled"]
    for topic in out["topics"]:
        area = topic["raw"].split("/", 1)[0]
        if area not in out["areas"]:
            out["areas"].append(area)
    return out


def _fact_status(fact: dict) -> dict:
    """`fact`, "discussed" if only the assistant states it or its scope is empty: neither is
    confirmed, whatever the LLM said."""
    if fact["origin"] == "assistant" or not fact["scope"].strip():
        return {**fact, "status": "discussed"}
    return fact


def response_format(areas: AreaList) -> dict:
    """The `response_format` of a chat completion request: a strict JSON schema of the result
    without `schema_version`, and without `known` (set by code). Under `strict` every object,
    nested ones included, requires all its keys and allows no others."""
    def string():
        return {"type": "string"}

    def array(items):
        return {"type": "array", "items": items}

    def field_schema(field):
        if field == "supersedes":
            return {"type": ["string", "null"]}
        if field in _ENUMS:
            return {"type": "string", "enum": list(_ENUMS[field][0])}
        return string()

    def record(key):
        return strict_object({field: field_schema(field) for field in _RECORDS[key]})

    schema = strict_object({
        "title": string(),
        "areas": array({"type": "string", "enum": list(areas.names)}),
        "topics": array(strict_object({"raw": string(),
                                       "role": {"type": "string", "enum": list(_ROLES)}})),
        "summary": string(),
        "decisions": array(record("decisions")),
        "state_changes": array(record("state_changes")),
        "rejected": array(record("rejected")),
        "open_questions": array(string()),
        "hard_facts": array(record("hard_facts")),
    })
    return {"type": "json_schema",
            "json_schema": {"name": "chat_enrichment", "strict": True, "schema": schema}}


def _get(obj: dict, key: str, where: str | None = None):
    if key not in obj:
        raise ResultError(f"{where or key}: missing")
    return obj[key]


def _list(data: dict, key: str) -> list:
    value = _get(data, key)
    if not isinstance(value, list):
        raise ResultError(f"{key}: must be a list")
    return value


def _non_empty(value, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ResultError(f"{where}: must be a non-empty string")
    return value


def _areas(value: list, areas: AreaList) -> list[str]:
    out: list[str] = []
    for i, area in enumerate(value):
        if not isinstance(area, str) or area not in areas.names:
            raise ResultError(f"areas[{i}]: unknown area {area!r}")
        if area not in out:
            out.append(area)
    return out


def _segments_hint(deep: bool) -> str:
    """The rule a topic path broke, from NEW_TOPIC_SEGMENTS; `deep`: it is longer than that, so
    it learns that a known topic may be deeper."""
    hint = f"at most {NEW_TOPIC_SEGMENTS} segments"
    return f"{hint}; deeper only for a known topic" if deep else hint


def _topics(value: list, areas: AreaList, labels: frozenset[str]) -> list[dict]:
    out: list[dict] = []
    for i, item in enumerate(value):
        if not isinstance(item, dict):
            raise ResultError(f"topics[{i}]: not an object")
        raw = _get(item, "raw", f"topics[{i}].raw")
        # fullmatch, not match: `$` would also match before a trailing newline.
        if not isinstance(raw, str) or not TOPIC_PATH.fullmatch(raw):
            # A deep path learns that it may be deep if known: the repair round must not
            # shorten a known deep label that is only written wrongly.
            segments = [s for s in raw.split("/") if s] if isinstance(raw, str) else []
            hint = _segments_hint(len(segments) > NEW_TOPIC_SEGMENTS)
            raise ResultError(f"topics[{i}].raw: {raw!r} is not a lowercase slug path "
                              f"area/topic[/subtopic] ({hint})")
        if len(raw.split("/")) > NEW_TOPIC_SEGMENTS and raw not in labels:
            raise ResultError(f"topics[{i}].raw: {raw!r} is not a topic path area/topic[/subtopic] "
                              f"({_segments_hint(True)})")
        segment = raw.split("/", 1)[0]
        if segment not in areas.names:
            raise ResultError(f"topics[{i}].raw: {segment!r} is not an area")
        role = _get(item, "role", f"topics[{i}].role")
        if not isinstance(role, str) or role not in _ROLES:
            raise ResultError(f"topics[{i}].role: must be 'primary' or 'secondary'")
        if all(raw != seen["raw"] for seen in out):
            out.append({"raw": raw, "role": role, "known": raw in labels})
    return out


def _records(data: dict, key: str, topics: set[str]) -> list[dict]:
    """The records of `key`; `topics` are the raw paths a record's `topic` may name."""
    out: list[dict] = []
    for i, item in enumerate(_list(data, key)):
        if not isinstance(item, dict):
            raise ResultError(f"{key}[{i}]: not an object")
        record = {}
        for field in _RECORDS[key]:
            where = f"{key}[{i}].{field}"
            value = _get(item, field, where)
            if field == "supersedes":
                if value is not None and not isinstance(value, str):
                    raise ResultError(f"{where}: must be a string or null")
            elif field in _ENUMS:
                allowed, message = _ENUMS[field]
                if not isinstance(value, str) or value not in allowed:
                    raise ResultError(f"{where}: {message}")
            elif (field == "value" and isinstance(value, (int, float))
                  and not isinstance(value, bool)):
                value = str(value)
            elif not isinstance(value, str):
                raise ResultError(f"{where}: must be a string")
            elif field == "text":
                value = _non_empty(value, where)
            elif field == "topic" and value not in topics:
                raise ResultError(f"{where}: {value!r} is not one of this chat's topics")
            record[field] = value
        out.append(record)
    return out


def _strings(data: dict, key: str) -> list[str]:
    value = _list(data, key)
    for i, item in enumerate(value):
        if not isinstance(item, str):
            raise ResultError(f"{key}[{i}]: must be a string")
    return list(value)
