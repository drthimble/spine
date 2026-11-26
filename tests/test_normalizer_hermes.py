# tests/test_normalizer_hermes.py
import json
import re
from pathlib import Path

import pytest

from spine.normalizer import NORMALIZERS
from spine.normalizer.base import epoch_iso
from spine.normalizer.hermes import INJECTED_USER_PREFIXES, HermesNormalizer
from spine.normalizer.hermes_legacy import HermesLegacyNormalizer
from spine.schema import NormalizationError, compute_document_id

FIX = Path(__file__).parent / "fixtures" / "hermes"
LEGACY = Path(__file__).parent / "fixtures" / "hermes_legacy"
FIXTURES = ["linear.jsonl", "compaction.jsonl", "runtime.jsonl", "session_export_multi.jsonl"]


def _text(name, folder=FIX):
    return (folder / name).read_text(encoding="utf-8")


def _sessions(name):
    return [json.loads(line) for line in _text(name).splitlines() if line.strip()]


def _parse(name):
    return list(HermesNormalizer().parse(FIX / name, _text(name)))


def _message(session, message_id):
    return next(m for m in session["messages"] if m["id"] == message_id)


def test_registered_in_registry():
    n = NORMALIZERS["hermes"]
    assert isinstance(n, HermesNormalizer)
    assert (n.source, n.files_glob, n.consume) == ("hermes", "session_export*.jsonl", True)
    assert NORMALIZERS["hermes-legacy"].source == "hermes"


@pytest.mark.parametrize("name", FIXTURES)
def test_detect(name):
    assert HermesNormalizer().detect(FIX / name, _text(name))


@pytest.mark.parametrize("text", [
    _text("session_export_multi.jsonl", LEGACY),     # the old format: a `session` wrapper
    '{"type":"user","sessionId":"x","uuid":"u1","message":{"role":"user","content":"hi"}}',
    '[{"mapping": {}}]',
    "# Some markdown\nbody",
])
def test_detect_false(text):
    assert not HermesNormalizer().detect(None, text)


def test_legacy_detect_rejects_new_format():
    assert not HermesLegacyNormalizer().detect(FIX / "linear.jsonl", _text("linear.jsonl"))


def test_linear_keeps_visible_turns():
    session, = _sessions("linear.jsonl")
    evs = _parse("linear.jsonl")
    assert [e.role for e in evs] == ["user", "assistant", "assistant"]
    assert [e.content for e in evs] == [
        _message(session, i)["content"].strip() for i in (11, 12, 15)]
    reasoning = {m["reasoning"] for m in session["messages"] if m["reasoning"]}
    assert reasoning and not reasoning & {e.content for e in evs}


def test_epoch_timestamp_becomes_iso():
    assert epoch_iso(1794217096.0) == "2026-11-09T09:38:16+00:00"
    assert epoch_iso(True) is None
    assert epoch_iso("x") is None
    session, = _sessions("linear.jsonl")
    first = _parse("linear.jsonl")[0]
    assert first.ts == epoch_iso(_message(session, 11)["timestamp"])
    assert first.ts_source == "original"


def test_meta_keys():
    session, = _sessions("linear.jsonl")
    for ev in _parse("linear.jsonl"):
        assert set(ev.meta) == {"session_id", "surface", "model", "title", "message_id",
                                "finish_reason", "source_file"}
        assert ev.meta["surface"] == session["source"]
        assert ev.meta["source_file"] == "linear.jsonl"


def test_keys_and_chain():
    session, = _sessions("linear.jsonl")
    sid = session["id"]
    evs = _parse("linear.jsonl")
    assert [e.key for e in evs] == [f"{sid}:{i}" for i in (11, 12, 15)]
    assert all(e.document_id == compute_document_id("hermes", sid) for e in evs)
    assert [e.parent_key for e in evs] == [None] + [e.key for e in evs[:-1]]


def test_compaction_keeps_each_uid_once():
    """A replay after the compaction (same message_uid, higher id, later time) is dropped: the
    original stays, with its id and its time; the in-flight originals (active=0, compacted=0)
    too."""
    session = _sessions("compaction.jsonl")[0]
    sid = session["id"]
    evs = [e for e in _parse("compaction.jsonl")
           if e.document_id == compute_document_id("hermes", sid)]
    kept_ids = [1, 2, 3, 4, 11, 12]
    assert [e.key for e in evs] == [f"{sid}:{i}" for i in kept_ids]
    assert [e.content for e in evs] == [
        "Are we connected?", "Yes, connected.", "Please plan the garden beds.",
        "Plan: three beds along the fence.", "Add a herb bed too.",
        "Done: a fourth bed for herbs."]
    assert [e.ts for e in evs] == [epoch_iso(_message(session, i)["timestamp"])
                                   for i in kept_ids]
    assert len({e.content for e in evs}) == len(evs)
    assert not any("[PRIOR CONTEXT" in e.content or "CONTEXT COMPACTION" in e.content
                   for e in _parse("compaction.jsonl"))


def test_messages_go_in_id_order():
    """The order is the messages' `id`, not their place in the line: with the messages
    reversed, the originals still come before their replays."""
    lines = []
    for session in _sessions("compaction.jsonl"):
        session["messages"].reverse()
        lines.append(json.dumps(session))
    evs = list(HermesNormalizer().parse(FIX / "compaction.jsonl", "\n".join(lines)))
    assert [(e.key, e.content, e.ts) for e in evs] == [
        (e.key, e.content, e.ts) for e in _parse("compaction.jsonl")]


def test_prior_context_without_original_is_unwrapped():
    session = _sessions("compaction.jsonl")[1]
    evs = [e for e in _parse("compaction.jsonl")
           if e.document_id == compute_document_id("hermes", session["id"])]
    assert [e.content for e in evs] == [
        "The beds are planned: three along the fence, one for herbs.",
        "Thanks, what comes next?"]


def test_steer_is_unwrapped():
    session = _sessions("runtime.jsonl")[1]
    by_key = {e.key: e for e in _parse("runtime.jsonl")}
    assert by_key[f"{session['id']}:3"].content == (
        "Also water the tomatoes today.\nAnd check the rain gauge.")
    # another shape: kept as it is rather than lost
    assert by_key[f"{session['id']}:4"].content == _message(session, 4)["content"].strip()


def _steer_content(session_text):
    """Message 3 of runtime.jsonl's telegram session with `session_text` as its content."""
    session = _sessions("runtime.jsonl")[1]
    _message(session, 3)["content"] = session_text
    by_key = {e.key: e for e in HermesNormalizer().parse(None, json.dumps(session))}
    return by_key[f"{session['id']}:3"].content


_STEER_FIXTURE = _message(_sessions("runtime.jsonl")[1], 3)["content"]


def test_steer_with_multiline_origin_kept_unchanged():
    lines = _STEER_FIXTURE.split("\n")
    origin = json.dumps(json.loads(lines[2]), indent=2).split("\n")
    text = "\n".join(lines[:2] + origin + lines[3:])
    assert _steer_content(text) == text


def test_steer_without_hint_line_kept_unchanged():
    lines = _STEER_FIXTURE.split("\n")
    text = "\n".join(lines[:3] + ["Also water the tomatoes today.", "And check the rain gauge.",
                                  lines[-1]])
    assert _steer_content(text) == text


def test_steer_measured_shape_unwraps():
    assert _steer_content(_STEER_FIXTURE) == (
        "Also water the tomatoes today.\nAnd check the rain gauge.")


def test_bare_origin_header_unwrapped():
    """The gateway's origin header without the steer envelope: only the user's text."""
    origin = _STEER_FIXTURE.split("\n")[1:4]
    assert _steer_content("\n".join(origin + ["", "Hallo"])) == "Hallo"


def test_bare_origin_with_multiline_json_kept_unchanged():
    origin = _STEER_FIXTURE.split("\n")[1:4]
    json_lines = json.dumps(json.loads(origin[1]), indent=2).split("\n")
    text = "\n".join(origin[:1] + json_lines + origin[2:] + ["", "Hallo"])
    assert _steer_content(text) == text


def test_runtime_messages_dropped():
    session = _sessions("runtime.jsonl")[1]
    sid = session["id"]
    evs = [e for e in _parse("runtime.jsonl")
           if e.document_id == compute_document_id("hermes", sid)]
    # 6 hidden, 7 failed_turn, 8 interrupted assistant, 9/10 internal_notification,
    # 13-15 runtime notices, 16 a compaction summary as assistant
    assert [e.key for e in evs] == [f"{sid}:{i}" for i in (1, 2, 3, 4, 5, 11, 12, 17, 18)]
    attachment = next(e for e in evs if e.key == f"{sid}:11")
    assert attachment.content == _message(session, 11)["content"].strip()
    assert attachment.content.startswith("[The user sent a text document: 'x.py'.")


def test_dropped_session_sources_cron_and_subagent():
    """A session's `source` (flat in the official export): cron runs and subagent sessions are
    dropped as a whole, only the telegram session gives events."""
    cron, telegram, subagent = _sessions("runtime.jsonl")
    assert (cron["source"], telegram["source"], subagent["source"]) == (
        "cron", "telegram", "subagent")
    evs = _parse("runtime.jsonl")
    assert {e.document_id for e in evs} == {compute_document_id("hermes", telegram["id"])}
    assert len(evs) == 9


def test_new_injected_user_prefixes_dropped():
    """Hermes' notices `[System: You edited code in this turn`, `[IMPORTANT: MCP servers have
    been reloaded`, `[ASYNC DELEGATION BATCH COMPLETE` under the user role, without a
    `display_kind`: no event, the chain runs over them."""
    session = _sessions("runtime.jsonl")[1]
    sid = session["id"]
    for i, prefix in ((13, "[System: You edited code in this turn"),
                      (14, "[IMPORTANT: MCP servers have been reloaded"),
                      (15, "[ASYNC DELEGATION BATCH COMPLETE")):
        m = _message(session, i)
        assert (m["role"], m["display_kind"]) == ("user", None)
        assert m["content"].startswith(prefix)
    by_key = {e.key: e for e in _parse("runtime.jsonl")}
    assert not {f"{sid}:{i}" for i in (13, 14, 15)} & set(by_key)
    assert by_key[f"{sid}:17"].parent_key == f"{sid}:12"


def test_compaction_summary_as_assistant_dropped():
    session = _sessions("runtime.jsonl")[1]
    sid = session["id"]
    m = _message(session, 16)
    assert m["role"] == "assistant"
    assert m["content"].startswith("[CONTEXT COMPACTION — REFERENCE ONLY]")
    evs = _parse("runtime.jsonl")
    assert f"{sid}:16" not in {e.key for e in evs}
    assert not any(e.content.startswith("[CONTEXT COMPACTION") for e in evs)


def test_prefix_inside_text_kept():
    """A denylist prefix counts only at the start of the text."""
    session = _sessions("runtime.jsonl")[1]
    by_key = {e.key: e for e in _parse("runtime.jsonl")}
    assert by_key[f"{session['id']}:17"].content == (
        "Was heißt [System: You edited code in this turn]?")


def test_dropped_messages_need_no_uid():
    session, = _sessions("linear.jsonl")
    for m in session["messages"]:
        if m["role"] == "tool" or m["content"] is None:
            del m["message_uid"]
    evs = list(HermesNormalizer().parse(None, json.dumps(session)))
    assert [e.content for e in evs] == [e.content for e in _parse("linear.jsonl")]


def test_dropped_first_occurrence_claims_its_uid():
    """The uid counts from its first occurrence on, even when that one is dropped: a later
    message with the same uid is a replay of it."""
    session, = _sessions("linear.jsonl")
    tool = next(m for m in session["messages"] if m["role"] == "tool")
    session["messages"].append(dict(tool, id=99, role="assistant", content="replayed"))
    evs = list(HermesNormalizer().parse(None, json.dumps(session)))
    assert "replayed" not in {e.content for e in evs}


def test_same_documents_and_keys_as_legacy():
    def rows(events):
        return [(e.document_id, e.key, e.role, e.content) for e in events]
    legacy = HermesLegacyNormalizer().parse(None, _text("session_export_multi.jsonl", LEGACY))
    new = _parse("session_export_multi.jsonl")
    assert rows(new) == rows(legacy)
    assert len(new) == 4


UNKNOWN = ("the hermes normalizer does not know this shape (a truncated export, or has the "
           "format changed?); check that the file is a complete Hermes session export, else "
           "the normalizer needs an update")


def _line(sid="s", messages=None, **fields):
    return json.dumps({"id": sid, "source": "cli",
                       "messages": [] if messages is None else messages, **fields})


def _m(**fields):
    return {"id": 1, "role": "user", "content": "Hi", "message_uid": "u1", **fields}


@pytest.mark.parametrize("lines,message", [
    ([_line("a"), '{"id": "b", "messages": ['],
     "lines that are not JSON objects: 1 (first: line 2)"),
    ([_line("a"), json.dumps({"id": 7, "messages": []})], "sessions without an id: 1"),
    ([_line("a"), json.dumps({"id": "b", "messages": {}})],
     "sessions without a messages list: 1"),
    ([_line("a", [_m(), "x"])], "messages that are not JSON objects: 1"),
    ([_line("a", [_m(id=True)])], "messages without an id: 1"),
    ([_line("a", [_m(id="1")])], "messages without an id: 1"),   # an int: the order
    ([_line("a", [_m(message_uid=None)])], "messages without a message_uid: 1"),
])
def test_rejects(lines, message):
    with pytest.raises(NormalizationError, match=re.escape(f"{message}: {UNKNOWN}")):
        list(HermesNormalizer().parse(None, "\n".join(lines)))


def test_rejects_before_any_event():
    """A cron session is checked too, and a broken message anywhere rejects the whole file
    before the first event."""
    good = _line("a", [_m()])
    cron = _line("b", [_m(message_uid="")], source="cron")
    events = HermesNormalizer().parse(None, "\n".join([good, cron]))
    with pytest.raises(NormalizationError, match="messages without a message_uid: 1"):
        next(events)


@pytest.mark.parametrize("kind,role", [
    ("internal_notification", "user"), ("hidden", "assistant"), ("failed_turn", "assistant")])
def test_runtime_display_kinds_dropped_by_kind_alone(kind, role):
    """A runtime message is dropped by its `display_kind` alone: a text no denylist prefix
    matches, no `interrupted`."""
    runtime = _m(id=2, role=role, content="A background job finished.", message_uid="u2",
                 display_kind=kind)
    evs = HermesNormalizer().parse(None, _line("a", [_m(), runtime]))
    assert [e.key for e in evs] == ["a:1"]


def test_async_delegation_notice_dropped():
    """A finished subagent's notice under the user role is Hermes' own text, also without a
    `display_kind`."""
    notice = _m(id=2, content="[ASYNC DELEGATION COMPLETE — deleg_1]\nThe subagent finished.",
                message_uid="u2")
    evs = HermesNormalizer().parse(None, _line("a", [_m(), notice]))
    assert [e.key for e in evs] == ["a:1"]


# Spelled out, not taken from the module, so that removing an entry fails a test.
DENYLISTED_USER_NOTICES = (
    "[IMPORTANT: You are running as a scheduled cron job",
    "[IMPORTANT: Background process",
    "[System note:",
    "[Note: model was just switched",
    "[Your active task list was preserved",
    "[ASYNC DELEGATION COMPLETE",
    "[ASYNC DELEGATION BATCH COMPLETE",
    "[System: You edited code in this turn",
    "[IMPORTANT: MCP servers have been reloaded",
)


def test_every_denylisted_user_notice_is_tested():
    assert set(INJECTED_USER_PREFIXES) == set(DENYLISTED_USER_NOTICES)


@pytest.mark.parametrize("prefix", DENYLISTED_USER_NOTICES)
def test_each_injected_user_prefix_dropped_by_both_readers(prefix):
    """Every denylisted notice drops a user message in both Hermes readers; the same text from
    the assistant stays."""
    injected = prefix + " invented notice]"
    texts = [("user", "Hi"), ("user", injected), ("assistant", "Hello"),
             ("assistant", injected)]
    official = _line("s", [_m(id=i, role=r, content=c, message_uid=f"u{i}")
                           for i, (r, c) in enumerate(texts, 1)])
    legacy = json.dumps({"session": {"id": "s", "source": "cli"},
                         "messages": [{"id": i, "role": r, "content": c}
                                      for i, (r, c) in enumerate(texts, 1)]})
    for evs in (HermesNormalizer().parse(None, official),
                HermesLegacyNormalizer().parse(None, legacy)):
        assert [(e.role, e.content) for e in evs] == [
            ("user", "Hi"), ("assistant", "Hello"), ("assistant", injected)]
