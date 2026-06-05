# tests/test_schema_finalize.py
import pytest
from spine.schema import RawEvent, Event, finalize, validate_event, NormalizationError

def _raw(**kw):
    base = dict(source="perplexity", document_id="perplexity:abc", seq=0,
                role="user", content="Hallo", ts=None, ts_source="ingest", meta={})
    base.update(kw)
    return RawEvent(**base)

def test_finalize_sets_id_ingested_at_and_ts_fallback():
    ev = finalize(_raw(ts=None), ingested_at="2026-06-05T10:00:00+00:00")
    assert isinstance(ev, Event)
    assert len(ev.id) == 64
    assert ev.ingested_at == "2026-06-05T10:00:00+00:00"
    assert ev.ts == "2026-06-05T10:00:00+00:00"   # fallback
    assert ev.schema_version == 1

def test_finalize_keeps_original_ts():
    ev = finalize(_raw(ts="2025-01-01T00:00:00+00:00", ts_source="original"),
                  ingested_at="2026-06-05T10:00:00+00:00")
    assert ev.ts == "2025-01-01T00:00:00+00:00"

def test_validate_rejects_bad_role_and_empty_content():
    with pytest.raises(NormalizationError):
        validate_event(finalize(_raw(role="system"), ingested_at="2026-06-05T10:00:00+00:00"))
    with pytest.raises(NormalizationError):
        validate_event(finalize(_raw(content=""), ingested_at="2026-06-05T10:00:00+00:00"))

def test_validate_accepts_none_role():
    validate_event(finalize(_raw(role=None, content="Body"), ingested_at="2026-06-05T10:00:00+00:00"))

def test_validate_rejects_non_iso_ts():
    with pytest.raises(NormalizationError):
        validate_event(finalize(_raw(ts="not-a-date", ts_source="original"),
                                ingested_at="2026-06-05T10:00:00+00:00"))
