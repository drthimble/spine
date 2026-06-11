# tests/test_normalizer_claude_chat.py
import json
from pathlib import Path

from spine.normalizer.claude_chat import ClaudeChatNormalizer
from spine.normalizer import NORMALIZERS

FIX = Path(__file__).parent / "fixtures" / "claude_chat"


def _text(name):
    return (FIX / name).read_text(encoding="utf-8")


def test_registered_in_registry():
    assert "claude-chat" in NORMALIZERS
    assert NORMALIZERS["claude-chat"].source == "claude-chat"


def test_detect_true_for_claude_export_array():
    assert ClaudeChatNormalizer().detect(FIX / "linear.json", _text("linear.json"))


def test_detect_true_for_single_conversation_dict():
    one = json.loads(_text("linear.json"))[0]
    assert ClaudeChatNormalizer().detect(None, json.dumps(one))


def test_detect_false_for_chatgpt_export():
    # ChatGPT items have `mapping`, no `chat_messages`
    chatgpt = json.dumps([{"conversation_id": "x", "id": "x", "mapping": {}}])
    assert not ClaudeChatNormalizer().detect(None, chatgpt)


def test_detect_false_for_perplexity_markdown():
    assert not ClaudeChatNormalizer().detect(None, "# Heading\nbody text")


def test_detect_false_for_unrelated_json():
    assert not ClaudeChatNormalizer().detect(None, json.dumps({"foo": "bar"}))
