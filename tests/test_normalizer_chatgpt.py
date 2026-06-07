# tests/test_normalizer_chatgpt.py
import json
from pathlib import Path

from spine.normalizer.chatgpt import ChatGPTNormalizer
from spine.normalizer import NORMALIZERS

FIX = Path(__file__).parent / "fixtures" / "chatgpt"


def _text(name):
    return (FIX / name).read_text(encoding="utf-8")


def test_registered_in_registry():
    assert "chatgpt" in NORMALIZERS
    assert NORMALIZERS["chatgpt"].source == "chatgpt"


def test_detect_true_for_chatgpt_export():
    assert ChatGPTNormalizer().detect(FIX / "linear.json", _text("linear.json"))


def test_detect_false_for_perplexity_markdown():
    assert not ChatGPTNormalizer().detect(None, "# Some markdown\nbody text")


def test_detect_false_for_unrelated_json():
    assert not ChatGPTNormalizer().detect(None, json.dumps({"foo": "bar"}))
    assert not ChatGPTNormalizer().detect(None, json.dumps([{"no": "mapping"}]))
