"""The maintainer's run over the basket: the facts of all instances' files set the basket of a wiki
sink (FactStore.take), its open entries are routed to the human pages whose tags match their
chats' tags, and each page with newly routed entries gets one LLM call for exact edits, kept as
open proposals that a human confirms or rejects later. Nothing is written to the wiki."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from spine.enrich.llm import LLMTally
from spine.errtext import os_reason
from spine.facts.edits import page_index
from spine.facts.llm import FactsLLMError, page_edits, route_by_tags
from spine.facts.shared import newest
from spine.facts.store import Entry, Fact, FactStore
from spine.wiki.repo import refuse_linked


def reconcile(repo: Path, sink: str, facts: Sequence[Fact], *, store: FactStore, client,
              oldest: str) -> dict:
    """The run over the basket of `sink` on the working copy `repo`, with `facts` from all
    instances' facts files (read_facts_files). `facts` must be the whole set: a key missing from it
    counts as gone, and its open entry and proposal are deleted, so a caller whose
    read_facts_files named a problem must not call this (decision 8). A fact whose chat_date is
    before `oldest` counts as
    absent (a stale file of a user who no longer syncs neither re-inserts it nor overwrites a
    tombstone every run). The newest of the others per key and scope sets the basket
    (FactStore.take: `new` counts the entries added or overwritten, `gone` the open ones whose
    key is in no file or only in stale facts, deleted with their proposals); then entries older
    than `oldest` leave it with their proposals (`expired` counts them; after take every open
    entry holds a fresh fact's chat_date, so in effect it counts the tombstones that aged out
    from their decision). The human pages of `repo` with their
    tags are noted (FactStore.note_pages): a new page or changed tags re-open the unrouted
    entries (`reopened`). Every open entry without a proposal is routed (route_by_tags: only
    pages whose tags match the fact's, no call without one); one that fits no page is settled
    `unrouted`. Each page with newly routed entries has its proposals dropped and gets one call
    over all its entries (the new ones and those of its dropped proposals): `same` entries are
    settled, the other edits become proposals. A page is asked before its proposals are dropped:
    when the call fails, they stay. A page whose answer stays invalid after the repair round, or
    whose text cannot be read, is named in `failed_pages` ([page, reason]), and its newly routed
    entries are settled as "failed" (only another value brings them back). A request that fails
    (or an answer cut off) settles nothing: its entries are routed again next run. A page whose
    invalid answer has edits that hold on their own keeps those as proposals; each edit that
    went is named in `dropped_edits` ([page, reason]) and the entries no kept edit names are
    settled as "failed". `failed` counts the entries settled so. A failed routing call raises
    FactsLLMError (the basket stays as take and expire left it). Returns the counts of the
    run."""
    repo, tally = Path(repo), LLMTally()
    new, gone = store.take(sink, newest(f for f in facts if f.chat_date >= oldest))
    counts = {"new": new, "gone": gone, "expired": store.expire(sink, oldest), "reopened": 0,
              "routed": 0, "unrouted": 0, "pages": 0, "proposals": 0, "same": 0, "failed": 0}
    failed: list[list[str]] = []
    dropped_edits: list[list[str]] = []
    index = page_index(repo)
    counts["reopened"] = store.note_pages(sink, {page.path: page.tags for page in index})
    entries = store.unassigned(sink)
    routes = route_by_tags(client, index, [e.fact for e in entries], tally)
    unrouted = [entry.id for entry, path in zip(entries, routes, strict=True) if path is None]
    store.settle(sink, unrouted, "unrouted")
    by_page: dict[str, list[Entry]] = {}
    for entry, path in zip(entries, routes, strict=True):
        if path is not None:
            by_page.setdefault(path, []).append(entry)
    counts["routed"], counts["unrouted"] = len(entries) - len(unrouted), len(unrouted)
    when = datetime.now(UTC).isoformat(timespec="seconds")

    def fail(rest: list[Entry]) -> int:
        store.settle(sink, [e.id for e in rest], "failed")
        return len(rest)

    for page, routed in sorted(by_page.items()):
        counts["pages"] += 1
        on_page = sorted([*store.entries_of_page(sink, page), *routed], key=lambda e: e.id)
        try:
            refuse_linked(repo, repo / page)              # never a link's target
            text = (repo / page).read_text(encoding="utf-8")
            dropped: list[str] = []
            edits = page_edits(client, page, text, [e.fact for e in on_page], tally,
                               dropped=dropped)
        except FactsLLMError as exc:
            failed.append([page, str(exc)])
            if exc.invalid:
                counts["failed"] += fail(routed)
            continue
        except (OSError, UnicodeDecodeError) as exc:
            failed.append([page, os_reason(exc)])
            counts["failed"] += fail(routed)
            continue
        store.drop_page_proposals(sink, page)
        dropped_edits.extend([page, reason] for reason in dropped)
        named = {on_page[i].id for edit in edits for i in edit.entries}
        counts["failed"] += fail([e for e in on_page if e.id not in named])
        for edit in edits:
            ids = [on_page[i].id for i in edit.entries]
            if edit.kind == "same":
                store.settle(sink, ids, "same")
                counts["same"] += len(ids)
            else:
                store.add_proposal(sink, page, edit.kind, edit.old, edit.new, edit.reason, ids,
                                   when=when)
                counts["proposals"] += 1
    return {"inbox": store.inbox_count(sink), **counts, "calls": tally.calls,
            "repairs": tally.repairs, "input_tokens": tally.input_tokens or 0,
            "output_tokens": tally.output_tokens or 0, "failed_pages": failed,
            "dropped_edits": dropped_edits}
