# src/spine/sink/runner.py
from __future__ import annotations

from dataclasses import dataclass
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


class SinkRunner:
    """Generic engine: projects the append-only log into a Sink (provider-agnostic;
    the analog of ingest.py for normalizers)."""

    def __init__(self, log: EventLog, cursor: CursorStore, sink: Sink,
                 *, sink_name: str = "default", progress: ProgressFn | None = None):
        self.log = log
        self.cursor = cursor
        self.sink = sink
        self.sink_name = sink_name
        self.progress = progress

    def sync(self) -> SyncSummary:
        from_offset = self.cursor.get(self.sink_name, self.sink.namespace)
        head = self.log.stats()["max_offset"]
        new_events = list(self.log.read(from_offset))
        touched = sorted({e.document_id for e in new_events})   # stable order for progress
        summary = SyncSummary(n_new_events=len(new_events), n_conversations=len(touched))
        for i, document_id in enumerate(touched, start=1):
            events = self.log.events_for_document(document_id)
            conv_items = 0
            for branch in enumerate_branches(events):
                self.sink.upsert(render_branch(branch))
                conv_items += 1
            summary.n_items += conv_items
            if self.progress is not None:
                self.progress(i, len(touched), document_id, conv_items)
        self.cursor.set(self.sink_name, self.sink.namespace, head)
        return summary

    def replay(self) -> SyncSummary:
        """Rebuild from offset 0 (e.g. into a fresh/empty bank)."""
        self.cursor.set(self.sink_name, self.sink.namespace, 0)
        return self.sync()
