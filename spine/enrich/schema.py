# spine/enrich/schema.py
"""The result of one enrichment call: the JSON schema the LLM answers in and the hand-written check
that turns its answer into a normalised result (or a ResultError for the repair round)."""
from __future__ import annotations

import re
import unicodedata
from urllib.parse import unquote

from spine.enrich.llm import strict_object
from spine.enrich.tags import TAG_SLUG, TagList
from spine.enrich.vocabulary import Vocabulary

# Covers what the code decides: the schema (response_format), the message layout (user message,
# part hint, previous summary block, repair round, merge input), the branch choice and turn
# labels, and the validation (validator normalisation). Bump on a change to any of them; that
# makes every stored enrichment stale. A change that leaves every result valid before unchanged
# needs no bump (version 7 kept: the lenient topics of Spine 2.0.0rc5). The prompt files are
# configuration and not covered, the shipped defaults included: a changed prompt file asks for
# `spine enrich --all` (then `spine sync --replay --sink NAME`), like a change of model,
# language or tag list.
ENRICH_VERSION = 8
# Shape of the stored result; a change also bumps ENRICH_VERSION.
SCHEMA_VERSION = 3
# tag/topic[/subtopic...]: a tag, then one or more segments, each a lowercase slug. Any depth
# is a topic path; how deep the enrichment may go is NEW_TOPIC_SEGMENTS.
TOPIC_PATH = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*(?:/[a-z0-9]+(?:-[a-z0-9]+)*)+$")
# How the check spells German umlauts in a topic path; other accents are dropped (_topic_path).
_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss",
                          "Ä": "ae", "Ö": "oe", "Ü": "ue", "ẞ": "ss"})
# The most segments of a topic the enrichment names on its own. The wiki's topics may be deeper
# (topics.toml, split topic pages; v2-wiki-team-app-design §5.5.1); the enrichment may use such a
# path only as a label of the vocabulary.
NEW_TOPIC_SEGMENTS = 3

# A hard fact's status: seen in output or a file, or stated by the user as the current state
# ("confirmed"); proposed, planned or unchecked ("discussed"). The check makes a fact "discussed"
# when only the assistant said it or its scope is unclear (empty), whatever the LLM answered.
FACT_STATUS = ("confirmed", "discussed")
# Where a hard fact comes from. "recalled" (from a memory, a wiki or earlier notes) is
# not this chat's own finding: such facts are dropped after the check.
FACT_ORIGIN = ("observed", "user", "assistant", "recalled")

_ROLES = ("primary", "secondary")
# The lists of records and their fields, in schema order. Every field is a string, except that
# `supersedes` may be null, `text` must not be blank, `topic` names one of the chat's topics
# (else it is filed under the primary one) and `status` and `origin` are enums (_ENUMS).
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


def is_topic_id(s: object) -> bool:
    """Whether `s` is a topic id: a topic path (TOPIC_PATH) or one segment, a tag (TAG_SLUG;
    only tags make topics of one segment)."""
    return isinstance(s, str) and bool(TOPIC_PATH.fullmatch(s) or TAG_SLUG.fullmatch(s))


def validate_result(data: object, tags: TagList, vocabulary: Vocabulary | None = None, *,
                    warnings: list[str] | None = None) -> dict:
    """Check an LLM answer (parsed JSON) and return it normalised: keys in schema order, led by
    `schema_version`; unknown keys dropped at every level; duplicate tags and topics dropped
    (first wins); every topic marked `known` if its raw label is in `vocabulary` (never without
    one; a `known` from the LLM is ignored); the tag of every topic added to `tags`; a numeric
    `hard_facts` value turned into a string; blank `user_questions` dropped; recalled hard facts
    dropped once checked, and a hard fact only the assistant states or without a scope made
    "discussed" (FACT_STATUS).

    Lenient on topics, since one bad entry must not fail the whole chat: every topic path (of a
    topic and of a record) is cleaned first (_topic_path). A topic that is then no slug path,
    whose first segment is no tag, or that has more than NEW_TOPIC_SEGMENTS segments without
    being known is dropped. A record whose `topic` is not one of the chat's raw topics is filed
    under the first primary topic (the first topic without one, "" if the chat has none). Each
    of these, and each topic path the cleaning changed, appends a line to `warnings` (if given).

    Raises ResultError with the first problem found, and when the LLM named topics and none is
    left. `data` is not changed."""
    if not isinstance(data, dict):
        raise ResultError("result: not a JSON object")
    labels = vocabulary.labels if vocabulary is not None else frozenset()
    out = {"schema_version": SCHEMA_VERSION}
    out["title"] = _non_empty(_get(data, "title"), "title")
    out["tags"] = _tags(_list(data, "tags"), tags)
    warned = warnings if warnings is not None else []
    out["topics"] = _topics(_list(data, "topics"), tags, labels, warned)
    out["summary"] = _non_empty(_get(data, "summary"), "summary")
    out["user_questions"] = [question for question in _strings(data, "user_questions")
                             if question.strip()]
    out["decisions"] = _records(data, "decisions", out["topics"], warned)
    out["state_changes"] = _records(data, "state_changes", out["topics"], warned)
    out["rejected"] = _records(data, "rejected", out["topics"], warned)
    out["open_questions"] = _strings(data, "open_questions")
    out["hard_facts"] = [_fact_status(fact)
                         for fact in _records(data, "hard_facts", out["topics"], warned)
                         if fact["origin"] != "recalled"]
    for topic in out["topics"]:
        tag = topic["raw"].split("/", 1)[0]
        if tag not in out["tags"]:
            out["tags"].append(tag)
    return out


def _fact_status(fact: dict) -> dict:
    """`fact`, "discussed" if only the assistant states it or its scope is empty: neither is
    confirmed, whatever the LLM said."""
    if fact["origin"] == "assistant" or not fact["scope"].strip():
        return {**fact, "status": "discussed"}
    return fact


def response_format(tags: TagList) -> dict:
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
        "tags": array({"type": "string", "enum": list(tags.names)}),
        "topics": array(strict_object({"raw": string(),
                                       "role": {"type": "string", "enum": list(_ROLES)}})),
        "summary": string(),
        "user_questions": array(string()),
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


def _tags(value: list, tags: TagList) -> list[str]:
    out: list[str] = []
    for i, tag in enumerate(value):
        if not isinstance(tag, str) or tag not in tags.names:
            raise ResultError(f"tags[{i}]: unknown tag {tag!r}")
        if tag not in out:
            out.append(tag)
    return out


def _topic_path(raw: str) -> str:
    """`raw` as a lowercase slug path, as far as it can be one: URL escapes decoded
    (`%C3%B6` -> `ö`), German umlauts spelled out (`ö` -> `oe`, `ß` -> `ss`), other accents
    dropped, lower case, in every segment each run of other characters one `-`, and outer `-`
    and empty segments removed. A valid path stays as it is. TOPIC_PATH decides what is left."""
    text = unicodedata.normalize("NFC", unquote(raw)).translate(_UMLAUTS)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    segments = (re.sub(r"[^a-z0-9]+", "-", segment).strip("-") for segment in text.split("/"))
    return "/".join(segment for segment in segments if segment)


def _topics(value: list, tags: TagList, labels: frozenset[str], warned: list[str]) -> list[dict]:
    out: list[dict] = []
    dropped: list[str] = []
    for i, item in enumerate(value):
        if not isinstance(item, dict):
            raise ResultError(f"topics[{i}]: not an object")
        where = f"topics[{i}].raw"
        raw = _get(item, "raw", where)
        path = _topic_path(raw) if isinstance(raw, str) else ""
        # fullmatch, not match: `$` would also match before a trailing newline.
        if not TOPIC_PATH.fullmatch(path):
            problem = "not a lowercase slug path tag/topic[/subtopic]"
        elif len(path.split("/")) > NEW_TOPIC_SEGMENTS and path not in labels:
            problem = f"more than {NEW_TOPIC_SEGMENTS} segments and not a known topic"
        elif (segment := path.split("/", 1)[0]) not in tags.names:
            problem = f"{segment!r} is not a tag"
        else:
            problem = None
        if problem is not None:
            dropped.append(f"{where}: {raw!r} dropped: {problem}")
            continue
        role = _get(item, "role", f"topics[{i}].role")
        if not isinstance(role, str) or role not in _ROLES:
            raise ResultError(f"topics[{i}].role: must be 'primary' or 'secondary'")
        if path != raw:
            warned.append(f"{where}: {raw!r} read as {path!r}")
        if all(path != seen["raw"] for seen in out):
            out.append({"raw": path, "role": role, "known": path in labels})
    if dropped and not out:
        raise ResultError(f"topics: no valid topic ({'; '.join(dropped)})")
    warned.extend(dropped)
    return out


def _records(data: dict, key: str, topics: list[dict], warned: list[str]) -> list[dict]:
    """The records of `key`; `topics` are the chat's checked topics. A record's `topic` is
    cleaned (_topic_path) and, if it is not one of them, filed under the primary topic."""
    own = {topic["raw"] for topic in topics} or {""}      # a chat without topics files under ""
    primary = next((t["raw"] for t in topics if t["role"] == "primary"),
                   topics[0]["raw"] if topics else "")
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
            elif field == "topic":
                path = value if value in own else _topic_path(value)
                if path not in own:
                    warned.append(f"{where}: {value!r} is not one of this chat's topics, "
                                  f"filed under {primary!r}")
                    path = primary
                value = path
            record[field] = value
        out.append(record)
    return out


def _strings(data: dict, key: str) -> list[str]:
    value = _list(data, key)
    for i, item in enumerate(value):
        if not isinstance(item, str):
            raise ResultError(f"{key}[{i}]: must be a string")
    return list(value)
