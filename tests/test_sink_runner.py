# tests/test_sink_runner.py
import hashlib
import urllib.error
from collections import Counter
from pathlib import Path

import pytest

from spine.approvals import ApprovalGate, ApprovalStore
from spine.enrich.store import EnrichStore
from spine.ingest import ingest_path
from spine.log import EventLog
from spine.sink.base import SinkDocument
from spine.sink.cursor import CursorStore
from spine.sink.preconditions import EnrichmentCurrent, HomeWikiCurrent
from spine.sink.runner import Gate, SinkRunner, Verdict, render_items
from spine.messages import Message, messages_of
from spine.wiki.chatfile import ChatNotDeliverable
from spine.schema import compute_document_id
from spine.schema import finalize, RawEvent
from tests.enrich_helpers import put_enrichment
from tests.fakes import FakeSink
from tests.helpers import capture_posts, ingest_copy, read_events

FIX = Path(__file__).parent / "fixtures" / "perplexity"
FIX_CHATGPT = Path(__file__).parent / "fixtures" / "chatgpt"
FIX_CLAUDE_CODE = Path(__file__).parent / "fixtures" / "claude_code"
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
FORK = "Wie kann ich aus Perplexity meine Chats exportiere-3.md"
LORA = "How Creating a LoRA for Image Generating AI Works.md"
ING = "2026-06-06T00:00:00+00:00"


def _runner(db, log, sink, close_after, *, enriched: bool = False, manual: str | None = None,
            progress=None, resent=None, async_sources=None, **kw) -> SinkRunner:
    """A SinkRunner (provider "hindsight") over `log` and a CursorStore of `db`, its Gate made
    with the keywords `kw`; `enriched`: the gate waits for a current enrichment and reads the
    tags from an EnrichStore of `db`; `manual`: approval = "manual" for the sink of that name
    (an ApprovalGate over an ApprovalStore of `db`). Every store it opens is closed after the
    test. A keyword in `kw` that `enriched` or `manual` sets as well raises TypeError instead of
    being overwritten."""
    if enriched:
        store = close_after(EnrichStore(db))
        kw = dict(tags_of=store.tags, preconditions=[EnrichmentCurrent(log, store)], **kw)
    if manual is not None:
        kw = dict(approvals=ApprovalGate(log, close_after(ApprovalStore(db)), manual), **kw)
    return SinkRunner(log, close_after(CursorStore(db)), sink, provider="hindsight",
                      gate=Gate(log, **kw), progress=progress, resent=resent,
                      async_sources=async_sources)


def test_sync_upserts_one_document_for_linear_chat(tmp_path, close_after):
    db = tmp_path / "t.db"
    log, sink = EventLog(db), FakeSink()
    runner = _runner(db, log, sink, close_after)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    summary = runner.sync()
    assert summary.n_conversations == 1 and sink.calls == 1
    (doc_id,) = sink.docs.keys()
    assert ":" in doc_id and "#" not in doc_id
    log.close()


def test_second_sync_is_noop_when_nothing_changed(tmp_path, close_after):
    db = tmp_path / "t.db"
    log, sink = EventLog(db), FakeSink()
    runner = _runner(db, log, sink, close_after)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    runner.sync()
    s2 = runner.sync()
    assert s2.n_new_events == 0 and s2.n_conversations == 0
    log.close()


def test_growth_replaces_same_document(tmp_path, close_after):
    db = tmp_path / "t.db"
    log, sink = EventLog(db), FakeSink()
    runner = _runner(db, log, sink, close_after)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    runner.sync()
    (doc_id, before), = sink.docs.items()
    question = "Wieviele Chats darf man in welchem Zeitraum runter laden?"
    assert question not in before
    ingest_copy(FIX / GROW, source="perplexity", log=log, now=ING)
    runner.sync()
    (same_id, after), = sink.docs.items()
    assert same_id == doc_id and sink.calls == 2
    assert question in after and after != before          # the grown chat replaced the first
    log.close()


def test_fork_adds_a_second_document(tmp_path, close_after):
    db = tmp_path / "t.db"
    log, sink = EventLog(db), FakeSink()
    runner = _runner(db, log, sink, close_after)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    ingest_copy(FIX / GROW, source="perplexity", log=log, now=ING)
    runner.sync()
    n_before = len(sink.docs)
    ingest_copy(FIX / FORK, source="perplexity", log=log, now=ING)
    runner.sync()
    assert len(sink.docs) == n_before + 1
    log.close()


def test_replay_from_zero_rebuilds_into_empty_bank(tmp_path, close_after):
    db = tmp_path / "t.db"
    log, sink = EventLog(db), FakeSink()
    runner = _runner(db, log, sink, close_after)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    ingest_copy(FIX / FORK, source="perplexity", log=log, now=ING)
    runner.sync()
    snapshot = dict(sink.docs)
    fresh = FakeSink()
    replay = SinkRunner(log, runner.cursor, fresh, provider="hindsight")
    replay.replay()
    assert fresh.docs == snapshot
    log.close()


def test_sync_reports_progress_per_conversation(tmp_path, close_after):
    DOC_A = compute_document_id("chatgpt", "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
    DOC_B = compute_document_id("chatgpt", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
    db = tmp_path / "p.db"
    log = EventLog(db)
    # forks.json = two conversations (DOC_A, DOC_B), one with a fork (2 branches).
    ingest_copy(FIX_CHATGPT / "forks.json", source="chatgpt", log=log,
                now="2026-06-06T00:00:00+00:00")

    seen = []
    runner = _runner(db, log, FakeSink(), close_after,
                     progress=lambda i, n, doc, items: seen.append((i, n, doc, items)))
    summary = runner.sync()
    log.close()

    assert [row[0] for row in seen] == [1, 2]               # 1-based running index
    assert all(row[1] == 2 for row in seen)                 # total = 2 conversations
    assert {row[2] for row in seen} == {DOC_A, DOC_B}       # both conversations reported
    assert sum(row[3] for row in seen) == summary.n_items   # per-conv item counts sum to total


def test_runner_cursor_independent_per_namespace(tmp_path, close_after):
    db = tmp_path / "p.db"
    log = EventLog(db)
    ingest_copy(FIX_CHATGPT / "forks.json", source="chatgpt", log=log,
                now="2026-06-06T00:00:00+00:00")
    cur = close_after(CursorStore(db))

    sink_a = FakeSink(namespace="bank_a")
    SinkRunner(log, cur, sink_a, provider="hindsight").sync()
    assert sink_a.calls > 0                       # bank_a synced from scratch

    # same provider, DIFFERENT namespace: must NOT be fast-forwarded by bank_a's cursor
    sink_b = FakeSink(namespace="bank_b")
    summary_b = SinkRunner(log, cur, sink_b, provider="hindsight").sync()
    assert sink_b.calls > 0 and summary_b.n_items == sink_a.calls   # bank_b re-projected fully

    # re-syncing bank_a now is a no-op (its cursor advanced to head)
    sink_a2 = FakeSink(namespace="bank_a")
    SinkRunner(log, cur, sink_a2, provider="hindsight").sync()
    assert sink_a2.calls == 0                      # nothing new for bank_a
    log.close()


def test_async_flag_set_per_source(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    ingest_path(FIX_CLAUDE_CODE / "linear.jsonl",
                source="claude-code", log=log, now=ING)
    sink = FakeSink()
    _runner(db, log, sink, close_after, async_sources={"claude-code"}).sync()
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


def test_failed_document_is_retried_without_resending_healthy_docs(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = EventLog(db)
    # Two LINEAR conversations -> each renders to a single branch whose id IS the conversation
    # id, so the flaky sink (keyed on the branch's document_id) and the per-document failure
    # list line up exactly.
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    ingest_path(FIX_CLAUDE_CODE / "linear.jsonl",
                source="claude-code", log=log, now=ING)
    docs = sorted({e.document_id for e in read_events(log)})
    fail_id = docs[0]
    cur = close_after(CursorStore(db))

    # Run 1: one document fails. The healthy one is upserted AND the cursor still advances,
    # so the failure is captured per-document instead of wedging the whole read window.
    s1 = SinkRunner(log, cur, _FlakySink(fail_id), provider="hindsight").sync()
    assert s1.n_failed == 1 and s1.failed[0][0] == fail_id

    # Run 2 with a HEALTHY sink: nothing new is re-read (cursor advanced), but the previously
    # failed document is retried on its own — the healthy doc is NOT re-sent.
    healthy = FakeSink()
    s2 = SinkRunner(log, cur, healthy, provider="hindsight").sync()
    assert s2.n_new_events == 0                 # cursor advanced past everything
    assert set(healthy.docs) == {fail_id}       # only the failed doc retried
    assert s2.n_failed == 0 and s2.n_conversations == 1

    # Run 3: the retry succeeded, so the failure is cleared — now a true no-op.
    s3 = SinkRunner(log, cur, FakeSink(), provider="hindsight").sync()
    assert s3.n_new_events == 0 and s3.n_conversations == 0
    log.close()


def test_persistent_failure_retries_each_run_but_never_resends_healthy(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX_CHATGPT / "forks.json", source="chatgpt", log=log, now=ING)
    docs = sorted({e.document_id for e in read_events(log)})
    fail_id = docs[0]
    cur = close_after(CursorStore(db))
    # A poison document that 500s on every run must never drag the healthy docs along with it.
    r1 = SinkRunner(log, cur, _FlakySink(fail_id), provider="hindsight").sync()
    r2 = SinkRunner(log, cur, _FlakySink(fail_id), provider="hindsight").sync()
    assert r1.n_failed == 1 and r2.n_failed == 1 and r2.failed[0][0] == fail_id
    assert r2.n_new_events == 0          # healthy docs are NOT re-read every run
    assert r2.n_conversations == 1       # run 2 processed ONLY the retried poison doc
    log.close()


def test_failure_list_is_isolated_per_namespace(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX_CHATGPT / "forks.json", source="chatgpt", log=log, now=ING)
    fail_id = min({e.document_id for e in read_events(log)})
    cur = close_after(CursorStore(db))

    # bank_a records a failure for fail_id.
    a1 = SinkRunner(log, cur, _FlakySink(fail_id, namespace="bank_a"), provider="hindsight").sync()
    assert a1.n_failed == 1 and cur.pending_get("hindsight", "bank_a") == {fail_id}

    # Syncing bank_b (healthy) must NOT retry bank_a's failure nor clear it.
    b = SinkRunner(log, cur, FakeSink(namespace="bank_b"), provider="hindsight").sync()
    assert b.n_failed == 0
    assert cur.pending_get("hindsight", "bank_a") == {fail_id}   # untouched by bank_b
    assert cur.pending_get("hindsight", "bank_b") == set()       # bank_b has none of its own
    log.close()


def test_async_sources_are_submitted_after_sync_sources(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = EventLog(db)
    # perplexity (sync) sorts AFTER claude-code (async) by document_id, so a plain sort would
    # submit the async source first; async-last ordering must flip that.
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    ingest_path(FIX_CLAUDE_CODE / "linear.jsonl",
                source="claude-code", log=log, now=ING)
    order: list[tuple[str, bool]] = []

    class _RecordingSink(FakeSink):
        def upsert(self, doc, *, async_=False):
            order.append((doc.document_id.split(":", 1)[0], async_))
            super().upsert(doc, async_=async_)

    _runner(db, log, _RecordingSink(), close_after, async_sources={"claude-code"}).sync()
    last_sync = max(i for i, (_, a) in enumerate(order) if not a)
    first_async = min(i for i, (_, a) in enumerate(order) if a)
    assert last_sync < first_async          # every sync upsert precedes every async one
    assert order[-1][0] == "claude-code"    # the async source ends up last
    log.close()


# --- SinkRunner attaches the chat's tags (from its enrichment) ---

def _one_doc(db):
    """Append one linear conversation (document_id 's:x') and return its EventLog."""
    log = EventLog(db)
    e = finalize(RawEvent(source="s", document_id="s:x", role="user", content="hi",
                          ts="2026-01-01T00:00:00+00:00", ts_source="original",
                          meta={"title": "T"}), None, "2026-01-01T00:00:00+00:00")
    log.append([e])
    return log


def test_sync_attaches_the_chats_tags(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    put_enrichment(db, log, "s:x", tags=("ai", "homelab"))
    fake = FakeSink()
    _runner(db, log, fake, close_after, tags_of=close_after(EnrichStore(db)).tags).sync()
    assert fake.tags_by_doc["s:x"] == ("ai", "homelab")
    log.close()


def test_grown_chat_waits_for_reenrichment_then_is_redelivered(tmp_path, close_after):
    """A chat grows after it was enriched and delivered."""
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    put_enrichment(db, log, doc, tags=("ai",))
    sink = FakeSink()
    runner = _runner(db, log, sink, close_after, enriched=True)
    assert runner.sync().n_items == 1
    delivered = dict(sink.docs)
    assert sink.tags_by_doc == {doc: ("ai",)}

    ingest_copy(FIX / GROW, source="perplexity", log=log, now=ING)    # the chat goes on
    s = runner.sync()
    assert (s.n_deferred, s.n_items) == (1, 0)
    assert runner.cursor.pending_get("hindsight", "") == {doc}       # parked on the retry list
    assert sink.docs == delivered and sink.calls == 1                 # the sink is unchanged
    assert runner.sync().n_deferred == 1                              # still waiting

    put_enrichment(db, log, doc, tags=("homelab",))                   # `spine enrich`
    s = runner.sync()
    assert (s.n_new_events, s.n_deferred, s.n_items) == (0, 0, 1)     # via the retry list alone
    (grown,) = render_items(sink, doc, log.events_for_document(doc), ("homelab",))
    assert grown.content != delivered[doc]
    assert sink.docs == {doc: grown.content}                          # the grown chat ...
    assert sink.tags_by_doc == {doc: ("homelab",)}                    # ... with its new tags
    assert runner.cursor.pending_get("hindsight", "") == set()
    log.close()


def test_reenrichment_of_an_unchanged_chat_needs_a_replay(tmp_path, close_after):
    """A new enrichment of the same content (`enrich --all`, a changed tag list) appends no
    events, so an incremental sync does not revisit the chat; a replay brings the new tags."""
    db = tmp_path / "t.db"
    log = _one_doc(db)
    put_enrichment(db, log, "s:x", tags=("ai",))
    sink = FakeSink()
    runner = _runner(db, log, sink, close_after, enriched=True)
    runner.sync()
    assert (sink.calls, sink.tags_by_doc) == (1, {"s:x": ("ai",)})

    put_enrichment(db, log, "s:x", tags=("homelab",))                 # same fingerprint
    s = runner.sync()
    assert s.n_conversations == 0 and sink.calls == 1                 # not looked at again
    assert sink.tags_by_doc == {"s:x": ("ai",)}

    runner.replay()
    assert (sink.calls, sink.tags_by_doc) == (2, {"s:x": ("homelab",)})
    log.close()


class _Gate:
    """A Precondition stub: ready for the document ids in `ready_ids` (mutable between runs);
    `calls` counts the document ids `ready` was asked for."""

    def __init__(self, ready_ids=(), name="gate", waiting=None):
        self.name = name
        self.waiting = f"{{n}} wait for {name}" if waiting is None else waiting
        self.ready_ids = set(ready_ids)
        self.calls = Counter()

    def ready(self, document_id):
        self.calls[document_id] += 1
        return document_id in self.ready_ids


def test_unready_precondition_defers_and_cursor_advances(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    cur = close_after(CursorStore(db))
    fake = FakeSink()
    gate = _Gate()                                         # s:x not ready
    s = SinkRunner(log, cur, fake, provider="hindsight",
                   gate=Gate(log, preconditions=[gate])).sync()
    assert fake.calls == 0                                 # not pushed
    assert s.n_deferred == 1 and s.n_items == 0
    assert cur.pending_get("hindsight", "") == {"s:x"}   # parked on the revisit set
    # cursor advanced: a second run reads no new events but STILL revisits the deferred doc
    s2 = SinkRunner(log, cur, FakeSink(), provider="hindsight",
                    gate=Gate(log, preconditions=[gate])).sync()
    assert s2.n_new_events == 0 and s2.n_deferred == 1     # not wedged; still deferred
    log.close()


def test_deferred_chat_is_pushed_once_ready(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    cur = close_after(CursorStore(db))
    gate = _Gate()
    SinkRunner(log, cur, FakeSink(), provider="hindsight",
                    gate=Gate(log, preconditions=[gate])).sync()
    gate.ready_ids.add("s:x")                              # e.g. `spine enrich` enriched it
    fake = FakeSink()
    s = SinkRunner(log, cur, fake, provider="hindsight",
                   gate=Gate(log, preconditions=[gate])).sync()
    assert s.n_new_events == 0                             # reached via the revisit set alone
    assert set(fake.docs) == {"s:x"} and s.n_deferred == 0
    assert cur.pending_get("hindsight", "") == set()     # ready -> not pending any more
    log.close()


def test_no_preconditions_pushes_immediately(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    cur = close_after(CursorStore(db))
    fake = FakeSink()
    s = SinkRunner(log, cur, fake, provider="hindsight",       # never enriched, but nothing waits
                   gate=Gate(log, tags_of=close_after(EnrichStore(db)).tags,
                             preconditions=())).sync()
    assert set(fake.docs) == {"s:x"} and s.n_deferred == 0
    assert cur.pending_get("hindsight", "") == set()
    log.close()


def test_every_precondition_must_be_ready(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    fake = FakeSink()
    s = _runner(db, log, fake, close_after,
                preconditions=[_Gate({"s:x"}, "a"), _Gate((), "b")]).sync()
    assert fake.calls == 0 and s.n_deferred == 1
    log.close()


def test_delivery_preconditions_come_after_the_filter(tmp_path, close_after):
    """A delivery precondition is checked past the tags filter and before the approval: a chat
    the filter routes elsewhere is excluded, never left waiting on the retry list for good, and a
    waiting chat is "deferred" with its tags, not "unapproved"."""
    db = tmp_path / "t.db"
    log = _two_docs(db)
    put_enrichment(db, log, "s:med", tags=("medical",))
    put_enrichment(db, log, "s:gar", tags=("garden",))
    home = _Gate(name="home wiki")                              # ready for no chat yet
    fake = FakeSink()
    runner = _runner(db, log, fake, close_after, enriched=True, manual="team",
                     tags_filter=("medical",), delivery_preconditions=[home])
    approvals = runner.gate.approvals
    # not waiting for the home wiki:
    assert runner.gate.verdict("s:gar") == Verdict("excluded", ("garden",))
    assert runner.gate.verdict("s:med") == Verdict("deferred", ("medical",), ("home wiki",))
    s = runner.sync()
    assert (s.n_excluded, s.n_deferred, s.n_unapproved, fake.calls) == (1, 1, 0, 0)
    assert runner.cursor.pending_get("hindsight", "") == {"s:med"}   # waits on the retry list

    home.ready_ids.add("s:med")
    assert runner.gate.verdict("s:med") == Verdict("unapproved", ("medical",))
    approvals.decide("s:med", "approved", ING)
    assert runner.gate.verdict("s:med") == Verdict("deliver", ("medical",))
    s = runner.sync()
    assert (s.n_items, set(fake.docs)) == (1, {"s:med"})
    # The plain preconditions still come first: without a current enrichment the chat waits
    # with no tags read.
    put_enrichment(db, log, "s:med", tags=("medical",), content_fp="an-older-content")
    assert runner.gate.verdict("s:med") == Verdict("deferred", (), ("enrichment",))
    log.close()


def test_a_deferred_verdict_names_every_precondition_not_ready(tmp_path, close_after):
    """In the order of gate: while one of `preconditions` is not ready, only those (a delivery
    precondition is not looked at, as gate does not reach it); then the delivery preconditions."""
    db = tmp_path / "t.db"
    log = _one_doc(db)
    a, b, c = _Gate({"s:x"}, "a"), _Gate((), "b"), _Gate((), "c")
    b2 = _Gate((), "b2")
    runner = _runner(db, log, FakeSink(), close_after, preconditions=[a, b, b2],
                     delivery_preconditions=[c])
    assert runner.gate.verdict("s:x").waiting == ("b", "b2")             # c is not reached yet
    b.ready_ids.add("s:x")
    b2.ready_ids.add("s:x")
    assert runner.gate.verdict("s:x").waiting == ("c",)
    c.ready_ids.add("s:x")
    assert runner.gate.verdict("s:x").kind == "deliver"
    assert _runner(db, log, FakeSink(), close_after).gate.verdict("s:x") == Verdict("deliver")
    log.close()


def test_the_verdict_waits_only_for_what_stops_the_gate(tmp_path, close_after):
    """Review of Task 3: the verdict names what gate stops at. A chat that is not enriched waits
    for the enrichment alone, never also for the home wiki; one the filter excludes waits for
    nothing (it is "excluded", not "deferred"); a deleted one neither. Only a chat past the
    filter waits for the home wiki."""
    db = tmp_path / "t.db"
    log = _two_docs(db)                                         # s:med, s:gar
    home = _Gate(name="home wiki")                              # no home file for any chat
    runner = _runner(db, log, FakeSink(), close_after, enriched=True, tags_filter=("medical",),
                     delivery_preconditions=[home])
    for doc in ("s:med", "s:gar"):                               # neither enriched
        assert runner.gate.verdict(doc) == Verdict("deferred", (), ("enrichment",))
    put_enrichment(db, log, "s:med", tags=("medical",))
    put_enrichment(db, log, "s:gar", tags=("garden",))
    assert runner.gate.verdict("s:gar") == Verdict("excluded", ("garden",))
    assert runner.gate.verdict("s:gar").waiting == ()
    assert runner.gate.verdict("s:med") == Verdict("deferred", ("medical",), ("home wiki",))
    home.ready_ids.add("s:med")
    assert runner.gate.verdict("s:med").waiting == ()
    home.ready_ids.clear()
    log.mark_deleted("s:med", ["s:med"], ING)
    assert runner.gate.verdict("s:med") == Verdict("deleted")
    assert runner.gate.verdict("s:med").waiting == ()
    log.close()


def test_the_warning_names_what_deferred_chats_wait_for(tmp_path, close_after):
    """A chat that waits for the home wiki is not blamed on the enrichment."""
    db = tmp_path / "t.db"
    log = _two_docs(db)                                         # s:med, s:gar
    put_enrichment(db, log, "s:med", tags=("medical",))         # s:gar never enriched
    home = _Gate({"s:gar"}, "home wiki", HomeWikiCurrent.waiting)   # s:med: no home file yet
    s = _runner(db, log, FakeSink(), close_after, enriched=True,
                delivery_preconditions=[home]).sync()
    assert (s.n_deferred, s.n_items) == (2, 0)
    assert s.warnings == [
        "1 conversation(s) wait for a current enrichment and none were pushed — run "
        "`spine enrich` (or `run --enrich`).",
        "1 conversation(s) wait for the home wiki (no chat file there for their current "
        "state): run `spine sync` with the home wiki first."]
    # A chat that is not enriched waits for its enrichment only, also without a home file (the
    # gate does not reach the home wiki before the enrichment is current).
    home.ready_ids.clear()
    s = _runner(db, log, FakeSink(), close_after, enriched=True,
                delivery_preconditions=[home]).sync()
    assert [w.split(" conversation(s) wait for ")[0] for w in s.warnings] == ["1", "1"]
    # Two plain preconditions that are not ready: the chat counts for both.
    gates = [_Gate(name="a"), _Gate(name="b")]
    s = SinkRunner(log, close_after(CursorStore(db)), FakeSink(), provider="other",
                   gate=Gate(log, preconditions=gates)).sync()
    assert s.warnings == ["2 wait for a", "2 wait for b"]
    # Only the home wiki: no word of the enrichment.
    put_enrichment(db, log, "s:gar", tags=("garden",))
    s = _runner(db, log, FakeSink(), close_after, enriched=True,
                delivery_preconditions=[home]).sync()
    assert s.warnings == [
        "2 conversation(s) wait for the home wiki (no chat file there for their current "
        "state): run `spine sync` with the home wiki first."]
    log.close()


def test_a_sync_asks_each_precondition_once_per_chat(tmp_path, close_after):
    """sync asks gate once per chat and counts the warnings from its verdicts,
    so no precondition is asked twice for a chat (a home wiki's precondition reads its file)."""
    db = tmp_path / "t.db"
    log = _two_docs(db)                                         # s:med, s:gar
    put_enrichment(db, log, "s:med", tags=("medical",))
    put_enrichment(db, log, "s:gar", tags=("garden",))
    a = _Gate({"s:med"}, "a")                                   # s:gar not ready
    b = _Gate((), "b")                                          # delivery: s:med not ready
    s = _runner(db, log, FakeSink(), close_after, preconditions=[a], delivery_preconditions=[b],
                tags_of=close_after(EnrichStore(db)).tags).sync()
    assert (s.n_deferred, s.n_items) == (2, 0)
    assert s.warnings == ["1 wait for a", "1 wait for b"]       # s:gar at `a`, s:med at `b`
    assert a.calls == Counter({"s:med": 1, "s:gar": 1})
    assert b.calls == Counter({"s:med": 1})                     # s:gar stopped at `a`
    log.close()


def test_the_waiting_text_comes_from_the_precondition(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    gate = _Gate((), "stub", waiting="{n} chat(s) wait for the stub")
    s = _runner(db, log, FakeSink(), close_after, preconditions=[gate]).sync()
    assert s.warnings == ["1 chat(s) wait for the stub"]
    log.close()


def test_n_waiting_counts_each_precondition_also_when_chats_went_out(tmp_path, close_after):
    """The app reads `n_waiting`, set on every sync: each precondition of the gate with the
    held-back chats waiting for it, also 0 and also when chats went out (no warning then)."""
    db = tmp_path / "t.db"
    log = _two_docs(db)                                         # s:med, s:gar
    put_enrichment(db, log, "s:med", tags=("medical",))         # s:gar never enriched
    # s:med enriched and in the home wiki -> sent; s:gar not enriched -> held for its enrichment
    home = _Gate({"s:med"}, "home wiki")
    s = _runner(db, log, FakeSink(), close_after, enriched=True,
                delivery_preconditions=[home]).sync()
    assert s.n_items > 0 and s.n_deferred == 1
    assert s.n_waiting == {"enrichment": 1, "home wiki": 0}
    assert list(s.n_waiting) == ["enrichment", "home wiki"]     # in the gate's order
    assert s.warnings == []                      # the terminal warning is unchanged
    log.close()


def test_n_waiting_counts_a_chat_for_every_precondition_it_waits_for(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = _two_docs(db)                                         # s:med, s:gar
    s = SinkRunner(log, close_after(CursorStore(db)), FakeSink(), provider="other",
                   gate=Gate(log, preconditions=[_Gate(name="a"), _Gate(name="b")])).sync()
    assert s.n_deferred == 2 and s.n_waiting == {"a": 2, "b": 2}
    log.close()


def test_n_waiting_is_empty_for_a_gate_without_preconditions(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    assert _runner(db, log, FakeSink(), close_after).sync().n_waiting == {}
    log.close()


def test_waiting_counts_name_a_shared_precondition_once_at_its_first_place(tmp_path):
    log = EventLog(tmp_path / "t.db")
    gate = Gate(log, preconditions=[_Gate(name="a"), _Gate(name="b")],
                delivery_preconditions=[_Gate(name="c"), _Gate(name="a")])
    counts = gate.waiting_counts(Counter({"c": 3, "a": 1}))
    assert counts == {"a": 1, "b": 0, "c": 3} and list(counts) == ["a", "b", "c"]
    log.close()


def _two_docs(db):
    """Append two linear conversations 's:med' and 's:gar' and return the EventLog."""
    log = EventLog(db)
    for did, title in (("s:med", "M"), ("s:gar", "G")):
        e = finalize(RawEvent(source="s", document_id=did, role="user", content="hi",
                              ts="2026-01-01T00:00:00+00:00", ts_source="original",
                              meta={"title": title}), None, "2026-01-01T00:00:00+00:00")
        log.append([e])
    return log


def test_tags_filter_pushes_match_excludes_nonmatch(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = _two_docs(db)
    put_enrichment(db, log, "s:med", tags=("medical",))
    put_enrichment(db, log, "s:gar", tags=("garden",))
    fake = FakeSink()
    runner = _runner(db, log, fake, close_after, enriched=True, tags_filter=("medical",))
    cur = runner.cursor
    s = runner.sync()
    assert set(fake.docs) == {"s:med"}          # only the medical doc pushed
    assert s.n_excluded == 1 and s.n_items == 1
    assert cur.pending_get("hindsight", "") == set()   # excluded doc is NOT left pending
    log.close()


def test_include_untagged_routes_enriched_docs_without_tags(tmp_path, close_after):
    def _enriched_without_tags(db):                # one doc, current enrichment, zero tags
        log = _one_doc(db)
        put_enrichment(db, log, "s:x", tags=())
        return log
    # without include_untagged: excluded (own DB -> independent of the run below)
    log1 = _enriched_without_tags(tmp_path / "a.db")
    f1 = FakeSink()
    s1 = _runner(tmp_path / "a.db", log1, f1, close_after, enriched=True,
                 tags_filter=("medical",)).sync()
    assert f1.calls == 0 and s1.n_excluded == 1
    # with include_untagged: pushed (the uncategorized sweep)
    log2 = _enriched_without_tags(tmp_path / "b.db")
    f2 = FakeSink()
    s2 = _runner(tmp_path / "b.db", log2, f2, close_after, enriched=True,
                 tags_filter=("medical",), include_untagged=True).sync()
    assert set(f2.docs) == {"s:x"} and s2.n_excluded == 0
    log1.close(); log2.close()


def test_include_untagged_still_excludes_a_tagged_non_matching_doc(tmp_path, close_after):
    """include_untagged adds the chats without tags; a chat with tags of which none matches
    stays excluded."""
    db = tmp_path / "t.db"
    log = _two_docs(db)
    put_enrichment(db, log, "s:med", tags=())
    put_enrichment(db, log, "s:gar", tags=("garden",))
    fake = FakeSink()
    s = _runner(db, log, fake, close_after, enriched=True, tags_filter=("medical",),
                include_untagged=True).sync()
    assert set(fake.docs) == {"s:med"}
    assert (s.n_excluded, s.n_items) == (1, 1)
    log.close()


def test_excluded_enriched_doc_is_dropped_from_revisit_set(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    put_enrichment(db, log, "s:x", tags=("garden",))
    runner = _runner(db, log, FakeSink(), close_after, enriched=True, tags_filter=("medical",))
    cur = runner.cursor
    cur.pending_add("hindsight", "", "s:x")    # pretend it was deferred on a prior run
    s = runner.sync()
    assert s.n_excluded == 1
    assert cur.pending_get("hindsight", "") == set()   # enriched-but-excluded -> removed
    log.close()


def test_sync_without_tags_of_attaches_nothing(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = EventLog(db)
    e = finalize(RawEvent(source="s", document_id="s:x", role="user", content="hi",
                          ts="2026-01-01T00:00:00+00:00", ts_source="original"),
                 None, "2026-01-01T00:00:00+00:00")
    log.append([e])
    fake = FakeSink()
    _runner(db, log, fake, close_after).sync()
    assert fake.tags_by_doc["s:x"] == ()
    log.close()


def test_warns_when_everything_deferred(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    s = _runner(db, log, FakeSink(), close_after, enriched=True).sync()   # nothing enriched yet
    assert s.n_deferred == 1 and s.n_items == 0
    assert s.warnings == ["1 conversation(s) wait for a current enrichment and none were pushed "
                          "— run `spine enrich` (or `run --enrich`)."]
    log.close()


def test_no_warning_when_routing_off(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    s = _runner(db, log, FakeSink(), close_after).sync()
    assert s.warnings == []
    log.close()


def test_mixed_deferred_and_failed_coexist_in_revisit_set(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = _two_docs(db)                         # s:med, s:gar
    put_enrichment(db, log, "s:med", tags=("medical",))    # s:gar never enriched (waits)
    # _FlakySink 500s on s:med (the enriched doc that WOULD push) -> failed; s:gar -> deferred
    runner = _runner(db, log, _FlakySink("s:med"), close_after, enriched=True)
    cur = runner.cursor
    s = runner.sync()
    assert s.n_failed == 1 and s.n_deferred == 1            # disjoint causes, one each
    assert s.failed[0][0] == "s:med"
    assert cur.pending_get("hindsight", "") == {"s:med", "s:gar"}   # both parked in the one set
    log.close()


# --- a sink with render_chat gets its own rendering, not render_branch's ---

class _SelfRenderingSink(FakeSink):
    """The RadarSink shape: render_chat(document_id, events, tags) builds the payload upsert
    receives, one per branch."""

    def __init__(self, namespace=""):
        super().__init__(namespace=namespace)
        self.received: list = []
        self.rendered_tags: list = []

    def render_chat(self, document_id, events, tags=()):
        from spine.branches import enumerate_branches
        self.rendered_tags.append(tags)
        return [[t.id for t in b.turns] for b in enumerate_branches(events)]

    def upsert(self, payload, *, async_=False):
        self.received.append(payload)


def test_sink_with_render_receives_its_own_rendering(tmp_path, close_after):
    from spine.branches import enumerate_branches
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX_CHATGPT / "forks.json", source="chatgpt", log=log, now=ING)
    sink = _SelfRenderingSink()
    summary = SinkRunner(log, close_after(CursorStore(db)), sink, provider="radar").sync()
    expected = [[t.id for t in b.turns]
                for doc in sorted({e.document_id for e in read_events(log)})
                for b in enumerate_branches(log.events_for_document(doc))]
    assert sink.received == expected            # one payload per branch, straight from render
    assert summary.n_items == len(expected) and len(expected) > 2   # fork -> more than 1 per doc
    log.close()


def test_sink_render_gets_the_documents_tags(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    put_enrichment(db, log, "s:x", tags=("ai",))
    sink = _SelfRenderingSink()
    SinkRunner(log, close_after(CursorStore(db)), sink, provider="radar",
               gate=Gate(log, tags_of=close_after(EnrichStore(db)).tags)).sync()
    assert sink.rendered_tags == [("ai",)]
    log.close()


class _ChatRenderingSink(FakeSink):
    """The WikiSink shape: render_chat(document_id, events, tags) builds the one item of a
    whole chat."""

    def __init__(self, namespace=""):
        super().__init__(namespace=namespace)
        self.received: list = []
        self.chats: list = []

    def upsert(self, payload, *, async_=False):
        self.received.append(payload)

    def render_chat(self, document_id, events, tags=()):
        self.chats.append((document_id, [e.id for e in events], tags))
        return [f"chat {document_id}"]


def test_render_chat_hook_gives_one_item_per_chat(tmp_path, close_after):
    from spine.branches import enumerate_branches
    db = tmp_path / "t.db"
    log = EventLog(db)
    for name in (BASE, GROW, FORK):                  # one chat with two branches
        ingest_copy(FIX / name, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    events = log.events_for_document(doc)
    assert len(enumerate_branches(events)) == 2
    put_enrichment(db, log, doc, tags=("ai",))
    sink = _ChatRenderingSink()
    runner = SinkRunner(log, close_after(CursorStore(db)), sink, provider="wiki",
                        gate=Gate(log, tags_of=close_after(EnrichStore(db)).tags))
    summary = runner.sync()
    assert sink.received == [f"chat {doc}"]          # one upsert for the chat
    assert summary.n_items == 1 and summary.n_failed == 0
    assert sink.chats == [(doc, [e.id for e in events], ("ai",))]   # all events, its tags
    assert render_items(sink, doc, events, ("ai",)) == [f"chat {doc}"]
    log.close()


def test_hindsight_sink_still_posts_render_branch_transcript(tmp_path, monkeypatch, close_after):
    """Without an author HindsightSink posts render_branch's SinkDocument, the transcript, as
    one item."""
    from spine.sink import hindsight
    from spine.branches import enumerate_branches
    from spine.sink.render import render_branch
    posted = capture_posts(monkeypatch)
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc_id,) = {e.document_id for e in read_events(log)}
    put_enrichment(db, log, doc_id, tags=("ai",))
    sink = hindsight.HindsightSink("http://h", "knowledge", namespace="c/knowledge")
    _runner(db, log, sink, close_after, tags_of=close_after(EnrichStore(db)).tags).sync()
    (branch,) = enumerate_branches(log.events_for_document(doc_id))
    doc = render_branch(branch, tags=("ai",))
    assert [call["body"] for call in posted] == [{"async": False, "items": [
        {"content": doc.content, "document_id": doc.document_id,
         "context": doc.context, "timestamp": doc.timestamp, "tags": ["ai"]}]}]
    log.close()


def test_runner_posts_the_author_context_to_hindsight(tmp_path, monkeypatch, close_after):
    """with_author: the runner renders through HindsightSink.render_chat, so the posted item names the
    author in its context; content, id, timestamp and tags stay render_branch's."""
    from spine.sink import hindsight
    from spine.branches import enumerate_branches
    from spine.sink.render import author_context, render_branch
    posted = capture_posts(monkeypatch)
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc_id,) = {e.document_id for e in read_events(log)}
    put_enrichment(db, log, doc_id, tags=("ai",))
    sink = hindsight.HindsightSink("http://h", "team", namespace="c/team", author="Ada Example")
    _runner(db, log, sink, close_after, tags_of=close_after(EnrichStore(db)).tags).sync()
    (branch,) = enumerate_branches(log.events_for_document(doc_id))
    doc = render_branch(branch, tags=("ai",))
    assert doc.context                                  # the chat's title
    assert [call["body"] for call in posted] == [{"async": False, "items": [
        {"content": doc.content, "document_id": doc.document_id,
         "context": author_context("Ada Example", doc.context), "timestamp": doc.timestamp,
         "tags": ["ai"]}]}]
    log.close()


# --- optional sink hooks: finish() once per run, listed (deleted) chats never delivered ---

def test_runner_calls_finish_once_after_upserts(tmp_path, close_after):
    class _OrderSink(FakeSink):
        calls_at_finish = None

        def finish(self):
            self.calls_at_finish = self.calls        # upserts done by the time finish runs
            super().finish()

    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX_CHATGPT / "forks.json", source="chatgpt", log=log, now=ING)
    sink = _OrderSink()
    runner = _runner(db, log, sink, close_after)
    runner.sync()
    assert sink.finish_calls == 1
    assert sink.calls > 0 and sink.calls_at_finish == sink.calls
    runner.replay()                                  # replay is one run too: exactly one more
    assert sink.finish_calls == 2
    log.close()


def test_finish_error_is_reported_and_cursor_still_advances(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    cur = close_after(CursorStore(db))
    head = log.stats()["max_offset"]
    cursor_at_finish = []

    class _FailingFinishSink(FakeSink):
        def finish(self):
            cursor_at_finish.append(cur.get("hindsight", ""))   # cursor is set BEFORE finish
            raise RuntimeError("boom")

    sink = _FailingFinishSink()
    summary = SinkRunner(log, cur, sink, provider="hindsight").sync()
    assert summary.finish_error == "boom"
    assert cursor_at_finish == [head] and cur.get("hindsight", "") == head
    assert sink.calls == 1 and summary.n_failed == 0      # the upserts themselves succeeded
    assert summary.finish is None
    log.close()


def test_what_finish_returns_is_in_the_summary(tmp_path, close_after):
    class _CountingSink(FakeSink):
        def finish(self):
            super().finish()
            return {"chats_new": self.calls, "committed": True}

    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    summary = SinkRunner(log, close_after(CursorStore(db)), _CountingSink(),
                         provider="wiki").sync()
    assert summary.finish == {"chats_new": 1, "committed": True}
    assert summary.finish_error is None
    # A finish() that returns None (FakeSink) leaves the field empty.
    summary = _runner(db, log, FakeSink("other"), close_after).sync()
    assert summary.finish is None
    log.close()


def test_runner_never_upserts_a_listed_chat(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    log.mark_deleted(doc, [doc], ING)                 # listed, events not purged (yet)
    sink = FakeSink()
    summary = _runner(db, log, sink, close_after).sync()
    assert sink.calls == 0
    assert summary.n_conversations == 0 and summary.n_failed == 0
    log.close()


def test_runner_drops_a_listed_chat_from_the_retry_list(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    cur = close_after(CursorStore(db))
    SinkRunner(log, cur, _FlakySink(doc), provider="hindsight").sync()
    assert cur.pending_get("hindsight", "") == {doc}
    log.mark_deleted(doc, [doc], ING)
    sink = FakeSink()
    SinkRunner(log, cur, sink, provider="hindsight").sync()
    assert sink.calls == 0                            # the retry is not delivered either
    assert cur.pending_get("hindsight", "") == set()
    log.close()


def test_fake_sink_delete_records_ids_and_tolerates_missing():
    from spine.sink.base import SinkDocument
    sink = FakeSink()
    sink.upsert(SinkDocument("s:a", "x", None, None))
    sink.upsert(SinkDocument("s:a#b", "y", None, None))
    sink.delete(["s:a", "s:never-sent"])              # a missing id counts as done
    assert sink.docs == {"s:a#b": "y"}
    assert sink.deleted == ["s:a", "s:never-sent"]


# --- approval = "manual": the approval is the last gate stage ---

def test_manual_sink_delivers_nothing_without_approval(tmp_path, close_after):
    db = tmp_path / "t.db"
    log, sink = EventLog(db), FakeSink("team")
    runner = _runner(db, log, sink, close_after, manual="team")
    cursor = runner.cursor
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    s = runner.sync()
    assert (s.n_unapproved, s.n_items, sink.calls) == (1, 0, 0)
    assert cursor.pending_get("hindsight", "team") == set()
    log.close()


def test_approved_and_enqueued_chat_is_delivered_on_the_next_sync(tmp_path, close_after):
    db = tmp_path / "t.db"
    log, sink = EventLog(db), FakeSink("team")
    runner = _runner(db, log, sink, close_after, manual="team")
    gate, cursor = runner.gate.approvals, runner.cursor
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    runner.sync()
    gate.decide(doc, "approved", ING)
    runner.enqueue(doc)
    assert cursor.pending_get("hindsight", "team") == {doc}     # the key sync reads
    s = runner.sync()
    assert (s.n_new_events, s.n_items, s.n_unapproved) == (0, 1, 0)
    assert set(sink.docs) == {doc}
    assert cursor.pending_get("hindsight", "team") == set()
    log.close()


def test_grown_chat_after_approval_waits_for_a_new_approval(tmp_path, close_after):
    db = tmp_path / "t.db"
    log, sink = EventLog(db), FakeSink("team")
    runner = _runner(db, log, sink, close_after, manual="team")
    gate = runner.gate.approvals
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    gate.decide(doc, "approved", ING)
    runner.enqueue(doc)
    assert runner.sync().n_items == 1
    delivered = dict(sink.docs)
    ingest_copy(FIX / GROW, source="perplexity", log=log, now=ING)    # the chat goes on
    s = runner.sync()
    assert (s.n_unapproved, s.n_items) == (1, 0)
    assert sink.docs == delivered                    # the approved version stays, no new turns
    assert gate.status(doc) == "changed"
    log.close()


def test_turns_ingested_right_after_the_gate_check_are_not_delivered(tmp_path, close_after):
    db = tmp_path / "t.db"
    log, sink = EventLog(db), FakeSink("team")
    runner = _runner(db, log, sink, close_after, manual="team")
    gate = runner.gate.approvals
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    gate.decide(doc, "approved", ING)
    runner.enqueue(doc)
    approved = {d.document_id: d.content
                for d in render_items(sink, doc, log.events_for_document(doc), ())}
    checked = runner.gate.verdict

    def gate_then_ingest(document_id):          # another process ingests during the sync
        verdict = checked(document_id)
        other = EventLog(tmp_path / "t.db")
        try:
            ingest_copy(FIX / GROW, source="perplexity", log=other, now=ING)
        finally:
            other.close()
        return verdict

    runner.gate.verdict = gate_then_ingest
    assert runner.sync().n_items == 1
    assert sink.docs == approved                 # only the approved turns, not the new ones
    assert gate.status(doc) == "changed"
    runner.gate.verdict = checked
    assert runner.sync().n_unapproved == 1       # the new turns wait for a new approval
    assert sink.docs == approved
    log.close()


def test_rejected_chat_on_the_retry_list_is_never_delivered(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = EventLog(db)
    runner = _runner(db, log, FakeSink("team"), close_after, manual="team")
    gate, cursor = runner.gate.approvals, runner.cursor
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    gate.decide(doc, "approved", ING)
    runner.enqueue(doc)
    flaky = SinkRunner(log, cursor, _FlakySink(doc, namespace="team"), provider="hindsight",
                       gate=Gate(log, approvals=gate))
    assert flaky.sync().n_failed == 1
    assert cursor.pending_get("hindsight", "team") == {doc}       # waiting for its retry
    gate.decide(doc, "rejected", ING)
    healthy = FakeSink("team")
    s = SinkRunner(log, cursor, healthy, provider="hindsight",
                   gate=Gate(log, approvals=gate)).sync()
    assert healthy.calls == 0 and s.n_unapproved == 1
    assert cursor.pending_get("hindsight", "team") == set()
    log.close()


def test_replay_delivers_only_approved_chats(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = EventLog(db)
    runner = _runner(db, log, FakeSink("team"), close_after, manual="team")
    gate, cursor = runner.gate.approvals, runner.cursor
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (base_doc,) = log.document_ids()
    ingest_copy(FIX / LORA, source="perplexity", log=log, now=ING)
    runner.sync()
    gate.decide(base_doc, "approved", ING)
    fresh = FakeSink("team")                          # e.g. a new, empty team bank
    s = SinkRunner(log, cursor, fresh, provider="hindsight",
                   gate=Gate(log, approvals=gate)).replay()
    assert set(fresh.docs) == {base_doc}
    assert (s.n_items, s.n_unapproved) == (1, 1)
    log.close()


def test_gate_reports_excluded_before_unapproved(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    put_enrichment(db, log, "s:x", tags=("garden",))
    runner = _runner(db, log, FakeSink("team"), close_after, enriched=True, manual="team",
                     tags_filter=("medical",))
    assert runner.gate.verdict("s:x") == Verdict("excluded", ("garden",))
    s = runner.sync()
    assert (s.n_excluded, s.n_unapproved) == (1, 0)
    log.close()


def test_gate_reports_deleted_and_deferred_before_unapproved(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    ready = _Gate()                                        # s:x not ready
    runner = _runner(db, log, FakeSink("team"), close_after, manual="team",
                     preconditions=[ready])
    gate = runner.gate.approvals
    assert runner.gate.verdict("s:x") == Verdict("deferred", (), ("gate",))
    ready.ready_ids.add("s:x")
    assert runner.gate.verdict("s:x") == Verdict("unapproved")
    gate.decide("s:x", "approved", ING)
    assert runner.gate.verdict("s:x") == Verdict("deliver")
    log.mark_deleted("s:x", ["s:x"], ING)
    assert runner.gate.verdict("s:x") == Verdict("deleted")
    log.close()


def test_auto_sink_ignores_approvals(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    ApprovalGate(log, close_after(ApprovalStore(db)), "team").decide(doc, "rejected", ING)
    sink = FakeSink("team")
    s = _runner(db, log, sink, close_after).sync()
    assert set(sink.docs) == {doc} and s.n_unapproved == 0
    log.close()


def test_chat_deleted_during_the_sync_is_not_delivered_and_leaves_the_retry_list(tmp_path,
                                                                                   close_after):
    """A concurrent `spine delete` lists the chat after the pre-check: the gate says "deleted"."""
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    cur = close_after(CursorStore(db))
    cur.pending_add("hindsight", "", doc)            # waiting for a retry
    sink = FakeSink()
    progress = []
    runner = SinkRunner(log, cur, sink, provider="hindsight",
                        progress=lambda i, n, d, items: progress.append((i, n, d, items)))
    checked = runner.gate.verdict

    def delete_then_gate(document_id):
        log.mark_deleted(document_id, [document_id], ING)
        return checked(document_id)

    runner.gate.verdict = delete_then_gate
    s = runner.sync()
    assert sink.calls == 0 and (s.n_items, s.n_failed) == (0, 0)
    assert cur.pending_get("hindsight", "") == set()
    assert progress == [(1, 1, doc, 0)]
    log.close()


def test_an_unknown_gate_verdict_is_an_error(tmp_path, close_after):
    db = tmp_path / "t.db"
    log, sink = EventLog(db), FakeSink()
    runner = _runner(db, log, sink, close_after)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    runner.gate.verdict = lambda document_id: Verdict("bogus")
    with pytest.raises(ValueError, match="unknown gate verdict 'bogus'"):
        runner.sync()
    assert sink.calls == 0
    log.close()


# --- the correction pass: a sink with delivered/outdated gets again what differs from it ---

def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class _SyncingSink(FakeSink):
    """The HindsightSummarySink shape: render_chat gives one item per chat, `<chat id>#summary`,
    its text from `texts` (default "v1": what the home wiki's chat file says); `bank` is the
    provider's copy {item id: content}, written by upsert. delivered lists it by chat id with the
    SHA-256 of each content (raises `listing_error` if set); outdated compares an item with the
    bank's text (raises RuntimeError(`broken`) if set). `rendered` records the chat ids
    render_chat got, `compared` (chat id, hash) per outdated call."""

    def __init__(self, namespace="team"):
        super().__init__(namespace)
        self.texts: dict[str, str] = {}
        self.bank: dict[str, str] = {}
        self.rendered: list[str] = []
        self.compared: list[tuple[str, str]] = []
        self.listing_error: Exception | None = None
        self.broken: str | None = None
        self.not_spines: set[str] = set()       # chats whose home file a person adopted

    def render_chat(self, document_id, events, tags=()):
        self.rendered.append(document_id)
        if document_id in self.not_spines:
            raise ChatNotDeliverable(document_id, Message("chat_file.not_spines",
                                                          {"path": "chats/x.md"}))
        return [SinkDocument(f"{document_id}#summary", self.texts.get(document_id, "v1"), None,
                             None, tuple(tags))]

    def upsert(self, doc, *, async_=False):
        super().upsert(doc, async_=async_)
        self.bank[doc.document_id] = doc.content

    def delivered(self):
        if self.listing_error is not None:
            raise self.listing_error
        return {item.removesuffix("#summary"): _sha(content) for item, content in self.bank.items()}

    def outdated(self, doc, content_hash):
        self.compared.append((doc.document_id.removesuffix("#summary"), content_hash))
        if self.broken is not None:
            raise RuntimeError(self.broken)
        return self.bank.get(doc.document_id) != doc.content


def _delivered_once(tmp_path, close_after, **kw):
    """BASE in a fresh SSOT, delivered by one sync of a runner (`kw`: _runner's) into a
    _SyncingSink: (log, sink, runner, doc)."""
    db = tmp_path / "t.db"
    log, sink = EventLog(db), _SyncingSink()
    runner = _runner(db, log, sink, close_after, **kw)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    assert runner.sync().n_items == 1
    sink.rendered.clear()
    return log, sink, runner, doc


def test_sync_delivered_resends_a_chat_whose_document_differs(tmp_path, close_after):
    log, sink, runner, doc = _delivered_once(tmp_path, close_after)
    sink.texts[doc] = "v2"                     # e.g. a correction in the home wiki's chat file
    s = runner.sync()
    assert (s.n_synced, s.n_items, s.n_conversations, s.n_failed) == (1, 0, 0, 0)
    assert sink.bank == {f"{doc}#summary": "v2"} and sink.calls == 2
    assert sink.compared == [(doc, _sha("v1"))]          # the stored hash, by chat id
    assert sink.async_by_doc == {f"{doc}#summary": False}
    assert s.finish_error is None
    log.close()


def test_a_chat_not_deliverable_is_named_once_and_not_retried(tmp_path, close_after):
    """render_chat refuses the chat for good (ChatNotDeliverable: the home wiki's file is a
    person's): no failure and not on the retry list; the delivery loop names it once in
    `skipped`, the correction pass never (it would on every run)."""
    db = tmp_path / "t.db"
    log, sink = EventLog(db), _SyncingSink()
    runner = _runner(db, log, sink, close_after)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    sink.not_spines.add(doc)
    s = runner.sync()
    assert (s.n_items, s.n_failed, s.failed) == (0, 0, [])
    [(skipped, reason)] = s.skipped
    assert skipped == doc and reason.startswith("the home wiki's chat file chats/x.md is not ")
    assert [m.code for m in messages_of(reason)] == ["chat_file.not_spines"]
    assert runner.cursor.pending_get("hindsight", sink.namespace) == set()
    sink.bank[f"{doc}#summary"] = "an older summary"       # the bank holds one from before
    s = runner.sync()
    assert (s.skipped, s.n_failed, s.n_synced) == ([], 0, 0)
    assert sink.rendered == [doc, doc] and sink.calls == 0
    log.close()


def test_sync_delivered_leaves_equal_documents_alone(tmp_path, close_after):
    log, sink, runner, doc = _delivered_once(tmp_path, close_after)
    s = runner.sync()
    assert (s.n_synced, s.n_items) == (0, 0)
    assert sink.compared == [(doc, _sha("v1"))] and sink.calls == 1     # compared, not sent
    log.close()


def test_sync_delivered_skips_documents_this_ssot_does_not_know(tmp_path, close_after):
    log, sink, runner, doc = _delivered_once(tmp_path, close_after)
    sink.bank["claude-chat:colleague#summary"] = "theirs"       # a shared bank: not our chat
    s = runner.sync()
    assert s.n_synced == 0 and s.n_failed == 0
    assert sink.rendered == [doc] and sink.compared == [(doc, _sha("v1"))]
    assert sink.bank["claude-chat:colleague#summary"] == "theirs" and sink.calls == 1
    log.close()


def test_sync_delivered_never_sends_an_unapproved_state(tmp_path, close_after):
    """Mutation check: without the gate check in _sync_delivered this test fails."""
    db = tmp_path / "t.db"
    log, sink = EventLog(db), _SyncingSink()
    runner = _runner(db, log, sink, close_after, manual="team")
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    runner.gate.approvals.decide(doc, "approved", ING)
    runner.enqueue(doc)
    assert runner.sync().n_items == 1
    ingest_copy(FIX / GROW, source="perplexity", log=log, now=ING)    # not approved as it is now
    s = runner.sync()
    assert (s.n_unapproved, s.n_items, s.n_synced) == (1, 0, 0)
    assert runner.cursor.pending_get("hindsight", "team") == set()
    sink.texts[doc] = "v2"                     # the home wiki's chat file of the new state
    s = runner.sync()
    assert (s.n_conversations, s.n_synced, s.n_failed) == (0, 0, 0)
    assert sink.bank == {f"{doc}#summary": "v1"} and sink.calls == 1
    log.close()


def test_sync_delivered_skips_what_this_run_handled(tmp_path, close_after):
    db = tmp_path / "t.db"
    log, sink = EventLog(db), _SyncingSink()
    runner = _runner(db, log, sink, close_after)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    s = runner.sync()
    assert (s.n_items, s.n_synced) == (1, 0)
    assert sink.rendered == [doc] and sink.compared == [] and sink.calls == 1
    log.close()


def test_sync_delivered_counts_a_failing_chat_as_failed_and_retries_it(tmp_path, close_after):
    log, sink, runner, doc = _delivered_once(tmp_path, close_after)
    sink.broken = "boom"
    s = runner.sync()
    assert (s.n_failed, s.failed, s.n_synced) == (1, [(doc, "boom")], 0)
    assert runner.cursor.pending_get("hindsight", "team") == {doc}
    sink.broken, sink.texts[doc] = None, "v2"
    s = runner.sync()                          # the retry list brings it back: delivered in full
    assert (s.n_conversations, s.n_items, s.n_failed, s.n_synced) == (1, 1, 0, 0)
    assert sink.bank == {f"{doc}#summary": "v2"}
    assert runner.cursor.pending_get("hindsight", "team") == set()
    log.close()


def test_sync_reports_a_listing_failure_as_finish_failed(tmp_path, close_after):
    db = tmp_path / "t.db"
    log, sink = EventLog(db), _SyncingSink()
    runner = _runner(db, log, sink, close_after)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    sink.listing_error = RuntimeError("cannot list the bank's documents: HTTP 500")
    s = runner.sync()
    assert s.finish_error == ("cannot sync from the home wiki: cannot list the bank's documents: "
                              "HTTP 500")
    assert runner.cursor.get("hindsight", "team") == log.stats()["max_offset"]
    assert (s.n_items, s.n_failed, s.n_synced) == (1, 0, 0)       # the loop's delivery stays
    assert sink.bank == {f"{doc}#summary": "v1"}
    assert runner.cursor.pending_get("hindsight", "team") == set()
    log.close()


def test_sync_reports_a_network_error_of_the_listing_as_finish_failed(tmp_path, close_after):
    log, sink, runner, doc = _delivered_once(tmp_path, close_after)
    sink.listing_error = urllib.error.URLError("refused")
    s = runner.sync()                          # no exception escapes
    assert s.finish_error == "cannot sync from the home wiki: <urlopen error refused>"
    assert (s.n_synced, s.n_failed) == (0, 0) and sink.compared == []
    log.close()


def test_a_resend_counts_as_pushed_for_the_waiting_warning(tmp_path, close_after):
    db = tmp_path / "t.db"
    log, sink = _two_docs(db), _SyncingSink()            # s:med, s:gar
    home = _Gate({"s:gar"}, "home wiki")                 # s:med waits
    runner = _runner(db, log, sink, close_after, delivery_preconditions=[home])
    s = runner.sync()
    assert (s.n_items, s.n_deferred, s.warnings) == (1, 1, [])
    sink.texts["s:gar"] = "v2"
    s = runner.sync()                          # nothing delivered, one chat re-sent: no warning
    assert (s.n_items, s.n_deferred, s.n_synced, s.warnings) == (0, 1, 1, [])
    s = runner.sync()                          # nothing re-sent either: the warning is back
    assert (s.n_synced, s.warnings) == (0, ["1 wait for home wiki"])
    log.close()


def test_sync_delivered_reports_a_chat_sent_again(tmp_path, close_after):
    seen = []
    log, sink, runner, doc = _delivered_once(tmp_path, close_after,
                                             resent=lambda *row: seen.append(row))
    assert runner.sync().n_synced == 0
    assert seen == []                          # delivered, then compared and equal: no line
    sink.texts[doc] = "v2"
    assert runner.sync().n_synced == 1
    assert seen == [(1, 1, doc, 1)]            # (index, chats to compare, chat, items sent)
    log.close()


def test_sync_delivered_counts_the_chats_it_compares(tmp_path, close_after):
    """The index is the chat's place among the chats the pass compares, so the lines of a long
    pass tell how far it is; a chat that needs nothing sent prints none."""
    db = tmp_path / "t.db"
    log, sink, seen = _two_docs(db), _SyncingSink(), []          # s:med, s:gar
    runner = _runner(db, log, sink, close_after, resent=lambda *row: seen.append(row))
    assert runner.sync().n_items == 2
    sink.texts["s:med"] = "v2"
    assert runner.sync().n_synced == 1
    assert seen == [(2, 2, "s:med", 1)]
    log.close()


def test_sync_delivered_reports_a_failing_chat(tmp_path, close_after):
    seen = []
    log, sink, runner, doc = _delivered_once(tmp_path, close_after,
                                             resent=lambda *row: seen.append(row))
    sink.broken = "boom"
    assert runner.sync().n_failed == 1
    assert seen == [(1, 1, doc, 0)]
    log.close()


class _ExtractingSink(_SyncingSink):
    """A _SyncingSink with HindsightSink's `extracting`: the item ids in `open` (raises
    `extracting_error` if set). `calls` records "extracting" and "delivered" in call order."""

    def __init__(self, namespace="team"):
        super().__init__(namespace)
        self.open: set[str] = set()
        self.extracting_error: Exception | None = None
        self.order: list[str] = []

    def extracting(self):
        self.order.append("extracting")
        if self.extracting_error is not None:
            raise self.extracting_error
        return set(self.open)

    def delivered(self):
        self.order.append("delivered")
        return super().delivered()


def _extracting_once(tmp_path, close_after):
    db = tmp_path / "t.db"
    log, sink = EventLog(db), _ExtractingSink()
    runner = _runner(db, log, sink, close_after, async_sources={"perplexity"})
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    assert runner.sync().n_items == 1
    assert sink.async_by_doc == {f"{doc}#summary": True}
    return log, sink, runner, doc


def test_sync_delivered_skips_a_document_hindsight_is_still_extracting(tmp_path, close_after):
    # Break caught: an async summary lists its old hash while Hindsight extracts it; the
    # correction pass sent it again, run after run.
    log, sink, runner, doc = _extracting_once(tmp_path, close_after)
    sink.texts[doc], sink.open = "v2", {f"{doc}#summary"}
    sink.order.clear()
    s = runner.sync()
    assert (s.n_synced, s.n_failed, s.finish_error) == (0, 0, None)
    assert sink.compared == [] and sink.bank == {f"{doc}#summary": "v1"}
    # Listed before the documents: an operation that finishes in between has its new hash there.
    assert sink.order == ["extracting", "delivered"]
    assert runner.cursor.pending_get("hindsight", "team") == set()
    sink.open = set()                          # Hindsight has finished: the next run compares
    s = runner.sync()
    assert s.n_synced == 1 and sink.bank == {f"{doc}#summary": "v2"}
    log.close()


def test_sync_delivered_without_async_sources_does_not_ask_what_is_extracting(tmp_path,
                                                                             close_after):
    # Nothing is sent async: two GETs of the operations each run would buy nothing.
    db = tmp_path / "t.db"
    log, sink = EventLog(db), _ExtractingSink()
    runner = _runner(db, log, sink, close_after)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    runner.sync()
    assert sink.order == ["delivered"]
    log.close()


def test_sync_delivered_reports_a_failing_operations_listing_as_finish_failed(tmp_path,
                                                                             close_after):
    log, sink, runner, doc = _extracting_once(tmp_path, close_after)
    sink.extracting_error = RuntimeError("cannot list open operations: HTTP 500")
    sink.order.clear()
    s = runner.sync()
    assert s.finish_error == ("cannot sync from the home wiki: cannot list open operations: "
                              "HTTP 500")
    assert (s.n_synced, s.n_failed) == (0, 0) and sink.order == ["extracting"]
    log.close()


def test_sync_of_a_sink_without_delivered_has_no_n_synced(tmp_path, close_after):
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    assert _runner(db, log, FakeSink(), close_after).sync().n_synced is None
    log.close()


def test_a_failed_chat_keeps_the_code_of_its_reason(tmp_path, close_after):
    """A failed chat's reason keeps the code of the error it came from (raised or in its
    chain), so the run log keeps it (record_messages) and the app can translate it."""
    from spine.messages import CodedError, messages_of

    class _NoChatFileSink(FakeSink):
        def upsert(self, doc, *, async_=False):
            raise CodedError("chat_file.missing")

    class _WrappedSink(FakeSink):
        def upsert(self, doc, *, async_=False):
            try:
                raise CodedError("chat_file.missing")
            except CodedError as exc:
                raise RuntimeError(f"{doc.document_id}: {exc}") from exc

    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    s = _runner(db, log, _NoChatFileSink(), close_after).sync()
    assert s.failed[0][1] == "no chat file in the home wiki yet"
    assert messages_of(s.failed[0][1])[0].code == "chat_file.missing"
    s = _runner(tmp_path / "u.db", log, _WrappedSink(), close_after).sync()
    assert s.failed[0][1].endswith(": no chat file in the home wiki yet")
    assert messages_of(s.failed[0][1])[0].code == "chat_file.missing"
    # An error without a code stays a plain text.
    s = _runner(tmp_path / "v.db", log, _FlakySink(s.failed[0][0]), close_after).sync()
    assert s.failed[0][1] == "boom" and messages_of(s.failed[0][1]) == ()
    log.close()
