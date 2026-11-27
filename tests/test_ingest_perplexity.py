# tests/test_ingest_perplexity.py
from pathlib import Path

from spine.cli import main
from spine.log import EventLog
from tests.helpers import copy_to, ingest_copy, read_events

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
FIXED = "2025-01-01T00:00:00+00:00"


def test_perplexity_ingest_uses_now_for_ts_and_ingested_at(tmp_path):
    log = EventLog(tmp_path / "db")
    s = ingest_copy(FIX / BASE, source="perplexity", log=log, now=FIXED)
    assert s.n_new > 0 and s.n_rejected == 0
    evs = read_events(log)
    assert evs
    for e in evs:
        assert e.ingested_at == FIXED
        assert e.ts == FIXED            # no original ts -> falls back to ingested_at
        assert e.ts_source == "ingest"
    log.close()


def test_perplexity_ingest_is_idempotent_regardless_of_date(tmp_path):
    log = EventLog(tmp_path / "db")
    first = ingest_copy(FIX / BASE, source="perplexity", log=log, now=FIXED)
    second = ingest_copy(FIX / BASE, source="perplexity", log=log,
                         now="2099-01-01T00:00:00+00:00")
    assert second.n_new == 0                       # ts/ingested_at are NOT in the id hash
    assert second.n_duplicate == first.n_new       # all deduped by content-hash id
    log.close()


def test_perplexity_ingest_single_deterministic_document_id(tmp_path):
    log = EventLog(tmp_path / "db")
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=FIXED)
    doc_ids = {e.document_id for e in read_events(log)}
    assert len(doc_ids) == 1
    assert next(iter(doc_ids)).startswith("perplexity:")
    log.close()


def test_cli_ingest_ingested_at_sets_fixed_date(tmp_path):
    db = tmp_path / "db"
    rc = main(["ingest", str(copy_to(tmp_path, FIX / BASE)), "--source", "perplexity",
               "--ingested-at", "2025-01-01", "--db", str(db)])
    assert rc == 0
    log = EventLog(db)
    evs = read_events(log)
    assert evs
    assert all(e.ingested_at == "2025-01-01T00:00:00+00:00" for e in evs)
    assert all(e.ts == "2025-01-01T00:00:00+00:00" for e in evs)
    log.close()


def test_cli_ingest_ingested_at_normalizes_offset_to_utc(tmp_path):
    db = tmp_path / "db"
    rc = main(["ingest", str(copy_to(tmp_path, FIX / BASE)), "--source", "perplexity",
               "--ingested-at", "2025-01-01T02:00:00+02:00", "--db", str(db)])
    assert rc == 0
    log = EventLog(db)
    evs = read_events(log)
    assert evs
    assert all(e.ingested_at == "2025-01-01T00:00:00+00:00" for e in evs)
    log.close()


def test_cli_ingest_ingested_at_rejects_bad_value(tmp_path, capsys):
    db = tmp_path / "db"
    rc = main(["ingest", str(copy_to(tmp_path, FIX / BASE)), "--source", "perplexity",
               "--ingested-at", "not-a-date", "--db", str(db)])
    assert rc == 2
    assert "invalid --ingested-at" in capsys.readouterr().out
