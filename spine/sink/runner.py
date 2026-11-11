# spine/sink/runner.py
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from spine.log import EventLog
from spine.sink.base import Sink
from spine.sink.branches import enumerate_branches
from spine.sink.cursor import CursorStore
from spine.sink.render import render_branch
from spine.tagger.store import content_fingerprint

# progress(index, total, document_id, n_items_for_this_conversation)
ProgressFn = Callable[[int, int, str, int], None]


@dataclass
class SyncSummary:
    n_new_events: int = 0
    n_conversations: int = 0      # documents processed this run (new + retried failures)
    n_items: int = 0              # branch documents upserted
    n_failed: int = 0             # documents whose upsert(s) errored this run
    n_deferred: int = 0           # documents held back: require_tags on + tags not yet settled
    n_excluded: int = 0           # documents the [[sink]] tags filter routed elsewhere (not pushed)
    failed: list[tuple[str, str]] = field(default_factory=list)  # (document_id, reason)
    warnings: list[str] = field(default_factory=list)            # surfaced misconfig notices
    finish_error: str | None = None   # the sink's optional finish() raised (cursor still advanced)


class SinkRunner:
    """Generic engine: projects the append-only log into a Sink (provider-agnostic;
    the analog of ingest.py for normalizers)."""

    def __init__(self, log: EventLog, cursor: CursorStore, sink: Sink,
                 *, sink_name: str = "default", progress: ProgressFn | None = None,
                 async_sources: set[str] | None = None,
                 tag_store=None, tag_min_confidence: float = 0.0,
                 tag_max_tags: int | None = None,
                 require_tags: bool = False, tag_taxonomy_fp: str | None = None,
                 tags_filter: tuple[str, ...] = (), include_untagged: bool = False):
        self.log = log
        self.cursor = cursor
        self.sink = sink
        self.sink_name = sink_name
        self.progress = progress
        self.async_sources = async_sources or set()   # sources to submit with async_=True
        self.tag_store = tag_store
        self.tag_min_confidence = tag_min_confidence
        self.tag_max_tags = tag_max_tags
        # Routing: defer a document until its tags are SETTLED (the tagger would not re-tag it).
        self.require_tags = require_tags
        self.tag_taxonomy_fp = tag_taxonomy_fp         # current taxonomy fingerprint (or None)
        self.tags_filter = tags_filter                 # [[sink]] tags include-filter ((): no filter)
        self.include_untagged = include_untagged        # with a filter: also push untagged docs

    def sync(self) -> SyncSummary:
        ns = self.sink.namespace
        from_offset = self.cursor.get(self.sink_name, ns)
        head = self.log.stats()["max_offset"]
        new_events = list(self.log.read(from_offset))
        # Process documents touched by new events PLUS any previously-failed documents (retried
        # in full until they succeed). Async sources go last so a synchronous upsert never has
        # to contend with another source's background extraction (and risk a timeout).
        touched = {e.document_id for e in new_events} | self.cursor.failures_get(self.sink_name, ns)
        # A chat on the delete list is never delivered, not even while its events still exist
        # (a deletion that stopped before the purge). Drop it from the retry list as well.
        for document_id in [d for d in touched if self.log.is_deleted(d)]:
            self.cursor.failures_remove(self.sink_name, ns, document_id)
            touched.discard(document_id)
        ordered = sorted(touched, key=lambda d: (d.split(":", 1)[0] in self.async_sources, d))
        # A sink that needs another shape than one transcript per branch renders the branch
        # itself (e.g. RadarSink: the user turns); upsert then receives whatever render returns.
        render = getattr(self.sink, "render", render_branch)
        summary = SyncSummary(n_new_events=len(new_events), n_conversations=len(ordered))
        if self.require_tags and self.tag_taxonomy_fp is None:
            summary.warnings.append(
                "require_tags is active but no taxonomy is configured: nothing can be settled, so "
                "every document is deferred. Set [tagger] taxonomy and run `spine tag`.")
        for i, document_id in enumerate(ordered, start=1):
            events = self.log.events_for_document(document_id)
            source = events[0].source if events else document_id.split(":", 1)[0]
            async_ = source in self.async_sources
            # Gate: with require_tags, hold a document back until its tags are SETTLED. Pushing on
            # un-settled tags mis-routes it permanently — the cursor advances unconditionally and
            # tagging appends no events, so an incremental sync never revisits it. Park it on the
            # retry list (revisited every run) instead of pushing.
            if self.require_tags and not self._settled(document_id):
                self.cursor.failures_add(self.sink_name, ns, document_id)
                summary.n_deferred += 1
                if self.progress is not None:
                    self.progress(i, len(ordered), document_id, 0)
                continue
            conv_items = 0
            tags = ()
            if self.tag_store is not None:
                tags = self.tag_store.get_tags(document_id, self.tag_min_confidence,
                                               self.tag_max_tags)
            # Filter: a [[sink]] tags include-filter pushes only documents whose (settled, read-time
            # filtered) tags overlap it — or, with include_untagged, documents that ended up with
            # no tags. An excluded document belongs to the catch-all / another run; it will never
            # match here, so drop it from the retry list (resolved for THIS bank, not pending).
            if self.tags_filter and not self._matches(tags):
                self.cursor.failures_remove(self.sink_name, ns, document_id)
                summary.n_excluded += 1
                if self.progress is not None:
                    self.progress(i, len(ordered), document_id, 0)
                continue
            try:
                for branch in enumerate_branches(events):
                    self.sink.upsert(render(branch, tags=tags), async_=async_)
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
        # Optional end-of-run hook, after the cursor: a failing finish() must not re-deliver the
        # documents above. It is reported, and the sink catches up on its next run.
        finish = getattr(self.sink, "finish", None)
        if finish is not None:
            try:
                finish()
            except Exception as exc:
                summary.finish_error = str(exc) or type(exc).__name__
        if summary.n_deferred and summary.n_items == 0:
            summary.warnings.append(
                f"{summary.n_deferred} conversation(s) deferred awaiting settled tags and none "
                f"were pushed — run `spine tag` (or check [tagger]).")
        return summary

    def _settled(self, document_id: str) -> bool:
        """True iff the tagger would NOT re-tag this document (a state row whose content_fp AND
        taxonomy_fp still match). False when no TagStore/taxonomy is wired, so an unconfigured
        require_tags defers everything (and Task 4 warns)."""
        if self.tag_store is None or self.tag_taxonomy_fp is None:
            return False
        content_fp = content_fingerprint(self.log.event_ids_for_document(document_id))
        return self.tag_store.is_settled(document_id, content_fp, self.tag_taxonomy_fp)

    def _matches(self, tags: tuple[str, ...]) -> bool:
        """Routing match: any overlap with the include-filter, or (include_untagged) no tags."""
        if set(tags) & set(self.tags_filter):
            return True
        return self.include_untagged and not tags

    def replay(self) -> SyncSummary:
        """Rebuild from offset 0 (e.g. into a fresh/empty bank)."""
        self.cursor.set(self.sink_name, self.sink.namespace, 0)
        self.cursor.failures_clear(self.sink_name, self.sink.namespace)
        return self.sync()
