# tests/test_normalizer_claude_chat.py
import json
from pathlib import Path

import pytest

from spine.ingest import iter_files
from spine.normalizer.claude_chat import ClaudeChatNormalizer
from spine.normalizer import NORMALIZERS
from spine.schema import NormalizationError, compute_document_id
from tests.helpers import export_zip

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


# `detect` only asks for JSON: whether its shape fits is `parse`'s rejection (with a reason), so a
# drifted file is never skipped quietly in a folder scan


def test_detect_true_for_any_json_so_parse_can_reject_a_foreign_shape():
    chatgpt = json.dumps([{"conversation_id": "x", "id": "x", "mapping": {}}])
    for text in (chatgpt, json.dumps({"foo": "bar"}), "[]", "42"):
        assert ClaudeChatNormalizer().detect(None, text)
        assert ClaudeChatNormalizer().detect(None, text)


def test_detect_false_for_non_json_text():
    for text in ("# Heading\nbody text", ""):
        assert not ClaudeChatNormalizer().detect(None, text)
        assert not ClaudeChatNormalizer().detect(None, text)


def test_chatgpts_conversations_json_is_named_as_such():
    with pytest.raises(NormalizationError, match="ChatGPT export: add it to a ChatGPT source"):
        _parse_data([{"id": "a", "mapping": {}}])


def test_unrelated_json_dict_is_rejected():
    with pytest.raises(NormalizationError, match="no uuid"):
        list(ClaudeChatNormalizer().parse(None, json.dumps({"foo": "bar"})))


def test_json_that_is_no_list_of_conversations_is_rejected():
    with pytest.raises(NormalizationError, match="not a list of conversations") as exc:
        list(ClaudeChatNormalizer().parse(None, "42"))
    assert "does not know this shape" in str(exc.value)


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


def test_attachment_is_a_leaf_beside_the_reply():
    # prompt text -> attachment leaf; the assistant reply hangs on the PROMPT, never on an
    # attachment, so the main chain is the same as from the official export (no attachments)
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
    assert pk["ATTACHMENT BODY"] == keys["Please review"]          # leaf under the prompt
    assert pk["Reviewed it"] == keys["Please review"]              # reply hangs on the prompt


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
                     "text": f"msg {i}", "content": [{"type": "text", "text": f"msg {i}"}],
                     "attachments": [], "files": []})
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


def test_siblings_follow_created_at_then_index_not_list_order():
    """The oldest sibling comes first (the trunk) whatever order the list has; on equal
    `created_at` the console's `index` decides, without one the place in the list."""
    data = json.loads(_text("forks.json"))
    for conv in data:
        conv["chat_messages"].reverse()
    reordered = list(ClaudeChatNormalizer().parse(None, json.dumps(data)))
    assert [e.key for e in reordered] == [e.key for e in _parse("forks.json")]
    a = next(c for c in data if c["uuid"] == A)["chat_messages"]   # m3, m2, m1 now
    a[0]["created_at"] = a[1]["created_at"]                         # m2 and m3 tie
    assert [e.content for e in ClaudeChatNormalizer().parse(None, json.dumps([data[0]]))
            if e.meta["conversation_uuid"] == A][1:] == ["Original answer",
                                                         "Regenerated answer"]  # by index
    for m in a:
        del m["index"]
    assert [e.content for e in ClaudeChatNormalizer().parse(None, json.dumps([data[0]]))
            if e.meta["conversation_uuid"] == A][1:] == ["Regenerated answer",
                                                         "Original answer"]     # by place


def test_multiroot_two_roots_same_conversation():
    evs = _parse("multiroot.json")
    roots = [e for e in evs if e.parent_key is None]
    assert {r.content for r in roots} == {"First version of question",
                                          "Edited version of question"}
    assert all(e.meta["conversation_uuid"] == C for e in evs)


def test_conversation_without_uuid_is_rejected():
    text = json.dumps([{"name": "no uuid", "chat_messages": [
        {"uuid": "m1", "parent_message_uuid": "00000000-0000-4000-8000-000000000000",
         "sender": "human", "text": "hi", "content": [{"type": "text", "text": "hi"}],
         "attachments": [], "files": []}]}])
    with pytest.raises(NormalizationError, match="^1 conversations have no uuid"):
        list(ClaudeChatNormalizer().parse(None, text))


def test_parent_cycle_rejects_the_file():
    """Messages whose parents form a cycle (every parent is in the chat, so no orphan) are never
    reached from a root: the file is rejected, not consumed with them lost."""
    data = json.loads(_text("linear.json"))
    msgs = data[0]["chat_messages"]
    msgs[2]["parent_message_uuid"] = msgs[3]["uuid"]          # m3 <-> m4: a cycle of two
    with pytest.raises(NormalizationError, match="^nodes that no root reaches: 2 "):
        list(ClaudeChatNormalizer().parse(None, json.dumps(data)))


def test_message_without_uuid_is_rejected():
    """Before the shared walk a text-less message without a uuid made the walk start over at
    the roots, forever."""
    text = json.dumps([{"uuid": C, "chat_messages": [
        {"parent_message_uuid": ROOT_SENTINEL, "sender": "human", "content": [],
         "attachments": []}]}])
    with pytest.raises(NormalizationError, match="^1 messages have no uuid: the claude-chat "
                                                 "normalizer does not know this shape"):
        list(ClaudeChatNormalizer().parse(None, text))
    # An empty uuid is none either.
    text = text.replace('"parent_message_uuid"', '"uuid": "", "parent_message_uuid"')
    with pytest.raises(NormalizationError, match="^1 messages have no uuid"):
        list(ClaudeChatNormalizer().parse(None, text))


def test_repeated_message_uuid_rejects_the_file():
    """Two messages with one uuid would be one event's key twice: the walk rejects the file."""
    data = json.loads(_text("linear.json"))
    msgs = data[0]["chat_messages"]
    msgs[3]["uuid"] = msgs[2]["uuid"]
    msgs[3]["parent_message_uuid"] = msgs[1]["uuid"]
    with pytest.raises(NormalizationError, match="^nodes that repeat another node's id: 1$"):
        list(ClaudeChatNormalizer().parse(None, json.dumps(data)))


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
        "index": 0, "text": "no timestamp here",
        "content": [{"type": "text", "text": "no timestamp here"}], "attachments": [], "files": []})
    evs = list(ClaudeChatNormalizer().parse(None, text))
    assert len(evs) == 1
    assert evs[0].ts is None                 # normalizer leaves ts unset; finalize fills ingested_at
    assert evs[0].ts_source == "ingest"


def test_nul_byte_attachment_is_dropped():
    text = _one_msg_conv("nul", {
        "uuid": "m1", "parent_message_uuid": ROOT_SENTINEL, "sender": "human",
        "index": 0, "text": "prompt", "content": [{"type": "text", "text": "prompt"}], "files": [],
        "attachments": [{"id": "a", "file_name": "blob.bin", "file_type": "",
                         "extracted_content": "binary\x00data"}]})
    evs = list(ClaudeChatNormalizer().parse(None, text))
    assert [e.content for e in evs] == ["prompt"]            # NUL-bearing attachment dropped
    assert all(not e.meta.get("attachment") for e in evs)


def test_attachment_kept_regardless_of_file_type():
    # gate is "has extracted_content", NOT extension/MIME (file_type is unreliable, spec §3)
    text = _one_msg_conv("ft", {
        "uuid": "m1", "parent_message_uuid": ROOT_SENTINEL, "sender": "human",
        "index": 0, "text": "prompt", "content": [{"type": "text", "text": "prompt"}], "files": [],
        "attachments": [
            {"id": "a1", "file_name": "", "file_type": "application/x-sh",
             "extracted_content": "#!/bin/sh\necho hi"},
            {"id": "a2", "file_name": "notes", "file_type": "",
             "extracted_content": "plain notes"}]})
    evs = list(ClaudeChatNormalizer().parse(None, text))
    atts = [e for e in evs if e.meta.get("attachment")]
    assert [e.content for e in atts] == ["#!/bin/sh\necho hi", "plain notes"]
    assert [e.meta["file_type"] for e in atts] == ["application/x-sh", ""]


# --- text blocks, attachments as leaves, format check (spec §3, §4, §6) ------

E = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee"


def _blocks():
    """blocks.json as data, so a test can break it in one place."""
    return json.loads(_text("blocks.json"))


def _parse_data(data, normalizer=None):
    return list((normalizer or ClaudeChatNormalizer()).parse(None, json.dumps(data)))


def test_content_comes_from_text_blocks_only():
    evs = _parse("blocks.json")
    reply = next(e for e in evs if e.meta["message_uuid"] == "b2")
    assert reply.content == "Part one\n\nPart two"
    assert all("This block is not supported" not in e.content for e in evs)
    assert all("THINKING" not in e.content for e in evs)
    assert all("TOOL OUTPUT" not in e.content for e in evs)


def _main_events(evs):
    """(key, content) of the events that are no attachment leaves."""
    return [(e.key, e.content) for e in evs if not e.meta.get("attachment")]


def test_cite_markup_of_the_official_export_is_stripped_so_both_ways_agree():
    # the official export keeps the web-search citation markup in an answer's text, the console
    # fetch does not; "(cite" and "< cite" are what the real export showed, "<cite" the plain tag
    console = _blocks()
    export = _blocks()
    b2, b4 = export[0]["chat_messages"][1], export[0]["chat_messages"][3]
    b2["content"][1]["text"] = '<cite index="1-2">Part one</cite>'
    b2["content"][5]["text"] = '(cite index="3-1,3-2">Part</cite> two'
    b4["content"][0]["text"] = 'Read < cite index="12-1">the log</cite>'
    for m in export[0]["chat_messages"]:
        m.pop("attachments"), m.pop("files")
    from_export = _parse_data(export, ClaudeChatNormalizer())
    assert _main_events(from_export) == _main_events(_parse_data(console))
    assert all("cite" not in e.content for e in from_export)


def test_cite_markup_in_a_human_message_is_kept():
    data = _blocks()
    data[0]["chat_messages"][0]["content"][0]["text"] = 'What does <cite index="1-2">x</cite> mean?'
    prompt = next(e for e in _parse_data(data) if e.meta["message_uuid"] == "b1")
    assert prompt.content == 'What does <cite index="1-2">x</cite> mean?'


def test_injected_prompt_block_is_dropped():
    evs = list(ClaudeChatNormalizer().parse(None, _text("blocks_export.json")))
    prompt = next(e for e in evs if e.meta["message_uuid"] == "b1")
    assert prompt.content == "Compare these two files"
    assert all("INJECTED PROMPT" not in e.content for e in evs)


def test_attachments_are_leaves_under_their_prompt():
    evs = _parse("blocks.json")
    keys = {e.key: e for e in evs}
    prompt = keys[f"{E}:b1"]
    atts = [keys[f"{E}:b1:att:0"], keys[f"{E}:b1:att:1"]]
    assert [a.content for a in atts] == ["FILE A BODY", "FILE B BODY"]
    assert all(a.parent_key == prompt.key for a in atts)
    assert all(a.role == "user" for a in atts)
    assert [(a.meta["attachment"], a.meta["file_name"], a.meta["file_type"],
             a.meta["attachment_id"]) for a in atts] == [
        (True, "a.txt", "text/plain", "att-a"), (True, "b.md", "text/markdown", "att-b")]
    assert keys[f"{E}:b2"].parent_key == prompt.key         # the reply: prompt, not an attachment


def test_attachment_of_text_less_prompt_hangs_on_nearest_kept_ancestor():
    evs = _parse("blocks.json")
    keys = {e.key: e for e in evs}
    assert f"{E}:b3" not in keys                             # no text: no main event
    att = keys[f"{E}:b3:att:0"]
    reply = keys[f"{E}:b4"]
    assert att.content == "LOG BODY"
    assert att.parent_key == reply.parent_key == f"{E}:b2"   # both on the previous answer


def test_rejects_raw_console_file():
    data = _blocks()
    del data[0]["chat_messages"][1]["content"]
    with pytest.raises(NormalizationError, match="old console format") as exc:
        _parse_data(data)
    assert "Sources › Script to copy" in str(exc.value)
    assert "spine_app/web/static/claude_chat_export.js" in str(exc.value)
    assert "in 1 messages" in str(exc.value)


def test_an_image_and_a_file_without_a_text_leave_the_prompt():
    # As both ways gave a prompt with a photo and a PDF on 2026-12-25: neither has their content.
    data = _blocks()
    prompt = data[0]["chat_messages"][0]
    before = [e.content for e in _parse_data(data)]
    prompt["content"] = [{"type": "image", "file_uuid": "i"},
                         {"type": "document", "title": "a.pdf", "file_uuid": "d"}, *prompt["content"]]
    prompt["files"] = [{"file_uuid": "i", "file_name": "a.jpg"},
                       {"file_uuid": "d", "file_name": "a.pdf"}]
    assert [e.content for e in _parse_data(data)] == before


def test_rejects_unknown_block_type():
    data = _blocks()
    data[0]["chat_messages"][0]["content"].append({"type": "voice_note"})
    with pytest.raises(NormalizationError, match="unknown content block type") as exc:
        _parse_data(data)
    assert "voice_note" in str(exc.value)
    assert "(1 blocks)" in str(exc.value)


def test_rejects_unknown_sender():
    data = _blocks()
    data[0]["chat_messages"][0]["sender"] = "system"
    with pytest.raises(NormalizationError, match="unknown sender") as exc:
        _parse_data(data)
    assert "system" in str(exc.value)


def test_rejects_message_whose_parent_is_missing():
    data = _blocks()
    data[0]["chat_messages"][2]["parent_message_uuid"] = "gone"
    with pytest.raises(NormalizationError, match="missing") as exc:
        _parse_data(data)
    assert '"all"' in str(exc.value)
    assert str(exc.value).startswith("1 messages miss their parent")


def test_parent_must_be_in_the_same_conversation():
    # b1 exists, but in ANOTHER chat of the file: still a missing parent
    data = _blocks() + json.loads(_text("linear.json"))
    data[1]["chat_messages"][0]["parent_message_uuid"] = "b1"
    with pytest.raises(NormalizationError, match="miss their parent"):
        _parse_data(data)


def test_console_file_without_any_attachments_field_is_rejected():
    data = _blocks()
    data[0]["spine"] = {"version": "1"}                # what the script adds to each chat
    for m in data[0]["chat_messages"]:
        del m["attachments"]
    with pytest.raises(NormalizationError, match="attachments"):
        _parse_data(data)


def test_export_without_attachments_field_is_accepted():
    data = _blocks()
    for m in data[0]["chat_messages"]:
        del m["attachments"]
    assert [e.content for e in _parse_data(data)] == [
        "Compare these two files", "Part one\n\nPart two", "Read the log", "Regenerated answer"]


def test_check_covers_the_whole_file_before_the_first_event():
    # the broken chat is the SECOND one: nothing is yielded before the rejection
    data = json.loads(_text("linear.json")) + _blocks()
    data[1]["chat_messages"][0]["content"].append({"type": "voice_note"})
    gen = ClaudeChatNormalizer().parse(None, json.dumps(data))
    with pytest.raises(NormalizationError, match="voice_note"):
        next(gen)


def test_rejects_conversation_without_chat_messages_list():
    data = _blocks() + json.loads(_text("linear.json"))
    for conv in data:
        conv["messages"] = conv.pop("chat_messages")
    with pytest.raises(NormalizationError, match="^2 conversations have no chat_messages list") \
            as exc:
        _parse_data(data, ClaudeChatNormalizer())
    assert "does not know this shape (has the format changed?)" in str(exc.value)


def test_rejects_conversation_that_is_no_object():
    data = _blocks() + ["not a chat"]
    with pytest.raises(NormalizationError, match="^1 conversations are not JSON objects"):
        _parse_data(data)


def test_rejects_conversation_with_empty_uuid_before_any_event():
    # the chat without uuid is the SECOND one: nothing is yielded before the rejection
    data = _blocks() + json.loads(_text("linear.json"))
    data[1]["uuid"] = ""
    gen = ClaudeChatNormalizer().parse(None, json.dumps(data))
    with pytest.raises(NormalizationError, match="^1 conversations have no uuid"):
        next(gen)


def test_rejects_message_that_is_no_object():
    data = _blocks()
    data[0]["chat_messages"].append("hi")
    with pytest.raises(NormalizationError, match="^1 messages are not JSON objects"):
        _parse_data(data)


def test_rejects_message_without_sender():
    data = _blocks()
    del data[0]["chat_messages"][0]["sender"]
    del data[0]["chat_messages"][1]["sender"]
    with pytest.raises(NormalizationError, match="^2 messages have no sender") as exc:
        _parse_data(data)
    assert "does not know this shape" in str(exc.value)


def test_shape_is_checked_before_the_other_checks():
    data = _blocks()
    del data[0]["chat_messages"][1]["content"]          # would be "old console format"
    del data[0]["chat_messages"][0]["sender"]
    with pytest.raises(NormalizationError, match="no sender"):
        _parse_data(data)


def test_checks_run_in_order_old_format_first():
    data = _blocks()
    del data[0]["chat_messages"][1]["content"]
    data[0]["chat_messages"][0]["content"].append({"type": "voice_note"})
    data[0]["chat_messages"][0]["sender"] = "system"
    data[0]["chat_messages"][2]["parent_message_uuid"] = "gone"
    with pytest.raises(NormalizationError, match="old console format"):
        _parse_data(data)


# --- the official export ------------------------------------------------------------------


def test_both_names_are_one_format():
    # "claude-chat-export" was the official export's format up to 2.1.0: a spine.toml may have it.
    for name in ("claude-chat", "claude-chat-export"):
        normalizer = NORMALIZERS[name]
        assert isinstance(normalizer, ClaudeChatNormalizer)
        assert normalizer.source == "claude-chat" and normalizer.consume is True


@pytest.mark.parametrize("fmt", ["claude-chat", "claude-chat-export"])
def test_one_folder_takes_every_file_of_claude(tmp_path, fmt):
    # The script's file, the export's zip, and what a browser leaves of the zip it unpacked.
    names = ["claude-export-2026-12-25.json", "conversations-000.zip", "conversations.json",
             "conversations 2.json", "conversations-1.json"]
    for name in [*names, "projects-000.zip", "notes.json"]:
        (tmp_path / name).write_bytes(b"[]")
    files, unreadable = iter_files(tmp_path, NORMALIZERS[fmt])
    assert ({file.name for file in files}, unreadable) == (set(names), [])


def test_the_unpacked_export_reads_like_its_zip(tmp_path):
    zipped = export_zip(tmp_path)
    unpacked = tmp_path / "conversations.json"
    unpacked.write_bytes((FIX / "blocks_export.json").read_bytes())
    normalizer = ClaudeChatNormalizer()
    assert normalizer.read(unpacked) == normalizer.read(zipped)


def test_export_read_returns_conversations_json(tmp_path):
    other = ("projects.json", b"[]")
    path = export_zip(tmp_path, other, ("conversations.json", "[\"\u00c4rger\"]".encode()))
    assert ClaudeChatNormalizer().read(path) == '["\u00c4rger"]'


def test_export_read_of_a_non_zip_says_so(tmp_path):
    path = tmp_path / "conversations-000.zip"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(NormalizationError, match="^not a zip file$"):
        ClaudeChatNormalizer().read(path)


# --- where a chat is from ---------------------------------------------------------------------

@pytest.mark.parametrize("extra, origin", [
    ({"account": {"uuid": "acc"}}, {"account_uuid": "acc"}),                  # the export
    ({"spine": {"version": "1", "account": "acc", "organization": "org"}},      # the script
     {"account_uuid": "acc", "organization_uuid": "org"}),
    ({"spine": {"version": "1", "account": None, "organization": "org"}},
     {"organization_uuid": "org"}),
    ({}, {}), ({"account": None}, {}), ({"account": {"uuid": 7}, "spine": "x"}, {})])
def test_events_keep_the_account_their_file_names(extra, origin):
    events = _parse_data([{**_blocks()[0], **extra}])
    assert events
    for event in events:
        assert {k: v for k, v in event.meta.items()
                if k in ("account_uuid", "organization_uuid")} == origin
