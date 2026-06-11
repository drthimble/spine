# tests/test_schema_finalize.py
import pytest
from spine.schema import (
    Event, RawEvent, NormalizationError, content_hash_id, finalize, validate_event,
)

ING = "2026-06-06T00:00:00+00:00"


def _raw(content, ts=None):
    return RawEvent(source="perplexity", document_id="perplexity:abc",
                    role="user", content=content, ts=ts, ts_source="ingest", meta={})


def test_finalize_sets_id_from_chain_and_prev_id():
    ev = finalize(_raw("Q1"), prev_id=None, ingested_at=ING)
    assert ev.prev_id is None
    assert ev.id == content_hash_id("perplexity", "perplexity:abc", "user", "Q1", None)
    assert not hasattr(ev, "seq")


def test_finalize_threads_prev_id():
    root = finalize(_raw("Q1"), prev_id=None, ingested_at=ING)
    child = finalize(_raw("A1"), prev_id=root.id, ingested_at=ING)
    assert child.prev_id == root.id
    assert child.id == content_hash_id("perplexity", "perplexity:abc", "user", "A1", root.id)


def test_finalize_nfc_normalizes_content():
    decomposed = finalize(_raw("Lösung"), prev_id=None, ingested_at=ING)   # o + combining diaeresis
    precomposed = finalize(_raw("Lösung"), prev_id=None, ingested_at=ING)   # precomposed ö
    assert decomposed.content == "Lösung"   # stored NFC
    assert decomposed.id == precomposed.id        # and hashed equal


def test_finalize_strips_nul_bytes_from_content():
    # A NUL byte (e.g. binary tool output captured in a session) survives NFC, but Postgres --
    # the Hindsight sink's store -- rejects it (json.dumps emits it as a \\u0000 escape ->
    # asyncpg UntranslatableCharacterError -> retain 500). NUL is never meaningful text, so
    # finalize strips it at the ingest seam and the id is hashed from the cleaned content.
    ev = finalize(_raw("before\x00after"), prev_id=None, ingested_at=ING)
    assert "\x00" not in ev.content and ev.content == "beforeafter"
    assert ev.id == content_hash_id("perplexity", "perplexity:abc", "user", "beforeafter", None)


def test_finalize_ts_falls_back_to_ingested_at():
    ev = finalize(_raw("Q1", ts=None), prev_id=None, ingested_at=ING)
    assert ev.ts == ING and ev.ts_source == "ingest"


def test_validate_rejects_bad_prev_id():
    ev = Event(id="x", source="perplexity", document_id="perplexity:abc", prev_id="too-short",
               role="user", content="Q1", ts=ING, ts_source="ingest", ingested_at=ING,
               meta={}, schema_version=1)
    with pytest.raises(NormalizationError):
        validate_event(ev)


def test_validate_accepts_none_prev_id_root():
    ev = finalize(_raw("Q1"), prev_id=None, ingested_at=ING)
    validate_event(ev)  # no raise
