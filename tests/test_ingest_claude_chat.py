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


# --- incremental export: a folder of dated delta files ingests idempotently ---

DOC_GROW = compute_document_id("claude-chat", "cccccccc-cccc-cccc-cccc-cccccccccccc")

_GROW_WEEK1 = """\
[{"uuid": "cccccccc-cccc-cccc-cccc-cccccccccccc", "name": "Growing chat", "created_at": "2026-06-01T10:00:00.000Z", "project_uuid": null, "chat_messages": [
  {"uuid": "g1", "parent_message_uuid": "00000000-0000-4000-8000-000000000000", "sender": "human", "index": 0, "created_at": "2026-06-01T10:00:01.000Z", "text": "Week one question", "attachments": [], "files": []},
  {"uuid": "g2", "parent_message_uuid": "g1", "sender": "assistant", "index": 1, "created_at": "2026-06-01T10:00:02.000Z", "text": "Week one answer", "attachments": [], "files": []}
]}]
"""

_GROW_WEEK2 = """\
[{"uuid": "cccccccc-cccc-cccc-cccc-cccccccccccc", "name": "Growing chat", "created_at": "2026-06-01T10:00:00.000Z", "project_uuid": null, "chat_messages": [
  {"uuid": "g1", "parent_message_uuid": "00000000-0000-4000-8000-000000000000", "sender": "human", "index": 0, "created_at": "2026-06-01T10:00:01.000Z", "text": "Week one question", "attachments": [], "files": []},
  {"uuid": "g2", "parent_message_uuid": "g1", "sender": "assistant", "index": 1, "created_at": "2026-06-01T10:00:02.000Z", "text": "Week one answer", "attachments": [], "files": []},
  {"uuid": "g3", "parent_message_uuid": "g2", "sender": "human", "index": 2, "created_at": "2026-06-08T10:00:03.000Z", "text": "Week two question", "attachments": [], "files": []},
  {"uuid": "g4", "parent_message_uuid": "g3", "sender": "assistant", "index": 3, "created_at": "2026-06-08T10:00:04.000Z", "text": "Week two answer", "attachments": [], "files": []}
]}]
"""


def test_folder_of_delta_files_ingests_growth_idempotently(tmp_path):
    d = tmp_path / "claude-chat"
    d.mkdir()
    # legacy baseline filename + a dated weekly delta of the SAME conversation, grown
    (d / "claude-export.json").write_text(_GROW_WEEK1, encoding="utf-8")
    (d / "claude-export-2026-06-15.json").write_text(_GROW_WEEK2, encoding="utf-8")
    # a foreign sibling that must NOT be picked up by the glob
    (d / "notbulk.json").write_text('{"foo": 1}', encoding="utf-8")

    log = EventLog(tmp_path / "t.db")
    summary = ingest_path(d, source="claude-chat", log=log, now=ING)

    assert summary.n_files == 2          # both claude-export*.json, not notbulk.json
    assert summary.n_new == 4            # g1,g2 once + g3,g4 from the grown delta
    assert summary.n_duplicate == 2      # g1,g2 re-seen across the two files, deduped

    evs = log.events_for_document(DOC_GROW)
    assert [e.content for e in evs] == [
        "Week one question", "Week one answer", "Week two question", "Week two answer"]
    log.close()
