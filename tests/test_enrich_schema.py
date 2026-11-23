# tests/test_enrich_schema.py
import json
import re

import pytest

from spine.enrich.schema import (ENRICHMENT_PARTS, FACT_ORIGIN, FACT_STATUS,
                                 NEW_TOPIC_SEGMENTS, SCHEMA_VERSION, ResultError,
                                 response_format, validate_result)
from spine.enrich.vocabulary import Vocabulary
from tests.enrich_helpers import AREAS, valid_result

SLUG_PATH = "is not a lowercase slug path area/topic[/subtopic] (at most 3 segments)"
SLUG_PATH_DEEP = ("is not a lowercase slug path area/topic[/subtopic] "
                  "(at most 3 segments; deeper only for a known topic)")
TOO_DEEP = ("is not a topic path area/topic[/subtopic] "
            "(at most 3 segments; deeper only for a known topic)")


def _raises(data, message, vocabulary: Vocabulary | None = None):
    """validate_result rejects `data` with exactly `message`."""
    with pytest.raises(ResultError, match=f"^{re.escape(message)}$"):
        validate_result(data, AREAS, vocabulary)


def _known(topics: list[dict], known: bool = False) -> list[dict]:
    """`topics` as validate_result returns them: each with `known`."""
    return [{**topic, "known": known} for topic in topics]


def test_valid_result_is_normalised_in_schema_order():
    out = validate_result(valid_result(), AREAS)
    assert list(out) == ["schema_version", "title", "areas", "topics", "summary", "decisions",
                         "state_changes", "rejected", "open_questions", "hard_facts"]
    assert out["schema_version"] == SCHEMA_VERSION == 2
    expected = valid_result()
    expected["topics"] = _known(expected["topics"])
    assert {k: v for k, v in out.items() if k != "schema_version"} == expected
    # The order comes from the schema, not from the answer; a schema_version from the LLM is
    # ignored.
    shuffled = dict(reversed(list(valid_result(schema_version=99).items())))
    out = validate_result(shuffled, AREAS)
    assert list(out)[:2] == ["schema_version", "title"] and list(out)[-1] == "hard_facts"
    assert out["schema_version"] == SCHEMA_VERSION
    assert issubclass(ResultError, ValueError)


def test_topic_areas_are_added_to_areas():
    data = valid_result(areas=["ai"], topics=[{"raw": "homelab/caddy", "role": "primary"}])
    assert validate_result(data, AREAS)["areas"] == ["ai", "homelab"]
    assert data["areas"] == ["ai"]  # the input is not changed
    data = valid_result(areas=[], topics=[{"raw": "homelab/caddy", "role": "secondary"},
                                          {"raw": "ai/x", "role": "primary"},
                                          {"raw": "homelab/dns", "role": "primary"}])
    assert validate_result(data, AREAS)["areas"] == ["homelab", "ai"]


def test_unknown_area_is_an_error():
    _raises(valid_result(areas=["medical"]), "areas[0]: unknown area 'medical'")
    _raises(valid_result(areas=["ai", "Homelab"]), "areas[1]: unknown area 'Homelab'")
    _raises(valid_result(areas=["ai", 3]), "areas[1]: unknown area 3")


def test_topic_outside_the_area_list_is_an_error():
    _raises(valid_result(topics=[{"raw": "garden/tomatoes", "role": "primary"}]),
            "topics[0].raw: 'garden' is not an area")


def test_topic_must_be_a_slug_path():
    # "ai/x\n" guards against `$` matching before a trailing newline.
    for raw in ("AI/Topic Layer", "ai", "ai/x\n", "ai/topic_layer", "ai//x", "ai/-x",
                "/ai/x", "ai/x/", "ai//a/b/", ""):
        _raises(valid_result(topics=[{"raw": raw, "role": "primary"}]),
                f"topics[0].raw: {raw!r} {SLUG_PATH}")
    _raises(valid_result(topics=[{"raw": 3, "role": "primary"}]), f"topics[0].raw: 3 {SLUG_PATH}")
    # A bad path of more than three segments says that only a known topic may be deeper, so the
    # repair round does not shorten a known deep label.
    for raw in ("ai/a/b/c/", "ai/a/B/c", "ai/a/b/c d/e"):
        _raises(valid_result(topics=[{"raw": raw, "role": "primary"}]),
                f"topics[0].raw: {raw!r} {SLUG_PATH_DEEP}")
    topics = [{"raw": "ai/x", "role": "primary"},
              {"raw": "homelab/llama-cpp/v2", "role": "primary"}]
    assert validate_result(valid_result(topics=topics), AREAS)["topics"] == _known(topics)
    # Four segments are a slug path, but too deep for a topic without a vocabulary.
    _raises(valid_result(topics=[{"raw": "ai/a/b/c", "role": "primary"}]),
            f"topics[0].raw: 'ai/a/b/c' {TOO_DEEP}")


def test_four_segments_say_at_most_three():
    assert NEW_TOPIC_SEGMENTS == 3
    with pytest.raises(ResultError, match=re.escape(
            "(at most 3 segments; deeper only for a known topic)") + "$"):
        validate_result(valid_result(topics=[{"raw": "ai/a/b/c", "role": "primary"}]), AREAS)


def test_the_depth_in_the_messages_is_new_topic_segments(monkeypatch):
    from spine.enrich import schema
    monkeypatch.setattr(schema, "NEW_TOPIC_SEGMENTS", 4)
    topics = [{"raw": "ai/a/b/c", "role": "primary"}]
    assert validate_result(valid_result(topics=topics), AREAS)["topics"] == _known(topics)
    with pytest.raises(ResultError, match=re.escape(
            "(at most 4 segments; deeper only for a known topic)") + "$"):
        validate_result(valid_result(topics=[{"raw": "ai/a/b/c/d", "role": "primary"}]), AREAS)
    with pytest.raises(ResultError, match=re.escape("(at most 4 segments)") + "$"):
        validate_result(valid_result(topics=[{"raw": "ai/A", "role": "primary"}]), AREAS)


def test_known_deep_topic_is_valid():
    # Deeper paths come from splitting a topic page; the enrichment may reuse them as written.
    vocab = Vocabulary((("ai/a/b/c", ()), ("homelab/x", ("homelab/y/z/w/v",))))
    topics = [{"raw": "ai/a/b/c", "role": "primary"},
              {"raw": "homelab/y/z/w/v", "role": "secondary"},
              {"raw": "ai/a/b", "role": "secondary"}]
    out = validate_result(valid_result(topics=topics), AREAS, vocab)
    assert out["topics"] == _known(topics[:2], True) + _known(topics[2:])


def test_unknown_deep_topic_is_invalid():
    vocab = Vocabulary((("ai/a/b/c", ()),))
    # Below a known topic, beside it or in another area: an invented deeper path is unknown.
    for raw in ("ai/a/b/c/d", "ai/a/b/x", "homelab/a/b/c"):
        _raises(valid_result(topics=[{"raw": raw, "role": "primary"}]),
                f"topics[0].raw: {raw!r} {TOO_DEEP}", vocab)
    # The topic is named by its place in the answer.
    topics = [{"raw": "ai/a/b/c", "role": "primary"}, {"raw": "ai/a/b/d", "role": "secondary"}]
    _raises(valid_result(topics=topics), f"topics[1].raw: 'ai/a/b/d' {TOO_DEEP}", vocab)


def test_unknown_keys_are_dropped():
    data = valid_result(mood="curious")
    data["topics"][0]["weight"] = 0.9
    data["decisions"][0]["confidence"] = "high"
    out = validate_result(data, AREAS)
    assert "mood" not in out
    assert out["topics"][0] == {"raw": "ai/topic-layer", "role": "primary", "known": False}
    assert out["decisions"][0] == {"topic": "ai/topic-layer",
                                   "text": "Summaries live in git, no own database",
                                   "supersedes": None}


def test_missing_key_and_wrong_types_raise():
    _raises(["not", "an", "object"], "result: not a JSON object")
    data = valid_result()
    del data["summary"]
    _raises(data, "summary: missing")
    data = valid_result()
    data["decisions"][0]["text"] = 3
    _raises(data, "decisions[0].text: must be a string")
    _raises(valid_result(open_questions="x"), "open_questions: must be a list")

    _raises(valid_result(title=" \n"), "title: must be a non-empty string")
    _raises(valid_result(summary=None), "summary: must be a non-empty string")
    _raises(valid_result(areas="ai"), "areas: must be a list")
    _raises(valid_result(topics={"raw": "ai/x"}), "topics: must be a list")
    _raises(valid_result(hard_facts=None), "hard_facts: must be a list")
    _raises(valid_result(topics=["ai/x"]), "topics[0]: not an object")
    _raises(valid_result(topics=[{"raw": "ai/x"}]), "topics[0].role: missing")
    _raises(valid_result(topics=[{"raw": "ai/x", "role": "main"}]),
            "topics[0].role: must be 'primary' or 'secondary'")
    _raises(valid_result(rejected=[None]), "rejected[0]: not an object")
    _raises(valid_result(open_questions=["ok", 3]), "open_questions[1]: must be a string")

    data = valid_result()
    data["decisions"][0]["text"] = "  "
    _raises(data, "decisions[0].text: must be a non-empty string")
    data = valid_result()
    data["decisions"][0]["supersedes"] = 3
    _raises(data, "decisions[0].supersedes: must be a string or null")
    data = valid_result()
    del data["decisions"][0]["supersedes"]
    _raises(data, "decisions[0].supersedes: missing")
    data = valid_result()
    data["state_changes"][0]["before"] = None
    _raises(data, "state_changes[0].before: must be a string")
    data = valid_result()
    data["hard_facts"][0]["kind"] = ["port"]
    _raises(data, "hard_facts[0].kind: must be a string")

    data = valid_result()
    data["decisions"][0]["supersedes"] = "Summaries live in a database"
    assert validate_result(data, AREAS)["decisions"] == data["decisions"]


def test_numeric_hard_fact_value_becomes_a_string():
    data = valid_result()
    data["hard_facts"][0]["value"] = 30009
    assert validate_result(data, AREAS)["hard_facts"][0]["value"] == "30009"
    data["hard_facts"][0]["value"] = 1.5
    assert validate_result(data, AREAS)["hard_facts"][0]["value"] == "1.5"
    data["hard_facts"][0]["value"] = True
    _raises(data, "hard_facts[0].value: must be a string")


def test_duplicates_are_dropped():
    out = validate_result(valid_result(areas=["homelab", "ai", "homelab", "ai"]), AREAS)
    assert out["areas"] == ["homelab", "ai"]
    topics = [{"raw": "ai/x", "role": "secondary"}, {"raw": "ai/y", "role": "primary"},
              {"raw": "ai/x", "role": "primary"}]
    assert validate_result(valid_result(topics=topics), AREAS)["topics"] == _known([
        {"raw": "ai/x", "role": "secondary"}, {"raw": "ai/y", "role": "primary"}])


def test_empty_areas_and_topics_are_valid():
    # A chat no area fits; its records have the topic "".
    out = validate_result(valid_result(areas=[], topics=[]), AREAS)
    assert out["areas"] == [] and out["topics"] == []


# --- known, record topics, facts with context ---

def test_known_is_set_from_the_vocabulary():
    vocab = Vocabulary((("ai/topic-layer", ("ai/topics",)),))
    out = validate_result(valid_result(), AREAS, vocab)
    assert [t["known"] for t in out["topics"]] == [True, False]
    # An alias is known as well.
    topics = [{"raw": "ai/topics", "role": "primary"}, {"raw": "ai/x", "role": "secondary"}]
    out = validate_result(valid_result(topics=topics), AREAS, vocab)
    assert [t["known"] for t in out["topics"]] == [True, False]


def test_known_from_the_llm_is_ignored_and_false_without_vocabulary():
    data = valid_result()
    data["topics"][0]["known"] = True
    data["topics"][1]["known"] = "yes"
    assert [t["known"] for t in validate_result(data, AREAS)["topics"]] == [False, False]
    assert [t["known"] for t in validate_result(data, AREAS, Vocabulary())["topics"]] == [
        False, False]
    vocab = Vocabulary((("ai/hindsight", ()),))
    assert [t["known"] for t in validate_result(data, AREAS, vocab)["topics"]] == [False, True]


def test_record_topic_must_be_one_of_the_chats_topics():
    for key in ("decisions", "state_changes", "rejected", "hard_facts"):
        data = valid_result()
        data[key][0]["topic"] = "honcho/ports"
        _raises(data, f"{key}[0].topic: 'honcho/ports' is not one of this chat's topics")
        data[key][0]["topic"] = ""
        _raises(data, f"{key}[0].topic: '' is not one of this chat's topics")
    # A duplicate topic still counts; the check uses the raw path, not an alias.
    data = valid_result(topics=[{"raw": "ai/x", "role": "primary"},
                                {"raw": "ai/y", "role": "secondary"},
                                {"raw": "ai/x", "role": "secondary"}])
    data["decisions"][0]["topic"] = "ai/y"
    assert validate_result(data, AREAS)["decisions"][0]["topic"] == "ai/y"
    data["rejected"][0]["topic"] = "ai/topics"
    with pytest.raises(ResultError, match=r"^rejected\[0\]\.topic: 'ai/topics' is not one"):
        validate_result(data, AREAS, Vocabulary((("ai/x", ("ai/topics",)),)))


def test_record_topic_is_empty_when_the_chat_has_no_topics():
    data = valid_result(areas=["ai"], topics=[])
    assert all(data[key][0]["topic"] == "" for key in
               ("decisions", "state_changes", "rejected", "hard_facts"))
    out = validate_result(data, AREAS)
    assert [out[key][0]["topic"] for key in
            ("decisions", "state_changes", "rejected", "hard_facts")] == ["", "", "", ""]
    data["state_changes"][0]["topic"] = "ai/x"
    _raises(data, "state_changes[0].topic: 'ai/x' is not one of this chat's topics")


def test_fact_status_and_origin_are_checked():
    assert FACT_STATUS == ("confirmed", "discussed")
    assert FACT_ORIGIN == ("observed", "user", "assistant", "recalled")
    for status in ("maybe", "Confirmed", None, 1):
        data = valid_result()
        data["hard_facts"][0]["status"] = status
        _raises(data, "hard_facts[0].status: must be 'confirmed' or 'discussed'")
    for origin in ("web", "", None):
        data = valid_result()
        data["hard_facts"][0]["origin"] = origin
        _raises(data, "hard_facts[0].origin: must be one of observed, user, assistant, recalled")
    for field in ("scope", "status", "origin"):
        data = valid_result()
        del data["hard_facts"][0][field]
        _raises(data, f"hard_facts[0].{field}: missing")
    data = valid_result()
    data["hard_facts"][0]["scope"] = None
    _raises(data, "hard_facts[0].scope: must be a string")
    data["hard_facts"][0]["scope"] = ""                     # unclear: empty is fine
    fact = validate_result(data, AREAS)["hard_facts"][0]
    assert fact == {"topic": "ai/hindsight", "kind": "port", "key": "llama.cpp reranker",
                    "value": "30009", "scope": "", "status": "discussed", "origin": "observed"}
    data["hard_facts"][0]["scope"] = "mini"
    for status in FACT_STATUS:
        for origin in ("observed", "user", "assistant"):
            data["hard_facts"][0].update(status=status, origin=origin)
            assert validate_result(data, AREAS)["hard_facts"][0]["origin"] == origin


def test_unsure_facts_become_discussed():
    """A fact only the assistant states, or one without a scope, is never "confirmed"; the
    others keep the status the LLM gave."""
    data = valid_result()
    fact = data["hard_facts"][0]
    expected = {("observed", "mini"): "confirmed", ("user", "mini"): "confirmed",
                ("assistant", "mini"): "discussed", ("observed", ""): "discussed",
                ("user", "  "): "discussed", ("assistant", ""): "discussed"}
    for (origin, scope), status in expected.items():
        fact.update(origin=origin, scope=scope, status="confirmed")
        assert validate_result(data, AREAS)["hard_facts"][0]["status"] == status, (origin, scope)
        assert fact["status"] == "confirmed"               # the input is not changed
    fact.update(origin="observed", scope="mini", status="discussed")
    assert validate_result(data, AREAS)["hard_facts"][0]["status"] == "discussed"


def test_recalled_facts_are_dropped():
    recalled = {"topic": "ai/hindsight", "kind": "port", "key": "hindsight api", "value": "8888",
                "scope": "mini", "status": "confirmed", "origin": "recalled"}
    data = valid_result()
    data["hard_facts"].insert(0, recalled)
    out = validate_result(data, AREAS)
    assert [f["key"] for f in out["hard_facts"]] == ["llama.cpp reranker"]
    assert len(data["hard_facts"]) == 2                    # the input is not changed
    # A recalled fact is still checked before it is dropped.
    data["hard_facts"][0]["topic"] = "ai/elsewhere"
    _raises(data, "hard_facts[0].topic: 'ai/elsewhere' is not one of this chat's topics")


def test_commit_facts_are_kept():
    # The prompt asks the model to leave commit hashes out; the code does not filter by kind, so a
    # kind like "pre-commit hook" or "commit convention" is kept like any other.
    data = valid_result()
    data["hard_facts"].insert(0, {"topic": "ai/topic-layer", "kind": "commit", "key": "merge",
                                  "value": "7b2b3c4", "scope": "knowledge-pipeline",
                                  "status": "confirmed", "origin": "observed"})
    out = validate_result(data, AREAS)
    assert [f["kind"] for f in out["hard_facts"]] == ["commit", "port"]


def _objects(node):
    """Every object schema inside a JSON schema."""
    if isinstance(node, dict):
        if node.get("type") == "object":
            yield node
        for value in node.values():
            yield from _objects(value)
    elif isinstance(node, list):
        for value in node:
            yield from _objects(value)


def test_response_format_constrains_areas_and_roles():
    s = response_format(AREAS)["json_schema"]["schema"]
    assert s["properties"]["areas"]["items"]["enum"] == ["ai", "homelab"]
    assert s["additionalProperties"] is False and "schema_version" not in s["required"]

    rf = response_format(AREAS)
    assert rf["type"] == "json_schema"
    assert rf["json_schema"]["name"] == "chat_enrichment" and rf["json_schema"]["strict"] is True
    json.dumps(rf)
    props = s["properties"]
    assert list(props) == list(validate_result(valid_result(), AREAS))[1:]
    assert ENRICHMENT_PARTS <= set(props)
    # strict: every object, nested ones included, requires all its keys and allows no others.
    objects = list(_objects(s))
    assert len(objects) == 6  # the result, topics, decisions, state_changes, rejected, hard_facts
    for obj in objects:
        assert obj["additionalProperties"] is False and obj["required"] == list(obj["properties"])
    assert props["topics"]["items"]["properties"] == {
        "raw": {"type": "string"}, "role": {"type": "string", "enum": ["primary", "secondary"]}}
    assert props["decisions"]["items"]["properties"] == {
        "topic": {"type": "string"}, "text": {"type": "string"},
        "supersedes": {"type": ["string", "null"]}}
    assert {k: list(props[k]["items"]["properties"])
            for k in ("state_changes", "rejected", "hard_facts")} == {
        "state_changes": ["topic", "before", "after"], "rejected": ["topic", "option", "reason"],
        "hard_facts": ["topic", "kind", "key", "value", "scope", "status", "origin"]}
    for key in ("state_changes", "rejected"):
        assert all(v == {"type": "string"} for v in props[key]["items"]["properties"].values())
    assert props["title"] == props["summary"] == {"type": "string"}
    assert props["open_questions"] == {"type": "array", "items": {"type": "string"}}


def test_response_format_has_fact_enums():
    fact = response_format(AREAS)["json_schema"]["schema"]["properties"]["hard_facts"]["items"]
    assert fact["properties"] == {
        "topic": {"type": "string"}, "kind": {"type": "string"}, "key": {"type": "string"},
        "value": {"type": "string"}, "scope": {"type": "string"},
        "status": {"type": "string", "enum": ["confirmed", "discussed"]},
        "origin": {"type": "string", "enum": ["observed", "user", "assistant", "recalled"]}}
    assert fact["required"] == list(fact["properties"])
