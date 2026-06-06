# tests/test_sink_hindsight.py
from pathlib import Path
from spine.ingest import ingest_path
from spine.log import EventLog
from spine.sink.client import FakeHindsightClient
from spine.sink.cursor import CursorStore
from spine.sink.hindsight import HindsightSink

FIX = Path("tests/fixtures/perplexity")
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
FORK = "Wie kann ich aus Perplexity meine Chats exportiere-3.md"
ING = "2026-06-06T00:00:00+00:00"


def _sink(tmp_path):
    db = tmp_path / "t.db"
    log = EventLog(db)
    cur = CursorStore(db)
    client = FakeHindsightClient()
    return log, HindsightSink(log, cur, client, sink_name="hindsight"), client


def test_sync_upserts_one_document_for_linear_chat(tmp_path):
    log, sink, client = _sink(tmp_path)
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)
    summary = sink.sync()
    assert summary.n_documents == 1 and client.calls == 1
    (doc_id,) = client.docs.keys()
    assert ":" in doc_id and "#" not in doc_id        # trunk keeps base id
    log.close()


def test_second_sync_is_noop_when_nothing_changed(tmp_path):
    log, sink, client = _sink(tmp_path)
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)
    sink.sync()
    s2 = sink.sync()
    assert s2.n_new_events == 0 and s2.n_documents == 0
    log.close()


def test_growth_replaces_same_document(tmp_path):
    log, sink, client = _sink(tmp_path)
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)
    sink.sync()
    keys_before = set(client.docs)
    ingest_path(FIX / GROW, source="perplexity", log=log, now=ING)   # growth
    sink.sync()
    assert set(client.docs) == keys_before            # same document_id replaced, not added
    log.close()


def test_fork_adds_a_second_document(tmp_path):
    log, sink, client = _sink(tmp_path)
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)
    ingest_path(FIX / GROW, source="perplexity", log=log, now=ING)
    sink.sync()
    n_before = len(client.docs)
    ingest_path(FIX / FORK, source="perplexity", log=log, now=ING)   # fork
    sink.sync()
    assert len(client.docs) == n_before + 1           # one extra branch document
    log.close()


def test_replay_from_zero_rebuilds_into_empty_bank(tmp_path):
    log, sink, client = _sink(tmp_path)
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)
    ingest_path(FIX / FORK, source="perplexity", log=log, now=ING)
    sink.sync()
    snapshot = dict(client.docs)
    fresh = FakeHindsightClient()
    replay = HindsightSink(log, sink.cursor, fresh, sink_name="hindsight")
    replay.replay()
    assert fresh.docs == snapshot                     # same end-state from offset 0
    log.close()
