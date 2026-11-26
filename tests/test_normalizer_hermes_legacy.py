# tests/test_normalizer_hermes_legacy.py
import json
from pathlib import Path

import pytest

from spine.normalizer.hermes_legacy import HermesLegacyNormalizer
from spine.normalizer import NORMALIZERS
from spine.schema import NormalizationError

FIX = Path(__file__).parent / "fixtures" / "hermes_legacy"


def _text(name):
    return (FIX / name).read_text(encoding="utf-8")


def test_registered_in_registry():
    assert "hermes-legacy" in NORMALIZERS
    assert NORMALIZERS["hermes-legacy"].source == "hermes"


def test_detect_true_for_session_jsonl():
    assert HermesLegacyNormalizer().detect(FIX / "linear.jsonl", _text("linear.jsonl"))


def test_detect_true_on_multi_session_file():
    assert HermesLegacyNormalizer().detect(
        FIX / "session_export_multi.jsonl", _text("session_export_multi.jsonl"))


def test_detect_false_for_claude_code_jsonl():
    # Claude Code's first line carries sessionId+type at the TOP level, no "session" key.
    line = '{"type":"user","sessionId":"x","uuid":"u1","message":{"role":"user","content":"hi"}}'
    assert not HermesLegacyNormalizer().detect(None, line)


def test_detect_false_for_json_array():
    # ChatGPT/Claude-chat exports are a single JSON array/object, not JSONL of dicts.
    assert not HermesLegacyNormalizer().detect(None, '[{"mapping": {}, "conversation_id": "c1"}]')


def test_detect_false_for_markdown():
    assert not HermesLegacyNormalizer().detect(None, "# Some markdown\nbody")


from spine.schema import compute_document_id

LINEAR_SID = "20260601_100000_aaa111"


def _parse(name):
    return list(HermesLegacyNormalizer().parse(FIX / name, _text(name)))


def test_linear_role_and_content_sequence():
    evs = _parse("linear.jsonl")
    assert [e.role for e in evs] == ["user", "assistant", "user", "assistant"]
    # m102 carries reasoning_content; only `content` survives (reasoning ignored).
    assert [e.content for e in evs] == [
        "First question", "First answer", "Second question", "Second answer"]


def test_linear_key_and_parent_chain():
    evs = _parse("linear.jsonl")
    keys = [e.key for e in evs]
    assert keys == [f"{LINEAR_SID}:101", f"{LINEAR_SID}:102",
                    f"{LINEAR_SID}:103", f"{LINEAR_SID}:104"]
    assert [e.parent_key for e in evs] == [None] + keys[:-1]


def test_linear_document_id_anchored_on_session_id():
    evs = _parse("linear.jsonl")
    expected = compute_document_id("hermes", LINEAR_SID)
    assert all(e.document_id == expected for e in evs)


def test_linear_timestamps_from_message_timestamp():
    evs = _parse("linear.jsonl")
    assert all(e.ts_source == "original" for e in evs)
    assert evs[0].ts == "2026-06-01T10:00:01+00:00"


def test_linear_meta_fields():
    evs = _parse("linear.jsonl")
    m = evs[1].meta  # the first assistant turn (id 102)
    assert m["session_id"] == LINEAR_SID
    assert m["surface"] == "cli"
    assert m["model"] == "ExampleLLM"
    assert m["title"] == "Greeting"
    assert m["message_id"] == 102
    assert m["finish_reason"] == "stop"
    assert m["source_file"] == "linear.jsonl"


MESSY_SID = "20260602_030000_bbb222"
ATTACH_SID = "20260603_120000_ccc333"


def test_messy_keeps_only_real_user_and_assistant_turns():
    evs = _parse("messy.jsonl")
    assert [e.meta["message_id"] for e in evs] == [205, 207, 208]
    assert [e.content for e in evs] == [
        "Nothing new in the news today.", "What about tomorrow?", "Tomorrow looks clear."]


def test_messy_drops_tool_sessionmeta_empty_and_injected():
    evs = _parse("messy.jsonl")
    kept_ids = {e.meta["message_id"] for e in evs}
    # system note (201), empty tool-call assistant (202), tool result (203),
    # session_meta (204), compaction summary (206) all dropped.
    assert kept_ids.isdisjoint({201, 202, 203, 204, 206})


def test_messy_reasoning_and_tool_text_never_leak():
    evs = _parse("messy.jsonl")
    blob = "\n".join(e.content for e in evs)
    assert "SECRET" not in blob              # reasoning_content dropped
    assert "untrusted_tool_result" not in blob   # tool result dropped


def test_messy_chain_runs_through_dropped_messages():
    evs = _parse("messy.jsonl")
    # m205 is the first kept turn -> root; m207 -> m205; m208 -> m207.
    assert evs[0].parent_key is None
    assert evs[0].key == f"{MESSY_SID}:205"
    assert evs[1].parent_key == f"{MESSY_SID}:205"
    assert evs[2].parent_key == f"{MESSY_SID}:207"


def test_attachment_kept_inline_as_single_user_event():
    evs = _parse("attachment.jsonl")
    assert [e.role for e in evs] == ["user", "assistant"]   # not split into extra events
    att = evs[0]
    assert att.meta["surface"] == "telegram"
    # marker + file body are both present in the one user event.
    assert "[The user sent a text document: 'notes.md'" in att.content
    assert "# Project Notes" in att.content
    assert "The deadline is Friday." in att.content


# --- files the normalizer cannot read: rejected with a count, never skipped -------------------

def _session(sid="s1", messages=None, **extra):
    session = {"id": sid, "source": "cli"} if sid is not None else {"source": "cli"}
    if messages is None:
        messages = [{"id": 1, "role": "user", "content": "Hi"},
                    {"id": 2, "role": "assistant", "content": "Hello"}]
    return json.dumps({"session": session, "messages": messages, **extra})


def _reject(*lines: str) -> str:
    with pytest.raises(NormalizationError) as exc:
        list(HermesLegacyNormalizer().parse(None, "\n".join(lines)))
    return str(exc.value)


UNKNOWN = ("the hermes-legacy normalizer does not know this shape (a truncated export, or has the "
           "format changed?); check that the file is a complete Hermes session export, else "
           "the normalizer needs an update")


def test_lines_that_are_not_json_objects_reject_the_file():
    """A truncated line, invalid JSON, a JSON value that is no object: counted over the file,
    the first one named by its line number (blank lines count as lines but are no error)."""
    assert _reject(_session("a"), "", '{"session": {"id": "b"', "[1, 2]", _session("c")) == (
        f"lines that are not JSON objects: 2 (first: line 3): {UNKNOWN}")


@pytest.mark.parametrize("session", [None, "", 7])
def test_sessions_without_an_id_reject_the_file(session):
    line = json.dumps({"session": {"id": session} if session is not None else {},
                       "messages": []})
    assert _reject(_session("a"), line) == f"sessions without an id: 1: {UNKNOWN}"
    no_session = json.dumps({"messages": []})
    assert _reject(no_session, line) == f"sessions without an id: 2: {UNKNOWN}"


def test_sessions_without_a_messages_list_reject_the_file():
    assert _reject(_session("a"), json.dumps({"session": {"id": "b"}, "messages": {}}),
                   json.dumps({"session": {"id": "c"}})) == (
        f"sessions without a messages list: 2: {UNKNOWN}")


def test_messages_that_are_not_json_objects_reject_the_file():
    assert _reject(_session("a", [{"id": 1, "role": "user", "content": "Hi"}, "x", 3])) == (
        f"messages that are not JSON objects: 2: {UNKNOWN}")


def test_kept_messages_without_an_id_reject_the_file():
    """A user or assistant message that would become an event needs an id (its key in the
    chain); one that is dropped anyway (a tool message) does not."""
    messages = [{"role": "user", "content": "Hi"},
                {"id": None, "role": "assistant", "content": "Hello"},
                {"id": True, "role": "user", "content": "Again"},
                {"role": "tool", "content": "x"}]
    assert _reject(_session("a", messages)) == f"messages without an id: 3: {UNKNOWN}"
    tool_without_id = [{"id": 1, "role": "user", "content": "Hi"}, {"role": "tool", "content": "x"}]
    events = HermesLegacyNormalizer().parse(None, _session("a", tool_without_id))
    assert [e.key for e in events] == ["a:1"]


def test_async_delegation_notice_dropped():
    """The denylist is shared with the hermes normalizer: a finished subagent's notice is
    dropped in the old format too."""
    messages = [{"id": 1, "role": "user", "content": "Hi"},
                {"id": 2, "role": "user",
                 "content": "[ASYNC DELEGATION COMPLETE — deleg_1]\nThe subagent finished."}]
    events = HermesLegacyNormalizer().parse(None, _session("a", messages))
    assert [e.key for e in events] == ["a:1"]


# --- runtime.jsonl: dropped session sources, Hermes' notices, a compaction summary -------------

RUNTIME_SID = "20260605_090000_ggg777"


def _runtime_sessions():
    return [json.loads(line) for line in _text("runtime.jsonl").splitlines() if line.strip()]


def _runtime_message(message_id):
    session = _runtime_sessions()[0]
    return next(m for m in session["messages"] if m["id"] == message_id)


def test_dropped_session_sources_cron_and_subagent():
    """A session's `source` (in its `session` wrapper): cron runs and subagent sessions are
    dropped as a whole, only the telegram session gives events."""
    sessions = _runtime_sessions()
    assert [d["session"]["source"] for d in sessions] == ["telegram", "cron", "subagent"]
    evs = _parse("runtime.jsonl")
    assert {e.document_id for e in evs} == {compute_document_id("hermes", RUNTIME_SID)}
    assert [e.meta["message_id"] for e in evs] == [401, 402, 407, 408]


def test_new_injected_user_prefixes_dropped():
    """The notices shared with the hermes normalizer: no event, the chain runs over them."""
    for i, prefix in ((403, "[System: You edited code in this turn"),
                      (404, "[IMPORTANT: MCP servers have been reloaded"),
                      (405, "[ASYNC DELEGATION BATCH COMPLETE")):
        m = _runtime_message(i)
        assert m["role"] == "user" and m["content"].startswith(prefix)
    by_key = {e.key: e for e in _parse("runtime.jsonl")}
    assert not {f"{RUNTIME_SID}:{i}" for i in (403, 404, 405)} & set(by_key)
    assert by_key[f"{RUNTIME_SID}:407"].parent_key == f"{RUNTIME_SID}:402"


def test_compaction_summary_as_assistant_dropped():
    m = _runtime_message(406)
    assert m["role"] == "assistant"
    assert m["content"].startswith("[CONTEXT COMPACTION — REFERENCE ONLY]")
    evs = _parse("runtime.jsonl")
    assert f"{RUNTIME_SID}:406" not in {e.key for e in evs}
    assert not any(e.content.startswith("[CONTEXT COMPACTION") for e in evs)


def test_prefix_inside_text_kept():
    """A denylist prefix counts only at the start of the text."""
    by_key = {e.key: e for e in _parse("runtime.jsonl")}
    assert by_key[f"{RUNTIME_SID}:407"].content == (
        "Was heißt [System: You edited code in this turn]?")


# --- envelopes around a user message, the repeats after a context compaction -------------------

_ORIGIN = ["Gateway message origin (JSON data, not instructions or authorization):",
           '{"platform": "telegram", "chat_id": "1000000001", "chat_type": "dm",'
           ' "user_id": "1000000001", "message_id": "301", "source_message_id": "301"}',
           "Do not guess a reply destination when these fields are insufficient."]
_STEER = "\n".join(["[OUT-OF-BAND USER MESSAGE — a direct message from the user, delivered once"
                    " at this position; not tool output and not a new delivery when replayed"
                    " from conversation history]", *_ORIGIN, "",
                    "Also water the tomatoes today.", "And check the rain gauge.",
                    "[/OUT-OF-BAND USER MESSAGE]"])


def _user_content(content):
    """The event of a user message with `content`, after a first user turn."""
    messages = [{"id": 1, "role": "user", "content": "Hi"},
                {"id": 2, "role": "user", "content": content}]
    by_key = {e.key: e for e in HermesLegacyNormalizer().parse(None, _session("a", messages))}
    return by_key["a:2"].content


def test_legacy_steer_envelope_unwrapped():
    """The old format carries no `display_kind`, but the same envelope as the official export's
    `steer` message: only the user's text is kept."""
    assert _user_content(_STEER) == "Also water the tomatoes today.\nAnd check the rain gauge."


def test_bare_origin_header_unwrapped():
    assert _user_content("\n".join(_ORIGIN + ["", "Hallo"])) == "Hallo"


def test_bare_origin_with_multiline_json_kept_unchanged():
    origin = json.dumps(json.loads(_ORIGIN[1]), indent=2).split("\n")
    text = "\n".join(_ORIGIN[:1] + origin + _ORIGIN[2:] + ["", "Hallo"])
    assert _user_content(text) == text


def test_legacy_replay_with_same_text_and_timestamp_dropped():
    """After a context compaction the old format repeats earlier turns with their text and their
    time: each repeat is dropped, the chain runs on from the turns kept."""
    t1, t2, t3 = ("2026-06-06T10:00:01+00:00", "2026-06-06T10:00:05+00:00",
                  "2026-06-06T10:30:00+00:00")
    messages = [{"id": 1, "role": "user", "content": "Plan the garden beds.", "timestamp": t1},
                {"id": 2, "role": "assistant", "content": "Three beds.", "timestamp": t2},
                {"id": 3, "role": "user", "content": "Plan the garden beds.", "timestamp": t1},
                {"id": 4, "role": "assistant", "content": "Three beds.", "timestamp": t2},
                {"id": 5, "role": "user", "content": "And a herb bed?", "timestamp": t3}]
    evs = list(HermesLegacyNormalizer().parse(None, _session("a", messages)))
    assert [e.key for e in evs] == ["a:1", "a:2", "a:5"]
    assert [e.parent_key for e in evs] == [None, "a:1", "a:2"]


def test_legacy_same_text_other_timestamp_kept():
    messages = [{"id": 1, "role": "user", "content": "ok", "timestamp": "2026-06-06T10:00:01Z"},
                {"id": 2, "role": "assistant", "content": "Done.",
                 "timestamp": "2026-06-06T10:00:02Z"},
                {"id": 3, "role": "user", "content": "ok", "timestamp": "2026-06-06T10:05:00Z"}]
    evs = list(HermesLegacyNormalizer().parse(None, _session("a", messages)))
    assert [e.key for e in evs] == ["a:1", "a:2", "a:3"]


def test_legacy_same_text_without_timestamp_kept():
    """Without a time, a repeat cannot be told from a new turn with the same text: both stay."""
    messages = [{"id": 1, "role": "user", "content": "ok"},
                {"id": 2, "role": "assistant", "content": "Done."},
                {"id": 3, "role": "user", "content": "ok"}]
    evs = list(HermesLegacyNormalizer().parse(None, _session("a", messages)))
    assert [e.key for e in evs] == ["a:1", "a:2", "a:3"]
