# tests/test_enrich_schema.py
import json
import re

import pytest

from spine.enrich.schema import (ENRICHMENT_PARTS, SCHEMA_VERSION, ResultError, response_format,
                                 validate_result)
from tests.enrich_helpers import AREAS, valid_result

SLUG_PATH = "is not a lowercase slug path area/topic[/subtopic]"


def _raises(data, message):
    """validate_result rejects `data` with exactly `message`."""
    with pytest.raises(ResultError, match=f"^{re.escape(message)}$"):
        validate_result(data, AREAS)


def test_valid_result_is_normalised_in_schema_order():
    out = validate_result(valid_result(), AREAS)
    assert list(out) == ["schema_version", "title", "areas", "topics", "summary", "decisions",
                         "state_changes", "rejected", "open_questions", "hard_facts"]
    assert out["schema_version"] == SCHEMA_VERSION
    assert {k: v for k, v in out.items() if k != "schema_version"} == valid_result()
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
    for raw in ("AI/Topic Layer", "ai", "ai/a/b/c", "ai/x\n", "ai/topic_layer", "ai//x", "ai/-x",
                "/ai/x", "ai/x/", ""):
        _raises(valid_result(topics=[{"raw": raw, "role": "primary"}]),
                f"topics[0].raw: {raw!r} {SLUG_PATH}")
    _raises(valid_result(topics=[{"raw": 3, "role": "primary"}]), f"topics[0].raw: 3 {SLUG_PATH}")
    topics = [{"raw": "ai/x", "role": "primary"},
              {"raw": "homelab/llama-cpp/v2", "role": "primary"}]
    assert validate_result(valid_result(topics=topics), AREAS)["topics"] == topics


def test_unknown_keys_are_dropped():
    data = valid_result(mood="curious")
    data["topics"][0]["known"] = False
    data["decisions"][0]["confidence"] = "high"
    out = validate_result(data, AREAS)
    assert "mood" not in out
    assert out["topics"][0] == {"raw": "ai/topic-layer", "role": "primary"}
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
    assert validate_result(valid_result(topics=topics), AREAS)["topics"] == [
        {"raw": "ai/x", "role": "secondary"}, {"raw": "ai/y", "role": "primary"}]


def test_empty_areas_and_topics_are_valid():
    # A chat no area fits; the topics of decisions and facts do not add areas.
    out = validate_result(valid_result(areas=[], topics=[]), AREAS)
    assert out["areas"] == [] and out["topics"] == []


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
        "hard_facts": ["topic", "kind", "key", "value"]}
    for key in ("state_changes", "rejected", "hard_facts"):
        assert all(v == {"type": "string"} for v in props[key]["items"]["properties"].values())
    assert props["title"] == props["summary"] == {"type": "string"}
    assert props["open_questions"] == {"type": "array", "items": {"type": "string"}}
