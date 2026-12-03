# tests/test_delete.py
import json
from pathlib import Path

import pytest

from spine.approvals import Approval, ApprovalStore
from spine.delete import DeleteReport, delete_document
from spine.enrich.store import EnrichStore
from spine.log import DocumentInfo, EventLog
from spine.sink.cursor import CursorStore
from spine.sink.runner import SinkRunner
from tests.cli_helpers import hindsight_sink
from tests.enrich_helpers import put_enrichment
from tests.fakes import FailingDeleteSink, FakeSink, NoDeleteSink
from tests.helpers import ingest_copy, make_event

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
FORK = "Wie kann ich aus Perplexity meine Chats exportiere-3.md"   # forks GROW's 3rd round
LORA = "How Creating a LoRA for Image Generating AI Works.md"
ING = "2026-06-06T00:00:00+00:00"
LATER = "2026-11-12T00:00:00+00:00"


def _synced(tmp_path, *files):
    """Ingest the fixtures into a fresh SSOT and sync it into a FakeSink."""
    db = tmp_path / "t.db"
    log = EventLog(db)
    for name in files:
        ingest_copy(FIX / name, source="perplexity", log=log, now=ING)
    cursor = CursorStore(db)
    sink = FakeSink()
    SinkRunner(log, cursor, sink, provider="hindsight").sync()
    cursor.close()
    return log, sink


def test_delete_removes_every_branch_everywhere(tmp_path):
    log, sink = _synced(tmp_path, BASE, GROW, FORK)
    (doc,) = log.document_ids()
    r = delete_document(doc, log=log, sinks=[("hs", sink)], deleted_at=ING)
    assert isinstance(r, DeleteReport) and r.document_id == doc
    assert r.ok and len(r.branch_ids) == 2 and any("#" in b for b in r.branch_ids)
    assert r.sinks == {"hs": "deleted"}
    assert sorted(sink.deleted) == sorted(r.branch_ids) and sink.docs == {}
    assert r.n_events_purged == 8
    assert log.events_for_document(doc) == [] and log.is_deleted(doc)
    assert log.get_deleted(doc).branch_ids == r.branch_ids
    log.close()


def test_a_sink_that_kept_files_not_spines_names_them(tmp_path):
    """A wiki leaves the chat files a human adopted (WikiSink.last_kept): its deletion went
    through, and its status names the files kept."""
    log, sink = _synced(tmp_path, BASE)
    (doc,) = log.document_ids()

    class Keeping(FakeSink):
        last_kept = ()

        def delete(self, document_ids):
            super().delete(document_ids)
            self.last_kept = ("chats/2026/a.md", "chats/2026/b.md")

    keeping = Keeping()
    r = delete_document(doc, log=log, sinks=[("hs", sink), ("wiki", keeping)], deleted_at=ING)
    assert r.sinks == {"hs": "deleted",
                       "wiki": "deleted (kept, not spine's: chats/2026/a.md, chats/2026/b.md)"}
    assert r.ok and r.purged
    log.close()


def test_sink_without_delete_is_reported_unsupported(tmp_path):
    log, _ = _synced(tmp_path, BASE)
    (doc,) = log.document_ids()
    r = delete_document(doc, log=log, sinks=[("radar", NoDeleteSink())], deleted_at=ING)
    assert r.sinks == {"radar": "unsupported"} and r.ok
    assert log.events_for_document(doc) == []
    log.close()


def test_deleting_providers_are_the_sinks_that_can_delete():
    """DELETING_PROVIDERS, which `spine delete --sink` reads instead of building a sink, names
    exactly the providers whose sink class has the delete hook."""
    from spine.sink import DELETING_PROVIDERS, SINK_BUILDERS, HindsightSink, RadarSink, WikiSink
    from spine.sink.facts import FactsSink
    classes = {"hindsight": HindsightSink, "radar": RadarSink, "wiki": WikiSink,
               "facts": FactsSink}
    assert set(classes) == set(SINK_BUILDERS)
    assert DELETING_PROVIDERS == {p for p, cls in classes.items() if hasattr(cls, "delete")}


def test_one_failing_sink_does_not_stop_the_others(tmp_path):
    log, sink = _synced(tmp_path, BASE, GROW, FORK)
    (doc,) = log.document_ids()
    r = delete_document(doc, log=log, sinks=[("bad", FailingDeleteSink()), ("hs", sink)],
                        deleted_at=ING)
    assert r.sinks["bad"] == "failed: HTTP 500" and r.sinks["hs"] == "deleted"
    assert not r.ok
    assert sink.docs == {}
    log.close()


def test_rerun_after_sink_failure_uses_stored_branch_ids(tmp_path):
    log, sink = _synced(tmp_path, BASE, GROW, FORK)
    (doc,) = log.document_ids()
    first = delete_document(doc, log=log, sinks=[("hs", FailingDeleteSink())], deleted_at=ING)
    assert not first.ok and first.sinks["hs"].startswith("failed: ")
    assert sink.docs                       # the sink still holds the chat

    second = delete_document(doc, log=log, sinks=[("hs", sink)],
                             deleted_at="2026-11-12T00:00:00+00:00")
    assert second.ok and second.sinks == {"hs": "deleted"}
    assert second.branch_ids == first.branch_ids and len(second.branch_ids) == 2
    assert sorted(sink.deleted) == sorted(first.branch_ids) and sink.docs == {}
    assert log.get_deleted(doc).deleted_at == ING      # first entry wins
    log.close()


def _partly_deleted(tmp_path):
    """BASE and LORA synced, each with an enrichment and an approval for "team"; BASE deleted
    with a sink that fails. Returns (log, enrichments, approvals, base, lora, report)."""
    log, _ = _synced(tmp_path, BASE, LORA)
    base, lora = log.document_ids()
    db = tmp_path / "t.db"
    for d in (base, lora):
        put_enrichment(db, log, d)
    enrichments, approvals = EnrichStore(db), ApprovalStore(db)
    for d in (base, lora):
        approvals.set(Approval("team", d, "approved", "cfp", ING))
    report = delete_document(base, log=log, sinks=[("bad", FailingDeleteSink())], deleted_at=ING,
                             enrichments=enrichments, approvals=approvals)
    return log, enrichments, approvals, base, lora, report


def test_a_failing_sink_keeps_the_events_on_the_delete_list(tmp_path):
    log, enrichments, approvals, base, _, report = _partly_deleted(tmp_path)
    assert not report.ok and not report.purged and report.n_events_purged == 0
    assert report.sinks == {"bad": "failed: HTTP 500"}
    assert log.is_deleted(base) and len(log.events_for_document(base)) == 4
    assert enrichments.get(base) is not None
    assert approvals.get("team", base) is not None
    for store in (enrichments, approvals, log):
        store.close()


def test_a_rerun_after_the_failure_purges(tmp_path):
    log, enrichments, approvals, base, lora, _ = _partly_deleted(tmp_path)
    sink = FakeSink()
    report = delete_document(base, log=log, sinks=[("bad", sink)], deleted_at=LATER,
                             enrichments=enrichments, approvals=approvals)
    assert report.ok and report.purged and report.n_events_purged == 4
    assert report.sinks == {"bad": "deleted"} and sink.deleted == list(report.branch_ids)
    assert log.events_for_document(base) == [] and log.get_deleted(base).deleted_at == ING
    assert enrichments.get(base) is None and approvals.get("team", base) is None
    assert enrichments.get(lora) is not None and approvals.get("team", lora) is not None
    for store in (enrichments, approvals, log):
        store.close()


def test_not_every_sink_keeps_the_events(tmp_path):
    """A run that reached only some of the deleting sinks (--sink) removes nothing from the
    SSOT, even though every sink it reached deleted."""
    log, sink = _synced(tmp_path, BASE)
    (doc,) = log.document_ids()
    db = tmp_path / "t.db"
    put_enrichment(db, log, doc)
    enrichments, approvals = EnrichStore(db), ApprovalStore(db)
    approvals.set(Approval("team", doc, "approved", "cfp", ING))
    report = delete_document(doc, log=log, sinks=[("hs", sink)], deleted_at=ING,
                             enrichments=enrichments, approvals=approvals, every_sink=False)
    assert report.ok and report.sinks == {"hs": "deleted"} and sink.docs == {}
    assert not report.purged and report.n_events_purged == 0
    assert log.is_deleted(doc) and len(log.events_for_document(doc)) == 4
    assert enrichments.get(doc) is not None and approvals.get("team", doc) is not None
    for store in (enrichments, approvals, log):
        store.close()


def test_sync_and_enrich_skip_a_listed_chat_with_events(tmp_path):
    from spine import approval_view
    from spine.config import load_config
    from spine.enrich.enricher import Enricher
    from tests.fakes import FakeChatClient
    from spine.enrich.runner import EnrichRunner
    from tests.enrich_helpers import TAGS, valid_result
    log, enrichments, approvals, base, lora, _ = _partly_deleted(tmp_path)
    db = tmp_path / "t.db"
    for d in (base, lora):
        enrichments.forget(d)                    # both would be enriched again
        approvals.forget(d)                      # both would be open for "team"
    # A fresh sink gets every chat sync delivers: LORA, not the listed BASE.
    cursor = CursorStore(db)
    fresh = FakeSink()
    SinkRunner(log, cursor, fresh, provider="hindsight").replay()
    assert set(fresh.docs) == {lora}
    cursor.close()
    # The enrichment selects LORA alone.
    client = FakeChatClient([json.dumps(valid_result())])
    summary = EnrichRunner(log, enrichments, Enricher(client, TAGS)).run(LATER)
    assert summary.n_total == 1 and enrichments.get(lora) is not None
    assert enrichments.get(base) is None
    # The approvals list LORA alone.
    toml = tmp_path / "spine.toml"
    toml.write_text(f'db = "{db}"\n' + hindsight_sink("team", "team") + 'approval = "manual"\n',
                    encoding="utf-8")
    chats = approval_view.list_chats(load_config(toml), "team", db)
    assert [chat.document_id for chat in chats] == [lora]
    for store in (enrichments, approvals, log):
        store.close()


def test_unknown_document_raises_lookup_error(tmp_path):
    log, sink = _synced(tmp_path, BASE)
    with pytest.raises(LookupError, match="unknown document: perplexity:nope"):
        delete_document("perplexity:nope", log=log, sinks=[("hs", sink)], deleted_at=ING)
    assert not log.is_deleted("perplexity:nope") and sink.deleted == []
    log.close()


def test_v1_database_fails_loudly(tmp_path):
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
    assert store.get(doc) is None and store.tags(doc) == ()
    assert store.get(other) == kept
    store.close()
    log.close()


def test_delete_forgets_the_chats_facts(tmp_path):
    """The facts of a deleted chat leave the facts inbox, settled or not, with the proposals
    they are part of; another chat's fact on such a proposal goes back to be routed again. Not
    while the chat stays on the delete list."""
    from spine.facts.store import Fact, FactStore

    def fact(doc, key):
        return Fact(doc, "2026-11-30", "homelab", "port", key, "1", "mini", "confirmed",
                    "observed")
    log, sink = _synced(tmp_path, BASE, LORA)
    doc, other = log.document_ids()
    facts = FactStore(tmp_path / "t.db")
    for f in (fact(doc, "a"), fact(other, "b"), fact(doc, "c")):
        facts.put("facts", f)
    by_key = {e.fact.key: e.id for e in facts.unassigned("facts")}
    pid = facts.add_proposal("facts", "p.md", "change", "o", "n", "r",
                             [by_key["a"], by_key["b"]], when=ING)
    facts.settle("facts", [by_key["c"]], "same")
    delete_document(doc, log=log, sinks=[("bad", FailingDeleteSink())], deleted_at=ING,
                    facts=facts)
    assert facts.get("facts", pid) is not None                      # not purged: kept
    delete_document(doc, log=log, sinks=[("hs", sink)], deleted_at=ING, facts=facts)
    assert facts.get("facts", pid) is None and facts.count("facts") == 0
    assert [e.fact.key for e in facts.unassigned("facts")] == ["b"]
    assert facts.inbox_count("facts") == 1
    assert facts.put("facts", fact(doc, "c"))         # its tombstone went with it
    facts.close()
    log.close()

# --- document overview (spine docs) ---------------------------------------------------------


def _ev(doc, content, ts, prev=None, meta=None, source="perplexity"):
    return make_event(doc, content, prev, ts=ts, meta=meta, source=source, ingested_at=ING)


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
