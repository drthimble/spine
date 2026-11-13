# spine/branches.py
"""A chat's branches and its turns as text: the tree of one document_id as root->leaf branches,
each with a growth-stable `fork_doc_id`, and one turn as the transcript shows it. Read by the
sinks, by the enrichment (under `ENRICH_VERSION`) and by `spine delete`."""
from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass

from spine.schema import Event

_LABEL = {"user": "User", "assistant": "Assistant", None: "Note"}


@dataclass(frozen=True)
class Branch:
    fork_doc_id: str
    turns: list[Event]          # root -> leaf order


def enumerate_branches(events: list[Event]) -> list[Branch]:
    """events: all events of ONE document_id, in offset (ascending) order.
    Returns one Branch per leaf (root->leaf path). The first-seen child at each
    fork point keeps the base document_id (the 'trunk'); every other branch gets a
    suffix derived from the lineage ids of the turns where it diverged."""
    if not events:
        return []
    base_doc_id = events[0].document_id
    by_id = {e.id: e for e in events}

    children: dict[str | None, list[Event]] = defaultdict(list)
    for e in events:                       # preserve offset order -> children[..][0] = first-seen
        children[e.prev_id].append(e)

    # a turn is "divergent" if it is NOT the first-seen child of its parent
    divergent: set[str] = set()
    for sibs in children.values():
        for e in sibs[1:]:
            divergent.add(e.id)

    has_children = {pid for pid in children if pid is not None}
    branches: list[Branch] = []
    for e in events:
        if e.id in has_children:
            continue                       # not a leaf
        path: list[Event] = []
        cur: Event | None = e
        while cur is not None:
            path.append(cur)
            cur = by_id.get(cur.prev_id) if cur.prev_id is not None else None
        path.reverse()
        fork_ids = [t.id for t in path if t.id in divergent]
        if fork_ids:
            suffix = hashlib.sha256("".join(fork_ids).encode("utf-8")).hexdigest()[:16]
            fork_doc_id = f"{base_doc_id}#{suffix}"
        else:
            fork_doc_id = base_doc_id
        branches.append(Branch(fork_doc_id=fork_doc_id, turns=path))
    return branches


def label_turn(event: Event) -> str:
    """One turn as the transcript shows it: `User: ...`, `Assistant: ...`, or `Note: ...` for a
    turn without a role. The sinks and the enrichment read the same text."""
    return f"{_LABEL.get(event.role, 'Note')}: {event.content}"
