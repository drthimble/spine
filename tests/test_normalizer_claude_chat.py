# tests/test_normalizer_claude_chat.py
import json
from pathlib import Path

import pytest

from spine.normalizer.claude_chat import ClaudeChatNormalizer
from spine.normalizer import NORMALIZERS
from spine.schema import compute_document_id

FIX = Path(__file__).parent / "fixtures" / "claude_chat"
# the parent Claude's export gives a chat's first message
ROOT_SENTINEL = "00000000-0000-4000-8000-000000000000"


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


ATT = "dddddddd-dddd-dddd-dddd-dddddddddddd"


def test_attachment_emitted_as_user_event_with_meta():
    evs = _parse("attachments.json")
    att = next(e for e in evs if e.meta.get("attachment"))
    assert att.role == "user"
    assert att.content == "ATTACHMENT BODY"
    assert att.meta["file_name"] == "notes.txt"
    assert att.meta["file_type"] == "txt"
    assert att.key == f"{ATT}:m1:att:0"


def test_attachment_is_inline_in_the_trunk():
    # prompt text -> attachment -> the assistant reply follows the ATTACHMENT (child_anchor=last)
    evs = _parse("attachments.json")
    assert [(e.role, e.content) for e in evs] == [
        ("user", "Please review"),
        ("user", "ATTACHMENT BODY"),
        ("assistant", "Reviewed it"),
        ("assistant", "Anything else?"),
    ]
    keys = {e.content: e.key for e in evs}
    pk = {e.content: e.parent_key for e in evs}
    assert pk["Please review"] is None
    assert pk["ATTACHMENT BODY"] == keys["Please review"]          # chained after prompt
    assert pk["Reviewed it"] == keys["ATTACHMENT BODY"]            # reply follows the attachment


def test_image_file_upload_is_excluded():
    evs = _parse("attachments.json")
    assert all("pic.png" not in (e.content or "") for e in evs)
    assert all(e.meta.get("file_name") != "pic.png" for e in evs)


def test_empty_text_files_only_turn_is_dropped_and_relinked():
    evs = _parse("attachments.json")
    # m3 has empty text + only an image file -> dropped; m4 relinks past it to m2
    assert all(e.meta["message_uuid"] != "m3" for e in evs)
    m4 = next(e for e in evs if e.content == "Anything else?")
    m2_key = next(e.key for e in evs if e.content == "Reviewed it")
    assert m4.parent_key == m2_key


def test_deep_conversation_does_not_overflow():
    N = 2000  # exceeds Python's default recursion limit (~1000)
    msgs = []
    prev = ROOT_SENTINEL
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


A = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
B = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
C = "cccccccc-cccc-cccc-cccc-cccccccccccc"


def test_regenerate_fork_two_children_share_parent_oldest_first():
    evs = [e for e in _parse("forks.json") if e.meta["conversation_uuid"] == A]
    assert [e.content for e in evs] == ["Question A", "Original answer", "Regenerated answer"]
    assert evs[1].parent_key == f"{A}:m1"
    assert evs[2].parent_key == f"{A}:m1"          # both assistant turns fork off m1


def test_edit_fork_three_children_share_parent():
    evs = [e for e in _parse("forks.json") if e.meta["conversation_uuid"] == B]
    edits = [e for e in evs if e.parent_key == f"{B}:m2"]
    assert [e.content for e in edits] == ["Edit 1", "Edit 2", "Edit 3"]


def test_multiroot_two_roots_same_conversation():
    evs = _parse("multiroot.json")
    roots = [e for e in evs if e.parent_key is None]
    assert {r.content for r in roots} == {"First version of question",
                                          "Edited version of question"}
    assert all(e.meta["conversation_uuid"] == C for e in evs)


def test_conversation_without_uuid_is_rejected():
    text = json.dumps([{"name": "no uuid", "chat_messages": [
        {"uuid": "m1", "parent_message_uuid": "00000000-0000-4000-8000-000000000000",
         "sender": "human", "text": "hi", "attachments": [], "files": []}]}])
    with pytest.raises(Exception):
        list(ClaudeChatNormalizer().parse(None, text))


def test_document_id_stable_across_rename(tmp_path):
    base = _parse("linear.json")
    data = json.loads(_text("linear.json"))
    data[0]["name"] = "A completely different title"
    p = tmp_path / "renamed.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    renamed = list(ClaudeChatNormalizer().parse(p, p.read_text(encoding="utf-8")))
    assert base[0].document_id == renamed[0].document_id     # anchor ignores name
    assert base[0].meta["title"] != renamed[0].meta["title"]


# --- defensive cases (spec §8) ---------------------------------------------

def _one_msg_conv(uuid, msg):
    return json.dumps([{"uuid": uuid, "name": "x", "chat_messages": [msg]}])


def test_missing_created_at_falls_back_to_ingest():
    text = _one_msg_conv("no-ts", {
        "uuid": "m1", "parent_message_uuid": ROOT_SENTINEL, "sender": "human",
        "index": 0, "text": "no timestamp here", "attachments": [], "files": []})
    evs = list(ClaudeChatNormalizer().parse(None, text))
    assert len(evs) == 1
    assert evs[0].ts is None                 # normalizer leaves ts unset; finalize fills ingested_at
    assert evs[0].ts_source == "ingest"


def test_nul_byte_attachment_is_dropped():
    text = _one_msg_conv("nul", {
        "uuid": "m1", "parent_message_uuid": ROOT_SENTINEL, "sender": "human",
        "index": 0, "text": "prompt", "files": [],
        "attachments": [{"id": "a", "file_name": "blob.bin", "file_type": "",
                         "extracted_content": "binary\x00data"}]})
    evs = list(ClaudeChatNormalizer().parse(None, text))
    assert [e.content for e in evs] == ["prompt"]            # NUL-bearing attachment dropped
    assert all(not e.meta.get("attachment") for e in evs)


def test_attachment_kept_regardless_of_file_type():
    # gate is "has extracted_content", NOT extension/MIME (file_type is unreliable, spec §3)
    text = _one_msg_conv("ft", {
        "uuid": "m1", "parent_message_uuid": ROOT_SENTINEL, "sender": "human",
        "index": 0, "text": "prompt", "files": [],
        "attachments": [
            {"id": "a1", "file_name": "", "file_type": "application/x-sh",
             "extracted_content": "#!/bin/sh\necho hi"},
            {"id": "a2", "file_name": "notes", "file_type": "",
             "extracted_content": "plain notes"}]})
    evs = list(ClaudeChatNormalizer().parse(None, text))
    atts = [e for e in evs if e.meta.get("attachment")]
    assert [e.content for e in atts] == ["#!/bin/sh\necho hi", "plain notes"]
    assert [e.meta["file_type"] for e in atts] == ["application/x-sh", ""]
