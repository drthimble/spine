# spine/enrich/runner.py
"""The enrich run: enriches every candidate chat whose stored enrichment is missing or stale,
newest chat first. A current chat costs no LLM call."""
from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from spine.enrich.enricher import EnrichError, Enricher
from spine.enrich.schema import ENRICH_VERSION
from spine.enrich.store import EnrichStore, Enrichment, is_current
from spine.log import EventLog, content_fingerprint
from spine.messages import coded
from spine.schema import Event

# progress(index, total, document_id, status, detail), one call per chat sent to the LLM: index
# runs from 1 to total, the number of chats this run sends (the stale ones, at most `limit`), so
# a progress bar fills; a current chat and one left over by `limit` get no call. status is
# "enriched" or "failed". detail: what the enrichment took for "enriched"
# ("parts=… repairs=… in=… out=… s=…", after repair rounds followed by "; repaired: " and every
# error that triggered one, joined by " | ", then, if the check fixed something on its own,
# "; warned: " and every warning, joined the same way), the error for "failed" (holding the
# coded message of the error it was raised from, spine.messages.coded).
ProgressFn = Callable[[int, int, str, str, str], None]
# previous_of(document_id, events): the chat's previous summary for Enricher.enrich, the raw text
# (whitespace only counts as none there) or None. An EnrichError fails only that chat, as a
# failed enrichment does. spine.wiring.previous_summary is the CLI's.
PreviousFn = Callable[[str, list[Event]], str | None]


@dataclass
class EnrichSummary:
    n_total: int = 0        # candidates: n_enriched + n_skipped + n_failed + n_left
    n_enriched: int = 0     # enriched and stored this run
    n_skipped: int = 0      # current -> no LLM call
    n_failed: int = 0       # EnrichError; nothing stored, retried next run
    n_left: int = 0         # stale, but past `limit`
    n_split: int = 0        # enriched in more than one part
    n_repaired: int = 0     # enriched after at least one repair round
    input_tokens: int = 0   # over every call, failed chats included
    output_tokens: int = 0
    seconds: float = 0.0    # wall time of the run
    failed: list[tuple[str, str]] = field(default_factory=list)   # (document_id, reason)


class EnrichRunner:
    """Enriches the stale chats among the candidates into the EnrichStore. Stale means no stored
    enrichment, or one made from other content or with another ENRICH_VERSION; `force` treats
    every candidate as stale. Candidates are `document_ids` in the given order, else every chat
    of the log, newest activity first; deleted chats drop out, and with `since` (YYYY-MM-DD) so
    does every chat whose last turn is before that date. `document_ids` must be chats of the
    SSOT: the caller checks them (the CLI with `_chat_error`). The chats in `skip` are no
    candidates at all (an id of no chat is no error): `--skip` leaves out a chat by hand.
    `limit` caps the chats sent to the LLM (a failed one counts); the stale chats after it are
    left for the next run. `previous_of` gives each chat sent its previous summary (none
    without it)."""

    def __init__(self, log: EventLog, store: EnrichStore, enricher: Enricher, *,
                 force: bool = False, document_ids: Sequence[str] = (),
                 since: str | None = None, limit: int | None = None,
                 skip: Sequence[str] = (), progress: ProgressFn | None = None,
                 previous_of: PreviousFn | None = None):
        self.log = log
        self.store = store
        self.enricher = enricher
        self.force = force
        self.document_ids = tuple(document_ids)
        self.since = since
        self.limit = limit
        self.skip = frozenset(skip)
        self.progress = progress
        self.previous_of = previous_of

    def _candidates(self) -> list[str]:
        last_ts = {info.document_id: info.last_ts for info in self.log.document_overview()}
        if self.document_ids:
            ids = [d for d in self.document_ids if not self.log.is_deleted(d)]
        else:
            ids = [d for d in last_ts if not self.log.is_deleted(d)]    # newest first
        ids = [d for d in ids if d not in self.skip]
        if self.since is not None:
            # ISO timestamps compared as text, as everywhere in the log.
            ids = [d for d in ids if last_ts[d] >= self.since]
        return ids

    def run(self, now: str) -> EnrichSummary:
        started = time.monotonic()
        candidates = self._candidates()
        summary = EnrichSummary(n_total=len(candidates))
        # First the stale chats, so the counter runs over the chats this run sends.
        stale = []
        for document_id in candidates:
            content_fp = content_fingerprint(self.log.event_ids_for_document(document_id))
            if not self.force and is_current(self.store.get(document_id), content_fp):
                summary.n_skipped += 1
            else:
                stale.append(document_id)
        to_send = stale if self.limit is None else stale[:self.limit]
        summary.n_left = len(stale) - len(to_send)
        total = len(to_send)
        for i, document_id in enumerate(to_send, start=1):
            # Read again: the fingerprint stored is that of the events sent.
            events = self.log.events_for_document(document_id)
            content_fp = content_fingerprint([e.id for e in events])
            t0 = time.monotonic()
            try:
                previous = (None if self.previous_of is None
                            else self.previous_of(document_id, events))
                outcome = self.enricher.enrich(events, previous=previous)
            except EnrichError as exc:              # isolate: nothing stored -> retried
                summary.input_tokens += exc.input_tokens or 0
                summary.output_tokens += exc.output_tokens or 0
                summary.n_failed += 1
                reason = coded(str(exc), exc)       # a cut-off answer's message held
                summary.failed.append((document_id, reason))
                self._report(i, total, document_id, "failed", reason)
                continue
            seconds = time.monotonic() - t0
            self.store.put(Enrichment(
                document_id=document_id, content_fp=content_fp,
                enrich_version=ENRICH_VERSION,
                chat_date=outcome.chat_date, model=self.enricher.model, enriched_at=now,
                parts=outcome.parts, input_tokens=outcome.input_tokens,
                output_tokens=outcome.output_tokens, seconds=seconds, result=outcome.result))
            summary.input_tokens += outcome.input_tokens or 0
            summary.output_tokens += outcome.output_tokens or 0
            summary.n_enriched += 1
            if outcome.parts > 1:
                summary.n_split += 1
            if outcome.repairs > 0:
                summary.n_repaired += 1
            detail = (f"parts={outcome.parts} repairs={outcome.repairs} "
                      f"in={outcome.input_tokens} out={outcome.output_tokens} s={seconds:.0f}")
            if outcome.repair_errors:
                detail += f"; repaired: {' | '.join(outcome.repair_errors)}"
            if outcome.warnings:
                detail += f"; warned: {' | '.join(outcome.warnings)}"
            self._report(i, total, document_id, "enriched", detail)
        summary.seconds = time.monotonic() - started
        return summary

    def _report(self, index: int, total: int, document_id: str, status: str,
                detail: str) -> None:
        if self.progress is not None:
            self.progress(index, total, document_id, status, detail)
