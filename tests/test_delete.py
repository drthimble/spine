# tests/test_delete.py
from pathlib import Path

import pytest

from spine.approvals import Approval, ApprovalStore
from spine.delete import DeleteReport, delete_document
from spine.enrich.store import EnrichStore
from spine.ingest import ingest_path
from spine.log import DocumentInfo, EventLog
from spine.schema import RawEvent, finalize
from spine.sink.base import FakeSink
from spine.sink.cursor import CursorStore
from spine.sink.runner import SinkRunner
from tests.enrich_helpers import put_enrichment

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
FORK = "Wie kann ich aus Perplexity meine Chats exportiere-3.md"   # forks GROW's 3rd round
LORA = "How Creating a LoRA for Image Generating AI Works.md"
ING = "2026-06-06T00:00:00+00:00"


def _synced(tmp_path, *files):
    """Ingest the fixtures into a fresh SSOT and sync it into a FakeSink."""
    db = tmp_path / "t.db"
    log = EventLog(db)
    for name in files:
        ingest_path(FIX / name, source="perplexity", log=log, now=ING)
    cursor = CursorStore(db)
    sink = FakeSink()
    SinkRunner(log, cursor, sink, sink_name="hindsight").sync()
    cursor.close()
    return log, sink


class _NoDeleteSink:
    """A sink without the optional delete hook (like RadarSink)."""
    namespace = ""

    def upsert(self, doc, *, async_=False):
        pass


class _FailingSink:
    namespace = ""

    def upsert(self, doc, *, async_=False):
        pass

    def delete(self, document_ids):
        raise RuntimeError("HTTP 500")


def test_delete_removes_every_branch_everywhere(tmp_path):
    log, sink = _synced(tmp_path, BASE, GROW, FORK)
    (doc,) = log.document_ids()
    r = delete_document(doc, log=log, sinks=[("hs", sink)], deleted_at=ING)
    assert isinstance(r, DeleteReport) and r.document_id == doc
    assert r.ok and len(r.branch_ids) == 2 and any("#" in b for b in r.branch_ids)
    assert r.sinks == {"hs": "deleted"}
    assert sorted(sink.deleted) == sorted(r.branch_ids) and sink.docs == {}
    assert r.n_events_purged > 0
    assert log.events_for_document(doc) == [] and log.is_deleted(doc)
    assert log.get_deleted(doc).branch_ids == r.branch_ids
    log.close()


def test_sink_without_delete_is_reported_unsupported(tmp_path):
    log, _ = _synced(tmp_path, BASE)
    (doc,) = log.document_ids()
    r = delete_document(doc, log=log, sinks=[("radar", _NoDeleteSink())], deleted_at=ING)
    assert r.sinks == {"radar": "unsupported"} and r.ok
    assert log.events_for_document(doc) == []
    log.close()


def test_deleting_providers_are_the_sinks_that_can_delete():
    """DELETING_PROVIDERS, which `spine delete --sink` reads instead of building a sink, names
    exactly the providers whose sink class has the delete hook."""
    from spine.sink import DELETING_PROVIDERS, SINK_BUILDERS, HindsightSink, RadarSink, WikiSink
    classes = {"hindsight": HindsightSink, "radar": RadarSink, "wiki": WikiSink}
    assert set(classes) == set(SINK_BUILDERS)
    assert DELETING_PROVIDERS == {p for p, cls in classes.items() if hasattr(cls, "delete")}


def test_one_failing_sink_does_not_stop_the_others(tmp_path):
    log, sink = _synced(tmp_path, BASE, GROW, FORK)
    (doc,) = log.document_ids()
    r = delete_document(doc, log=log, sinks=[("bad", _FailingSink()), ("hs", sink)],
                        deleted_at=ING)
    assert r.sinks["bad"] == "failed: HTTP 500" and r.sinks["hs"] == "deleted"
    assert not r.ok
    assert sink.docs == {}
    log.close()


def test_rerun_after_sink_failure_uses_stored_branch_ids(tmp_path):     # Review Focus 2
    log, sink = _synced(tmp_path, BASE, GROW, FORK)
    (doc,) = log.document_ids()
    first = delete_document(doc, log=log, sinks=[("hs", _FailingSink())], deleted_at=ING)
    assert not first.ok and first.sinks["hs"].startswith("failed: ")
    assert first.n_events_purged > 0 and log.events_for_document(doc) == []
    assert sink.docs                       # the sink still holds the chat

    second = delete_document(doc, log=log, sinks=[("hs", sink)],
                             deleted_at="2026-11-12T00:00:00+00:00")
    assert second.ok and second.sinks == {"hs": "deleted"}
    assert second.branch_ids == first.branch_ids and len(second.branch_ids) == 2
    assert second.n_events_purged == 0
    assert sorted(sink.deleted) == sorted(first.branch_ids) and sink.docs == {}
    assert log.get_deleted(doc).deleted_at == ING      # first entry wins
    log.close()


def test_unknown_document_raises_lookup_error(tmp_path):
    log, sink = _synced(tmp_path, BASE)
    with pytest.raises(LookupError, match="unknown document: perplexity:nope"):
        delete_document("perplexity:nope", log=log, sinks=[("hs", sink)], deleted_at=ING)
    assert not log.is_deleted("perplexity:nope") and sink.deleted == []
    log.close()


def test_v1_database_fails_loudly(tmp_path):                            # Review Focus 4
    log, sink = _synced(tmp_path, BASE)
    (doc,) = log.document_ids()
    # A V1 SSOT opened with V2 code still carries the old unconditional trigger.
    log._con.execute("CREATE TRIGGER events_no_delete BEFORE DELETE ON events "
                     "BEGIN SELECT RAISE(ABORT, 'x'); END;")
    log._con.commit()
    with pytest.raises(RuntimeError, match="fresh V2 database"):
        delete_document(doc, log=log, sinks=[("hs", sink)], deleted_at=ING)
    # Refused before anything is touched: no sink call, not listed, nothing purged.
    assert sink.deleted == [] and doc in sink.docs
    assert not log.is_deleted(doc)
    assert len(log.events_for_document(doc)) == 4
    log.close()


def test_delete_forgets_the_approvals_of_the_chat(tmp_path):
    log, sink = _synced(tmp_path, BASE, LORA)
    store = ApprovalStore(tmp_path / "t.db")
    doc, other = log.document_ids()
    for d in (doc, other):
        store.set(Approval("team", d, "approved", "cfp", ING))
    delete_document(doc, log=log, sinks=[("hs", sink)], deleted_at=ING, approvals=store)
    assert store.get("team", doc) is None
    assert store.get("team", other) == Approval("team", other, "approved", "cfp", ING)
    store.close()
    log.close()


def test_delete_forgets_the_chats_enrichment(tmp_path):
    log, sink = _synced(tmp_path, BASE, LORA)
    doc, other = log.document_ids()
    put_enrichment(tmp_path / "t.db", log, doc)
    kept = put_enrichment(tmp_path / "t.db", log, other)
    store = EnrichStore(tmp_path / "t.db")
    delete_document(doc, log=log, sinks=[("hs", sink)], deleted_at=ING, enrichments=store)
    assert store.get(doc) is None and store.areas(doc) == ()
    assert store.get(other) == kept
    store.close()
    log.close()


# --- document overview (spine docs) ---------------------------------------------------------

def _ev(doc, content, ts, prev=None, meta=None, source="perplexity"):
    return finalize(RawEvent(source, doc, "user", content, ts, "original", meta or {}),
                    prev_id=prev, ingested_at=ING)


def _overview_log(tmp_path):
    log = EventLog(tmp_path / "o.db")
    a1 = _ev("perplexity:a", "first turn", "2026-01-01T00:00:00+00:00",
             meta={"title": "Garden Planning"})
    a2 = _ev("perplexity:a", "second turn", "2026-03-01T00:00:00+00:00", prev=a1.id)
    long_text = "Line one\nline two " + "x" * 80
    b1 = _ev("claude-code:b", long_text, "2026-02-01T00:00:00+00:00", source="claude-code")
    c1 = _ev("chatgpt:c", "hello", "2026-04-01T00:00:00+00:00", meta={"title": ""},
             source="chatgpt")
    log.append([a1, a2, b1, c1])
    return log


def test_document_overview_lists_newest_first_with_titles(tmp_path):
    log = _overview_log(tmp_path)
    infos = log.document_overview()
    assert [i.document_id for i in infos] == ["chatgpt:c", "perplexity:a", "claude-code:b"]
    a = infos[1]
    assert a == DocumentInfo("perplexity:a", "perplexity", "Garden Planning", 2,
                             "2026-03-01T00:00:00+00:00")
    # No (or an empty) title: the first 60 characters of the first event, on one line.
    assert infos[2].title == ("Line one line two " + "x" * 80)[:60]
    assert infos[0].title == "hello"
    log.close()


def test_document_overview_match_and_source(tmp_path):
    log = _overview_log(tmp_path)
    assert [i.document_id for i in log.document_overview(match="garden")] == ["perplexity:a"]
    assert [i.document_id for i in log.document_overview(match="CODE:B")] == ["claude-code:b"]
    assert [i.document_id for i in log.document_overview(source="chatgpt")] == ["chatgpt:c"]
    assert log.document_overview(match="garden", source="chatgpt") == []
    log.close()
