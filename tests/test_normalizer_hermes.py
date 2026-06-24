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
