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


from spine.cli import main
from spine.ingest import ingest_path
from spine.log import EventLog


def test_cli_ingest_then_stats(tmp_path, capsys):
    db = tmp_path / "db"
    rc = main(["ingest", str(FIX / "linear.json"), "--source", "chatgpt", "--db", str(db)])
    assert rc == 0
    assert "n_new=4" in capsys.readouterr().out
    rc = main(["stats", "--db", str(db)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "count=4" in out and "chatgpt" in out


def test_reingest_same_file_is_noop(tmp_path):
    log = EventLog(tmp_path / "t.db")
    s1 = ingest_path(FIX / "linear.json", source="chatgpt", log=log, now=ING)
    s2 = ingest_path(FIX / "linear.json", source="chatgpt", log=log, now=ING)
    assert s1.n_new == 4 and s2.n_new == 0
    log.close()


def test_growth_appends_only_new_turns(tmp_path):
    # base = linear.json (4 turns); grown = same conversation + one extra Q/A round
    base = json.loads((FIX / "linear.json").read_text(encoding="utf-8"))
    grown = json.loads((FIX / "linear.json").read_text(encoding="utf-8"))
    grown[0]["mapping"]["u3"] = {"id": "u3", "parent": "a2", "message": {
        "id": "u3", "author": {"role": "user"}, "recipient": "all",
        "create_time": 1700000005.0,
        "content": {"content_type": "text", "parts": ["Third question"]}}}
    grown[0]["mapping"]["a3"] = {"id": "a3", "parent": "u3", "message": {
        "id": "a3", "author": {"role": "assistant"}, "recipient": "all",
        "create_time": 1700000006.0,
        "content": {"content_type": "text", "parts": ["Third answer"]}}}
    grown_path = tmp_path / "linear_grown.json"
    grown_path.write_text(json.dumps(grown), encoding="utf-8")

    log = EventLog(tmp_path / "t.db")
    b = ingest_path(FIX / "linear.json", source="chatgpt", log=log, now=ING)
    g = ingest_path(grown_path, source="chatgpt", log=log, now=ING)
    assert b.n_new == 4
    assert g.n_new == 2                       # only the two new turns
    assert g.n_duplicate == 4                 # unchanged prefix deduped
    roots = [e for e in log.read(0) if e.prev_id is None]
    assert len(roots) == 1                    # still one root
    log.close()
