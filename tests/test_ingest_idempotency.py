# tests/test_ingest_idempotency.py
from pathlib import Path

import pytest

from spine.ingest import ingest_path
from spine.log import EventLog
from tests.helpers import FOUR_EVENT_FILES, copy_to, ingest_copy, read_events

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
FORK = "Wie kann ich aus Perplexity meine Chats exportiere-3.md"
ING = "2026-06-06T00:00:00+00:00"


def _ingest(log, name):
    return ingest_copy(FIX / name, source="perplexity", log=log, now=ING)


@pytest.mark.parametrize("source", FOUR_EVENT_FILES)
def test_reingest_is_a_no_op(tmp_path, close_after, source):
    log = close_after(EventLog(tmp_path / "t.db"))
    # through a copy each time: every format but claude-code removes a file once it is in
    s1, s2 = (ingest_path(copy_to(tmp_path, FOUR_EVENT_FILES[source]), source=source,
                          log=log, now=ING) for _ in range(2))
    assert (s1.n_new, s2.n_new, s2.n_duplicate) == (4, 0, 4)


def test_growth_appends_only_new_turns(tmp_path):
    log = EventLog(tmp_path / "t.db")
    base = _ingest(log, BASE)
    grow = _ingest(log, GROW)                    # base + extra round
    assert (base.n_new, grow.n_new) == (4, 2)  # the extra round: question + answer
    assert grow.n_duplicate == base.n_new        # shared prefix deduped
    docs = {e.document_id for e in read_events(log)}
    assert len(docs) == 1
    roots = [e for e in read_events(log) if e.prev_id is None]
    assert len(roots) == 1                       # exactly one root
    log.close()


def test_fork_creates_sibling_under_shared_parent(tmp_path):
    log = EventLog(tmp_path / "t.db")
    _ingest(log, BASE)
    _ingest(log, GROW)
    _ingest(log, FORK)                           # round-3 diverges from GROW
    evs = read_events(log)
    from collections import Counter
    by_prev = Counter(e.prev_id for e in evs if e.prev_id is not None)
    assert sorted(by_prev.values()) == [1, 1, 1, 1, 1, 2]   # one parent, two children: the fork
    log.close()


def test_document_id_invariant_across_variants(tmp_path):
    log = EventLog(tmp_path / "t.db")
    _ingest(log, BASE); _ingest(log, GROW); _ingest(log, FORK)
    assert len({e.document_id for e in read_events(log)}) == 1
    log.close()
