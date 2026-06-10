# tests/test_sink_runner.py
from pathlib import Path
from spine.ingest import ingest_path
from spine.log import EventLog
from spine.sink.base import FakeSink
from spine.sink.cursor import CursorStore
from spine.sink.runner import SinkRunner
from spine.schema import compute_document_id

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


def test_sync_reports_progress_per_conversation(tmp_path):
    DOC_A = compute_document_id("chatgpt", "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
    DOC_B = compute_document_id("chatgpt", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
    db = tmp_path / "p.db"
    log = EventLog(db)
    # forks.json = two conversations (DOC_A, DOC_B), one with a fork (2 branches).
    ingest_path(Path("tests/fixtures/chatgpt/forks.json"), source="chatgpt", log=log,
                now="2026-06-06T00:00:00+00:00")

    seen = []
    runner = SinkRunner(log, CursorStore(db), FakeSink(), sink_name="hindsight",
                        progress=lambda i, n, doc, items: seen.append((i, n, doc, items)))
    summary = runner.sync()
    log.close()

    assert [row[0] for row in seen] == [1, 2]               # 1-based running index
    assert all(row[1] == 2 for row in seen)                 # total = 2 conversations
    assert {row[2] for row in seen} == {DOC_A, DOC_B}       # both conversations reported
    assert sum(row[3] for row in seen) == summary.n_items   # per-conv item counts sum to total


def test_runner_cursor_independent_per_namespace(tmp_path):
    db = tmp_path / "p.db"
    log = EventLog(db)
    ingest_path(Path("tests/fixtures/chatgpt/forks.json"), source="chatgpt", log=log,
                now="2026-06-06T00:00:00+00:00")
    cur = CursorStore(db)

    sink_a = FakeSink(namespace="bank_a")
    SinkRunner(log, cur, sink_a, sink_name="hindsight").sync()
    assert sink_a.calls > 0                       # bank_a synced from scratch

    # same provider, DIFFERENT namespace: must NOT be fast-forwarded by bank_a's cursor
    sink_b = FakeSink(namespace="bank_b")
    summary_b = SinkRunner(log, cur, sink_b, sink_name="hindsight").sync()
    assert sink_b.calls > 0 and summary_b.n_items == sink_a.calls   # bank_b re-projected fully

    # re-syncing bank_a now is a no-op (its cursor advanced to head)
    sink_a2 = FakeSink(namespace="bank_a")
    SinkRunner(log, cur, sink_a2, sink_name="hindsight").sync()
    assert sink_a2.calls == 0                      # nothing new for bank_a
    log.close(); cur.close()


def test_async_flag_set_per_source(tmp_path):
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)
    ingest_path(Path("tests/fixtures/claude_code/linear.jsonl"),
                source="claude-code", log=log, now=ING)
    sink = FakeSink()
    SinkRunner(log, CursorStore(db), sink, sink_name="hindsight",
               async_sources={"claude-code"}).sync()
    by_src = {}
    for doc_id, is_async in sink.async_by_doc.items():
        by_src.setdefault(doc_id.split(":", 1)[0], set()).add(is_async)
    assert by_src["claude-code"] == {True}      # async source -> async_=True
    assert by_src["perplexity"] == {False}      # others stay synchronous
    log.close()


class _FlakySink(FakeSink):
    def __init__(self, fail_id, namespace=""):
        super().__init__(namespace=namespace)
        self.fail_id = fail_id

    def upsert(self, doc, *, async_=False):
        if doc.document_id == self.fail_id:
            raise RuntimeError("boom")
        super().upsert(doc, async_=async_)


def test_one_failing_document_does_not_wedge_the_rest(tmp_path):
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_path(Path("tests/fixtures/chatgpt/forks.json"), source="chatgpt", log=log, now=ING)
    docs = sorted({e.document_id for e in log.read(0)})
    fail_id, other = docs[0], docs[1]
    cur = CursorStore(db)
    summary = SinkRunner(log, cur, _FlakySink(fail_id), sink_name="hindsight").sync()
    assert summary.n_failed == 1 and summary.failed[0][0] == fail_id
    # the failing document blocked the cursor but NOT the healthy one
    s2 = SinkRunner(log, cur, FakeSink(), sink_name="hindsight").sync()
    assert s2.n_new_events > 0          # cursor was held -> events are re-read next run
    log.close(); cur.close()
