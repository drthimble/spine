# src/spine/sink/runner.py
from __future__ import annotations

from dataclasses import dataclass

from spine.log import EventLog
from spine.sink.base import Sink
from spine.sink.branches import enumerate_branches
from spine.sink.cursor import CursorStore
from spine.sink.render import render_branch


@dataclass
class SyncSummary:
    n_new_events: int = 0
    n_conversations: int = 0      # distinct document_ids with new events (touched)
    n_items: int = 0              # branch documents upserted


class SinkRunner:
    """Generic engine: projects the append-only log into a Sink (provider-agnostic;
    the analog of ingest.py for normalizers)."""

    def __init__(self, log: EventLog, cursor: CursorStore, sink: Sink,
                 *, sink_name: str = "default"):
        self.log = log
        self.cursor = cursor
        self.sink = sink
        self.sink_name = sink_name

    def sync(self) -> SyncSummary:
        from_offset = self.cursor.get(self.sink_name)
        head = self.log.stats()["max_offset"]
        new_events = list(self.log.read(from_offset))
        touched = {e.document_id for e in new_events}
        summary = SyncSummary(n_new_events=len(new_events), n_conversations=len(touched))
        for document_id in touched:
            events = self.log.events_for_document(document_id)
            for branch in enumerate_branches(events):
                self.sink.upsert(render_branch(branch))
                summary.n_items += 1
        self.cursor.set(self.sink_name, head)
        return summary

    def replay(self) -> SyncSummary:
        """Rebuild from offset 0 (e.g. into a fresh/empty bank)."""
        self.cursor.set(self.sink_name, 0)
        return self.sync()
