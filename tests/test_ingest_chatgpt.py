# tests/test_ingest_chatgpt.py
import json
from collections import Counter
from pathlib import Path

import pytest

from spine.normalizer.chatgpt import ChatGPTNormalizer
from spine.ingest import build_events
from spine.schema import NormalizationError, compute_document_id
from spine.sink.branches import enumerate_branches

FIX = Path(__file__).parent / "fixtures" / "chatgpt"
ING = "2026-06-06T00:00:00+00:00"
DOC_A = compute_document_id("chatgpt", "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
DOC_B = compute_document_id("chatgpt", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")


def _events(name):
    text = (FIX / name).read_text(encoding="utf-8")
    raws = ChatGPTNormalizer().parse(FIX / name, text)
    return build_events(raws, ING)


def test_forks_split_into_two_document_ids():
    evs = _events("forks.json")
    assert {e.document_id for e in evs} == {DOC_A, DOC_B}


def test_regenerated_answer_is_a_fork_under_shared_parent():
    evs = [e for e in _events("forks.json") if e.document_id == DOC_A]
    by_prev = Counter(e.prev_id for e in evs if e.prev_id is not None)
    assert max(by_prev.values()) == 2          # the user turn has two assistant children


def test_edited_followup_has_three_children():
    evs = [e for e in _events("forks.json") if e.document_id == DOC_B]
    by_prev = Counter(e.prev_id for e in evs if e.prev_id is not None)
    assert max(by_prev.values()) == 3          # the assistant turn has three user children


def test_oldest_sibling_is_trunk():
    evs = [e for e in _events("forks.json") if e.document_id == DOC_A]
    branches = enumerate_branches(evs)
    trunk = [b for b in branches if "#" not in b.fork_doc_id]
    assert len(trunk) == 1
    assert trunk[0].fork_doc_id == DOC_A                      # clean anchor, no suffix
    assert trunk[0].turns[-1].content == "Original answer"   # oldest assistant = trunk leaf
    assert len(branches) == 2                                # one trunk + one fork branch


def test_multiroot_two_roots_same_document_id():
    evs = _events("multiroot.json")
    roots = [e for e in evs if e.prev_id is None]
    assert len(roots) == 2
    assert len({e.document_id for e in evs}) == 1
    assert {r.content for r in roots} == {"First version of question",
                                          "Edited version of question"}
    branches = enumerate_branches(evs)
    assert len(branches) == 2                                  # each root -> its own branch
    assert {b.turns[-1].content for b in branches} == {"Answer to v1", "Answer to edited"}
    assert {b.turns[0].content for b in branches} == {"First version of question",
                                                       "Edited version of question"}


def test_conversation_without_id_is_rejected():
    text = json.dumps([{"title": "no id",
                        "mapping": {"root": {"id": "root", "message": None, "parent": None}}}])
    with pytest.raises(NormalizationError):
        list(ChatGPTNormalizer().parse(None, text))
