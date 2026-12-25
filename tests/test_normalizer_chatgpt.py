# tests/test_normalizer_chatgpt.py
import json
import re
from datetime import UTC, datetime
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


def test_an_empty_list_is_passed_over():
    # An account without chats: nothing to read and nothing to reject.
    assert not ChatGPTNormalizer().detect(None, "[]")


@pytest.mark.parametrize("data, reason", [
    ({"foo": "bar"}, "no list of conversations"), (["x"], "no list of conversations"),
    ([{"no": "mapping"}], "no conversation has a mapping"),
    ([{"uuid": "a", "chat_messages": []}], "claude.ai export: add it to a Claude source")])
def test_another_json_is_rejected_with_its_reason(data, reason):
    # claude.ai's export has a conversations.json too: passed over, it would lie there in silence.
    normalizer, text = ChatGPTNormalizer(), json.dumps(data)
    assert normalizer.detect(None, text)
    with pytest.raises(NormalizationError, match=reason):
        list(normalizer.parse(None, text))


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
    assert evs[0].ts == datetime.fromtimestamp(1700000001.0, tz=UTC).isoformat()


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


# Web search: ChatGPT marks citations, entities and highlights with private-use characters
# (U+E200 type U+E202 data U+E201; U+E203 ... U+E204; U+E206 alone) and keeps the sources in
# metadata.content_references. websearch.json has invented text in the measured export shape.

def _websearch(node_id):
    return next(e for e in _parse("websearch.json") if e.meta["node_id"] == node_id).content


def test_cite_marker_removed():
    assert _websearch("a1") == "Fakt."


def test_entity_marker_becomes_name():
    assert _websearch("a2") == "Acme GmbH baut Ambosse."


def test_unreadable_entity_marker_dropped():
    assert _websearch("a6") == "Vor Rest."


def test_highlight_unwrapped_and_e206_dropped():
    assert _websearch("a3") == "wichtig"


def test_sources_appended_from_content_references():
    """grouped_webpages items and sources_footnote sources, each URL once, in order of first
    appearance; supporting_websites, images and the other reference types are not listed."""
    assert _websearch("a4") == (
        "Ambosse sind schwer. Sie halten lange.\n\n"
        "**Gewicht**:\n\n"
        "Ein Amboss wiegt viel.\n\n"
        "- Modell A (Hersteller):\n"
        "- Preis (Liste).  \nEnde."
        "\n\nSources:\n- [Titel A](https://a.example)\n- [Titel B](https://b.example)")


def test_markers_without_references_no_sources_block():
    assert "Sources:" not in _websearch("a1")     # no content_references
    assert "Sources:" not in _websearch("a3")     # only a hidden reference


def test_references_without_markers_still_list_sources():
    """A model-predicted fallback group with title and url counts like grouped_webpages."""
    assert _websearch("a5") == (
        "Ohne Marker.\n\nSources:\n- [Titel C](https://c.example)\n- [Titel D](https://d.example)")


def test_no_private_use_chars_left():
    evs = _parse("websearch.json")
    assert len(evs) == 12
    assert not [e.key for e in evs if re.search("[\ue000-\uf8ff]", e.content)]


def test_source_without_title_shows_its_url():
    convs = json.loads(_text("websearch.json"))
    a5 = convs[0]["mapping"]["a5"]["message"]
    a5["metadata"]["content_references"][1]["items"][0]["title"] = ""
    evs = ChatGPTNormalizer().parse(None, json.dumps(convs))
    content = next(e for e in evs if e.meta["node_id"] == "a5").content
    assert content.endswith("- [https://d.example](https://d.example)")


def _with_parts(node_id, text):
    """websearch.json with the node's text replaced and its content_references dropped."""
    convs = json.loads(_text("websearch.json"))
    msg = convs[0]["mapping"][node_id]["message"]
    msg["content"]["parts"] = [text]
    (msg.get("metadata") or {}).pop("content_references", None)
    evs = ChatGPTNormalizer().parse(None, json.dumps(convs))
    return next(e for e in evs if e.meta["node_id"] == node_id).content


def test_unclosed_marker_does_not_eat_the_text_after_it():
    """A marker without its U+E201 ends at the next marker's U+E200: its text stays visible
    (without the delimiters), nothing up to the next marker's end is lost."""
    text = ("A \ue200cite\ue202turn0search1 B keeps this text. "
            "More \ue200cite\ue202turn0search2\ue201 end.")
    assert _with_parts("a1", text) == "A citeturn0search1 B keeps this text. More end."


def test_unclosed_marker_without_data_does_not_eat_the_text_after_it():
    text = "A \ue200cite B keeps this. More \ue200cite\ue202turn0search2\ue201 end."
    assert _with_parts("a1", text) == "A cite B keeps this. More end."


def test_other_private_use_chars_kept():
    """Only the marker characters U+E200-U+E206 are web-search markup; the Apple logo (U+F8FF)
    or a Nerd-Font glyph (U+E0B0) a user typed stays."""
    text = "Mein \uf8ff Mac zeigt \ue0b0 im Prompt."
    assert _with_parts("u1", text) == text
    assert _with_parts("a1", text) == text
