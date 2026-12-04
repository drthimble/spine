# spine/sink/facts.py
"""The facts sink (provider "facts"): the confirmed hard facts of each chat's enrichment go into
the inbox in the SSOT (spine.facts.store.FactStore), and the end of every run routes the inbox
to the pages of the facts wiki and asks the LLM per page for exact edits, kept as open proposals
that a human confirms or rejects later. The sink reads its clone of the facts wiki and writes
nothing into it."""
from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from spine.config import DEFAULT_MAX_CHAT_AGE_DAYS
from spine.enrich.llm import LLMTally
from spine.errtext import os_reason
from spine.facts.candidates import candidates_of
from spine.facts.edits import page_index
from spine.facts.llm import FactsLLMError, page_edits, route
from spine.facts.store import Entry, Fact, FactStore
from spine.schema import Event
from spine.wiki.publish import Publisher
from spine.wiki.repo import refuse_linked


class FactsSink:
    """The facts sink `name` on `repo`, its clone of the facts wiki. `publisher` brings the
    forge's branch in before a run (`pull`: Publisher.fast_forward; None: nothing to pull),
    `client` is the LLM of [enrich], `enrichment_of` reads a chat's stored enrichment
    (EnrichStore.get), `store` is the inbox, kept under the sink's name. A chat whose chat_date
    is more than `max_chat_age_days` before `today()` (ISO strings compared; the default clock
    is the date of this process's time zone) puts nothing into the inbox, and an entry that
    grows that old leaves it. Built without them (spine delete, spine check: no publisher,
    `client` or `store`) it can neither pull nor deliver."""

    enrichment = "required"

    def __init__(self, repo: str | Path, *, name: str, publisher: Publisher | None = None,
                 client=None, enrichment_of: Callable | None = None,
                 store: FactStore | None = None,
                 max_chat_age_days: int = DEFAULT_MAX_CHAT_AGE_DAYS,
                 today: Callable[[], date] = date.today) -> None:
        self.repo = Path(repo)
        self.namespace = str(self.repo.resolve())
        self.name = name
        self.publisher = publisher
        self._client = client
        self._enrichment_of = enrichment_of
        self._store = store
        self._max_age = max_chat_age_days
        self._today = today
        self._new = 0                      # entries put (new or overwritten) in this run

    def pull(self) -> str:
        """Bring the forge's branch in before a run, as confirm does (Publisher.fast_forward:
        fetch and fast-forward only; uncommitted changes of tracked files or commits origin
        lacks are refused, never committed or merged): "local" without a publisher. Raises
        WikiRepoError (wiring.pull: the sink is skipped)."""
        return "local" if self.publisher is None else self.publisher.fast_forward()

    def close(self) -> None:
        """Close the inbox's store (the CLI calls this after the run)."""
        if self._store is not None:
            self._store.close()

    def _fail(self, entries: list[Entry]) -> int:
        """Settle `entries` as "failed" (the LLM's edit for them stayed invalid): only another
        value brings them back. Returns how many."""
        self._store.settle(self.name, [e.id for e in entries], "failed")
        return len(entries)

    def _oldest(self) -> str:
        """The oldest chat_date that still counts: `max_chat_age_days` before today."""
        return (self._today() - timedelta(days=self._max_age)).isoformat()

    def render_chat(self, document_id: str, events: list[Event],
                    tags: tuple[str, ...] = ()) -> list[Fact]:
        """The facts of the chat that may go into the inbox (candidates_of its stored
        enrichment), none when its chat_date is older than max_chat_age_days or it has no
        events. `tags` are not used. Raises RuntimeError without an enrichment (the runner
        counts the chat as failed and retries it)."""
        if not events:
            return []
        enrichment = self._enrichment_of(document_id) if self._enrichment_of else None
        if enrichment is None:
            raise RuntimeError(f"{document_id}: no enrichment to take facts from")
        if enrichment.chat_date < self._oldest():
            return []
        return candidates_of(enrichment.result, document_id=document_id,
                             chat_date=enrichment.chat_date)

    def upsert(self, fact: Fact, *, async_: bool = False) -> None:
        """Put `fact` into the inbox (FactStore.put: a chat not older with another value
        overwrites the entry of the same key and scope and opens it again, one with the same
        value only refreshes its chat and date and keeps its proposal or its being settled, an
        older one changes nothing). `new` counts the entries that need routing again."""
        if self._store.put(self.name, fact):
            self._new += 1

    def finish(self) -> dict:
        """The run over the inbox: entries older than max_chat_age_days leave it (with their
        proposals), settled ones too; every open entry without a proposal is routed to a page of
        the facts wiki (one LLM call per ROUTE_BATCH entries, none without a page), one that
        fits no page is settled (`unrouted`). Each page with newly routed entries has its
        proposals dropped and gets one call over all its entries (the new ones and those of its
        dropped proposals): `same` entries are settled, the other edits become proposals. A
        settled entry stays in the inbox until it ages out, so the same fact delivered again is
        neither routed nor proposed again (FactStore.put); `expired` counts the open entries
        that aged out. First the pages of the facts wiki are noted (FactStore.note_pages): a page
        that was not there at the last run re-opens the unrouted entries (`reopened`), to be
        routed in this run. A page is asked before its proposals are dropped: when the call
        fails, they stay. A page whose answer stays invalid after the repair round, or whose
        text cannot be read, is named in `failed_pages` ([page, reason]), and its newly routed
        entries are settled as "failed": only another value brings them back, so the page is not
        asked again on every run. A request that fails (or an answer cut off) settles nothing:
        its entries are routed again next run. A page whose invalid answer has edits that hold
        on their own keeps those as proposals (page_edits' `dropped`); each edit that went is
        named in `dropped_edits` ([page, reason]) and the entries no kept edit names are settled
        as "failed". `failed` counts the entries settled so. A failed routing call raises
        FactsLLMError (the runner reports it; the inbox stays as it is). Returns the counts of
        the run."""
        sink, store, tally = self.name, self._store, LLMTally()
        counts = {"new": self._new, "expired": store.expire(sink, self._oldest()),
                  "reopened": 0, "routed": 0, "unrouted": 0, "pages": 0, "proposals": 0,
                  "same": 0, "failed": 0}
        self._new = 0
        failed: list[list[str]] = []
        dropped_edits: list[list[str]] = []
        index = page_index(self.repo)
        counts["reopened"] = store.note_pages(sink, {page.path: () for page in index})
        entries = store.unassigned(sink)
        routes: list[str | None] = []
        if entries:
            routes = ([None] * len(entries) if not index else
                      route(self._client, index, [e.fact for e in entries], tally))
        unrouted = [entry.id for entry, path in zip(entries, routes) if path is None]
        store.settle(sink, unrouted, "unrouted")
        by_page: dict[str, list[Entry]] = {}
        for entry, path in zip(entries, routes):
            if path is not None:
                by_page.setdefault(path, []).append(entry)
        counts["routed"], counts["unrouted"] = len(entries) - len(unrouted), len(unrouted)
        when = datetime.now(UTC).isoformat(timespec="seconds")
        for page, new in sorted(by_page.items()):
            counts["pages"] += 1
            proposed = store.entries_of_page(sink, page)
            on_page = sorted([*proposed, *new], key=lambda e: e.id)
            try:
                refuse_linked(self.repo, self.repo / page)    # never a link's target
                text = (self.repo / page).read_text(encoding="utf-8")
                dropped: list[str] = []
                edits = page_edits(self._client, page, text, [e.fact for e in on_page], tally,
                                   dropped=dropped)
            except FactsLLMError as exc:
                failed.append([page, str(exc)])
                if exc.invalid:
                    counts["failed"] += self._fail(new)
                continue
            except (OSError, UnicodeDecodeError) as exc:
                failed.append([page, os_reason(exc)])
                counts["failed"] += self._fail(new)
                continue
            store.drop_page_proposals(sink, page)
            dropped_edits.extend([page, reason] for reason in dropped)
            named = {on_page[i].id for edit in edits for i in edit.entries}
            counts["failed"] += self._fail([e for e in on_page if e.id not in named])
            for edit in edits:
                ids = [on_page[i].id for i in edit.entries]
                if edit.kind == "same":
                    store.settle(sink, ids, "same")
                    counts["same"] += len(ids)
                else:
                    store.add_proposal(sink, page, edit.kind, edit.old, edit.new, edit.reason,
                                       ids, when=when)
                    counts["proposals"] += 1
        return {"inbox": store.inbox_count(sink), **counts, "calls": tally.calls,
                "repairs": tally.repairs, "input_tokens": tally.input_tokens or 0,
                "output_tokens": tally.output_tokens or 0, "failed_pages": failed,
                "dropped_edits": dropped_edits}
