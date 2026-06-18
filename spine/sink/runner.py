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
    n_conversations: int = 0      # documents processed this run (new + retried failures)
    n_items: int = 0              # branch documents upserted
    n_failed: int = 0             # documents whose upsert(s) errored this run
    failed: list[tuple[str, str]] = field(default_factory=list)  # (document_id, reason)


class SinkRunner:
    """Generic engine: projects the append-only log into a Sink (provider-agnostic;
    the analog of ingest.py for normalizers)."""

    def __init__(self, log: EventLog, cursor: CursorStore, sink: Sink,
                 *, sink_name: str = "default", progress: ProgressFn | None = None,
                 async_sources: set[str] | None = None,
                 tag_store=None, tag_min_confidence: float = 0.0,
                 tag_max_tags: int | None = None):
        self.log = log
        self.cursor = cursor
        self.sink = sink
        self.sink_name = sink_name
        self.progress = progress
        self.async_sources = async_sources or set()   # sources to submit with async_=True
        self.tag_store = tag_store
        self.tag_min_confidence = tag_min_confidence
        self.tag_max_tags = tag_max_tags

    def sync(self) -> SyncSummary:
        ns = self.sink.namespace
        from_offset = self.cursor.get(self.sink_name, ns)
        head = self.log.stats()["max_offset"]
        new_events = list(self.log.read(from_offset))
        # Process documents touched by new events PLUS any previously-failed documents (retried
        # in full until they succeed). Async sources go last so a synchronous upsert never has
        # to contend with another source's background extraction (and risk a timeout).
        touched = {e.document_id for e in new_events} | self.cursor.failures_get(self.sink_name, ns)
        ordered = sorted(touched, key=lambda d: (d.split(":", 1)[0] in self.async_sources, d))
        summary = SyncSummary(n_new_events=len(new_events), n_conversations=len(ordered))
        for i, document_id in enumerate(ordered, start=1):
            events = self.log.events_for_document(document_id)
            source = events[0].source if events else document_id.split(":", 1)[0]
            async_ = source in self.async_sources
            conv_items = 0
            tags = ()
            if self.tag_store is not None:
                tags = self.tag_store.get_tags(document_id, self.tag_min_confidence,
                                               self.tag_max_tags)
            try:
                for branch in enumerate_branches(events):
                    self.sink.upsert(render_branch(branch, tags=tags), async_=async_)
                    conv_items += 1
            except Exception as exc:
                # Record the failure and keep going. The cursor still advances below; this
                # document is tracked by id and retried next run, so one bad document neither
                # wedges the read window nor forces the healthy documents to be re-sent.
                summary.n_failed += 1
                summary.failed.append((document_id, str(exc)))
                self.cursor.failures_add(self.sink_name, ns, document_id)
            else:
                # Fully upserted (or no branches) -> clear any prior failure for this document.
                self.cursor.failures_remove(self.sink_name, ns, document_id)
            summary.n_items += conv_items
            if self.progress is not None:
                self.progress(i, len(ordered), document_id, conv_items)
        # Advance unconditionally: failures are tracked per-document (above), so the read window
        # always moves forward and healthy documents are projected exactly once.
        self.cursor.set(self.sink_name, ns, head)
        return summary

    def replay(self) -> SyncSummary:
        """Rebuild from offset 0 (e.g. into a fresh/empty bank)."""
        self.cursor.set(self.sink_name, self.sink.namespace, 0)
        self.cursor.failures_clear(self.sink_name, self.sink.namespace)
        return self.sync()
