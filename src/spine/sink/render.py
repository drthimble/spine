# src/spine/sink/render.py
from __future__ import annotations

from spine.sink.base import SinkDocument
from spine.sink.branches import Branch

_LABEL = {"user": "User", "assistant": "Assistant", None: "Note"}


def render_branch(branch: Branch) -> SinkDocument:
    parts = [f"{_LABEL.get(t.role, 'Note')}: {t.content}" for t in branch.turns]
    title = branch.turns[0].meta.get("title") if branch.turns else None
    timestamp = branch.turns[-1].ts if branch.turns else None
    return SinkDocument(
        document_id=branch.fork_doc_id,
        content="\n\n".join(parts),
        context=title,
        timestamp=timestamp,
    )
