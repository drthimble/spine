# tests/test_normalizer_hermes.py
from pathlib import Path

from spine.normalizer.hermes import HermesNormalizer
from spine.normalizer import NORMALIZERS

FIX = Path(__file__).parent / "fixtures" / "hermes"


def _text(name):
    return (FIX / name).read_text(encoding="utf-8")


def test_registered_in_registry():
    assert "hermes" in NORMALIZERS
    assert NORMALIZERS["hermes"].source == "hermes"


def test_detect_true_for_session_jsonl():
    assert HermesNormalizer().detect(FIX / "linear.jsonl", _text("linear.jsonl"))


def test_detect_true_on_multi_session_file():
    assert HermesNormalizer().detect(
        FIX / "session_export_multi.jsonl", _text("session_export_multi.jsonl"))


def test_detect_false_for_claude_code_jsonl():
    # Claude Code's first line carries sessionId+type at the TOP level, no "session" key.
    line = '{"type":"user","sessionId":"x","uuid":"u1","message":{"role":"user","content":"hi"}}'
    assert not HermesNormalizer().detect(None, line)


def test_detect_false_for_json_array():
    # ChatGPT/Claude-chat exports are a single JSON array/object, not JSONL of dicts.
    assert not HermesNormalizer().detect(None, '[{"mapping": {}, "conversation_id": "c1"}]')


def test_detect_false_for_markdown():
    assert not HermesNormalizer().detect(None, "# Some markdown\nbody")


from spine.schema import compute_document_id

LINEAR_SID = "20260601_100000_aaa111"


def _parse(name):
    return list(HermesNormalizer().parse(FIX / name, _text(name)))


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
