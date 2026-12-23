# tests/test_log_deletions.py
import sqlite3
from pathlib import Path

import pytest

from spine.log import DeletedDocument, EventLog
from tests.helpers import ingest_copy, make_event

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
ING = "2026-06-06T00:00:00+00:00"
DEL_AT = "2026-11-11T00:00:00+00:00"


def test_purge_removes_only_the_listed_document(tmp_path):
    log = EventLog(tmp_path / "db")
    log.append([make_event("perplexity:a", "x"), make_event("perplexity:b", "y")])
    log.mark_deleted("perplexity:a", ["perplexity:a"], DEL_AT)
    assert log.purge_document("perplexity:a") == 1
    assert log.events_for_document("perplexity:a") == []
    assert len(log.events_for_document("perplexity:b")) == 1
    log.close()


def test_knows_a_chat_with_events_and_a_deleted_one(tmp_path):
    """A chat is known while the SSOT has an event of it and, once purged, as long as it is on
    the delete list; any other id is another instance's."""
    log = EventLog(tmp_path / "db")
    log.append([make_event("perplexity:a", "x")])
    assert log.knows("perplexity:a") and not log.knows("perplexity:b")
    log.mark_deleted("perplexity:a", ["perplexity:a"], DEL_AT)
    log.purge_document("perplexity:a")
    assert log.knows("perplexity:a")
    log.close()


def test_purge_unlisted_document_raises(tmp_path):
    log = EventLog(tmp_path / "db")
    log.append([make_event("perplexity:a", "x")])
    with pytest.raises(sqlite3.IntegrityError):
        log.purge_document("perplexity:a")
    assert len(log.events_for_document("perplexity:a")) == 1
    # The failed DELETE must not leave the write lock held: other connections on the same
    # file (e.g. CursorStore) still write.
    other = sqlite3.connect(str(tmp_path / "db"), timeout=0)
    other.execute("CREATE TABLE probe (x)")
    other.commit()
    other.close()
    log.close()


def test_append_skips_events_of_deleted_document(tmp_path):
    log = EventLog(tmp_path / "db")
    log.mark_deleted("perplexity:a", ["perplexity:a"], DEL_AT)
    assert log.append([make_event("perplexity:a", "x")]) == 0
    assert log.events_for_document("perplexity:a") == []
    # Events of other chats in the same batch still land.
    assert log.append([make_event("perplexity:a", "z"), make_event("perplexity:b", "y")]) == 1
    assert log.document_ids() == ["perplexity:b"]
    log.close()


def test_mark_deleted_is_idempotent_keeps_first(tmp_path):
    log = EventLog(tmp_path / "db")
    log.mark_deleted("perplexity:a", ["perplexity:a", "perplexity:a#2"], DEL_AT)
    log.mark_deleted("perplexity:a", ["perplexity:a"], "2026-11-12T00:00:00+00:00")
    assert log.get_deleted("perplexity:a") == DeletedDocument(
        "perplexity:a", ("perplexity:a", "perplexity:a#2"), DEL_AT)
    assert log.deleted_documents() == [log.get_deleted("perplexity:a")]
    log.close()


def test_get_and_is_deleted_for_unlisted_document(tmp_path):
    log = EventLog(tmp_path / "db")
    assert log.get_deleted("perplexity:a") is None
    assert log.is_deleted("perplexity:a") is False
    log.mark_deleted("perplexity:a", ["perplexity:a"], DEL_AT)
    assert log.is_deleted("perplexity:a") is True
    log.close()


def test_deleted_documents_sorted_by_deleted_at_then_document_id(tmp_path):
    log = EventLog(tmp_path / "db")
    log.mark_deleted("perplexity:c", ["perplexity:c"], "2026-11-12T00:00:00+00:00")
    log.mark_deleted("perplexity:b", ["perplexity:b"], DEL_AT)
    log.mark_deleted("perplexity:a", ["perplexity:a"], DEL_AT)
    assert [d.document_id for d in log.deleted_documents()] == [
        "perplexity:a", "perplexity:b", "perplexity:c"]
    log.close()


def test_offsets_not_reused_after_purge(tmp_path):
    log = EventLog(tmp_path / "db")
    log.append([make_event("perplexity:a", "x"), make_event("perplexity:b", "y")])
    old_max = log.stats()["max_offset"]
    log.mark_deleted("perplexity:b", ["perplexity:b"], DEL_AT)
    log.purge_document("perplexity:b")
    log.append([make_event("perplexity:c", "z")])
    (c_offset,) = [r[0] for r in log._con.execute(
        "SELECT offset FROM events WHERE document_id = 'perplexity:c'")]
    assert c_offset > old_max
    log.close()


def test_ingest_skips_deleted_chat_even_when_grown(tmp_path):
    log = EventLog(tmp_path / "db")
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    log.mark_deleted(doc, [doc], ING)
    log.purge_document(doc)
    s = ingest_copy(FIX / GROW, source="perplexity", log=log, now=ING)
    assert s.n_new == 0 and s.n_deleted > 0 and s.n_duplicate == 0
    assert log.events_for_document(doc) == []
    log.close()


def test_a_readonly_log_without_the_delete_list_has_no_deleted_chat(tmp_path):
    """A read-only EventLog creates nothing (connect's readonly): on an SSOT without the
    deleted_documents table no chat is deleted, as connect reads a missing table as empty."""
    db = tmp_path / "db"
    EventLog(db).close()
    con = sqlite3.connect(db)
    con.executescript("DROP TRIGGER events_delete_only_listed; DROP TABLE deleted_documents;")
    con.close()
    log = EventLog(db, readonly=True)
    try:
        assert log.is_deleted("perplexity:a") is False
    finally:
        log.close()
