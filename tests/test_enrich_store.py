import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from spine.enrich.schema import ENRICH_VERSION
from spine.enrich.store import EnrichStore, Enrichment, enriched_before, is_current
from spine.log import EventLog, content_fingerprint
from tests.enrich_helpers import put_enrichment, stored_enrichments, valid_result
from tests.helpers import ingest_copy

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
LORA = "How Creating a LoRA for Image Generating AI Works.md"
ING = "2026-06-06T00:00:00+00:00"


def _enrichment(document_id="perplexity:a", **overrides) -> Enrichment:
    fields = dict(document_id=document_id, content_fp="cfp", enrich_version=ENRICH_VERSION,
                  chat_date=ING, model="m1", enriched_at="2026-11-11T00:00:00+00:00", parts=1,
                  input_tokens=None, output_tokens=None, seconds=12.5,
                  result=valid_result(tags=["homelab"], title="Ports", topics=[]))
    fields.update(overrides)
    return Enrichment(**fields)


def _ssot(tmp_path):
    """A fresh SSOT holding BASE and LORA; returns (db, log, [base, lora])."""
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (base,) = log.document_ids()
    ingest_copy(FIX / LORA, source="perplexity", log=log, now=ING)
    (lora,) = set(log.document_ids()) - {base}
    return db, log, [base, lora]


def test_put_get_roundtrip_and_replace(tmp_path):
    store = EnrichStore(tmp_path / "t.db")
    assert store.get("perplexity:a") is None
    first = _enrichment()
    store.put(first)
    store.close()

    store = EnrichStore(tmp_path / "t.db")                 # survives reopening the file
    got = store.get("perplexity:a")
    assert got == first and got.input_tokens is None and got.output_tokens is None
    assert got.tags == ("homelab",) and got.title == "Ports"

    second = _enrichment(content_fp="cfp2", model="m2", parts=3, input_tokens=900,
                         output_tokens=90, seconds=0.25,
                         result=valid_result(tags=["ai", "homelab"], title="Ü", topics=[]))
    store.put(second)                                      # replaces, no second row
    store.put(_enrichment("perplexity:0"))
    assert store.get("perplexity:a") == second
    assert store.get("perplexity:a").title == "Ü"
    assert [e.document_id for e in stored_enrichments(tmp_path / "t.db")] == ["perplexity:0", "perplexity:a"]
    store.close()


def test_is_current_needs_fingerprint_and_version(tmp_path):
    db, log, (base, lora) = _ssot(tmp_path)
    fp = content_fingerprint(log.event_ids_for_document(base))
    e = put_enrichment(db, log, base)
    assert e.content_fp == fp and e.enrich_version == ENRICH_VERSION
    assert is_current(e, fp)
    assert not is_current(None, fp)
    assert not is_current(e, content_fingerprint(log.event_ids_for_document(lora)))
    assert not is_current(put_enrichment(db, log, base, version=ENRICH_VERSION - 1), fp)
    log.close()


def test_enriched_before():
    """Compared as times, not as text: no enrichment, an older one, and one whose time has no
    time zone or cannot be read count as before; the same instant (`Z` or `+00:00`) or a later
    one does not."""
    t = datetime.fromisoformat("2026-11-24T10:00:00+00:00")
    assert enriched_before(None, t)
    assert enriched_before(_enrichment(enriched_at="2026-11-24T09:59:59+00:00"), t)
    assert enriched_before(_enrichment(enriched_at="2026-11-24T11:00:00+02:00"), t)
    assert not enriched_before(_enrichment(enriched_at="2026-11-24T10:00:00+00:00"), t)
    assert not enriched_before(_enrichment(enriched_at="2026-11-24T10:00:00Z"), t)
    assert not enriched_before(_enrichment(enriched_at="2026-11-24T10:00:01+00:00"), t)
    assert not enriched_before(_enrichment(enriched_at="2026-11-24T11:00:00+01:00"), t)
    assert enriched_before(_enrichment(enriched_at="2026-11-24T12:00:00"), t)   # no time zone
    assert enriched_before(_enrichment(enriched_at="not a time"), t)


def test_tags_of_an_unenriched_chat_is_empty(tmp_path):
    db, log, (base, lora) = _ssot(tmp_path)
    store = EnrichStore(db)
    assert store.tags(base) == () and store.tags("perplexity:nope") == ()
    put_enrichment(db, log, base, tags=("ai", "homelab"))
    put_enrichment(db, log, lora, tags=(), content_fp="stale")
    assert store.tags(base) == ("ai", "homelab")
    assert store.tags(lora) == ()                          # enriched, no tag fits
    put_enrichment(db, log, lora, tags=("homelab",), content_fp="stale")
    assert store.tags(lora) == ("homelab",)                # stale rows still answer
    store.close()
    log.close()


def test_forget_removes_the_row(tmp_path):
    db, log, (base, lora) = _ssot(tmp_path)
    put_enrichment(db, log, base)
    kept = put_enrichment(db, log, lora)
    store = EnrichStore(db)
    store.forget(base)
    assert store.get(base) is None and store.tags(base) == ()
    assert store.get(lora) == kept
    store.forget(base)                                       # nothing left: no error
    assert store.get(base) is None and store.get(lora) == kept
    store.close()
    log.close()


def test_readonly_store_reads_without_making_the_table_and_refuses_writes(tmp_path):
    """A read-only store writes nothing: no enrichment yet; once a writer has stored one, the
    store reads it. Every write fails."""
    db, log, (base, lora) = _ssot(tmp_path)
    ro = EnrichStore(db, readonly=True)
    assert ro.get(base) is None and ro.tags(base) == () and stored_enrichments(db) == []
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        ro.put(_enrichment(base))
    assert stored_enrichments(db) == []

    stored = put_enrichment(db, log, base, tags=("ai",))
    assert ro.get(base) == stored and ro.tags(base) == ("ai",)
    assert stored_enrichments(db) == [stored]
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        ro.forget(base)
    assert ro.get(base) == stored
    ro.close()
    log.close()

    with pytest.raises(sqlite3.OperationalError):
        EnrichStore(tmp_path / "missing.db", readonly=True)
    assert not (tmp_path / "missing.db").exists()


def test_recent_lists_the_chats_from_a_date_on(tmp_path):
    store = EnrichStore(tmp_path / "t.db")
    store.put(_enrichment("perplexity:c", chat_date="2026-11-20T08:00:00+00:00"))
    store.put(_enrichment("perplexity:a", chat_date="2026-11-01T00:00:00+00:00"))
    store.put(_enrichment("perplexity:b", chat_date="2026-10-31T23:59:59+00:00"))
    assert store.recent("2026-11-01") == ["perplexity:a", "perplexity:c"]
    assert store.recent("2026-12-01") == []
    store.close()
