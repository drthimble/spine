# spine/sink/runner.py
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from spine.log import EventLog
from spine.sink.base import Sink
from spine.sink.branches import enumerate_branches
from spine.sink.cursor import CursorStore
from spine.sink.render import render_branch

# progress(index, total, document_id, n_items_for_this_conversation)
ProgressFn = Callable[[int, int, str, int], None]


@dataclass
class SyncSummary:
    n_new_events: int = 0
    n_conversations: int = 0      # distinct document_ids with new events (touched)
    n_items: int = 0              # branch documents upserted
    n_failed: int = 0             # documents whose upsert(s) errored this run
    failed: list[tuple[str, str]] = field(default_factory=list)  # (document_id, reason)


class SinkRunner:
    """Generic engine: projects the append-only log into a Sink (provider-agnostic;
    the analog of ingest.py for normalizers)."""

    def __init__(self, log: EventLog, cursor: CursorStore, sink: Sink,
                 *, sink_name: str = "default", progress: ProgressFn | None = None,
                 async_sources: set[str] | None = None):
        self.log = log
        self.cursor = cursor
        self.sink = sink
        self.sink_name = sink_name
        self.progress = progress
        self.async_sources = async_sources or set()   # sources to submit with async_=True

    def sync(self) -> SyncSummary:
        from_offset = self.cursor.get(self.sink_name, self.sink.namespace)
        head = self.log.stats()["max_offset"]
        new_events = list(self.log.read(from_offset))
        touched = sorted({e.document_id for e in new_events})   # stable order for progress
        summary = SyncSummary(n_new_events=len(new_events), n_conversations=len(touched))
        for i, document_id in enumerate(touched, start=1):
            events = self.log.events_for_document(document_id)
            source = events[0].source if events else document_id.split(":", 1)[0]
            async_ = source in self.async_sources
            conv_items = 0
            try:
                for branch in enumerate_branches(events):
                    self.sink.upsert(render_branch(branch), async_=async_)
                    conv_items += 1
            except Exception as exc:
                # One document's failure must not wedge the rest of the sync; record it and
                # keep going. The cursor is held back below so this document retries next run.
                summary.n_failed += 1
                summary.failed.append((document_id, str(exc)))
            summary.n_items += conv_items
            if self.progress is not None:
                self.progress(i, len(touched), document_id, conv_items)
        # Only advance the cursor when every document synced — a partial run must re-read the
        # unconfirmed events next time (re-upserting the healthy ones is idempotent).
        if summary.n_failed == 0:
            self.cursor.set(self.sink_name, self.sink.namespace, head)
        return summary

    def replay(self) -> SyncSummary:
        """Rebuild from offset 0 (e.g. into a fresh/empty bank)."""
        self.cursor.set(self.sink_name, self.sink.namespace, 0)
        return self.sync()
