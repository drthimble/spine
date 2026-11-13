# tests/test_ingest_idempotency.py
from pathlib import Path
from spine.ingest import ingest_path
from spine.log import EventLog

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
FORK = "Wie kann ich aus Perplexity meine Chats exportiere-3.md"
ING = "2026-06-06T00:00:00+00:00"


def _ingest(log, name):
    return ingest_path(FIX / name, source="perplexity", log=log, now=ING)


def test_reingest_same_file_is_noop(tmp_path):
    log = EventLog(tmp_path / "t.db")
    s1 = _ingest(log, BASE)
    s2 = _ingest(log, BASE)
    assert s1.n_new > 0 and s2.n_new == 0
    log.close()


def test_growth_appends_only_new_turns(tmp_path):
    log = EventLog(tmp_path / "t.db")
    base = _ingest(log, BASE)
    grow = _ingest(log, GROW)                    # base + extra round
    assert grow.n_new > 0
    assert grow.n_duplicate >= base.n_new        # shared prefix deduped
    docs = {e.document_id for e in log.read(0)}
    assert len(docs) == 1
    roots = [e for e in log.read(0) if e.prev_id is None]
    assert len(roots) == 1                       # exactly one root
    log.close()


def test_fork_creates_sibling_under_shared_parent(tmp_path):
    log = EventLog(tmp_path / "t.db")
    _ingest(log, BASE)
    _ingest(log, GROW)
    _ingest(log, FORK)                           # round-3 diverges from GROW
    evs = list(log.read(0))
    from collections import Counter
    by_prev = Counter(e.prev_id for e in evs if e.prev_id is not None)
    assert max(by_prev.values()) >= 2            # some parent has >= 2 children = fork
    log.close()


def test_document_id_invariant_across_variants(tmp_path):
    log = EventLog(tmp_path / "t.db")
    _ingest(log, BASE); _ingest(log, GROW); _ingest(log, FORK)
    assert len({e.document_id for e in log.read(0)}) == 1
    log.close()
