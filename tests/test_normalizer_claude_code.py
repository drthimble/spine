# tests/test_normalizer_claude_code.py
from pathlib import Path

from spine.normalizer.claude_code import ClaudeCodeNormalizer
from spine.normalizer import NORMALIZERS
from spine.schema import compute_document_id

FIX = Path(__file__).parent / "fixtures" / "claude_code"

LINEAR_SID = "55555555-5555-5555-5555-555555555555"


def _text(name):
    return (FIX / name).read_text(encoding="utf-8")


def test_registered_in_registry():
    assert "claude-code" in NORMALIZERS
    assert NORMALIZERS["claude-code"].source == "claude-code"


def test_detect_true_for_session_jsonl():
    assert ClaudeCodeNormalizer().detect(FIX / "linear.jsonl", _text("linear.jsonl"))


def test_detect_false_for_subagent_path():
    p = FIX / "subagents" / "agent-deadbeef.jsonl"
    assert not ClaudeCodeNormalizer().detect(p, p.read_text(encoding="utf-8"))


def test_detect_false_for_markdown():
    assert not ClaudeCodeNormalizer().detect(None, "# Some markdown\nbody")


def test_detect_false_for_unrelated_json():
    assert not ClaudeCodeNormalizer().detect(None, '{"foo": "bar"}')


def _parse(name):
    return list(ClaudeCodeNormalizer().parse(FIX / name, _text(name)))


def test_linear_role_and_content_sequence():
    evs = _parse("linear.jsonl")
    assert [e.role for e in evs] == ["user", "assistant", "user", "assistant"]
    # the thinking block on a1 is dropped; only the text survives
    assert [e.content for e in evs] == [
        "First question", "First answer", "Second question", "Second answer"]


def test_linear_key_and_parent_chain():
    evs = _parse("linear.jsonl")
    keys = [e.key for e in evs]
    assert keys == [f"{LINEAR_SID}:u1", f"{LINEAR_SID}:a1",
                    f"{LINEAR_SID}:u2", f"{LINEAR_SID}:a2"]
    assert [e.parent_key for e in evs] == [None] + keys[:-1]


def test_linear_document_id_anchored_on_session_id():
    evs = _parse("linear.jsonl")
    expected = compute_document_id("claude-code", LINEAR_SID)
    assert all(e.document_id == expected for e in evs)


def test_linear_timestamps_from_record_timestamp():
    evs = _parse("linear.jsonl")
    assert all(e.ts_source == "original" for e in evs)
    assert evs[0].ts == "2026-06-05T10:00:00.000Z"


def test_linear_meta_fields():
    evs = _parse("linear.jsonl")
    m = evs[1].meta  # a1
    assert m["sessionId"] == LINEAR_SID
    assert m["uuid"] == "a1"
    assert m["parentUuid"] == "u1"
    assert m["version"] == "2.1.161"
    assert m["cwd"] == "/Users/me/proj"
    assert m["gitBranch"] == "main"
    assert m["source_file"] == "linear.jsonl"
    assert m["record_type"] == "assistant"


def test_cyclic_parentuuid_does_not_hang():
    import json as _json
    sid = "99999999-9999-9999-9999-999999999999"
    recs = [
        {"type": "user", "sessionId": sid, "uuid": "x", "parentUuid": "y",
         "timestamp": "2026-06-05T10:00:00.000Z",
         "message": {"role": "user", "content": "X"}},
        {"type": "user", "sessionId": sid, "uuid": "y", "parentUuid": "x",
         "timestamp": "2026-06-05T10:00:01.000Z",
         "message": {"role": "user", "content": "Y"}},
    ]
    text = "\n".join(_json.dumps(r) for r in recs)
    evs = list(ClaudeCodeNormalizer().parse(None, text))
    assert len(evs) == 2
    # the cycle is broken -> at least one node is treated as a root
    assert any(e.parent_key is None for e in evs)
