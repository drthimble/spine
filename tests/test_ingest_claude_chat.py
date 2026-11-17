# tests/test_ingest_claude_chat.py
from collections import Counter
from pathlib import Path

import pytest

from spine.normalizer.claude_chat import ClaudeChatNormalizer
from spine.branches import enumerate_branches
from spine.ingest import build_events, ingest_path
from spine.log import EventLog
from spine.normalizer import NORMALIZERS
from spine.schema import compute_document_id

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


# --- incremental export: a folder of dated delta files ingests idempotently ---

DOC_GROW = compute_document_id("claude-chat", "cccccccc-cccc-cccc-cccc-cccccccccccc")

_GROW_WEEK1 = """\
[{"uuid": "cccccccc-cccc-cccc-cccc-cccccccccccc", "name": "Growing chat", "created_at": "2026-06-01T10:00:00.000Z", "project_uuid": null, "chat_messages": [
  {"uuid": "g1", "parent_message_uuid": "00000000-0000-4000-8000-000000000000", "sender": "human", "index": 0, "created_at": "2026-06-01T10:00:01.000Z", "text": "Week one question", "content": [{"type": "text", "text": "Week one question"}], "attachments": [], "files": []},
  {"uuid": "g2", "parent_message_uuid": "g1", "sender": "assistant", "index": 1, "created_at": "2026-06-01T10:00:02.000Z", "text": "Week one answer", "content": [{"type": "text", "text": "Week one answer"}], "attachments": [], "files": []}
]}]
"""

_GROW_WEEK2 = """\
[{"uuid": "cccccccc-cccc-cccc-cccc-cccccccccccc", "name": "Growing chat", "created_at": "2026-06-01T10:00:00.000Z", "project_uuid": null, "chat_messages": [
  {"uuid": "g1", "parent_message_uuid": "00000000-0000-4000-8000-000000000000", "sender": "human", "index": 0, "created_at": "2026-06-01T10:00:01.000Z", "text": "Week one question", "content": [{"type": "text", "text": "Week one question"}], "attachments": [], "files": []},
  {"uuid": "g2", "parent_message_uuid": "g1", "sender": "assistant", "index": 1, "created_at": "2026-06-01T10:00:02.000Z", "text": "Week one answer", "content": [{"type": "text", "text": "Week one answer"}], "attachments": [], "files": []},
  {"uuid": "g3", "parent_message_uuid": "g2", "sender": "human", "index": 2, "created_at": "2026-06-08T10:00:03.000Z", "text": "Week two question", "content": [{"type": "text", "text": "Week two question"}], "attachments": [], "files": []},
  {"uuid": "g4", "parent_message_uuid": "g3", "sender": "assistant", "index": 3, "created_at": "2026-06-08T10:00:04.000Z", "text": "Week two answer", "content": [{"type": "text", "text": "Week two answer"}], "attachments": [], "files": []}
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


# --- switching between the official export and the console fetch ---------------

DOC_E = compute_document_id("claude-chat", "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee")
# the two branches as read: the attachments right after their prompt (b1) or, for the
# text-less prompt b3, after the answer it hangs on (b2); b5 regenerates the answer to b1
TRUNK_E = ["Compare these two files", "FILE A BODY", "FILE B BODY", "Part one\n\nPart two",
           "LOG BODY", "Read the log"]
FORK_E = ["Compare these two files", "FILE A BODY", "FILE B BODY", "Regenerated answer"]


@pytest.fixture
def ingest_as(monkeypatch):
    """ingest(log, name, way): ingest a blocks fixture the console way or the export way. The
    export side is, until its own normalizer exists, the console parser without the attachments
    check (the official export has no `attachments` field)."""
    export = ClaudeChatNormalizer()
    export.require_attachments_field = False

    def ingest(log, name, way):
        with monkeypatch.context() as m:
            if way == "export":
                m.setitem(NORMALIZERS, "claude-chat", export)
            return ingest_path(FIX / name, source="claude-chat", log=log, now=ING)
    return ingest


def _forks_and_branches(log):
    """The fork_doc_ids of the blocks chat and its branches as contents, trunk first."""
    branches = enumerate_branches(log.events_for_document(DOC_E))
    assert branches[0].fork_doc_id == DOC_E                  # the oldest answer is the trunk
    return {b.fork_doc_id for b in branches}, [[t.content for t in b.turns] for b in branches]


def test_export_then_console_adds_only_attachments_and_keeps_fork_doc_ids(
        tmp_path, ingest_as, close_after):
    log = close_after(EventLog(tmp_path / "t.db"))
    first = ingest_as(log, "blocks_export.json", "export")
    assert (first.n_new, first.n_rejected) == (4, 0)        # b1, b2, b4, b5; b3 has no text
    before = {e.id for e in log.events_for_document(DOC_E)}
    forks_before, _ = _forks_and_branches(log)
    assert len(forks_before) == 2

    second = ingest_as(log, "blocks.json", "console")
    assert (second.n_new, second.n_duplicate, second.n_rejected) == (3, 4, 0)
    added = [e for e in log.events_for_document(DOC_E) if e.id not in before]
    assert sorted(e.content for e in added) == ["FILE A BODY", "FILE B BODY", "LOG BODY"]
    assert all(e.meta.get("attachment") is True for e in added)
    forks_after, branches = _forks_and_branches(log)
    assert forks_after == forks_before
    assert branches == [TRUNK_E, FORK_E]                     # attachments right after their prompt


def test_console_then_export_adds_nothing(tmp_path, ingest_as, close_after):
    log = close_after(EventLog(tmp_path / "t.db"))
    first = ingest_as(log, "blocks.json", "console")
    assert (first.n_new, first.n_rejected) == (7, 0)
    forks_before, _ = _forks_and_branches(log)
    assert len(forks_before) == 2

    second = ingest_as(log, "blocks_export.json", "export")
    assert (second.n_new, second.n_duplicate, second.n_rejected) == (0, 4, 0)
    forks_after, branches = _forks_and_branches(log)
    assert forks_after == forks_before
    assert branches == [TRUNK_E, FORK_E]
