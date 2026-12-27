# tests/test_enrich_schema.py
import json
import re

import pytest

from spine.enrich.schema import (FACT_ORIGIN, FACT_STATUS,
                                 NEW_TOPIC_SEGMENTS, SCHEMA_VERSION, ResultError,
                                 response_format, validate_result)
from spine.enrich.vocabulary import Vocabulary
from tests.enrich_helpers import TAGS, valid_result

SLUG_PATH = "not a lowercase slug path tag/topic[/subtopic]"
TOO_DEEP = "more than 3 segments and not a known topic"
RECORDS = ("decisions", "state_changes", "rejected", "hard_facts")


def _raises(data, message, vocabulary: Vocabulary | None = None):
    """validate_result rejects `data` with exactly `message`."""
    with pytest.raises(ResultError, match=f"^{re.escape(message)}$"):
        validate_result(data, TAGS, vocabulary)


def _lenient(data, vocabulary: Vocabulary | None = None) -> tuple[dict, list[str]]:
    """validate_result's result for `data` and the warnings it gave."""
    warned: list[str] = []
    return validate_result(data, TAGS, vocabulary, warnings=warned), warned


def _filed(data: dict, topic: str) -> dict:
    """`data` with the topic of every record set to `topic`."""
    for key in RECORDS:
        for record in data[key]:
            record["topic"] = topic
    return data


def _known(topics: list[dict], known: bool = False) -> list[dict]:
    """`topics` as validate_result returns them: each with `known`."""
    return [{**topic, "known": known} for topic in topics]


def test_valid_result_is_normalised_in_schema_order():
    out = validate_result(valid_result(), TAGS)
    assert list(out) == ["schema_version", "title", "tags", "topics", "summary", "user_questions",
                         "decisions", "state_changes", "rejected", "open_questions", "hard_facts"]
    assert out["schema_version"] == SCHEMA_VERSION == 3
    expected = valid_result()
    expected["topics"] = _known(expected["topics"])
    assert {k: v for k, v in out.items() if k != "schema_version"} == expected
    # The order comes from the schema, not from the answer; a schema_version from the LLM is
    # ignored.
    shuffled = dict(reversed(list(valid_result(schema_version=99).items())))
    out = validate_result(shuffled, TAGS)
    assert list(out)[:2] == ["schema_version", "title"] and list(out)[-1] == "hard_facts"
    assert out["schema_version"] == SCHEMA_VERSION
    assert issubclass(ResultError, ValueError)


def test_topic_tags_are_added_to_tags():
    data = valid_result(tags=["ai"], topics=[{"raw": "homelab/caddy", "role": "primary"}])
    assert validate_result(data, TAGS)["tags"] == ["ai", "homelab"]
    assert data["tags"] == ["ai"]   # the input is not changed
    data = valid_result(tags=[], topics=[{"raw": "homelab/caddy", "role": "secondary"},
                                         {"raw": "ai/x", "role": "primary"},
                                         {"raw": "homelab/dns", "role": "primary"}])
    assert validate_result(data, TAGS)["tags"] == ["homelab", "ai"]


def test_unknown_tag_is_an_error():
    _raises(valid_result(tags=["medical"]), "tags[0]: unknown tag 'medical'")
    _raises(valid_result(tags=["ai", "Homelab"]), "tags[1]: unknown tag 'Homelab'")
    _raises(valid_result(tags=["ai", 3]), "tags[1]: unknown tag 3")


def test_topic_outside_the_tag_list_is_dropped():
    topics = [{"raw": "garden/tomatoes", "role": "primary"}, {"raw": "ai/x", "role": "secondary"}]
    out, warned = _lenient(_filed(valid_result(topics=topics), "ai/x"))
    assert out["topics"] == _known(topics[1:])
    assert warned == ["topics[0].raw: 'garden/tomatoes' dropped: 'garden' is not a tag"]


def test_topic_path_is_cleaned_before_the_check():
    # Case 1 of the Mac Mini run: the model wrote the umlaut as a URL escape.
    cleaned = {"ai/br%C3%B6tchen-sauerteig-rezept": "ai/broetchen-sauerteig-rezept",
               "AI/Topic Layer": "ai/topic-layer", "ai/topic_layer": "ai/topic-layer",
               "ai/x\n": "ai/x", "ai//x": "ai/x", "ai/-x": "ai/x", "/ai/x/": "ai/x",
               "ai/Größe/Äpfel Übel": "ai/groesse/aepfel-uebel", "ai/café--crème": "ai/cafe-creme",
               "homelab/llama.cpp": "homelab/llama-cpp"}
    for raw, path in cleaned.items():
        data = valid_result(topics=[{"raw": raw, "role": "primary"}])
        out, warned = _lenient(data)
        assert out["topics"] == _known([{"raw": path, "role": "primary"}]), raw
        assert warned == [f"topics[0].raw: {raw!r} read as {path!r}"]
        # The records name the topic as the model wrote it; they are cleaned the same way.
        assert {out[key][0]["topic"] for key in RECORDS} == {path}
    # A valid path stays as it is, without a warning.
    topics = [{"raw": "ai/x", "role": "primary"},
              {"raw": "homelab/llama-cpp/v2", "role": "primary"}]
    assert _lenient(valid_result(topics=topics)) == (
        validate_result(valid_result(topics=topics), TAGS), [])
    assert validate_result(valid_result(topics=topics), TAGS)["topics"] == _known(topics)
    # Two spellings of one topic are one topic, the first wins.
    topics = [{"raw": "ai/X", "role": "primary"}, {"raw": "ai/x", "role": "secondary"}]
    assert _lenient(valid_result(topics=topics))[0]["topics"] == _known(
        [{"raw": "ai/x", "role": "primary"}])


def test_topic_that_is_no_slug_path_is_dropped():
    # Case 2 of the Mac Mini run: an empty topic.
    for raw in ("", "ai", "ai/", "ai/%%%", "  ", 3, None):
        topics = [{"raw": raw, "role": "primary"}, {"raw": "ai/x", "role": "secondary"}]
        out, warned = _lenient(_filed(valid_result(topics=topics), "ai/x"))
        assert out["topics"] == _known(topics[1:]), raw
        assert warned == [f"topics[0].raw: {raw!r} dropped: {SLUG_PATH}"]


def test_no_valid_topic_is_an_error():
    # The model named topics and none is left: nothing to file the records under.
    _raises(valid_result(topics=[{"raw": "", "role": "primary"},
                                 {"raw": "garden/x", "role": "secondary"}]),
            f"topics: no valid topic (topics[0].raw: '' dropped: {SLUG_PATH}; "
            "topics[1].raw: 'garden/x' dropped: 'garden' is not a tag)")
    # Without topics the chat files its records under "".
    assert validate_result(valid_result(topics=[]), TAGS)["topics"] == []


def test_unknown_topic_deeper_than_new_topic_segments_is_dropped():
    assert NEW_TOPIC_SEGMENTS == 3
    topics = [{"raw": "ai/a/b/c", "role": "primary"}, {"raw": "ai/x", "role": "secondary"}]
    out, warned = _lenient(_filed(valid_result(topics=topics), "ai/x"))
    assert out["topics"] == _known(topics[1:])
    assert warned == [f"topics[0].raw: 'ai/a/b/c' dropped: {TOO_DEEP}"]


def test_the_depth_in_the_messages_is_new_topic_segments(monkeypatch):
    from spine.enrich import schema
    monkeypatch.setattr(schema, "NEW_TOPIC_SEGMENTS", 4)
    topics = [{"raw": "ai/a/b/c", "role": "primary"}]
    assert validate_result(valid_result(topics=topics), TAGS)["topics"] == _known(topics)
    topics = [{"raw": "ai/a/b/c/d", "role": "primary"}, {"raw": "ai/x", "role": "secondary"}]
    assert _lenient(_filed(valid_result(topics=topics), "ai/x"))[1] == [
        "topics[0].raw: 'ai/a/b/c/d' dropped: more than 4 segments and not a known topic"]


def test_known_deep_topic_is_valid():
    # Deeper paths come from splitting a topic page; the enrichment may reuse them as written.
    vocab = Vocabulary((("ai/a/b/c", ()), ("homelab/x", ("homelab/y/z/w/v",))))
    topics = [{"raw": "ai/a/b/c", "role": "primary"},
              {"raw": "homelab/y/z/w/v", "role": "secondary"},
              {"raw": "ai/a/b", "role": "secondary"}]
    out = validate_result(valid_result(topics=topics), TAGS, vocab)
    assert out["topics"] == _known(topics[:2], True) + _known(topics[2:])
    # A known deep label only written wrongly is cleaned, then known.
    out, warned = _lenient(valid_result(topics=[{"raw": "ai/a/B/c", "role": "primary"}]), vocab)
    assert out["topics"] == _known([{"raw": "ai/a/b/c", "role": "primary"}], True)
    assert warned == ["topics[0].raw: 'ai/a/B/c' read as 'ai/a/b/c'"]


def test_unknown_deep_topic_is_dropped():
    vocab = Vocabulary((("ai/a/b/c", ()),))
    # Below a known topic, beside it or in another tag: an invented deeper path is unknown. The
    # topic is named by its place in the answer.
    for raw in ("ai/a/b/c/d", "ai/a/b/x", "homelab/a/b/c"):
        topics = [{"raw": "ai/a/b/c", "role": "primary"}, {"raw": raw, "role": "secondary"}]
        out, warned = _lenient(valid_result(topics=topics), vocab)
        assert out["topics"] == _known(topics[:1], True)
        assert warned == [f"topics[1].raw: {raw!r} dropped: {TOO_DEEP}"]


def test_topic_role_and_shape_stay_errors():
    _raises(valid_result(topics=[{"raw": "ai/x", "role": "main"}]),
            "topics[0].role: must be 'primary' or 'secondary'")
    _raises(valid_result(topics=["ai/x"]), "topics[0]: not an object")
    _raises(valid_result(topics=[{"role": "primary"}]), "topics[0].raw: missing")


def test_unknown_keys_are_dropped():
    data = valid_result(mood="curious")
    data["topics"][0]["weight"] = 0.9
    data["decisions"][0]["confidence"] = "high"
    out = validate_result(data, TAGS)
    assert "mood" not in out
    assert out["topics"][0] == {"raw": "ai/topic-layer", "role": "primary", "known": False}
    assert out["decisions"][0] == {"topic": "ai/topic-layer",
                                   "text": "Summaries live in git, no own database",
                                   "supersedes": None}


def test_user_questions_are_required_strings_without_blanks():
    data = valid_result()
    del data["user_questions"]
    _raises(data, "user_questions: missing")
    _raises(valid_result(user_questions="x"), "user_questions: must be a list")
    _raises(valid_result(user_questions=["ok", 3]), "user_questions[1]: must be a string")
    out = validate_result(valid_result(user_questions=["Is it worth it?", " \n", ""]), TAGS)
    assert out["user_questions"] == ["Is it worth it?"]
    assert validate_result(valid_result(user_questions=[]), TAGS)["user_questions"] == []
    four = ["a?", "b?", "c?", "d?"]     # the prompt asks for three at most; the code cuts nothing
    assert validate_result(valid_result(user_questions=four), TAGS)["user_questions"] == four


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
    _raises(valid_result(tags="ai"), "tags: must be a list")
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
    assert validate_result(data, TAGS)["decisions"] == data["decisions"]


def test_numeric_hard_fact_value_becomes_a_string():
    data = valid_result()
    data["hard_facts"][0]["value"] = 30009
    assert validate_result(data, TAGS)["hard_facts"][0]["value"] == "30009"
    data["hard_facts"][0]["value"] = 1.5
    assert validate_result(data, TAGS)["hard_facts"][0]["value"] == "1.5"
    data["hard_facts"][0]["value"] = True
    _raises(data, "hard_facts[0].value: must be a string")


def test_duplicates_are_dropped():
    out = validate_result(valid_result(tags=["homelab", "ai", "homelab", "ai"]), TAGS)
    assert out["tags"] == ["homelab", "ai"]
    topics = [{"raw": "ai/x", "role": "secondary"}, {"raw": "ai/y", "role": "primary"},
              {"raw": "ai/x", "role": "primary"}]
    assert validate_result(valid_result(topics=topics), TAGS)["topics"] == _known([
        {"raw": "ai/x", "role": "secondary"}, {"raw": "ai/y", "role": "primary"}])


def test_empty_tags_and_topics_are_valid():
    # A chat no tag fits; its records have the topic "".
    out = validate_result(valid_result(tags=[], topics=[]), TAGS)
    assert out["tags"] == [] and out["topics"] == []


# --- known, record topics, facts with context ---

def test_known_is_set_from_the_vocabulary():
    vocab = Vocabulary((("ai/topic-layer", ("ai/topics",)),))
    out = validate_result(valid_result(), TAGS, vocab)
    assert [t["known"] for t in out["topics"]] == [True, False]
    # An alias is known as well.
    topics = [{"raw": "ai/topics", "role": "primary"}, {"raw": "ai/x", "role": "secondary"}]
    out = validate_result(valid_result(topics=topics), TAGS, vocab)
    assert [t["known"] for t in out["topics"]] == [True, False]


def test_known_from_the_llm_is_ignored_and_false_without_vocabulary():
    data = valid_result()
    data["topics"][0]["known"] = True
    data["topics"][1]["known"] = "yes"
    assert [t["known"] for t in validate_result(data, TAGS)["topics"]] == [False, False]
    assert [t["known"] for t in validate_result(data, TAGS, Vocabulary())["topics"]] == [
        False, False]
    vocab = Vocabulary((("ai/hindsight", ()),))
    assert [t["known"] for t in validate_result(data, TAGS, vocab)["topics"]] == [False, True]


def test_record_with_an_unknown_topic_goes_to_the_primary_topic():
    # Case 3 of the Mac Mini run: a record names an empty topic or one not in `topics`.
    for key in RECORDS:
        for topic in ("ai/memory-backends/chronos", "", "honcho/ports", 3):
            data = valid_result(topics=[{"raw": "ai/x", "role": "secondary"},
                                        {"raw": "ai/y", "role": "primary"}])
            data[key][0]["topic"] = topic
            if topic == 3:      # not a string: still an error
                _raises(data, f"{key}[0].topic: must be a string")
                continue
            out, warned = _lenient(data)
            assert out[key][0]["topic"] == "ai/y"
            assert warned == [f"{key}[0].topic: {topic!r} is not one of this chat's topics, "
                              "filed under 'ai/y'"]
    # Without a primary topic the first one takes it; a dropped topic counts as unknown.
    data = _filed(valid_result(topics=[{"raw": "", "role": "primary"},
                                       {"raw": "ai/x", "role": "secondary"},
                                       {"raw": "ai/y", "role": "secondary"}]), "ai/y")
    data["rejected"][0]["topic"] = ""
    out, warned = _lenient(data)
    assert out["rejected"][0]["topic"] == "ai/x"
    assert warned[-1] == ("rejected[0].topic: '' is not one of this chat's topics, "
                          "filed under 'ai/x'")
    # A duplicate topic still counts; the check uses the raw path, not an alias.
    data = valid_result(topics=[{"raw": "ai/x", "role": "primary"},
                                {"raw": "ai/y", "role": "secondary"},
                                {"raw": "ai/x", "role": "secondary"}])
    data["decisions"][0]["topic"] = "ai/y"
    assert validate_result(data, TAGS)["decisions"][0]["topic"] == "ai/y"
    data["rejected"][0]["topic"] = "ai/topics"
    out, warned = _lenient(data, Vocabulary((("ai/x", ("ai/topics",)),)))
    assert out["rejected"][0]["topic"] == "ai/x" and len(warned) == 1


def test_record_topic_is_empty_when_the_chat_has_no_topics():
    data = valid_result(tags=["ai"], topics=[])
    assert all(data[key][0]["topic"] == "" for key in RECORDS)
    out = validate_result(data, TAGS)
    assert [out[key][0]["topic"] for key in RECORDS] == ["", "", "", ""]
    data["state_changes"][0]["topic"] = "ai/x"
    out, warned = _lenient(data)
    assert out["state_changes"][0]["topic"] == ""
    assert warned == ["state_changes[0].topic: 'ai/x' is not one of this chat's topics, "
                      "filed under ''"]


def test_warnings_go_to_the_given_list_only():
    data = valid_result(topics=[{"raw": "ai/X", "role": "primary"}])
    assert validate_result(data, TAGS)["topics"][0]["raw"] == "ai/x"   # no list: not kept
    warned = ["earlier"]
    validate_result(data, TAGS, warnings=warned)
    assert warned == ["earlier", "topics[0].raw: 'ai/X' read as 'ai/x'"]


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
    fact = validate_result(data, TAGS)["hard_facts"][0]
    assert fact == {"topic": "ai/hindsight", "kind": "port", "key": "llama.cpp reranker",
                    "value": "30009", "scope": "", "status": "discussed", "origin": "observed"}
    data["hard_facts"][0]["scope"] = "mini"
    for status in FACT_STATUS:
        for origin in ("observed", "user", "assistant"):
            data["hard_facts"][0].update(status=status, origin=origin)
            assert validate_result(data, TAGS)["hard_facts"][0]["origin"] == origin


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
        assert validate_result(data, TAGS)["hard_facts"][0]["status"] == status, (origin, scope)
        assert fact["status"] == "confirmed"               # the input is not changed
    fact.update(origin="observed", scope="mini", status="discussed")
    assert validate_result(data, TAGS)["hard_facts"][0]["status"] == "discussed"


def test_recalled_facts_are_dropped():
    recalled = {"topic": "ai/hindsight", "kind": "port", "key": "hindsight api", "value": "8888",
                "scope": "mini", "status": "confirmed", "origin": "recalled"}
    data = valid_result()
    data["hard_facts"].insert(0, recalled)
    out = validate_result(data, TAGS)
    assert [f["key"] for f in out["hard_facts"]] == ["llama.cpp reranker"]
    assert len(data["hard_facts"]) == 2                    # the input is not changed
    # A recalled fact is still checked before it is dropped.
    data["hard_facts"][0]["origin"] = "web"
    _raises(data, "hard_facts[0].origin: must be one of observed, user, assistant, recalled")


def test_commit_facts_are_kept():
    # The prompt asks the model to leave commit hashes out; the code does not filter by kind, so a
    # kind like "pre-commit hook" or "commit convention" is kept like any other.
    data = valid_result()
    data["hard_facts"].insert(0, {"topic": "ai/topic-layer", "kind": "commit", "key": "merge",
                                  "value": "7b2b3c4", "scope": "knowledge-pipeline",
                                  "status": "confirmed", "origin": "observed"})
    out = validate_result(data, TAGS)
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


def test_response_format_constrains_tags_and_roles():
    s = response_format(TAGS)["json_schema"]["schema"]
    assert s["properties"]["tags"]["items"]["enum"] == ["ai", "homelab"]
    assert s["additionalProperties"] is False and "schema_version" not in s["required"]

    rf = response_format(TAGS)
    assert rf["type"] == "json_schema"
    assert rf["json_schema"]["name"] == "chat_enrichment" and rf["json_schema"]["strict"] is True
    json.dumps(rf)
    props = s["properties"]
    assert list(props) == list(validate_result(valid_result(), TAGS))[1:]
    assert {"tags", "topics", "summary"} <= set(props)   # what the sinks take from it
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
    assert props["user_questions"] == {"type": "array", "items": {"type": "string"}}


def test_response_format_has_fact_enums():
    fact = response_format(TAGS)["json_schema"]["schema"]["properties"]["hard_facts"]["items"]
    assert fact["properties"] == {
        "topic": {"type": "string"}, "kind": {"type": "string"}, "key": {"type": "string"},
        "value": {"type": "string"}, "scope": {"type": "string"},
        "status": {"type": "string", "enum": ["confirmed", "discussed"]},
        "origin": {"type": "string", "enum": ["observed", "user", "assistant", "recalled"]}}
    assert fact["required"] == list(fact["properties"])
