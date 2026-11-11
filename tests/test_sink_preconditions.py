# tests/test_sink_preconditions.py
from spine.enrich import store as store_module
from spine.enrich.schema import ENRICH_VERSION
from spine.enrich.store import EnrichStore
from spine.log import EventLog
from spine.schema import RawEvent, finalize
from spine.sink.preconditions import EnrichmentCurrent
from tests.enrich_helpers import put_enrichment

TS = "2026-01-01T00:00:00+00:00"


def _turn(content, prev_id=None):
    return finalize(RawEvent(source="s", document_id="s:x", role="user", content=content, ts=TS,
                             ts_source="original", meta={"title": "T"}), prev_id, TS)


def test_enrichment_current_follows_fingerprint_and_version(tmp_path, monkeypatch):
    db = tmp_path / "t.db"
    log = EventLog(db)
    first = _turn("hi")
    log.append([first])
    store = EnrichStore(db)
    gate = EnrichmentCurrent(log, store)
    assert gate.name == "enrichment"
    assert gate.ready("s:x") is False                          # never enriched

    put_enrichment(db, log, "s:x", areas=())
    assert gate.ready("s:x") is True                           # current, even without areas
    put_enrichment(db, log, "s:x", content_fp="other content")
    assert gate.ready("s:x") is False                          # made from other content

    put_enrichment(db, log, "s:x")
    monkeypatch.setattr(store_module, "ENRICH_VERSION", ENRICH_VERSION + 1)
    assert gate.ready("s:x") is False                          # the prompts or schema moved on
    monkeypatch.undo()
    assert gate.ready("s:x") is True

    log.append([_turn("more", prev_id=first.id)])              # the chat grew: content drift
    assert gate.ready("s:x") is False
    log.close(); store.close()
