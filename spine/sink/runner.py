# spine/sink/runner.py
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Sequence

from spine.approvals import ApprovalGate
from spine.branches import enumerate_branches
from spine.log import EventLog
from spine.sink.base import Sink
from spine.sink.cursor import CursorStore
from spine.sink.preconditions import Precondition
from spine.sink.render import render_branch

# progress(index, total, document_id, n_items_for_this_conversation)
ProgressFn = Callable[[int, int, str, int], None]


@dataclass(frozen=True)
class Verdict:
    """What sync does with one chat (SinkRunner.gate). `kind` is "deleted", "deferred",
    "excluded", "unapproved" or "deliver"; `tags` are the areas a delivery carries (empty while
    the chat is deleted or waits for one of the runner's `preconditions`: its areas are not read
    then); `waiting` names the preconditions a deferred chat waits for, in the runner's order
    (empty unless `kind` is "deferred")."""
    kind: str
    tags: tuple[str, ...] = ()
    waiting: tuple[str, ...] = ()


@dataclass
class SyncSummary:
    """The counts of one SinkRunner.sync. The `n_*` counts and `failed` cover the delivery loop;
    a sink with `delivered` (a summary sink) adds its correction pass: `n_synced`, plus its
    failed chats in `n_failed`/`failed` and a failed listing in `finish_error`."""
    n_new_events: int = 0
    n_conversations: int = 0      # documents processed this run (new + retried failures)
    n_items: int = 0              # branch documents upserted
    n_failed: int = 0             # documents whose upsert(s) errored this run
    n_deferred: int = 0           # documents held back: a precondition is not ready yet
    n_excluded: int = 0           # documents the [[sink]] tags filter routed elsewhere (not pushed)
    n_unapproved: int = 0         # documents an approval = "manual" sink holds back (not approved)
    # chats the correction pass sent again (their provider copy differed); None: the sink has no
    # `delivered`, so it does not sync with what it already holds
    n_synced: int | None = None
    failed: list[tuple[str, str]] = field(default_factory=list)  # (document_id, reason)
    # what the deferred chats wait for, one line per precondition, when nothing was delivered
    # or sent again
    warnings: list[str] = field(default_factory=list)
    # the sink's optional finish() raised, or the correction pass could not list what the sink
    # holds (cursor still advanced)
    finish_error: str | None = None
    finish: dict | None = None   # what the sink's finish() returned, if it is a dict


class SinkRunner:
    """Generic engine: projects the append-only log into a Sink (provider-agnostic;
    the analog of ingest.py for normalizers). The provider names the cursor and the retry list
    (with the sink's namespace), never the `[[sink]]` name. A runner that only reads has no
    `cursor` (sync, replay and enqueue need it; gate and documents do not) and, built to gate
    alone (wiring.gate_runner), no `sink` either (documents needs it)."""

    def __init__(self, log: EventLog, cursor: CursorStore | None, sink: Sink | None,
                 *, provider: str, progress: ProgressFn | None = None,
                 async_sources: set[str] | None = None,
                 areas_of: Callable[[str], tuple[str, ...]] | None = None,
                 preconditions: Sequence[Precondition] = (),
                 tags_filter: tuple[str, ...] = (), include_untagged: bool = False,
                 approvals: ApprovalGate | None = None,
                 delivery_preconditions: Sequence[Precondition] = ()):
        self.log = log
        self.cursor = cursor
        self.sink = sink
        self.provider = provider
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

    def gate(self, document_id: str) -> Verdict:
        """What sync does with this chat. The first check that applies wins: "deleted" (on the
        delete list), "deferred" (one of `preconditions` is not ready), "excluded" (the tags
        filter routes it elsewhere), "deferred" (one of `delivery_preconditions` is not ready),
        "unapproved" (approval = "manual" and no approval for its current content), else
        "deliver". The approval comes last, so "unapproved" means exactly: would be delivered
        once approved. Where it stops at a stage of preconditions, it asks each of that stage
        once and names the ones not ready in `waiting` (an unenriched chat waits for its
        enrichment, not also for the home wiki: the later stage is not asked then). `tags` are
        the ones a delivery carries: the chat's areas, read with `areas_of` (empty without
        it)."""
        if self.log.is_deleted(document_id):
            return Verdict("deleted")
        waiting = tuple(p.name for p in self.preconditions if not p.ready(document_id))
        if waiting:
            return Verdict("deferred", waiting=waiting)
        tags = self.areas_of(document_id) if self.areas_of is not None else ()
        # Filter: a [[sink]] tags include-filter pushes only documents whose areas overlap it —
        # or, with include_untagged, documents that ended up without areas. The CLI always pairs
        # a filter with EnrichmentCurrent, so these areas come from a current enrichment.
        if self.tags_filter and not self._matches(tags):
            return Verdict("excluded", tags)
        waiting = tuple(p.name for p in self.delivery_preconditions if not p.ready(document_id))
        if waiting:
            return Verdict("deferred", tags, waiting)
        if self.approvals is not None and not self.approvals.approved(document_id):
            return Verdict("unapproved", tags)
        return Verdict("deliver", tags)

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
        self.cursor.pending_add(self.provider, self.sink.namespace, document_id)

    def sync(self) -> SyncSummary:
        """One run: deliver every chat touched by new events or on the retry list (as `gate`
        decides), advance the cursor, run the correction pass (_sync_delivered, for a sink with
        `delivered`), call the sink's optional finish(), and warn about deferred chats when
        nothing was delivered or sent again."""
        ns = self.sink.namespace
        from_offset = self.cursor.get(self.provider, ns)
        head = self.log.stats()["max_offset"]
        new_events = list(self.log.read(from_offset))
        # Process documents touched by new events PLUS those on the pending list (failed,
        # deferred, approved again; looked at in full until delivered or dropped). Async sources
        # go last so a synchronous upsert never has to contend with another source's background
        # extraction (and risk a timeout).
        touched = {e.document_id for e in new_events} | self.cursor.pending_get(self.provider, ns)
        # A chat on the delete list is never delivered, not even while its events still exist
        # (a deletion that stopped before the purge). Drop it from the retry list as well. (One
        # deleted concurrently, after this check, gets the gate's "deleted" below.)
        for document_id in [d for d in touched if self.log.is_deleted(d)]:
            self.cursor.pending_remove(self.provider, ns, document_id)
            touched.discard(document_id)
        ordered = sorted(touched, key=lambda d: (d.split(":", 1)[0] in self.async_sources, d))
        summary = SyncSummary(n_new_events=len(new_events), n_conversations=len(ordered))
        waiting: Counter[str] = Counter()   # precondition name -> the deferred chats waiting for it
        for i, document_id in enumerate(ordered, start=1):
            # Read the events BEFORE the gate checks them and deliver exactly these: the log is
            # append-only, so they are a prefix of what the checks saw. Turns ingested meanwhile
            # (another process) were not checked, and reach the sink only once a later sync has
            # checked them.
            events = self.log.events_for_document(document_id)
            verdict = self.gate(document_id)
            conv_items = 0
            if verdict.kind == "deleted":
                # Deleted by a concurrent `spine delete` since the check above: never delivered,
                # and not pending either.
                self.cursor.pending_remove(self.provider, ns, document_id)
            elif verdict.kind == "deferred":
                # Hold a document back until every precondition is ready (its enrichment is
                # current; for another wiki, the home wiki has its file). Pushing it early would
                # be final — the cursor advances unconditionally and an enrichment appends no
                # events, so an incremental sync never revisits it. So a deferred document waits
                # on the retry list, revisited every run.
                self.cursor.pending_add(self.provider, ns, document_id)
                summary.n_deferred += 1
                waiting.update(set(verdict.waiting))
            elif verdict.kind == "excluded":
                # An excluded document belongs to the catch-all / another run; it will never
                # match here, so drop it from the retry list (resolved for THIS bank, not pending).
                self.cursor.pending_remove(self.provider, ns, document_id)
                summary.n_excluded += 1
            elif verdict.kind == "unapproved":
                # Not delivered and not pending: an approval puts it back on the retry list
                # (enqueue). So a chat rejected while waiting for a retry is never delivered.
                self.cursor.pending_remove(self.provider, ns, document_id)
                summary.n_unapproved += 1
            elif verdict.kind == "deliver":
                source = events[0].source if events else document_id.split(":", 1)[0]
                async_ = source in self.async_sources
                try:
                    for item in self._render(document_id, events, verdict.tags):
                        self.sink.upsert(item, async_=async_)
                        conv_items += 1
                except Exception as exc:
                    # Record the failure and keep going. The cursor still advances below; this
                    # document is tracked by id and retried next run, so one bad document neither
                    # wedges the read window nor forces the healthy documents to be re-sent.
                    summary.n_failed += 1
                    summary.failed.append((document_id, str(exc)))
                    self.cursor.pending_add(self.provider, ns, document_id)
                else:
                    # Fully upserted (or no branches) -> clear any prior failure for this document.
                    self.cursor.pending_remove(self.provider, ns, document_id)
            else:
                raise ValueError(f"unknown gate verdict {verdict.kind!r}")
            summary.n_items += conv_items
            if self.progress is not None:
                self.progress(i, len(ordered), document_id, conv_items)
        # Advance unconditionally: failures are tracked per-document (above), so the read window
        # always moves forward and healthy documents are projected exactly once.
        self.cursor.set(self.provider, ns, head)
        self._sync_delivered(summary, set(ordered))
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
                    summary.finish = details
        if summary.n_deferred and summary.n_items == 0 and not summary.n_synced:
            # A chat that waits for two counts for both; a name shared by two preconditions is
            # warned about once, with the first one's text.
            for p in (*self.preconditions, *self.delivery_preconditions):
                n = waiting.pop(p.name, 0)
                if n:
                    summary.warnings.append(p.waiting.format(n=n))
        return summary

    def _sync_delivered(self, summary: SyncSummary, handled: set[str]) -> None:
        """The correction pass of a sink with `delivered` (a summary sink), after the cursor: what
        the sink already holds is compared with the chat as rendered now, and sent again where it
        differs (a correction in the home wiki's chat file reaches the bank although the chat
        appended no event). It looks at every chat `delivered()` lists, in sorted order, that
        this run did not handle (`handled`), that has events in this SSOT (another instance's
        documents in a shared bank do not) and that `gate` would deliver: a chat grown since
        its approval and not approved again is never sent from here. Each item of it goes out
        again (synchronously) where `outdated(item, <its listed hash>)` holds; `n_synced`
        counts the chats with one. A chat that fails counts in `n_failed`/`failed` and goes on
        the retry list, as in the delivery loop. A listing that fails, with any exception, ends
        the pass in `finish_error`: the cursor is already past this run's deliveries."""
        delivered = getattr(self.sink, "delivered", None)
        if delivered is None:
            return
        summary.n_synced = 0
        try:
            stored = delivered()
        except Exception as exc:
            summary.finish_error = (f"cannot sync from the home wiki: "
                                    f"{str(exc) or type(exc).__name__}")
            return
        for document_id in sorted(stored):
            if document_id in handled:
                continue
            # Read the events before the gate, as the delivery loop does: what is sent is what
            # the gate checked.
            events = self.log.events_for_document(document_id)
            if not events:
                continue
            verdict = self.gate(document_id)
            if verdict.kind != "deliver":
                continue
            sent = 0
            try:
                for item in self._render(document_id, events, verdict.tags):
                    if self.sink.outdated(item, stored[document_id]):
                        self.sink.upsert(item, async_=False)
                        sent += 1
            except Exception as exc:
                summary.n_failed += 1
                summary.failed.append((document_id, str(exc)))
                self.cursor.pending_add(self.provider, self.sink.namespace, document_id)
            if sent:
                summary.n_synced += 1

    def _matches(self, tags: tuple[str, ...]) -> bool:
        """Routing match: any overlap with the include-filter, or (include_untagged) no areas."""
        if set(tags) & set(self.tags_filter):
            return True
        return self.include_untagged and not tags

    def replay(self) -> SyncSummary:
        """Rebuild from offset 0 (e.g. into a fresh/empty bank)."""
        self.cursor.set(self.provider, self.sink.namespace, 0)
        self.cursor.pending_clear(self.provider, self.sink.namespace)
        return self.sync()
