# spine/sink/runner.py
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Sequence

from spine.approvals import ApprovalGate
from spine.log import EventLog
from spine.sink.base import Sink
from spine.sink.branches import enumerate_branches
from spine.sink.cursor import CursorStore
from spine.sink.preconditions import Precondition
from spine.sink.render import render_branch

# progress(index, total, document_id, n_items_for_this_conversation)
ProgressFn = Callable[[int, int, str, int], None]

# sync's warning when chats wait and none was delivered, one per thing they wait for (the
# Precondition's name); {n} is the number of chats waiting for it.
_WAITING = {
    "enrichment": "{n} conversation(s) wait for a current enrichment and none were pushed — run "
                  "`spine enrich` (or `run --enrich`).",
    "home wiki": "{n} conversation(s) wait for the home wiki (no chat file there for their "
                 "current state): run `spine sync` with the home wiki first.",
}
_WAITING_OTHER = "{n} conversation(s) wait for {name!r} and none were pushed."


@dataclass
class SyncSummary:
    n_new_events: int = 0
    n_conversations: int = 0      # documents processed this run (new + retried failures)
    n_items: int = 0              # branch documents upserted
    n_failed: int = 0             # documents whose upsert(s) errored this run
    n_deferred: int = 0           # documents held back: a precondition is not ready yet
    n_excluded: int = 0           # documents the [[sink]] tags filter routed elsewhere (not pushed)
    n_unapproved: int = 0         # documents an approval = "manual" sink holds back (not approved)
    failed: list[tuple[str, str]] = field(default_factory=list)  # (document_id, reason)
    warnings: list[str] = field(default_factory=list)            # surfaced misconfig notices
    finish_error: str | None = None   # the sink's optional finish() raised (cursor still advanced)
    finish_details: dict | None = None   # what the sink's finish() returned, if it is a dict


class SinkRunner:
    """Generic engine: projects the append-only log into a Sink (provider-agnostic;
    the analog of ingest.py for normalizers)."""

    def __init__(self, log: EventLog, cursor: CursorStore, sink: Sink,
                 *, sink_name: str = "default", progress: ProgressFn | None = None,
                 async_sources: set[str] | None = None,
                 areas_of: Callable[[str], tuple[str, ...]] | None = None,
                 preconditions: Sequence[Precondition] = (),
                 tags_filter: tuple[str, ...] = (), include_untagged: bool = False,
                 approvals: ApprovalGate | None = None,
                 delivery_preconditions: Sequence[Precondition] = ()):
        self.log = log
        self.cursor = cursor
        self.sink = sink
        self.sink_name = sink_name
        self.progress = progress
        self.async_sources = async_sources or set()   # sources to submit with async_=True
        self.areas_of = areas_of                        # document_id -> its areas (the tags)
        # Gate: a document reaches the sink only once every precondition is ready (the CLI
        # wires them from the sink type's requires/uses and its tags filter).
        self.preconditions = tuple(preconditions)
        # Checked past the tags filter (a chat the filter routes elsewhere never waits for them),
        # before the approval: what a delivery needs besides (another wiki: the home wiki's file).
        self.delivery_preconditions = tuple(delivery_preconditions)
        self.tags_filter = tags_filter                 # [[sink]] tags include-filter ((): no filter)
        self.include_untagged = include_untagged        # with a filter: also push untagged docs
        self.approvals = approvals                      # approval = "manual" (None: "auto")

    def gate(self, document_id: str) -> tuple[str, tuple[str, ...]]:
        """What sync does with this chat, as (verdict, tags). The first check that applies wins:
        "deleted" (on the delete list), "deferred" (one of `preconditions` is not ready),
        "excluded" (the tags filter routes it elsewhere), "deferred" (one of
        `delivery_preconditions` is not ready), "unapproved" (approval = "manual" and no approval
        for its current content), else "deliver". The approval comes last, so "unapproved" means
        exactly: would be delivered once approved. `tags` are the ones a delivery carries: the
        chat's areas, read with `areas_of` (empty without it, and while the chat is deleted or
        waits for one of `preconditions`: its areas are not read then)."""
        if self.log.is_deleted(document_id):
            return "deleted", ()
        if not all(p.ready(document_id) for p in self.preconditions):
            return "deferred", ()
        tags = self.areas_of(document_id) if self.areas_of is not None else ()
        # Filter: a [[sink]] tags include-filter pushes only documents whose areas overlap it —
        # or, with include_untagged, documents that ended up without areas. The CLI always pairs
        # a filter with EnrichmentCurrent, so these areas come from a current enrichment.
        if self.tags_filter and not self._matches(tags):
            return "excluded", tags
        if not all(p.ready(document_id) for p in self.delivery_preconditions):
            return "deferred", tags
        if self.approvals is not None and not self.approvals.approved(document_id):
            return "unapproved", tags
        return "deliver", tags

    def waiting_for(self, document_id: str) -> list[str]:
        """What a deferred chat waits for: the names of the preconditions that are not ready for
        it, in the order of `gate` ([] when none). While one of `preconditions` is not ready,
        only those (an unenriched chat waits for its enrichment, not also for the home wiki);
        a chat that is deleted or that the tags filter excludes waits for nothing; else the
        `delivery_preconditions` that are not ready."""
        if self.log.is_deleted(document_id):
            return []
        waiting = [p.name for p in self.preconditions if not p.ready(document_id)]
        if waiting:
            return waiting
        tags = self.areas_of(document_id) if self.areas_of is not None else ()
        if self.tags_filter and not self._matches(tags):
            return []
        return [p.name for p in self.delivery_preconditions if not p.ready(document_id)]

    def documents(self, document_id: str, tags: tuple[str, ...]) -> list:
        """What `upsert` receives for this chat, one item per branch. A sink that needs another
        shape than one transcript per branch renders the branch itself (e.g. RadarSink: the user
        turns); otherwise it is render_branch's SinkDocument. A sink with `render_chat` renders
        the whole chat instead (WikiSink: one chat file per chat)."""
        return self._render(document_id, self.log.events_for_document(document_id), tags)

    def _render(self, document_id: str, events: list, tags: tuple[str, ...]) -> list:
        render_chat = getattr(self.sink, "render_chat", None)
        if render_chat is not None:
            return render_chat(document_id, events, tags)
        render = getattr(self.sink, "render", render_branch)
        return [render(branch, tags=tags) for branch in enumerate_branches(events)]

    def enqueue(self, document_id: str) -> None:
        """Put the chat on this sink's retry list, so the next sync looks at it although no new
        event touched it (an approval appends none)."""
        self.cursor.failures_add(self.sink_name, self.sink.namespace, document_id)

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
        # (a deletion that stopped before the purge). Drop it from the retry list as well. (One
        # deleted concurrently, after this check, gets the gate's "deleted" below.)
        for document_id in [d for d in touched if self.log.is_deleted(d)]:
            self.cursor.failures_remove(self.sink_name, ns, document_id)
            touched.discard(document_id)
        ordered = sorted(touched, key=lambda d: (d.split(":", 1)[0] in self.async_sources, d))
        summary = SyncSummary(n_new_events=len(new_events), n_conversations=len(ordered))
        deferred: list[str] = []
        for i, document_id in enumerate(ordered, start=1):
            # Read the events BEFORE the gate checks them and deliver exactly these: the log is
            # append-only, so they are a prefix of what the checks saw. Turns ingested meanwhile
            # (another process) were not checked, and reach the sink only once a later sync has
            # checked them.
            events = self.log.events_for_document(document_id)
            verdict, tags = self.gate(document_id)
            conv_items = 0
            if verdict == "deleted":
                # Deleted by a concurrent `spine delete` since the check above: never delivered,
                # and not pending either.
                self.cursor.failures_remove(self.sink_name, ns, document_id)
            elif verdict == "deferred":
                # Hold a document back until every precondition is ready (its enrichment is
                # current; for another wiki, the home wiki has its file). Pushing it early would
                # be final — the cursor advances unconditionally and an enrichment appends no
                # events, so an incremental sync never revisits it. So a deferred document waits
                # on the retry list, revisited every run.
                self.cursor.failures_add(self.sink_name, ns, document_id)
                summary.n_deferred += 1
                deferred.append(document_id)
            elif verdict == "excluded":
                # An excluded document belongs to the catch-all / another run; it will never
                # match here, so drop it from the retry list (resolved for THIS bank, not pending).
                self.cursor.failures_remove(self.sink_name, ns, document_id)
                summary.n_excluded += 1
            elif verdict == "unapproved":
                # Not delivered and not pending: an approval puts it back on the retry list
                # (enqueue). So a chat rejected while waiting for a retry is never delivered.
                self.cursor.failures_remove(self.sink_name, ns, document_id)
                summary.n_unapproved += 1
            elif verdict == "deliver":
                source = events[0].source if events else document_id.split(":", 1)[0]
                async_ = source in self.async_sources
                try:
                    for item in self._render(document_id, events, tags):
                        self.sink.upsert(item, async_=async_)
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
            else:
                raise ValueError(f"unknown gate verdict {verdict!r}")
            summary.n_items += conv_items
            if self.progress is not None:
                self.progress(i, len(ordered), document_id, conv_items)
        # Advance unconditionally: failures are tracked per-document (above), so the read window
        # always moves forward and healthy documents are projected exactly once.
        self.cursor.set(self.sink_name, ns, head)
        # Optional end-of-run hook, after the cursor: a failing finish() must not re-deliver the
        # documents above. It is reported, and the sink catches up on its next run. What it
        # returns, if a dict (WikiSink: its counts), goes into the summary.
        finish = getattr(self.sink, "finish", None)
        if finish is not None:
            try:
                details = finish()
            except Exception as exc:
                summary.finish_error = str(exc) or type(exc).__name__
            else:
                if isinstance(details, dict):
                    summary.finish_details = details
        if summary.n_deferred and summary.n_items == 0:
            summary.warnings.extend(self._waiting_warnings(deferred))
        return summary

    def _waiting_warnings(self, deferred: list[str]) -> list[str]:
        """One warning per thing the `deferred` chats wait for (waiting_for, asked again now), in
        the order of the preconditions, with the number of chats waiting for it: a chat that
        waits for two things counts for both."""
        counts = Counter(name for document_id in deferred
                         for name in set(self.waiting_for(document_id)))
        names = [p.name for p in (*self.preconditions, *self.delivery_preconditions)]
        return [_WAITING.get(name, _WAITING_OTHER).format(n=counts[name], name=name)
                for name in dict.fromkeys(names) if counts[name]]

    def _matches(self, tags: tuple[str, ...]) -> bool:
        """Routing match: any overlap with the include-filter, or (include_untagged) no areas."""
        if set(tags) & set(self.tags_filter):
            return True
        return self.include_untagged and not tags

    def replay(self) -> SyncSummary:
        """Rebuild from offset 0 (e.g. into a fresh/empty bank)."""
        self.cursor.set(self.sink_name, self.sink.namespace, 0)
        self.cursor.failures_clear(self.sink_name, self.sink.namespace)
        return self.sync()
