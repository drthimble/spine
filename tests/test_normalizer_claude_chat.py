# tests/test_normalizer_claude_chat.py
import json
from pathlib import Path

from spine.normalizer.claude_chat import ClaudeChatNormalizer
from spine.normalizer.claude_chat import _ROOT_SENTINEL  # add to imports
from spine.normalizer import NORMALIZERS
from spine.schema import compute_document_id  # add to imports at top of the test file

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


U = "11111111-1111-1111-1111-111111111111"


def _parse(name):
    return list(ClaudeChatNormalizer().parse(FIX / name, _text(name)))


def test_linear_role_and_content_sequence():
    evs = _parse("linear.json")
    assert [e.role for e in evs] == ["user", "assistant", "user", "assistant"]
    assert [e.content for e in evs] == [
        "First question", "First answer", "Second question", "Second answer"]


def test_linear_key_and_parent_chain():
    evs = _parse("linear.json")
    keys = [e.key for e in evs]
    assert keys == [f"{U}:m1", f"{U}:m2", f"{U}:m3", f"{U}:m4"]
    assert evs[0].parent_key is None                      # root: parent is the sentinel
    assert [e.parent_key for e in evs] == [None] + keys[:-1]


def test_linear_document_id_anchored_on_conversation_uuid():
    evs = _parse("linear.json")
    expected = compute_document_id("claude-chat", U)
    assert all(e.document_id == expected for e in evs)


def test_linear_timestamps_from_created_at():
    evs = _parse("linear.json")
    assert all(e.ts_source == "original" for e in evs)
    assert evs[0].ts == "2026-01-01T10:00:01.000Z"


def test_linear_meta_fields():
    evs = _parse("linear.json")
    m = evs[0].meta
    assert m["title"] == "Linear chat"
    assert m["conversation_uuid"] == U
    assert m["message_uuid"] == "m1"
    assert m["sender"] == "human"
    assert m["source_file"] == "linear.json"


def test_deep_conversation_does_not_overflow():
    N = 2000  # exceeds Python's default recursion limit (~1000)
    msgs = []
    prev = _ROOT_SENTINEL
    for i in range(N):
        mid = f"n{i}"
        msgs.append({"uuid": mid, "parent_message_uuid": prev,
                     "sender": "human" if i % 2 == 0 else "assistant",
                     "index": i, "created_at": f"2026-01-01T10:00:{i:02d}.000Z" if i < 60 else "2026-01-01T11:00:00.000Z",
                     "text": f"msg {i}", "attachments": [], "files": []})
        prev = mid
    text = json.dumps([{"uuid": "deep", "name": "Deep", "chat_messages": msgs}])
    evs = list(ClaudeChatNormalizer().parse(None, text))
    assert len(evs) == N
    assert evs[0].parent_key is None
    assert all(e.parent_key == evs[i].key for i, e in enumerate(evs[1:]))
