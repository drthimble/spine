# tests/test_enrich_enricher.py
import json
from pathlib import Path
from string import Template

import pytest

from spine.enrich.areas import AreaList
from spine.enrich.enricher import (DEFAULT_MERGE_PROMPT, DEFAULT_PROMPT, MAX_ATTEMPTS,
                                   MERGE_PROMPT_REQUIRED, PROMPT_REQUIRED, EnrichError, Enricher,
                                   PromptError, load_prompt, newest_branch, split_parts)
from spine.enrich.llm import Completion, FakeChatClient
from spine.enrich.schema import response_format, validate_result
from spine.enrich.vocabulary import Vocabulary
from spine.ingest import ingest_path
from spine.log import EventLog
from spine.schema import RawEvent, finalize
from spine.sink.branches import enumerate_branches
from spine.sink.render import label_turn
from tests.enrich_helpers import AREAS, valid_result

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
FORK = "Wie kann ich aus Perplexity meine Chats exportiere-3.md"
ING = "2026-06-06T00:00:00+00:00"
VALID = json.dumps(valid_result())
LENGTH_ERROR = "output cut off (finish_reason=length); raise [enrich] max_output_tokens"


def _events(tmp_path, *names):
    """The events of the one chat the Perplexity fixtures `names` ingest into, in offset order."""
    log = EventLog(tmp_path / "t.db")
    for name in names:
        ingest_path(FIX / name, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    events = log.events_for_document(doc)
    log.close()
    return events


def _base_events(tmp_path):
    return _events(tmp_path, BASE)


def _ev(content, prev, ts, role="user", meta=None):
    return finalize(RawEvent("perplexity", "perplexity:a", role, content, ts, "original",
                             {"title": "T"} if meta is None else meta),
                    prev_id=prev, ingested_at=ING)


def _enrich_raises(events, replies, **kwargs):
    """Enrich with these replies, expect an EnrichError; returns (error, client)."""
    client = FakeChatClient(replies)
    with pytest.raises(EnrichError) as info:
        Enricher(client, AREAS, **kwargs).enrich(events)
    return info.value, client


# --- the newest branch ---

def test_newest_branch_is_the_leaf_with_the_latest_timestamp():
    root = _ev("Q", None, "2026-01-01T00:00:00+00:00")
    late = _ev("late answer", root.id, "2026-01-03T00:00:00+00:00", role="assistant")
    early = _ev("early answer", root.id, "2026-01-02T00:00:00+00:00", role="assistant")
    events = [root, late, early]
    # The later leaf is the first branch, so the tie-break rule alone would pick the other one.
    assert [b.turns[-1] for b in enumerate_branches(events)] == [late, early]
    assert newest_branch(events).turns == [root, late]


def test_newest_branch_on_equal_timestamps_takes_the_later_branch(tmp_path):
    events = _events(tmp_path, BASE, GROW, FORK)
    assert len(events) == 8
    branches = enumerate_branches(events)
    assert len(branches) == 2 and branches[0].turns[-1].ts == branches[1].turns[-1].ts
    assert newest_branch(events) == branches[1]


# --- one call ---

def test_one_call_sends_rules_language_areas_and_the_chat(tmp_path):
    events = _base_events(tmp_path)
    client = FakeChatClient([json.dumps(valid_result())])
    out = Enricher(client, AREAS, language="German").enrich(events)
    (messages, fmt), = client.calls
    assert fmt == response_format(AREAS)
    assert "German" in messages[0]["content"] and AREAS.prompt_block in messages[0]["content"]
    assert label_turn(events[0]) in messages[1]["content"]
    assert (out.parts, out.calls, out.repairs, out.input_tokens, out.output_tokens) == (1, 1, 0, 100, 10)
    assert out.chat_date == newest_branch(events).turns[-1].ts
    assert out.result == validate_result(valid_result(), AREAS)
    assert out.repair_errors == ()


def test_user_message_has_the_headers_then_the_conversation(tmp_path):
    events = _base_events(tmp_path)
    client = FakeChatClient([VALID])
    Enricher(client, AREAS).enrich(events)
    (messages, _), = client.calls
    assert [m["role"] for m in messages] == ["system", "user"]
    assert messages[1]["content"] == (
        f"Title: {events[0].meta['title']}\nSource: perplexity\nDate: {ING}\n\nConversation:\n"
        + "\n\n".join(label_turn(e) for e in events))


def test_user_message_without_a_title_has_no_title_line():
    root = _ev("Q", None, "2026-01-01T00:00:00+00:00", meta={})
    client = FakeChatClient([VALID])
    Enricher(client, AREAS).enrich([root])
    (messages, _), = client.calls
    assert messages[1]["content"] == (
        "Source: perplexity\nDate: 2026-01-01T00:00:00+00:00\n\nConversation:\nUser: Q")


def test_enrich_reads_the_newest_branch_dated_by_its_last_turn():
    root = _ev("Q", None, "2026-01-01T00:00:00+00:00")
    other = {"title": "Not the first turn's title"}
    early = _ev("early answer", root.id, "2026-01-02T00:00:00+00:00", "assistant", other)
    late = _ev("late answer", root.id, "2026-01-04T00:00:00+00:00", "assistant", other)
    middle = _ev("middle answer", root.id, "2026-01-03T00:00:00+00:00", "assistant", other)
    events = [root, early, late, middle]
    # The newest leaf is neither the first nor the last branch; the title is the first turn's.
    assert [b.turns[-1] for b in enumerate_branches(events)] == [early, late, middle]
    client = FakeChatClient([VALID])
    out = Enricher(client, AREAS).enrich(events)
    assert out.chat_date == "2026-01-04T00:00:00+00:00"
    assert client.calls[0][0][1]["content"] == (
        "Title: T\nSource: perplexity\nDate: 2026-01-04T00:00:00+00:00\n\n"
        "Conversation:\nUser: Q\n\nAssistant: late answer")


def test_system_message_takes_the_language_and_the_area_list(tmp_path):
    areas = AreaList(("garden",), "- garden: plants and plant care")
    client = FakeChatClient([json.dumps(valid_result(areas=["garden"], topics=[]))])
    Enricher(client, areas, language="French").enrich(_base_events(tmp_path))
    system = client.calls[0][0][0]["content"]
    assert "French" in system and "German" not in system
    assert "- garden: plants and plant care" in system and "- ai" not in system


def test_model_is_the_clients():
    assert Enricher(FakeChatClient([], model="m-1"), AREAS).model == "m-1"


# --- repair, errors, usage ---

def test_invalid_json_is_repaired_once(tmp_path):
    events = _base_events(tmp_path)
    client = FakeChatClient(["not json", VALID])
    out = Enricher(client, AREAS).enrich(events)
    assert (out.calls, out.repairs, out.input_tokens, out.output_tokens) == (2, 1, 200, 20)
    (error,) = out.repair_errors
    assert error.startswith("Expecting value")
    first, second = client.calls[0][0], client.calls[1][0]
    assert second[:2] == first
    assert second[2] == {"role": "assistant", "content": "not json"}
    assert second[3] == {"role": "user", "content":
                         f"Your reply was not valid: {error}. "
                         "Reply with the corrected JSON object only."}
    assert out.result == validate_result(valid_result(), AREAS)


def test_two_invalid_replies_raise_with_the_tokens_spent(tmp_path):
    err, client = _enrich_raises(_base_events(tmp_path),
                                 ["not json", json.dumps(valid_result(areas=["cooking"])), VALID])
    # The last error, then the one that triggered the repair round.
    assert str(err) == (f"invalid result after {MAX_ATTEMPTS} attempts: areas[0]: unknown area "
                        "'cooking' (repaired: Expecting value: line 1 column 1 (char 0))")
    assert (err.calls, err.input_tokens, err.output_tokens) == (2, 200, 20)
    assert len(client.calls) == 2


def test_unknown_area_counts_as_invalid(tmp_path):
    client = FakeChatClient([json.dumps(valid_result(areas=["cooking"])), VALID])
    out = Enricher(client, AREAS).enrich(_base_events(tmp_path))
    assert out.repairs == 1
    assert out.repair_errors == ("areas[0]: unknown area 'cooking'",)
    assert out.result == validate_result(valid_result(), AREAS)


def test_finish_reason_length_fails_without_retry(tmp_path):
    cut = Completion(VALID[:40], "length", 100, 8192)
    err, client = _enrich_raises(_base_events(tmp_path), [cut, VALID])
    assert str(err) == LENGTH_ERROR
    assert (err.calls, err.input_tokens, err.output_tokens) == (1, 100, 8192)
    assert len(client.calls) == 1


def test_client_error_fails_without_retry(tmp_path):
    boom = RuntimeError("LLM endpoint: HTTP 400: context length exceeded")
    err, client = _enrich_raises(_base_events(tmp_path), [boom, VALID])
    assert str(err) == "LLM endpoint: HTTP 400: context length exceeded"
    assert (err.calls, err.input_tokens, err.output_tokens) == (1, None, None)
    assert len(client.calls) == 1


# JSON that json.loads rejects with something other than a JSONDecodeError.
HUGE_INT = '{"title": ' + "1" * 5000 + "}"         # ValueError: above int's digit limit
DEEP = "[" * 100_000 + "]" * 100_000                # RecursionError


def test_too_long_integer_counts_as_invalid(tmp_path):
    client = FakeChatClient([HUGE_INT, VALID])
    out = Enricher(client, AREAS).enrich(_base_events(tmp_path))
    assert (out.calls, out.repairs) == (2, 1)
    (error,) = out.repair_errors
    assert "integer string conversion" in error
    assert out.result == validate_result(valid_result(), AREAS)


def test_too_deeply_nested_reply_counts_as_invalid(tmp_path):
    err, client = _enrich_raises(_base_events(tmp_path), [DEEP, DEEP, VALID])
    assert str(err).startswith(
        f"invalid result after {MAX_ATTEMPTS} attempts: maximum recursion depth exceeded")
    assert err.calls == 2 and len(client.calls) == 2


@pytest.mark.parametrize("reply", [
    "```json\n" + VALID + "\n```",
    "```\n" + VALID + "\n```",
    "\n  ```json\n" + VALID + "\n```\n ",
    "  " + VALID + "\n",
], ids=["json-fence", "bare-fence", "whitespace-around-fence", "no-fence"])
def test_fenced_json_is_accepted(tmp_path, reply):
    client = FakeChatClient([reply])
    out = Enricher(client, AREAS).enrich(_base_events(tmp_path))
    assert (out.calls, out.repairs) == (1, 0)
    assert out.result == validate_result(valid_result(), AREAS)


def test_only_one_fence_is_removed(tmp_path):
    twice = "```json\n```json\n" + VALID + "\n```\n```"
    client = FakeChatClient([twice, VALID])
    out = Enricher(client, AREAS).enrich(_base_events(tmp_path))
    assert out.repairs == 1


def test_usage_none_everywhere_gives_none_tokens(tmp_path):
    client = FakeChatClient([Completion("not json", "stop", None, None),
                             Completion(VALID, "stop", None, None)])
    out = Enricher(client, AREAS).enrich(_base_events(tmp_path))
    assert (out.calls, out.input_tokens, out.output_tokens) == (2, None, None)


def test_usage_of_some_calls_is_summed_with_none_as_zero(tmp_path):
    client = FakeChatClient([Completion("not json", "stop", None, 7),
                             Completion(VALID, "stop", 50, None)])
    out = Enricher(client, AREAS).enrich(_base_events(tmp_path))
    assert (out.input_tokens, out.output_tokens) == (50, 7)


# --- long chats: split and merge ---

def test_split_parts_greedy_at_turn_boundaries():
    assert split_parts(["a" * 4, "b" * 4, "c" * 4], 10) == ["a" * 4 + "\n\n" + "b" * 4, "c" * 4]


def test_split_parts_cuts_an_oversize_turn():                    # Review Focus 3
    assert split_parts(["x" * 25, "y"], 10) == ["x" * 10, "x" * 10, "x" * 5 + "\n\n" + "y"]


def test_split_parts_counts_the_blank_line_toward_the_budget():
    assert split_parts(["a" * 4, "b" * 4], 9) == ["a" * 4, "b" * 4]


def test_split_parts_gives_at_least_one_part():
    assert split_parts([], 10) == [""]
    assert split_parts(["a" * 10], 10) == ["a" * 10]


def _part_replies():
    return [json.dumps(valid_result(title=t)) for t in ("Part one", "Part two", "Part three")]


def _merge_input(result: dict) -> dict:
    """A partial result as the merge call lists it: without what the code sets."""
    out = {k: v for k, v in result.items() if k != "schema_version"}
    out["topics"] = [{"raw": t["raw"], "role": t["role"]} for t in result["topics"]]
    return out


def test_long_chat_is_split_and_merged(tmp_path):                # Review Focus 3
    events = _base_events(tmp_path)
    turns = [label_turn(e) for e in events]
    # 600 tokens = 1800 chars: the first three turns fit one part; the fourth (2484 chars) is cut.
    assert [len(t) for t in turns] == [58, 1493, 78, 2484]
    expected = ["\n\n".join(turns[:3]), turns[3][:1800], turns[3][1800:]]
    merged = valid_result(title="The whole chat", areas=["ai", "homelab"])
    client = FakeChatClient(_part_replies() + [json.dumps(merged)])
    out = Enricher(client, AREAS, max_input_tokens=600).enrich(events)

    assert (out.parts, out.calls, out.repairs) == (3, 4, 0)
    assert (out.input_tokens, out.output_tokens) == (400, 40)
    assert out.result == validate_result(merged, AREAS)
    single = FakeChatClient([VALID])
    Enricher(single, AREAS).enrich(events)
    single_system = single.calls[0][0][0]["content"]
    head = f"Title: {events[0].meta['title']}\nSource: perplexity\nDate: {ING}\n\n"
    for i, (messages, fmt) in enumerate(client.calls[:3]):
        assert fmt == response_format(AREAS)
        assert messages[0]["content"] == single_system
        assert messages[1]["content"] == (
            head + f"This is part {i + 1} of 3 of one chat; describe only this part.\n\n"
            + "Conversation:\n" + expected[i])
        assert len(expected[i]) <= 1800

    (merge, fmt) = client.calls[3]
    assert fmt == response_format(AREAS)
    assert merge[0]["content"] != single_system
    assert "German" in merge[0]["content"] and AREAS.prompt_block in merge[0]["content"]
    assert merge[1]["content"].startswith(head)
    listed = json.loads(merge[1]["content"].rsplit("\n", 1)[1])
    assert listed == [_merge_input(validate_result(json.loads(r), AREAS))
                      for r in _part_replies()]
    assert [p["title"] for p in listed] == ["Part one", "Part two", "Part three"]


def test_every_part_and_the_merge_get_their_own_repair_round(tmp_path):
    p1, p2, p3 = _part_replies()
    client = FakeChatClient([p1, "bad", p2, p3, "bad merge", VALID])
    out = Enricher(client, AREAS, max_input_tokens=600).enrich(_base_events(tmp_path))
    assert (out.parts, out.calls, out.repairs, len(out.repair_errors)) == (3, 6, 2, 2)
    assert (out.input_tokens, out.output_tokens) == (600, 60)


def test_an_error_in_a_later_call_carries_the_calls_and_tokens_so_far(tmp_path):
    p1, p2, _ = _part_replies()
    err, client = _enrich_raises(_base_events(tmp_path),
                                 [p1, "bad", p2, RuntimeError("timed out")],
                                 max_input_tokens=600)
    assert str(err) == "timed out"
    assert (err.calls, err.input_tokens, err.output_tokens) == (4, 300, 30)


def test_a_failed_split_chat_names_every_repair_of_the_chat(tmp_path):
    p1, _, _ = _part_replies()
    cooking = json.dumps(valid_result(areas=["cooking"]))
    err, _ = _enrich_raises(_base_events(tmp_path), [p1, "bad", p1, "[]", cooking],
                            max_input_tokens=600)
    # Part 1 is fine, part 2 is repaired, part 3 fails after its repair round.
    assert str(err) == (f"invalid result after {MAX_ATTEMPTS} attempts: areas[0]: unknown area "
                        "'cooking' (repaired: Expecting value: line 1 column 1 (char 0) | "
                        "result: not a JSON object)")
    assert err.calls == 5


# --- the prompts: files the configuration points to, with shipped defaults ---

# Hints with `$` and braces: a filled-in value is never read as a placeholder again.
HINTED = AreaList(("ai", "homelab"), "- ai: models, {json} and $cost\n- homelab: servers")


def _split_systems(tmp_path, **kwargs) -> tuple[str, str]:
    """Enrich the BASE chat split into three parts; returns the system messages of the first
    part call and of the merge call."""
    client = FakeChatClient(_part_replies() + [VALID])
    Enricher(client, kwargs.pop("areas", AREAS), max_input_tokens=600,
             **kwargs).enrich(_base_events(tmp_path))
    assert len(client.calls) == 4
    return client.calls[0][0][0]["content"], client.calls[3][0][0]["content"]


def _default(path, language="German", areas=AREAS, topics="(none yet)") -> str:
    """A shipped prompt file with its placeholders filled in."""
    return Template(path.read_text(encoding="utf-8")).substitute(
        language=language, areas=areas.prompt_block, topics=topics)


@pytest.mark.parametrize("language", ["German", "French"])
def test_default_prompts_are_the_shipped_files_filled_in(tmp_path, language):
    system, merge = _split_systems(tmp_path, areas=HINTED, language=language)
    assert system == _default(DEFAULT_PROMPT, language, HINTED)
    assert merge == _default(DEFAULT_MERGE_PROMPT, language, HINTED)
    # The defaults are the shipped files; passing them explicitly changes nothing.
    assert _split_systems(tmp_path / "again", areas=HINTED, language=language,
                          prompt=load_prompt(DEFAULT_PROMPT, required=PROMPT_REQUIRED),
                          merge_prompt=load_prompt(DEFAULT_MERGE_PROMPT,
                                                   required=MERGE_PROMPT_REQUIRED)
                          ) == (system, merge)


def test_shipped_prompts_have_all_placeholders_and_load_as_the_main_prompt():
    assert PROMPT_REQUIRED == frozenset({"areas", "topics"})
    assert MERGE_PROMPT_REQUIRED == frozenset({"areas"})
    for path in (DEFAULT_PROMPT, DEFAULT_MERGE_PROMPT):
        text = path.read_text(encoding="utf-8")
        assert set(Template(text).get_identifiers()) == {"areas", "language", "topics"}
        assert load_prompt(path, required=PROMPT_REQUIRED) == text


def test_a_custom_prompt_is_sent_with_its_placeholders_filled_in(tmp_path):
    (tmp_path / "chats").mkdir()
    prompt = tmp_path / "enrich.md"
    prompt.write_text('In ${language}, areas:\n$areas\nTopics: ${topics}\nCosts in $$, e.g. '
                      '$$5. Reply like {"title": "...", "areas": ["ai"]}.\n', encoding="utf-8")
    merge = tmp_path / "merge.md"
    merge.write_text("Merge the parts. Areas:\n$areas\n", encoding="utf-8")   # no $language
    system, merge_system = _split_systems(tmp_path / "chats", language="French",
                                          prompt=load_prompt(prompt, required=PROMPT_REQUIRED),
                                          merge_prompt=load_prompt(merge))
    assert system == ('In French, areas:\n- ai\n- homelab\nTopics: (none yet)\nCosts in $, e.g. '
                      '$5. Reply like {"title": "...", "areas": ["ai"]}.\n')
    assert merge_system == "Merge the parts. Areas:\n- ai\n- homelab\n"


def test_one_custom_prompt_keeps_the_other_default(tmp_path):
    (tmp_path / "chats").mkdir()
    merge = tmp_path / "merge.md"
    merge.write_text("Merge:\n$areas\n", encoding="utf-8")
    system, merge_system = _split_systems(tmp_path / "chats", merge_prompt=load_prompt(merge))
    assert system == _default(DEFAULT_PROMPT)
    assert merge_system == "Merge:\n- ai\n- homelab\n"


def _prompt_error(tmp_path, text: str, **kwargs) -> str:
    p = tmp_path / "p.md"
    p.write_text(text, encoding="utf-8")
    with pytest.raises(PromptError) as info:
        load_prompt(p, **kwargs)
    return str(info.value)


@pytest.mark.parametrize("text", [
    "$areas costs $5",            # `$` before a digit
    "$areas, then a lone $",      # `$` at the end
    "${areas",                    # unclosed brace
    "$areas and ${ language }",   # spaces inside the braces
], ids=["dollar-digit", "trailing-dollar", "unclosed-brace", "spaced-brace"])
def test_invalid_placeholder_is_an_error(tmp_path, text):
    assert _prompt_error(tmp_path, text) == (
        f"{tmp_path / 'p.md'}: invalid placeholder (use $language, $areas, $topics; "
        f"$$ for a literal $)")


def test_unknown_placeholders_are_an_error(tmp_path):
    assert _prompt_error(tmp_path, "$areas for $customer and ${team}, $customer again") == (
        f"{tmp_path / 'p.md'}: unknown placeholder(s): $customer, $team; "
        f"allowed: $areas, $language, $topics")
    # Placeholders are case-sensitive.
    assert _prompt_error(tmp_path, "$Areas $topics") == (
        f"{tmp_path / 'p.md'}: unknown placeholder(s): $Areas; "
        f"allowed: $areas, $language, $topics")


def test_missing_areas_placeholder_is_an_error(tmp_path):
    for text in ("Write in $language.", "No placeholder; $$areas is a literal."):
        assert _prompt_error(tmp_path, text) == (
            f"{tmp_path / 'p.md'}: $areas is missing (the model must see the area list)")


def test_main_prompt_without_topics_is_an_error(tmp_path):
    for text in ("Areas: $areas in $language.", "$areas; $$topics is a literal."):
        assert _prompt_error(tmp_path, text, required=PROMPT_REQUIRED) == (
            f"{tmp_path / 'p.md'}: $topics is missing (the model must see the known topics)")
    # Both missing: $areas is named first.
    assert _prompt_error(tmp_path, "Write in $language.", required=PROMPT_REQUIRED) == (
        f"{tmp_path / 'p.md'}: $areas is missing (the model must see the area list)")
    p = tmp_path / "p.md"
    p.write_text("$areas\n$topics", encoding="utf-8")
    assert load_prompt(p, required=PROMPT_REQUIRED) == "$areas\n$topics"


def test_merge_prompt_may_omit_topics(tmp_path):
    p = tmp_path / "p.md"
    for text in ("Merge:\n$areas\n", "Merge:\n$areas\nPrefer:\n$topics\n"):
        p.write_text(text, encoding="utf-8")
        assert load_prompt(p, required=MERGE_PROMPT_REQUIRED) == text
        assert load_prompt(p) == text                    # the default asks for $areas only
    assert _prompt_error(tmp_path, "$topics", required=MERGE_PROMPT_REQUIRED) == (
        f"{tmp_path / 'p.md'}: $areas is missing (the model must see the area list)")


def test_language_is_optional_and_braced_form_works(tmp_path):
    p = tmp_path / "p.md"
    p.write_text("Areas: ${areas}", encoding="utf-8")
    assert load_prompt(p) == "Areas: ${areas}"         # returned as written, not yet filled in


def test_unreadable_prompt_file_raises_as_is(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_prompt(tmp_path / "missing.md")
    latin = tmp_path / "latin.md"
    latin.write_bytes("Grüße $areas".encode("latin-1"))
    with pytest.raises(UnicodeDecodeError):
        load_prompt(latin)


def test_chars_per_token_sets_the_split_budget(tmp_path):
    events = _base_events(tmp_path)
    total = len("\n\n".join(label_turn(e) for e in events))
    assert total == 4119

    def parts(**kwargs) -> int:
        client = FakeChatClient([VALID] * 4)
        return Enricher(client, AREAS, **kwargs).enrich(events).parts

    assert parts(max_input_tokens=600) == 3                       # default 3.0: 1800 chars
    assert parts(max_input_tokens=600, chars_per_token=7.0) == 1  # 4200 chars: the whole chat
    assert parts(max_input_tokens=1373, chars_per_token=3.0) == 1  # exactly 4119 chars
    # The budget is rounded down: 1373 * 2.9999 = 4118.86 -> 4118 chars, one short.
    assert parts(max_input_tokens=1373, chars_per_token=2.9999) == 2
    # A fractional ratio splits exactly like the same budget in whole tokens.
    client = FakeChatClient(_part_replies() + [VALID])
    Enricher(client, AREAS, max_input_tokens=1000, chars_per_token=1.8).enrich(events)
    reference = FakeChatClient(_part_replies() + [VALID])
    Enricher(reference, AREAS, max_input_tokens=600).enrich(events)
    assert client.calls == reference.calls


# --- the topic vocabulary ---

VOCAB = Vocabulary((("ai/hindsight", ("ai/memory",)),
                    ("homelab/reverse-proxy", ("homelab/caddy",))))


def test_topics_placeholder_gets_the_vocabulary(tmp_path):
    assert VOCAB.prompt_block == ("- ai/hindsight (also: ai/memory)\n"
                                  "- homelab/reverse-proxy (also: homelab/caddy)")
    client = FakeChatClient([VALID])
    out = Enricher(client, AREAS, vocabulary=VOCAB).enrich(_base_events(tmp_path))
    assert VOCAB.prompt_block in client.calls[0][0][0]["content"]
    assert client.calls[0][0][0]["content"] == _default(DEFAULT_PROMPT, topics=VOCAB.prompt_block)
    # ai/topic-layer is new, ai/hindsight is known.
    assert [(t["raw"], t["known"]) for t in out.result["topics"]] == [
        ("ai/topic-layer", False), ("ai/hindsight", True)]
    assert out.result == validate_result(valid_result(), AREAS, VOCAB)
    # The merge prompt gets it as well.
    system, merge = _split_systems(tmp_path / "split", vocabulary=VOCAB)
    assert VOCAB.prompt_block in system and VOCAB.prompt_block in merge


def test_without_vocabulary_topics_says_none_yet(tmp_path):
    client = FakeChatClient([VALID])
    out = Enricher(client, AREAS).enrich(_base_events(tmp_path))
    system = client.calls[0][0][0]["content"]
    assert "(none yet)" in system and "$topics" not in system
    assert [t["known"] for t in out.result["topics"]] == [False, False]
    # An empty vocabulary is the same as none.
    empty = FakeChatClient([VALID])
    assert Enricher(empty, AREAS, vocabulary=Vocabulary()).enrich(
        _base_events(tmp_path / "again")).result == out.result
    assert empty.calls == client.calls


def test_vocabulary_outside_the_area_list_is_left_out(tmp_path):
    vocab = Vocabulary((("ai/hindsight", ("garden/hindsight",)),
                        ("garden/x", ("ai/topic-layer",))))
    client = FakeChatClient([VALID])
    out = Enricher(client, AREAS, vocabulary=vocab).enrich(_base_events(tmp_path))
    system = client.calls[0][0][0]["content"]
    assert "- ai/hindsight\n" in system
    assert "garden/" not in system and "ai/topic-layer" not in system
    # ai/topic-layer is only an alias of garden/x, which the area list leaves out.
    assert [(t["raw"], t["known"]) for t in out.result["topics"]] == [
        ("ai/topic-layer", False), ("ai/hindsight", True)]


def test_merge_input_has_no_known(tmp_path):
    client = FakeChatClient(_part_replies() + [VALID])
    out = Enricher(client, AREAS, max_input_tokens=600, vocabulary=VOCAB).enrich(
        _base_events(tmp_path))
    merge_user = client.calls[3][0][1]["content"]
    listed = json.loads(merge_user.rsplit("\n", 1)[1])
    assert '"known"' not in merge_user and '"schema_version"' not in merge_user
    assert [p["topics"] for p in listed] == [valid_result()["topics"]] * 3
    assert listed[0]["hard_facts"] == valid_result()["hard_facts"]   # facts keep their context
    # The merged result gets `known` from the vocabulary again.
    assert [t["known"] for t in out.result["topics"]] == [False, True]
