# tests/test_normalizer_chatgpt.py
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from spine.normalizer.chatgpt import ChatGPTNormalizer
from spine.normalizer import NORMALIZERS
from spine.schema import NormalizationError, compute_document_id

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


LINEAR_CID = "11111111-1111-1111-1111-111111111111"


def _parse(name):
    return list(ChatGPTNormalizer().parse(FIX / name, _text(name)))


def test_linear_role_and_content_sequence():
    evs = _parse("linear.json")
    assert [e.role for e in evs] == ["user", "assistant", "user", "assistant"]
    assert [e.content for e in evs] == [
        "First question", "First answer", "Second question", "Second answer"]


def test_linear_key_and_parent_chain():
    evs = _parse("linear.json")
    keys = [e.key for e in evs]
    assert keys == [f"{LINEAR_CID}:u1", f"{LINEAR_CID}:a1",
                    f"{LINEAR_CID}:u2", f"{LINEAR_CID}:a2"]
    assert evs[0].parent_key is None                 # root dropped -> first turn is a root
    assert [e.parent_key for e in evs] == [None] + keys[:-1]


def test_linear_document_id_anchored_on_conversation_id():
    evs = _parse("linear.json")
    expected = compute_document_id("chatgpt", LINEAR_CID)
    assert all(e.document_id == expected for e in evs)


def test_linear_timestamps_from_create_time():
    evs = _parse("linear.json")
    assert all(e.ts_source == "original" for e in evs)
    assert evs[0].ts == datetime.fromtimestamp(1700000001.0, tz=timezone.utc).isoformat()


def test_linear_meta_fields():
    evs = _parse("linear.json")
    m = evs[0].meta
    assert m["title"] == "Linear chat"
    assert m["conversation_id"] == LINEAR_CID
    assert m["source_file"] == "linear.json"
    assert m["node_id"] == "u1"


def test_deep_conversation_does_not_overflow():
    N = 2000  # exceeds Python's default recursion limit (~1000)
    mapping = {"root": {"id": "root", "message": None, "parent": None}}
    prev = "root"
    for i in range(N):
        nid = f"n{i}"
        role = "user" if i % 2 == 0 else "assistant"
        mapping[nid] = {"id": nid, "parent": prev, "message": {
            "id": nid, "author": {"role": role}, "recipient": "all",
            "create_time": 1700000000.0 + i,
            "content": {"content_type": "text", "parts": [f"msg {i}"]}}}
        prev = nid
    text = json.dumps([{"conversation_id": "deep", "id": "deep",
                         "title": "Deep", "mapping": mapping}])
    evs = list(ChatGPTNormalizer().parse(None, text))
    assert len(evs) == N
    assert evs[0].parent_key is None
    assert all(e.parent_key == evs[i].key for i, e in enumerate(evs[1:]))


MESSY_CID = "22222222-2222-2222-2222-222222222222"


def test_messy_only_user_and_visible_assistant_kept():
    evs = _parse("messy.json")
    assert [e.role for e in evs] == ["user", "assistant", "user", "assistant"]
    node_ids = [e.meta["node_id"] for e in evs]
    # dropped: sys (system role), tcall (tool-call recipient), tresult (tool role),
    # hid (hidden flag), a3 (image-only -> empty text)
    assert node_ids == ["u1", "a1", "u2", "a2"]


def test_messy_code_in_answer_is_kept_verbatim():
    evs = _parse("messy.json")
    a1 = next(e for e in evs if e.meta["node_id"] == "a1")
    assert "```python" in a1.content and "print(2+2)" in a1.content


def test_messy_multimodal_keeps_text_drops_image():
    evs = _parse("messy.json")
    u2 = next(e for e in evs if e.meta["node_id"] == "u2")
    assert u2.content == "Describe this image"


def test_messy_relinks_across_dropped_tool_nodes():
    evs = _parse("messy.json")
    a1 = next(e for e in evs if e.meta["node_id"] == "a1")
    u1 = next(e for e in evs if e.meta["node_id"] == "u1")
    # a1's raw parent chain is tresult -> tcall -> u1 (two dropped nodes); it re-links to u1
    assert a1.parent_key == f"{MESSY_CID}:u1"
    assert u1.parent_key is None


def test_messy_hidden_node_is_dropped_and_relinked_past():
    evs = _parse("messy.json")
    assert all(e.meta["node_id"] != "hid" for e in evs)       # is_visually_hidden_from_conversation
    a1 = next(e for e in evs if e.meta["node_id"] == "a1")
    assert a1.parent_key == f"{MESSY_CID}:u1"                 # re-links across tcall, tresult AND hid


def test_document_id_stable_across_retitle(tmp_path):
    base = _parse("linear.json")
    data = json.loads(_text("linear.json"))
    data[0]["title"] = "A completely different title"
    p = tmp_path / "retitled.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    retitled = list(ChatGPTNormalizer().parse(p, p.read_text(encoding="utf-8")))
    assert base[0].document_id == retitled[0].document_id   # anchor ignores title
    assert base[0].meta["title"] != retitled[0].meta["title"]


def test_orphan_nodes_reject_the_file():
    """A node whose parent is neither None nor a node of its mapping (messages are missing): its
    subtree could never be reached, so the whole file is rejected, counted over all its
    conversations, before any event."""
    convs = json.loads(_text("linear.json"))
    second = json.loads(json.dumps(convs[0]))
    second["conversation_id"] = second["id"] = "22222222-2222-2222-2222-222222222222"
    convs[0]["mapping"]["u2"]["parent"] = "gone"              # u2 -> a2 hang below it
    second["mapping"]["u1"]["parent"] = "lost"
    second["mapping"]["a2"]["parent"] = "lost"
    with pytest.raises(NormalizationError) as exc:
        list(ChatGPTNormalizer().parse(None, json.dumps([convs[0], second])))
    assert str(exc.value) == (
        "nodes whose parent is not in their conversation's mapping: 3 (in conversations: 2; "
        "messages are missing): the export is incomplete, or the chatgpt normalizer needs an "
        "update")


def test_siblings_follow_create_time_not_mapping_order():
    """The oldest sibling comes first (the trunk) whatever order the mapping lists them in; a
    node without a create_time goes last."""
    convs = json.loads(_text("forks.json"))
    for conv in convs:
        conv["mapping"] = dict(reversed(list(conv["mapping"].items())))
    reordered = list(ChatGPTNormalizer().parse(None, json.dumps(convs)))
    assert [e.key for e in reordered] == [e.key for e in _parse("forks.json")]
    q3 = next(c for c in convs if "q3" in c["mapping"])["mapping"]["q3"]
    q3["message"]["create_time"] = None                       # q3 is listed first now
    keys = [e.key.split(":")[1] for e in ChatGPTNormalizer().parse(None, json.dumps(convs))]
    assert keys[-3:] == ["q1", "q2", "q3"]


def test_parent_cycle_rejects_the_file():
    """Nodes whose parents form a cycle (every parent is in the mapping, so no orphan) are never
    reached from the root: the file is rejected, not consumed with them lost."""
    convs = json.loads(_text("linear.json"))
    convs[0]["mapping"]["u2"]["parent"] = "a2"               # u2 <-> a2: a cycle of two
    with pytest.raises(NormalizationError, match="^nodes that no root reaches: 2 "):
        list(ChatGPTNormalizer().parse(None, json.dumps(convs)))


def test_self_parent_rejects_the_file():
    convs = json.loads(_text("linear.json"))
    convs[0]["mapping"]["a2"]["parent"] = "a2"
    with pytest.raises(NormalizationError, match="^nodes that no root reaches: 1 "):
        list(ChatGPTNormalizer().parse(None, json.dumps(convs)))
