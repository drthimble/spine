# tests/test_normalizer_openwebui.py
import copy
import json
from contextlib import closing
from pathlib import Path

import pytest

from spine.ingest import ingest_path
from spine.log import EventLog
from spine.normalizer import NORMALIZERS
from spine.normalizer.openwebui import OpenWebUINormalizer, attachment_text
from spine.schema import NormalizationError, compute_document_id

FIX = Path(__file__).parent / "fixtures" / "openwebui"
A = "aaaaaaaa-0000-4000-8000-000000000001"
B = "bbbbbbbb-0000-4000-8000-000000000002"
C = "cccccccc-0000-4000-8000-000000000003"
D = "dddddddd-0000-4000-8000-000000000004"
E = "eeeeeeee-0000-4000-8000-000000000005"
F = "ffffffff-0000-4000-8000-000000000006"
SHELL = "#!/bin/sh\n# start the services\nset -e\necho starting\n"


def _text(name):
    return (FIX / name).read_text(encoding="utf-8")


def _chats(name):
    return json.loads(_text(name))


def _parse(name):
    return list(OpenWebUINormalizer().parse(FIX / name, _text(name)))


def _parse_data(data):
    return list(OpenWebUINormalizer().parse(None, json.dumps(data)))


def _by_key(evs):
    return {e.key: e for e in evs}


def test_registered_and_consumes():
    n = NORMALIZERS["openwebui"]
    assert (n.source, n.files_glob, n.consume) == ("openwebui", "chat-export-*.json", True)


def test_detect_any_json_only():
    n = OpenWebUINormalizer()
    for text in ("[]", "42", json.dumps({"foo": "bar"}), _text("chat-export-basic.json")):
        assert n.detect(None, text)
    for text in ("", "# not json"):
        assert not n.detect(None, text)


def test_document_and_keys():
    evs = _parse("chat-export-basic.json")
    assert evs and all(e.source == "openwebui" for e in evs)
    for e in evs:
        chat, msg = e.meta["chat_id"], e.meta["message_id"]
        assert e.document_id == compute_document_id("openwebui", chat)
        assert e.key == f"{chat}:{msg}"
    assert {e.meta["chat_id"] for e in evs} == {A, B, C}


def test_branch_order_and_parents():
    evs = [e for e in _parse("chat-export-basic.json") if e.meta["chat_id"] == A]
    keys = [e.key for e in evs]
    # the original answer is older, though it comes second in the dict and in childrenIds
    assert keys.index(f"{A}:a-a1") < keys.index(f"{A}:a-a2")
    by_key = _by_key(evs)
    assert by_key[f"{A}:a-a1"].parent_key == f"{A}:a-u1"
    assert by_key[f"{A}:a-a2"].parent_key == f"{A}:a-u1"
    assert by_key[f"{A}:a-u1"].parent_key is None
    # walk order: a parent before its children, the trunk's subtree before the fork
    assert keys == [f"{A}:{m}" for m in ("a-u1", "a-a1", "a-u2", "a-u3", "a-a4", "a-a2")]


def test_empty_content_gives_no_event_children_reattach():
    by_key = _by_key(_parse("chat-export-basic.json"))
    assert f"{A}:a-a3" not in by_key                       # the error answer, empty content
    assert by_key[f"{A}:a-u3"].parent_key == f"{A}:a-u2"   # hangs on the grandparent
    out = _by_key(_parse("chat-export-output-only.json"))
    assert f"{D}:d-u2" not in out                          # a user message with only an image
    assert out[f"{D}:d-a2"].parent_key == f"{D}:d-a1"


def test_text_from_output_when_content_empty():
    by_key = _by_key(_parse("chat-export-output-only.json"))
    # each part stripped, the empty one left out, joined with a blank line
    assert by_key[f"{D}:d-a1"].content == "Part one.\n\nPart two."
    assert by_key[f"{D}:d-a2"].content == "A small square."


def test_content_wins_over_output():
    by_key = _by_key(_parse("chat-export-basic.json"))
    assert by_key[f"{A}:a-a1"].content == "Use ls."          # output says "(from output)"
    assert by_key[f"{A}:a-a4"].content == "Use ls -a."       # stripped


def test_running_answer_skipped():
    by_key = _by_key(_parse("chat-export-basic.json"))
    assert f"{C}:c-a1" not in by_key
    assert by_key[f"{C}:c-u2"].parent_key == f"{C}:c-u1"


def test_new_chat_title_is_empty():
    evs = _parse("chat-export-basic.json")
    assert {e.meta["title"] for e in evs if e.meta["chat_id"] == C} == {""}
    assert {e.meta["title"] for e in evs if e.meta["chat_id"] == A} == {"Listing files"}


def test_meta_fields():
    by_key = _by_key(_parse("chat-export-basic.json"))
    answer = by_key[f"{A}:a-a1"]
    assert answer.meta == {"chat_id": A, "message_id": "a-a1", "parent_id": "a-u1",
                           "title": "Listing files", "tags": ["shell", "dev"],
                           "archived": False, "pinned": True, "folder_id": "folder-1",
                           "model": "synthetic-model",
                           "source_file": "chat-export-basic.json"}
    assert answer.role == "assistant"
    assert answer.ts == "2026-11-02T11:46:03+00:00"      # timestamp 1793619963
    assert answer.ts_source == "original"
    question = by_key[f"{B}:b-u1"]
    assert question.role == "user"
    assert "model" not in question.meta
    assert (question.meta["parent_id"], question.meta["archived"], question.meta["tags"]) \
        == (None, True, ["old", "notes"])


def test_tags_missing_give_empty_list():
    evs = _parse("chat-export-output-only.json")      # its chat has `meta: {}`
    assert evs and all(e.meta["tags"] == [] for e in evs)


def test_tags_not_a_list_give_empty_list():
    data = _chats("chat-export-basic.json")
    data[0]["meta"]["tags"] = "shell"
    data[1]["meta"]["tags"] = {"old": True}
    evs = _parse_data(data)
    assert all(e.meta["tags"] == [] for e in evs if e.meta["chat_id"] in (A, B))


def test_known_details_blocks_removed():
    by_key = _by_key(_parse("chat-export-details.json"))
    for m in ("f-a1", "f-a2", "f-a3"):
        assert by_key[f"{F}:{m}"].content == "Answer"
    assert by_key[f"{F}:f-u1"].content == _chats("chat-export-details.json")[0][
        "chat"]["history"]["messages"]["f-u1"]["content"]
    assert '<details type="reasoning">' in by_key[f"{F}:f-u1"].content


def test_unknown_details_block_rejects():
    with pytest.raises(NormalizationError, match="mystery") as exc:
        _parse("chat-export-unknown-details.json")
    assert "1 answers" in str(exc.value)


def test_attachment_leaf():
    evs = _parse("chat-export-attachments.json")
    leaves = [e for e in evs if e.meta.get("attachment")]
    assert len(leaves) == 1
    leaf = leaves[0]
    assert (leaf.role, leaf.content) == ("user", SHELL)
    assert leaf.key == f"{E}:e-u1:file:file-sh"
    assert leaf.parent_key == f"{E}:e-u1"
    assert leaf.meta["attachment"] is True
    assert (leaf.meta["file_id"], leaf.meta["file_name"], leaf.meta["content_type"]) == \
        ("file-sh", "start.sh", "application/x-sh")
    assert leaf.meta["chat_id"] == E and leaf.meta["message_id"] == "e-u1"
    assert not any(e.parent_key == leaf.key for e in evs)     # nothing hangs on a leaf
    assert _by_key(evs)[f"{E}:e-a1"].parent_key == f"{E}:e-u1"
    assert len(evs) == 3


def test_attachment_of_textless_message_hangs_on_nearest_kept_ancestor():
    data = _chats("chat-export-attachments.json")
    msgs = data[0]["chat"]["history"]["messages"]
    msgs["e-u1"]["content"] = ""
    by_key = _by_key(_parse_data(data))
    assert f"{E}:e-u1" not in by_key
    assert by_key[f"{E}:e-u1:file:file-sh"].parent_key is None   # the message was the root
    assert by_key[f"{E}:e-a1"].parent_key is None


def test_repeated_file_id_in_one_message_gives_one_leaf(tmp_path):
    """A file listed twice in one message is one leaf: the second would repeat its key and
    reject the whole export."""
    data = _chats("chat-export-attachments.json")
    files = data[0]["chat"]["history"]["messages"]["e-u1"]["files"]
    files.append(copy.deepcopy(files[0]))
    evs = _parse_data(data)
    assert [e.key for e in evs if e.meta.get("attachment")] == [f"{E}:e-u1:file:file-sh"]
    # and ingest takes the export (its node-key check would reject a repeated key)
    f = tmp_path / "chat-export-1.json"
    f.write_text(json.dumps(data), encoding="utf-8")
    with closing(EventLog(tmp_path / "t.db")) as log:
        summary = ingest_path(f, source="openwebui", log=log)
    assert (summary.n_rejected, summary.n_new) == (0, 3)


def test_attachment_guard():
    def entry(content):
        return {"type": "file", "id": "x", "file": {"data": {"status": "completed",
                                                              "content": content}}}
    assert attachment_text(entry("plain\ttext\r\n\fmore")) == "plain\ttext\r\n\fmore"
    assert attachment_text(entry(SHELL)) == SHELL
    assert attachment_text(entry("nul\x00byte")) is None
    # C1 controls too: a macOS alias "extracted" as Latin-1 has no NUL, only \t and \f below
    # U+0020, but U+0081, U+008F, U+0090
    assert attachment_text(entry("book\tmark\x0c88|a\x8fn[\x90A`Users\x81")) is None
    for c in ("\x7f", "\x80", "\x9f"):
        assert attachment_text(entry(f"bad{c}char")) is None
    for good in ("Grüße aus Köln", "emoji \U0001F600 ok", "page\fbreak", "\xa0nbsp"):
        assert attachment_text(entry(good)) == good
    for c in ("\x01", "\x08", "\x0b", "\x0e", "\x1b", "\x1f"):
        assert attachment_text(entry(f"bad{c}char")) is None
    assert attachment_text(entry("")) is None
    assert attachment_text(entry("  \n ")) is None
    assert attachment_text(entry(42)) is None
    assert attachment_text({"type": "file", "file": {"data": {"status": "completed"}}}) is None
    assert attachment_text({"type": "file", "file": {}}) is None
    assert attachment_text({"type": "file"}) is None
    assert attachment_text("not a dict") is None


def test_image_and_other_file_types_give_no_leaf():
    data = _chats("chat-export-attachments.json")
    files = data[0]["chat"]["history"]["messages"]["e-u1"]["files"]
    files[0]["type"] = "image"
    assert not any(e.meta.get("attachment") for e in _parse_data(data))


def test_single_chat_dict_accepted():
    one = _chats("chat-export-basic.json")[1]
    evs = _parse_data(one)
    assert [e.key for e in evs] == [f"{B}:b-u1", f"{B}:b-a1"]


# --- rejections: each with a count, before any event ----------------------------------------

def _rejects(data, match):
    gen = OpenWebUINormalizer().parse(None, json.dumps(data))
    with pytest.raises(NormalizationError, match=match):
        next(gen)                      # the first event already needs the whole file checked


def _basic_with(change):
    data = _chats("chat-export-basic.json")
    change(data)
    return data


def _msgs(data, i=0):
    return data[i]["chat"]["history"]["messages"]


def test_rejects_not_a_list_of_chats():
    _rejects(42, "not a list of chats but a JSON int")
    _rejects([42, {}], "1 chats are not JSON objects")


def test_rejects_chat_without_string_id():
    _rejects(_basic_with(lambda d: d[0].__setitem__("id", 7)), "1 chats have no id")
    _rejects(_basic_with(lambda d: [c.pop("id") for c in d[:2]]), "2 chats have no id")


def test_rejects_missing_history_messages():
    _rejects(_basic_with(lambda d: d[1]["chat"]["history"].pop("messages")),
             "1 chats have no chat.history.messages dict")
    _rejects(_basic_with(lambda d: d[0].pop("chat")),
             "1 chats have no chat.history.messages dict")
    _rejects(_basic_with(lambda d: d[0]["chat"]["history"].__setitem__("messages", [])),
             "1 chats have no chat.history.messages dict")


def test_rejects_message_shapes():
    _rejects(_basic_with(lambda d: _msgs(d).__setitem__("a-u1", "x")),
             "1 messages are not JSON objects")
    _rejects(_basic_with(lambda d: _msgs(d)["a-u1"].__setitem__("id", "other")),
             "1 messages have an id other than their key")
    _rejects(_basic_with(lambda d: _msgs(d)["a-u1"].pop("id")),
             "1 messages have no id")


def test_rejects_non_string_content():
    def change(d):
        _msgs(d)["a-a1"]["content"] = [{"type": "text", "text": "x"}]
        _msgs(d, 1)["b-a1"].pop("content")
    _rejects(_basic_with(change), "2 messages have no content string")


def test_rejects_unknown_role():
    _rejects(_basic_with(lambda d: _msgs(d)["a-u1"].__setitem__("role", "system")),
             r"unknown role\(s\) \['system'\] \(1 messages\)")
    _rejects(_basic_with(lambda d: _msgs(d)["a-u1"].__setitem__("role", [])),
             r"unknown role\(s\) \['\[\]'\] \(1 messages\)")


def test_missing_parent_id_is_a_root():
    data = _chats("chat-export-basic.json")
    _msgs(data)["a-u1"].pop("parentId")
    by_key = _by_key(_parse_data(data))
    assert by_key[f"{A}:a-u1"].parent_key is None
    assert by_key[f"{A}:a-a1"].parent_key == f"{A}:a-u1"


def test_rejects_parent_outside_the_chat():
    _rejects(_basic_with(lambda d: _msgs(d)["a-a2"].__setitem__("parentId", "b-u1")),
             "1 messages miss their parent in the chat")


def test_rejects_parent_cycle():
    # the cycle is in the second chat: the first chat's events must not come out before it
    def change(d):
        _msgs(d, 1)["b-u1"]["parentId"] = "b-a1"
    _rejects(_basic_with(change), "nodes that no root reaches")


def test_rejection_names_the_shape_hint():
    with pytest.raises(NormalizationError, match="does not know this shape"):
        _parse_data([{"conversation_id": "x", "mapping": {}}])


# --- covers ------------------------------------------------------------------------------------

def _dump(data):
    return json.dumps(data)


def test_covers_equal_and_grown():
    old = _text("chat-export-basic.json")
    cover = OpenWebUINormalizer().covers
    assert cover(old, old)
    data = _chats("chat-export-basic.json")
    _msgs(data, 2)["c-a1"]["content"] = "Half an answer, now done."   # was "Half an ans"
    assert cover(old, _dump(data))
    # a new chat and new messages do not matter
    data.append(copy.deepcopy(data[0]) | {"id": "new-chat"})
    assert cover(old, _dump(data))


def test_covers_ignores_title_tags_and_other_fields():
    old = _text("chat-export-basic.json")
    data = _chats("chat-export-basic.json")
    data[0]["title"] = "Renamed"
    data[0]["meta"]["tags"] = ["other"]
    data[1]["archived"] = False
    _msgs(data)["a-a1"]["output"] = []
    assert OpenWebUINormalizer().covers(old, _dump(data))


def test_covers_false_on_loss():
    old = _text("chat-export-basic.json")
    cover = OpenWebUINormalizer().covers
    data = _chats("chat-export-basic.json")
    del data[1]                                                     # a chat deleted
    assert not cover(old, _dump(data))
    data = _chats("chat-export-basic.json")
    del _msgs(data)["a-a2"]                                         # a message deleted
    _msgs(data)["a-u1"]["childrenIds"].remove("a-a2")
    assert not cover(old, _dump(data))
    data = _chats("chat-export-basic.json")
    _msgs(data)["a-a1"]["content"] = "Use dir."                     # edited, not grown
    assert not cover(old, _dump(data))


def test_covers_compares_raw_content_not_normalized_text():
    data = _chats("chat-export-basic.json")
    old = _dump(data)
    _msgs(data)["a-a4"]["content"] = "Use ls -a."   # raw "  Use ls -a.  ", same normalized text
    assert not OpenWebUINormalizer().covers(old, _dump(data))


def test_covers_attachments():
    old = _text("chat-export-attachments.json")
    cover = OpenWebUINormalizer().covers
    assert cover(old, old)
    data = _chats("chat-export-attachments.json")
    _msgs(data)["e-u1"]["files"][0]["file"]["data"].pop("content")   # the text is gone
    assert not cover(old, _dump(data))
    data = _chats("chat-export-attachments.json")
    _msgs(data)["e-u1"]["files"][0]["file"]["data"]["content"] = SHELL + "more"
    assert not cover(old, _dump(data))
    # an attachment text only the new download has is no loss
    data = _chats("chat-export-attachments.json")
    _msgs(data)["e-u1"]["files"][1]["file"]["data"]["content"] = "now extracted"
    assert cover(old, _dump(data))
    assert not cover(_dump(data), old)


def test_covers_false_when_unreadable():
    old = _text("chat-export-basic.json")
    cover = OpenWebUINormalizer().covers
    assert not cover("{not json", old)
    assert not cover(old, "{not json")
    assert not cover("42", old)


def test_covers_false_not_raising_for_a_non_hashable_file_id():
    data = _chats("chat-export-attachments.json")
    _msgs(data)["e-u1"]["files"][0]["id"] = ["file-sh"]
    odd = _dump(data)
    cover = OpenWebUINormalizer().covers
    assert cover(odd, odd)
    assert not cover(odd, _text("chat-export-attachments.json"))


def test_covers_protects_text_that_lives_only_in_output():
    old = _text("chat-export-output-only.json")       # d-a1's text is only in `output`
    cover = OpenWebUINormalizer().covers
    data = _chats("chat-export-output-only.json")
    parts = _msgs(data)["d-a1"]["output"][1]["content"]
    parts[2]["text"] = "Part three.\n"                 # was "Part two.\n"
    assert not cover(old, _dump(data))
    data = _chats("chat-export-output-only.json")
    parts = _msgs(data)["d-a1"]["output"][1]["content"]
    parts[2]["text"] = "Part two.\nAnd more."           # grown
    parts.append({"type": "output_text", "text": "Part four."})
    assert cover(old, _dump(data))
