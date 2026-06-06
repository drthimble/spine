# tests/test_sink_runner.py
from pathlib import Path
from spine.ingest import ingest_path
from spine.log import EventLog
from spine.sink.base import FakeSink
from spine.sink.cursor import CursorStore
from spine.sink.runner import SinkRunner

FIX = Path("tests/fixtures/perplexity")
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
FORK = "Wie kann ich aus Perplexity meine Chats exportiere-3.md"
ING = "2026-06-06T00:00:00+00:00"


def _runner(tmp_path):
    db = tmp_path / "t.db"
    log = EventLog(db)
    cur = CursorStore(db)
    sink = FakeSink()
    return log, SinkRunner(log, cur, sink, sink_name="hindsight"), sink


def test_sync_upserts_one_document_for_linear_chat(tmp_path):
    log, runner, sink = _runner(tmp_path)
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)
    summary = runner.sync()
    assert summary.n_conversations == 1 and sink.calls == 1
    (doc_id,) = sink.docs.keys()
    assert ":" in doc_id and "#" not in doc_id
    log.close()


def test_second_sync_is_noop_when_nothing_changed(tmp_path):
    log, runner, sink = _runner(tmp_path)
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)
    runner.sync()
    s2 = runner.sync()
    assert s2.n_new_events == 0 and s2.n_conversations == 0
    log.close()


def test_growth_replaces_same_document(tmp_path):
    log, runner, sink = _runner(tmp_path)
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)
    runner.sync()
    keys_before = set(sink.docs)
    ingest_path(FIX / GROW, source="perplexity", log=log, now=ING)
    runner.sync()
    assert set(sink.docs) == keys_before
    log.close()


def test_fork_adds_a_second_document(tmp_path):
    log, runner, sink = _runner(tmp_path)
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)
    ingest_path(FIX / GROW, source="perplexity", log=log, now=ING)
    runner.sync()
    n_before = len(sink.docs)
    ingest_path(FIX / FORK, source="perplexity", log=log, now=ING)
    runner.sync()
    assert len(sink.docs) == n_before + 1
    log.close()


def test_replay_from_zero_rebuilds_into_empty_bank(tmp_path):
    log, runner, sink = _runner(tmp_path)
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)
    ingest_path(FIX / FORK, source="perplexity", log=log, now=ING)
    runner.sync()
    snapshot = dict(sink.docs)
    fresh = FakeSink()
    replay = SinkRunner(log, runner.cursor, fresh, sink_name="hindsight")
    replay.replay()
    assert fresh.docs == snapshot
    log.close()
