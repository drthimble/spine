# spine/sink/runner.py
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from spine.approvals import ApprovalGate
from spine.branches import enumerate_branches
from spine.errtext import exc_text
from spine.log import EventLog
from spine.messages import coded
from spine.sink.base import Sink
from spine.sink.cursor import CursorStore
from spine.sink.preconditions import Precondition
from spine.sink.render import render_branch
from spine.wiki.chatfile import ChatNotDeliverable

# progress(index, total, document_id, n_items_for_this_conversation)
ProgressFn = Callable[[int, int, str, int], None]


@dataclass(frozen=True)
class Verdict:
    """What sync does with one chat (Gate.verdict). `kind` is "deleted", "deferred",
    "excluded", "unapproved" or "deliver"; `tags` are the tags a delivery carries (empty while
    the chat is deleted or waits for one of the gate's `preconditions`: its tags are not read
    then); `waiting` names the preconditions a deferred chat waits for, in the gate's order
    (empty unless `kind` is "deferred")."""
    kind: str
    tags: tuple[str, ...] = ()
    waiting: tuple[str, ...] = ()


@dataclass
class SyncSummary:
    """The counts of one SinkRunner.sync. The `n_*` counts and `failed` cover the delivery loop;
    a sink with `delivered` (a summary sink) adds its correction pass: `n_synced`, plus its
    failed chats in `n_failed`/`failed` and a failed listing in `finish_error`. The app reads
    the held-back chats per precondition from `n_waiting`; `warnings` are for the terminal
    alone."""
    n_new_events: int = 0
    n_conversations: int = 0      # documents processed this run (new + retried failures)
    n_items: int = 0              # branch documents upserted
    n_failed: int = 0             # documents whose upsert(s) errored this run
    n_deferred: int = 0           # documents held back: a precondition is not ready yet
    n_excluded: int = 0           # documents the sink tags filter routed elsewhere (not pushed)
    n_unapproved: int = 0         # documents an approval = "manual" sink holds back (not approved)
    # chats the correction pass sent again (their provider copy differed); None: the sink has no
    # `delivered`, so it does not sync with what it already holds
    n_synced: int | None = None
    failed: list[tuple[str, str]] = field(default_factory=list)  # (document_id, reason)
    # (document_id, reason) per chat the sink never takes as it is (ChatNotDeliverable: the
    # home wiki's file is a person's): named once, not retried; back when the chat changes
    skipped: list[tuple[str, str]] = field(default_factory=list)
    # every precondition of the gate (Gate.waiting_counts) -> the deferred chats waiting for
    # it, also 0; set on every sync ({} for a gate without preconditions)
    n_waiting: dict[str, int] = field(default_factory=dict)
    # what the deferred chats wait for, one line per precondition, when nothing was delivered
    # or sent again
    warnings: list[str] = field(default_factory=list)
    # the sink's optional finish() raised, or the correction pass could not list what the sink
    # holds (cursor still advanced)
    finish_error: str | None = None
    finish: dict | None = None   # what the sink's finish() returned, if it is a dict


class Gate:
    """What decides whether sync delivers a chat (`verdict`): the delete list of `log`, the
    `preconditions` (a document reaches the sink only once every one is ready; wiring gives
    them from the sink type's `enrichment` and its tags filter), the sink tags
    include-filter (`tags_filter`, () for none, with `include_untagged`) on the tags
    `tags_of` reads (document_id -> the chat's tags, which a delivery carries; None: no tags),
    the `delivery_preconditions` (checked past the filter: what a delivery needs besides, for
    another wiki the home wiki's file) and the `approvals` of an approval = "manual" sink (None:
    "auto"). It reads, never writes: spine.approval_view gates with it alone."""

    def __init__(self, log: EventLog, *, preconditions: Sequence[Precondition] = (),
                 tags_of: Callable[[str], tuple[str, ...]] | None = None,
                 tags_filter: tuple[str, ...] = (), include_untagged: bool = False,
                 delivery_preconditions: Sequence[Precondition] = (),
                 approvals: ApprovalGate | None = None):
        self.log = log
        self.preconditions = tuple(preconditions)
        self.tags_of = tags_of
        self.tags_filter = tags_filter
        self.include_untagged = include_untagged
        self.delivery_preconditions = tuple(delivery_preconditions)
        self.approvals = approvals

    def verdict(self, document_id: str) -> Verdict:
        """What sync does with this chat. The first check that applies wins: "deleted" (on the
        delete list), "deferred" (one of `preconditions` is not ready), "excluded" (the tags
        filter routes it elsewhere), "deferred" (one of `delivery_preconditions` is not ready),
        "unapproved" (approval = "manual" and no approval for its current content), else
        "deliver". The approval comes last, so "unapproved" means exactly: would be delivered
        once approved. Where it stops at a stage of preconditions, it asks each of that stage
        once and names the ones not ready in `waiting` (an unenriched chat waits for its
        enrichment, not also for the home wiki: the later stage is not asked then). `tags` are
        the ones a delivery carries: the chat's tags, read with `tags_of` (empty without
        it)."""
        if self.log.is_deleted(document_id):
            return Verdict("deleted")
        waiting = tuple(p.name for p in self.preconditions if not p.ready(document_id))
        if waiting:
            return Verdict("deferred", waiting=waiting)
        tags = self.tags_of(document_id) if self.tags_of is not None else ()
        # Filter: a sink tags include-filter pushes only documents whose tags overlap it —
        # or, with include_untagged, documents that ended up without tags. The CLI always pairs
        # a filter with EnrichmentCurrent, so these tags come from a current enrichment.
        if self.tags_filter and not self._matches(tags):
            return Verdict("excluded", tags)
        waiting = tuple(p.name for p in self.delivery_preconditions if not p.ready(document_id))
        if waiting:
            return Verdict("deferred", tags, waiting)
        if self.approvals is not None and not self.approvals.approved(document_id):
            return Verdict("unapproved", tags)
        return Verdict("deliver", tags)

    def _matches(self, tags: tuple[str, ...]) -> bool:
        """Routing match: any overlap with the include-filter, or (include_untagged) no tags."""
        if set(tags) & set(self.tags_filter):
            return True
        return self.include_untagged and not tags

    def waiting_warnings(self, waiting: Counter[str]) -> list[str]:
        """Sync's warnings for the deferred chats (`waiting`: precondition name -> the chats
        waiting for it), one per precondition in this gate's order, its `waiting` text. A chat
        that waits for two counts for both; a name shared by two preconditions is warned about
        once, with the first one's text."""
        waiting = Counter(waiting)
        warnings = []
        for p in (*self.preconditions, *self.delivery_preconditions):
            n = waiting.pop(p.name, 0)
            if n:
                warnings.append(p.waiting.format(n=n))
        return warnings

    def waiting_counts(self, waiting: Counter[str]) -> dict[str, int]:
        """Every precondition of this gate (`preconditions`, then `delivery_preconditions`; a
        name shared by two once, at its first place) -> the deferred chats waiting for it
        (`waiting`, as for waiting_warnings), also 0. A chat that waits for two counts for
        both."""
        return {p.name: waiting.get(p.name, 0)
                for p in (*self.preconditions, *self.delivery_preconditions)}


def render_items(sink: Sink, document_id: str, events: list, tags: tuple[str, ...]) -> list:
    """What `sink.upsert` receives for this chat (`events`, all of it): what the sink's
    `render_chat` returns (RadarSink: the user turns per branch; WikiSink: one chat file per
    chat), else render_branch's SinkDocument per branch."""
    render_chat = getattr(sink, "render_chat", None)
    if render_chat is not None:
        return render_chat(document_id, events, tags)
    return [render_branch(branch, tags) for branch in enumerate_branches(events)]


class SinkRunner:
    """Generic engine: projects the append-only log into a Sink (provider-agnostic;
    the analog of ingest.py for normalizers), delivering what `gate` lets through (Gate(log),
    which checks only the delete list, when none is given). The provider names the cursor and
    the retry list (with the sink's namespace), never the sink name. Chats of
    `async_sources` are submitted with async_=True, after all others. `progress` is called per
    chat of the delivery loop, `resent` per chat the correction pass (_sync_delivered) sent
    again or failed on."""

    def __init__(self, log: EventLog, cursor: CursorStore, sink: Sink, *, provider: str,
                 gate: Gate | None = None, progress: ProgressFn | None = None,
                 resent: ProgressFn | None = None,
                 async_sources: set[str] | None = None):
        self.log = log
        self.cursor = cursor
        self.sink = sink
        self.provider = provider
        self.gate = gate if gate is not None else Gate(log)
        self.progress = progress
        self.resent = resent
        self.async_sources = async_sources or set()

    def enqueue(self, document_id: str) -> None:
        """Put the chat on this sink's retry list, so the next sync looks at it although no new
        event touched it (an approval appends none)."""
        self.cursor.pending_add(self.provider, self.sink.namespace, document_id)

    def sync(self) -> SyncSummary:
        """One run: deliver every chat touched by new events or on the retry list (as the gate
        decides), advance the cursor, run the correction pass (_sync_delivered, for a sink with
        `delivered`), call the sink's optional finish() (_run_finish), count the deferred chats
        per precondition in `n_waiting` (always; the app reads it), and warn about them in
        `warnings` (for the terminal) when nothing was delivered or sent again."""
        ns = self.sink.namespace
        from_offset = self.cursor.get(self.provider, ns)
        head = self.log.max_offset()
        n_new, touched = self.log.touched_since(from_offset)
        # Process documents touched by new events PLUS those on the pending list (failed,
        # deferred, approved again; looked at in full until delivered or dropped). Async sources
        # go last so a synchronous upsert never has to contend with another source's background
        # extraction (and risk a timeout).
        touched |= self.cursor.pending_get(self.provider, ns)
        # A chat on the delete list is never delivered, not even while its events still exist
        # (a deletion that stopped before the purge). Drop it from the retry list as well. (One
        # deleted concurrently, after this check, gets the gate's "deleted" below.)
        for document_id in [d for d in touched if self.log.is_deleted(d)]:
            self.cursor.pending_remove(self.provider, ns, document_id)
            touched.discard(document_id)
        ordered = sorted(touched, key=lambda d: (d.split(":", 1)[0] in self.async_sources, d))
        summary = SyncSummary(n_new_events=n_new, n_conversations=len(ordered))
        waiting: Counter[str] = Counter()   # precondition name -> the deferred chats waiting for it
        for i, document_id in enumerate(ordered, start=1):
            # Read the events BEFORE the gate checks them and deliver exactly these: the log is
            # append-only, so they are a prefix of what the checks saw. Turns ingested meanwhile
            # (another process) were not checked, and reach the sink only once a later sync has
            # checked them.
            events = self.log.events_for_document(document_id)
            verdict = self.gate.verdict(document_id)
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
                conv_items, failed = self._deliver(summary, document_id, events, verdict.tags,
                                                   async_=source in self.async_sources,
                                                   name_skipped=True)
                if not failed:
                    # Fully upserted (or no branches) -> clear any prior failure for this chat.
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
        self._run_finish(summary)
        summary.n_waiting = self.gate.waiting_counts(waiting)
        if summary.n_deferred and summary.n_items == 0 and not summary.n_synced:
            summary.warnings.extend(self.gate.waiting_warnings(waiting))
        return summary

    def _deliver(self, summary: SyncSummary, document_id: str, events: list,
                 tags: tuple[str, ...], *, async_: bool,
                 keep: Callable[[object], bool] | None = None,
                 name_skipped: bool = False) -> tuple[int, bool]:
        """Render the chat (`events`, with `tags`) and upsert its items, those `keep` holds (all
        without it): (the number upserted, whether it failed). A render or upsert that raises
        stops the chat there: it counts in `n_failed`/`failed` and goes on the retry list. The
        cursor still advances past it; the chat is tracked by id and retried next run, so one
        bad document neither wedges the read window nor forces healthy ones to be re-sent. A
        ChatNotDeliverable (the sink never takes the chat as it is) is no failure and not
        retried: with `name_skipped` (the delivery loop, not the correction pass, which would
        name it on every run) it goes into `skipped`."""
        sent = 0
        try:
            for item in render_items(self.sink, document_id, events, tags):
                if keep is None or keep(item):
                    self.sink.upsert(item, async_=async_)
                    sent += 1
        except ChatNotDeliverable as exc:
            if name_skipped:
                summary.skipped.append((document_id, coded(exc.message.text, exc)))
            return sent, False
        except Exception as exc:
            summary.n_failed += 1
            summary.failed.append((document_id, coded(str(exc), exc)))   # its code kept
            self.cursor.pending_add(self.provider, self.sink.namespace, document_id)
            return sent, True
        return sent, False

    def _sync_delivered(self, summary: SyncSummary, handled: set[str]) -> None:
        """The correction pass of a sink with `delivered` (a summary sink), after the cursor: what
        the sink already holds is compared with the chat as rendered now, and sent again where it
        differs (a correction in the home wiki's chat file reaches the bank although the chat
        appended no event). With `async_sources`, a sink with `extracting` (HindsightSink) names
        the documents its provider is still writing (an open async operation): their listed hash
        may be the old one, so they are left alone until it has finished (without, nothing is
        sent async and it is not asked). It is asked before `delivered()`, so
        an operation that finishes in between has its new hash in the listing. The pass looks
        at every chat `delivered()` lists, in sorted order, that
        this run did not handle (`handled`), that has events in this SSOT (another instance's
        documents in a shared bank do not) and that the gate would deliver: a chat grown since
        its approval and not approved again is never sent from here. Each item of it goes out
        again (synchronously) where `outdated(item, <its listed hash>)` holds; `n_synced`
        counts the chats with one. A chat that fails counts in `n_failed`/`failed` and goes on
        the retry list, as in the delivery loop (_deliver). Each chat sent again or failed is
        reported to `resent` (its place among the listed chats this run did not handle, their
        number, the chat, its items sent): a pass that sends many again, each one waiting for
        the provider, shows how far it is; a chat left alone reports nothing. A listing that
        fails (either), with any exception, ends the pass in `finish_error`: the cursor is
        already past this run's deliveries."""
        delivered = getattr(self.sink, "delivered", None)
        if delivered is None:
            return
        extracting = getattr(self.sink, "extracting", None) if self.async_sources else None
        summary.n_synced = 0
        try:
            busy = extracting() if extracting is not None else set()
            stored = delivered()
        except Exception as exc:
            summary.finish_error = (f"cannot sync from the home wiki: "
                                    f"{exc_text(exc)}")
            return
        compared = sorted(set(stored) - handled)
        for i, document_id in enumerate(compared, start=1):
            # Read the events before the gate, as the delivery loop does: what is sent is what
            # the gate checked.
            events = self.log.events_for_document(document_id)
            if not events:
                continue
            verdict = self.gate.verdict(document_id)
            if verdict.kind != "deliver":
                continue
            listed = stored[document_id]
            sent, failed = self._deliver(summary, document_id, events, verdict.tags,
                                         async_=False,
                                         keep=lambda item: (item.document_id not in busy
                                                            and self.sink.outdated(item, listed)))
            if sent:
                summary.n_synced += 1
            if (sent or failed) and self.resent is not None:
                self.resent(i, len(compared), document_id, sent)

    def _run_finish(self, summary: SyncSummary) -> None:
        """The sink's optional end-of-run hook, after the cursor: a failing finish() must not
        re-deliver the documents of this run. Its error goes into `finish_error` (the sink
        catches up on its next run); what it returns, if a dict (WikiSink: its counts), into
        `finish`."""
        finish = getattr(self.sink, "finish", None)
        if finish is None:
            return
        try:
            details = finish()
        except Exception as exc:
            summary.finish_error = exc_text(exc)
        else:
            if isinstance(details, dict):
                summary.finish = details

    def replay(self) -> SyncSummary:
        """Rebuild from offset 0 (e.g. into a fresh/empty bank)."""
        self.cursor.set(self.provider, self.sink.namespace, 0)
        self.cursor.pending_clear(self.provider, self.sink.namespace)
        return self.sync()
