# tests/test_ingest_claude_chat.py
import json
import sqlite3
from collections import Counter
from pathlib import Path

import pytest

from spine.normalizer.claude_chat import ROOT_SENTINEL, ClaudeChatNormalizer
from spine.branches import enumerate_branches
from spine.ingest import build_events, ingest_path
from spine.log import EventLog
from spine.schema import compute_document_id
from tests.helpers import copy_to, export_zip, raising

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
def ingest_as(tmp_path):
    """ingest(log, name, way): ingest a blocks fixture the console way (a copy of it as
    `claude-chat`) or the export way (a zip holding it as conversations.json, as
    `claude-chat-export`)."""
    def ingest(log, name, way):
        if way == "export":
            path = export_zip(tmp_path, ("conversations.json", (FIX / name).read_bytes()))
            return ingest_path(path, source="claude-chat-export", log=log, now=ING)
        return ingest_path(copy_to(tmp_path, FIX / name), source="claude-chat", log=log,
                           now=ING)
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


@pytest.mark.parametrize("first, second", [("export", "script"), ("script", "export")])
def test_an_attachment_comes_the_same_both_ways(tmp_path, close_after, first, second):
    # As both gave the same chat on 2026-12-25: the export has a `document` block, which only
    # refers to the file, and the attachment without an id and a time.
    message = {"uuid": "m", "parent_message_uuid": ROOT_SENTINEL, "sender": "human",
               "created_at": "2026-12-25T11:14:00Z"}
    text = {"type": "text", "text": "What is this?"}
    attachment = {"file_name": "tags.txt", "file_size": 4, "file_type": "text/plain",
                  "extracted_content": "ai\n"}
    ways = {
        "export": {"account": {"uuid": "acc"}, "chat_messages": [{
            **message, "attachments": [attachment],
            "files": [{"file_uuid": "f", "file_name": "tags.txt"}],
            "content": [{"type": "document", "title": "tags.txt", "file_uuid": "f"}, text]}]},
        "script": {"spine": {"version": "1", "account": "acc", "organization": "org"},
                   "chat_messages": [{**message, "files": [], "content": [text], "attachments": [
                       {**attachment, "id": "a", "created_at": "2026-12-25T11:13:59Z"}]}]}}
    log = close_after(EventLog(tmp_path / "t.db"))
    new = []
    for n, way in enumerate((first, second)):
        path = tmp_path / f"conversations-{n}.json"
        path.write_text(json.dumps([{"uuid": "c", "name": "T", **ways[way]}]), encoding="utf-8")
        summary = ingest_path(path, source="claude-chat", log=log, now=ING)
        assert summary.rejected == []
        new.append(summary.n_new)
    assert new == [2, 0]
    [branch] = enumerate_branches(log.events_for_document(compute_document_id("claude-chat", "c")))
    assert [turn.content for turn in branch.turns] == ["What is this?", "ai\n"]


# --- the state of each chat the console script fetched ------------------------------------

STATE = "2026-12-01T10:00:00.123456Z"


def _console_file(folder, *chats, name="claude-export-2026-12-25.json") -> Path:
    """A download of the console script: each of `chats` as (uuid, version or None for a chat
    without the script's field, the text of its one message or None for a chat without one)."""
    data = []
    for uuid, version, text in chats:
        chat = {"uuid": uuid, "name": "T", "updated_at": "of the single fetch", "chat_messages": [
            {"uuid": f"m-{uuid}", "parent_message_uuid": ROOT_SENTINEL, "sender": "human",
             "created_at": STATE, "attachments": [], "content": [{"type": "text", "text": text}]}]
            if text else []}
        if version is not None:
            chat["spine"] = {"version": version, "account": "acc", "organization": "org"}
        data.append(chat)
    path = folder / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_ingest_notes_the_state_of_each_fetched_chat(tmp_path, close_after):
    # As the script listed it. A chat on the delete list and one without a text count as fetched
    # too: they would be fetched again each time otherwise.
    log = close_after(EventLog(tmp_path / "t.db"))
    log.mark_deleted(compute_document_id("claude-chat", "gone"), [], ING)
    path = _console_file(tmp_path, ("a", STATE, "Hi"), ("gone", STATE, "Hi"),
                         ("empty", STATE, None))
    assert ingest_path(path, source="claude-chat", log=log, now=ING).n_new == 1
    assert log.fetched("claude-chat") == {"a": STATE, "gone": STATE, "empty": STATE}
    ingest_path(_console_file(tmp_path, ("a", "later", "Hi")), source="claude-chat", log=log,
                now=ING)
    assert log.fetched("claude-chat")["a"] == "later"
    assert log.fetched("chatgpt") == {}


def test_a_file_of_chats_without_a_text_is_taken(tmp_path, close_after):
    log = close_after(EventLog(tmp_path / "t.db"))
    path = _console_file(tmp_path, ("empty", STATE, None))
    summary = ingest_path(path, source="claude-chat", log=log, now=ING)
    assert (summary.n_rejected, summary.n_removed, path.exists()) == (0, 1, False)
    assert log.fetched("claude-chat") == {"empty": STATE}


def test_only_the_scripts_own_field_counts_as_fetched(tmp_path, ingest_as, close_after):
    # The official export may lack attachments, whatever fields it has: the script is to fetch
    # its chats once more. A field of another shape counts for nothing.
    log = close_after(EventLog(tmp_path / "t.db"))
    ingest_as(log, "blocks_export.json", "export")
    ingest_path(_console_file(tmp_path, ("a", None, "Hi"), ("b", 7, "Hi")), source="claude-chat",
                log=log, now=ING)
    assert log.fetched("claude-chat") == {}


@pytest.mark.parametrize("content", [[], [{"type": "text", "body": "Hi"}]])
def test_a_text_the_blocks_do_not_have_rejects_the_file(tmp_path, close_after, content):
    # claude.ai's format changed: taken as chats without a text they would count as fetched and
    # never come again.
    log = close_after(EventLog(tmp_path / "t.db"))
    path = _console_file(tmp_path, ("a", STATE, "Hi"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data[0]["chat_messages"][0].update(text="Hi", content=content)
    path.write_text(json.dumps(data), encoding="utf-8")
    summary = ingest_path(path, source="claude-chat", log=log, now=ING)
    assert "1 messages have a text but no text block" in summary.rejected[0][1]
    assert path.exists() and log.fetched("claude-chat") == {}


def test_a_message_of_tools_alone_is_no_change_of_the_format(tmp_path, close_after):
    # Its `text` holds a placeholder for them.
    log = close_after(EventLog(tmp_path / "t.db"))
    path = _console_file(tmp_path, ("a", STATE, "Hi"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data[0]["chat_messages"][0].update(
        text="This block is not supported on your current device yet.",
        content=[{"type": "tool_use"}, {"type": "tool_result"}])
    path.write_text(json.dumps(data), encoding="utf-8")
    assert ingest_path(path, source="claude-chat", log=log, now=ING).n_rejected == 0
    assert log.fetched("claude-chat") == {"a": STATE}


def test_a_rejected_file_notes_nothing(tmp_path, close_after):
    log = close_after(EventLog(tmp_path / "t.db"))
    path = _console_file(tmp_path, ("a", STATE, "Hi"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data[0]["chat_messages"][0]["sender"] = "robot"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert ingest_path(path, source="claude-chat", log=log, now=ING).n_rejected == 1
    assert log.fetched("claude-chat") == {}


def test_a_state_that_cannot_be_noted_keeps_the_file(tmp_path, close_after, monkeypatch):
    # The events are in by then; the file stays, so the next run notes the state.
    log = close_after(EventLog(tmp_path / "t.db"))
    path = _console_file(tmp_path, ("a", STATE, "Hi"))
    with monkeypatch.context() as m:
        m.setattr(EventLog, "note_fetched", raising(sqlite3.OperationalError("disk I/O error")))
        with pytest.raises(sqlite3.OperationalError):
            ingest_path(path, source="claude-chat", log=log, now=ING)
    assert path.exists() and log.stats()["count"] == 1
    assert ingest_path(path, source="claude-chat", log=log, now=ING).n_duplicate == 1
    assert log.fetched("claude-chat") == {"a": STATE} and not path.exists()


# --- the official export: zips of conversations.json --------------------------------------


def _blocks_export_with(change) -> bytes:
    """blocks_export.json as bytes, after `change(data)`."""
    data = json.loads((FIX / "blocks_export.json").read_text(encoding="utf-8"))
    change(data)
    return json.dumps(data).encode("utf-8")


def _ingest_export(tmp_path, path):
    log = EventLog(tmp_path / "t.db")
    try:
        return ingest_path(path, source="claude-chat-export", log=log, now=ING), \
            log.events_for_document(DOC_E)
    finally:
        log.close()


def test_export_rejects_non_zip(tmp_path):
    path = tmp_path / "conversations-000.zip"
    path.write_bytes((FIX / "blocks_export.json").read_bytes())
    summary, _ = _ingest_export(tmp_path, path)
    assert summary.rejected == [(str(path), "not a zip file")]
    assert path.exists()


def test_export_rejects_zip_without_conversations_json(tmp_path):
    path = export_zip(tmp_path, ("other.json", b"[]"))
    summary, _ = _ingest_export(tmp_path, path)
    assert summary.rejected == [(str(path), "the zip holds no conversations.json")]


def test_export_rejects_nested_conversations_json_only(tmp_path):
    path = export_zip(tmp_path, ("sub/conversations.json",
                                 (FIX / "blocks_export.json").read_bytes()))
    summary, _ = _ingest_export(tmp_path, path)
    assert summary.rejected == [(str(path), "the zip holds no conversations.json")]


def test_export_rejects_two_conversations_json(tmp_path):
    data = (FIX / "blocks_export.json").read_bytes()
    path = export_zip(tmp_path, ("conversations.json", data), ("conversations.json", data))
    summary, events = _ingest_export(tmp_path, path)
    assert summary.rejected == [(str(path), "the zip holds more than one conversations.json")]
    assert events == []


def test_export_rejects_conversations_json_not_utf8(tmp_path):
    path = export_zip(tmp_path, ("conversations.json", "[\"Ärger\"]".encode("latin-1")))
    summary, _ = _ingest_export(tmp_path, path)
    assert summary.rejected == [(str(path), "conversations.json is not UTF-8")]


def test_export_ingest_skips_nothing_without_attachments_field(tmp_path):
    summary, events = _ingest_export(tmp_path, export_zip(tmp_path))
    assert (summary.n_files, summary.n_new, summary.n_rejected) == (1, 4, 0)
    assert [e.content for e in events] == ["Compare these two files", "Part one\n\nPart two",
                                           "Read the log", "Regenerated answer"]


def test_export_zip_is_removed_after_ingest(tmp_path):
    folder = tmp_path / "in"
    folder.mkdir()
    path = export_zip(folder)
    summary, events = _ingest_export(tmp_path, folder)
    assert not path.exists()
    assert (summary.n_new, summary.n_removed, summary.unremoved) == (4, 1, [])
    assert len(events) == 4


def test_export_zip_already_known_is_removed_too(tmp_path):
    folder = tmp_path / "in"
    folder.mkdir()
    log = EventLog(tmp_path / "t.db")
    first = ingest_path(export_zip(folder), source="claude-chat-export", log=log, now=ING)
    again = export_zip(folder, name="conversations-001.zip")
    second = ingest_path(folder, source="claude-chat-export", log=log, now=ING)
    log.close()
    assert (first.n_new, first.n_removed) == (4, 1)
    assert (second.n_files, second.n_new, second.n_duplicate, second.n_removed) == (1, 0, 4, 1)
    assert not again.exists()


def test_export_zip_of_a_deleted_chat_is_removed_too(tmp_path):
    log = EventLog(tmp_path / "t.db")
    log.mark_deleted(DOC_E, [], ING)
    path = export_zip(tmp_path)
    summary = ingest_path(path, source="claude-chat-export", log=log, now=ING)
    log.close()
    assert (summary.n_new, summary.n_deleted, summary.n_removed) == (0, 4, 1)
    assert not path.exists()


def test_rejected_export_zip_stays(tmp_path):
    def unknown_block(data):
        data[0]["chat_messages"][0]["content"].append({"type": "voice_note"})

    folder = tmp_path / "in"
    folder.mkdir()
    path = export_zip(folder, ("conversations.json", _blocks_export_with(unknown_block)))
    summary, events = _ingest_export(tmp_path, folder)
    assert (summary.n_rejected, summary.n_removed, events) == (1, 0, [])
    assert "voice_note" in summary.rejected[0][1]
    assert path.exists()


def _rename_chat_messages(data):
    """The drift the claude-chat normalizer must not skip quietly: `chat_messages` renamed."""
    for conv in data:
        conv["messages"] = conv.pop("chat_messages")


def test_drifted_export_zip_in_a_folder_is_rejected_not_skipped(tmp_path):
    folder = tmp_path / "in"
    folder.mkdir()
    path = export_zip(folder, ("conversations.json", _blocks_export_with(_rename_chat_messages)))
    summary, events = _ingest_export(tmp_path, folder)
    assert (summary.n_skipped, summary.n_rejected, summary.n_removed, events) == (0, 1, 0, [])
    assert "chat_messages" in summary.rejected[0][1]
    assert path.exists()


def test_drifted_console_file_in_a_folder_is_rejected_not_skipped(tmp_path):
    folder = tmp_path / "in"
    folder.mkdir()
    data = json.loads((FIX / "blocks.json").read_text(encoding="utf-8"))
    _rename_chat_messages(data)
    path = folder / "claude-export-x.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    log = EventLog(tmp_path / "t.db")
    summary = ingest_path(folder, source="claude-chat", log=log, now=ING)
    log.close()
    assert (summary.n_skipped, summary.n_rejected, summary.n_removed) == (0, 1, 0)
    assert "chat_messages" in summary.rejected[0][1]
    assert path.exists()


def test_export_zip_stays_when_the_append_fails(tmp_path, monkeypatch):
    path = export_zip(tmp_path)
    log = EventLog(tmp_path / "t.db")

    def append(events):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(log, "append", append)
    with pytest.raises(sqlite3.OperationalError):
        ingest_path(path, source="claude-chat-export", log=log, now=ING)
    log.close()
    assert path.exists()


def test_console_file_is_removed_after_ingest(tmp_path):
    folder = tmp_path / "in"
    folder.mkdir()
    path = folder / "claude-export-x.json"
    path.write_bytes((FIX / "blocks.json").read_bytes())
    log = EventLog(tmp_path / "t.db")
    summary = ingest_path(folder, source="claude-chat", log=log, now=ING)
    log.close()
    assert (summary.n_new, summary.n_removed) == (7, 1)
    assert not path.exists()


def test_claude_code_never_removes_its_files(tmp_path):
    log = EventLog(tmp_path / "t.db")
    code = copy_to(tmp_path, FIX.parent / "claude_code" / "linear.jsonl")
    s_code = ingest_path(code, source="claude-code", log=log, now=ING)
    log.close()
    assert (s_code.n_new, s_code.n_removed) == (4, 0)
    assert code.exists()


def test_unremovable_export_zip_is_reported_not_rejected(tmp_path, monkeypatch):
    path = export_zip(tmp_path)

    def unlink(self, missing_ok=False):
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(Path, "unlink", unlink)
    summary, events = _ingest_export(tmp_path, path)
    assert (summary.rejected, summary.n_rejected, summary.n_removed) == ([], 0, 0)
    assert summary.unremoved == [
        (str(path), f"PermissionError: [Errno 13] Permission denied: '{path}'")]
    assert len(events) == 4
    assert path.exists()
