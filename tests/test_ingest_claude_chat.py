# tests/test_ingest_claude_chat.py
from collections import Counter
from pathlib import Path

from spine.normalizer.claude_chat import ClaudeChatNormalizer
from spine.cli import main
from spine.ingest import build_events, ingest_path
from spine.log import EventLog
from spine.schema import compute_document_id
from spine.sink.branches import enumerate_branches

FIX = Path(__file__).parent / "fixtures" / "claude_chat"
ING = "2026-06-11T00:00:00+00:00"
DOC_A = compute_document_id("claude-chat", "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
DOC_B = compute_document_id("claude-chat", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
DOC_ATT = compute_document_id("claude-chat", "dddddddd-dddd-dddd-dddd-dddddddddddd")


def _events(name):
    text = (FIX / name).read_text(encoding="utf-8")
    return build_events(ClaudeChatNormalizer().parse(FIX / name, text), ING)


def test_regenerate_fork_two_children_under_shared_parent():
    evs = [e for e in _events("forks.json") if e.document_id == DOC_A]
    by_prev = Counter(e.prev_id for e in evs if e.prev_id is not None)
    assert max(by_prev.values()) == 2


def test_edit_fork_three_children_under_shared_parent():
    evs = [e for e in _events("forks.json") if e.document_id == DOC_B]
    by_prev = Counter(e.prev_id for e in evs if e.prev_id is not None)
    assert max(by_prev.values()) == 3


def test_oldest_sibling_is_trunk():
    evs = [e for e in _events("forks.json") if e.document_id == DOC_A]
    branches = enumerate_branches(evs)
    trunk = [b for b in branches if "#" not in b.fork_doc_id]
    assert len(trunk) == 1
    assert trunk[0].fork_doc_id == DOC_A
    assert trunk[0].turns[-1].content == "Original answer"   # oldest assistant = trunk leaf
    assert len(branches) == 2


def test_multiroot_two_roots_two_branches():
    evs = _events("multiroot.json")
    roots = [e for e in evs if e.prev_id is None]
    assert len(roots) == 2
    assert len({e.document_id for e in evs}) == 1
    branches = enumerate_branches(evs)
    assert {b.turns[-1].content for b in branches} == {"Answer to v1", "Answer to edited"}


def test_attachment_context_is_in_the_conversation_branch():
    evs = _events("attachments.json")
    branches = enumerate_branches([e for e in evs if e.document_id == DOC_ATT])
    assert len(branches) == 1                                # linear, one branch
    contents = [t.content for t in branches[0].turns]
    assert contents == ["Please review", "ATTACHMENT BODY", "Reviewed it", "Anything else?"]


def test_cli_ingest_then_stats(tmp_path, capsys):
    db = tmp_path / "db"
    rc = main(["ingest", str(FIX / "linear.json"), "--source", "claude-chat", "--db", str(db)])
    assert rc == 0
    assert "n_new=4" in capsys.readouterr().out
    rc = main(["stats", "--db", str(db)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "count=4" in out and "sources={'claude-chat': 4}" in out


def test_reingest_same_file_is_noop(tmp_path):
    log = EventLog(tmp_path / "t.db")
    s1 = ingest_path(FIX / "linear.json", source="claude-chat", log=log, now=ING)
    s2 = ingest_path(FIX / "linear.json", source="claude-chat", log=log, now=ING)
    assert s1.n_new == 4 and s2.n_new == 0
    log.close()
