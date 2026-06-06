# src/spine/sink/render.py
from __future__ import annotations

from dataclasses import dataclass

from spine.sink.branches import Branch

_LABEL = {"user": "User", "assistant": "Assistant", None: "Note"}


@dataclass(frozen=True)
class RetainItem:
    document_id: str
    content: str
    context: str | None
    timestamp: str | None


def render_branch(branch: Branch) -> RetainItem:
    parts = [f"{_LABEL.get(t.role, 'Note')}: {t.content}" for t in branch.turns]
    title = branch.turns[0].meta.get("title") if branch.turns else None
    timestamp = branch.turns[-1].ts if branch.turns else None
    return RetainItem(
        document_id=branch.fork_doc_id,
        content="\n\n".join(parts),
        context=title,
        timestamp=timestamp,
    )
