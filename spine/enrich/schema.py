# spine/enrich/schema.py
"""The result of one enrichment call: the JSON schema the LLM answers in and the hand-written check
that turns its answer into a normalised result (or a ResultError for the repair round)."""
from __future__ import annotations

import re

from spine.enrich.areas import AreaList

# Covers what the code decides: the schema (response_format), the message layout (user message,
# part hint, repair round, merge input), the branch choice and turn labels, and the validation
# (validator normalisation). Bump on a change to any of them; that makes every stored enrichment
# stale. The prompt files are configuration and not covered, the shipped defaults included: a
# changed prompt file asks for `spine enrich --all` (then `spine sync --replay --sink NAME`), like
# a change of model, language or area list.
ENRICH_VERSION = 1
# Shape of the stored result; a change also bumps ENRICH_VERSION.
SCHEMA_VERSION = 1
# The names sinks may list in `requires`/`uses`; all of them come from the same call.
ENRICHMENT_PARTS = frozenset({"areas", "topics", "summary"})
# area/topic[/subtopic], each segment a lowercase slug; the first segment is an area.
TOPIC_PATH = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*(?:/[a-z0-9]+(?:-[a-z0-9]+)*){1,2}$")

_ROLES = ("primary", "secondary")
# The lists of records and their fields, in schema order. Every field is a string, except that
# `supersedes` may be null and `text` must not be blank.
_RECORDS = {
    "decisions": ("topic", "text", "supersedes"),
    "state_changes": ("topic", "before", "after"),
    "rejected": ("topic", "option", "reason"),
    "hard_facts": ("topic", "kind", "key", "value"),
}


class ResultError(ValueError):
    """Raised on an LLM answer that does not fit the schema; the message names the field."""


def validate_result(data: object, areas: AreaList) -> dict:
    """Check an LLM answer (parsed JSON) and return it normalised: keys in schema order, led by
    `schema_version`; unknown keys dropped at every level; duplicate areas and topics dropped
    (first wins); the area of every topic added to `areas`; a numeric `hard_facts` value turned
    into a string. Raises ResultError with the first problem found. `data` is not changed."""
    if not isinstance(data, dict):
        raise ResultError("result: not a JSON object")
    out = {"schema_version": SCHEMA_VERSION}
    out["title"] = _non_empty(_get(data, "title"), "title")
    out["areas"] = _areas(_list(data, "areas"), areas)
    out["topics"] = _topics(_list(data, "topics"), areas)
    out["summary"] = _non_empty(_get(data, "summary"), "summary")
    out["decisions"] = _records(data, "decisions")
    out["state_changes"] = _records(data, "state_changes")
    out["rejected"] = _records(data, "rejected")
    out["open_questions"] = _strings(data, "open_questions")
    out["hard_facts"] = _records(data, "hard_facts")
    for topic in out["topics"]:
        area = topic["raw"].split("/", 1)[0]
        if area not in out["areas"]:
            out["areas"].append(area)
    return out


def response_format(areas: AreaList) -> dict:
    """The `response_format` of a chat completion request: a strict JSON schema of the result
    without `schema_version`. Under `strict` every object, nested ones included, requires all its
    keys and allows no others."""
    def string():
        return {"type": "string"}

    def array(items):
        return {"type": "array", "items": items}

    def record(key):
        return _object({field: {"type": ["string", "null"]} if field == "supersedes" else string()
                        for field in _RECORDS[key]})

    schema = _object({
        "title": string(),
        "areas": array({"type": "string", "enum": list(areas.names)}),
        "topics": array(_object({"raw": string(),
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


def _object(properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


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


def _topics(value: list, areas: AreaList) -> list[dict]:
    out: list[dict] = []
    for i, item in enumerate(value):
        if not isinstance(item, dict):
            raise ResultError(f"topics[{i}]: not an object")
        raw = _get(item, "raw", f"topics[{i}].raw")
        # fullmatch, not match: `$` would also match before a trailing newline.
        if not isinstance(raw, str) or not TOPIC_PATH.fullmatch(raw):
            raise ResultError(
                f"topics[{i}].raw: {raw!r} is not a lowercase slug path area/topic[/subtopic]")
        segment = raw.split("/", 1)[0]
        if segment not in areas.names:
            raise ResultError(f"topics[{i}].raw: {segment!r} is not an area")
        role = _get(item, "role", f"topics[{i}].role")
        if not isinstance(role, str) or role not in _ROLES:
            raise ResultError(f"topics[{i}].role: must be 'primary' or 'secondary'")
        if all(raw != seen["raw"] for seen in out):
            out.append({"raw": raw, "role": role})
    return out


def _records(data: dict, key: str) -> list[dict]:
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
            elif (field == "value" and isinstance(value, (int, float))
                  and not isinstance(value, bool)):
                value = str(value)
            elif not isinstance(value, str):
                raise ResultError(f"{where}: must be a string")
            elif field == "text":
                value = _non_empty(value, where)
            record[field] = value
        out.append(record)
    return out


def _strings(data: dict, key: str) -> list[str]:
    value = _list(data, key)
    for i, item in enumerate(value):
        if not isinstance(item, str):
            raise ResultError(f"{key}[{i}]: must be a string")
    return list(value)
