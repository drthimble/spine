# tests/test_ingest_idempotency.py
from pathlib import Path
from spine.ingest import ingest_path
from spine.log import EventLog

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = FIX / "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
FORK = FIX / "Wie kann ich aus Perplexity meine Chats exportiere-3.md"
NOW = "2026-06-05T10:00:00+00:00"

def _log(tmp_path):
    return EventLog(tmp_path / "db")

def test_reimport_same_file_adds_nothing(tmp_path):
    log = _log(tmp_path)
    ingest_path(BASE, source="perplexity", log=log, now=NOW)
    s = ingest_path(BASE, source="perplexity", log=log, now="2026-07-01T00:00:00+00:00")
    assert s.n_new == 0 and s.n_duplicate == 4
    assert log.stats()["count"] == 4
    log.close()

def test_growth_appends_only_new_round(tmp_path):
    log = _log(tmp_path)
    ingest_path(BASE, source="perplexity", log=log, now=NOW)     # 4 turns
    s = ingest_path(GROW, source="perplexity", log=log, now=NOW)  # base + round 3
    assert s.n_new == 2 and s.n_duplicate == 4                    # one new Q/A pair
    assert log.stats()["count"] == 6
    log.close()

def test_fork_appends_competing_slot_events(tmp_path):
    log = _log(tmp_path)
    ingest_path(GROW, source="perplexity", log=log, now=NOW)      # 6 turns
    s = ingest_path(FORK, source="perplexity", log=log, now=NOW)  # diverges at round 3
    assert s.n_new == 2 and s.n_duplicate == 4
    # slot (document_id, seq=4) now has two competing events
    events = list(log.read())
    doc = events[0].document_id
    seq4 = [e for e in events if e.document_id == doc and e.seq == 4]
    assert len(seq4) == 2
    # latest-offset projection picks the fork (-3) for that slot
    latest = seq4[-1]            # read() is offset-ordered → last = highest offset
    assert latest.role == "user"

def test_order_independence_subset_adds_nothing(tmp_path):
    log = _log(tmp_path)
    ingest_path(GROW, source="perplexity", log=log, now=NOW)     # superset (6)
    s = ingest_path(BASE, source="perplexity", log=log, now=NOW)  # subset (4)
    assert s.n_new == 0 and s.n_duplicate == 4
    log.close()
