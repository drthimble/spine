# spine/sink/render.py
from __future__ import annotations

from spine.schema import Event
from spine.sink.base import SinkDocument
from spine.sink.branches import Branch

_LABEL = {"user": "User", "assistant": "Assistant", None: "Note"}


def label_turn(event: Event) -> str:
    """One turn as the transcript shows it: `User: ...`, `Assistant: ...`, or `Note: ...` for a
    turn without a role. The sinks and the enrichment read the same text."""
    return f"{_LABEL.get(event.role, 'Note')}: {event.content}"


def render_branch(branch: Branch, tags: tuple[str, ...] = ()) -> SinkDocument:
    parts = [label_turn(t) for t in branch.turns]
    title = branch.turns[0].meta.get("title")
    timestamp = branch.turns[-1].ts
    return SinkDocument(
        document_id=branch.fork_doc_id,
        content="\n\n".join(parts),
        context=title,
        timestamp=timestamp,
        tags=tuple(tags),
    )


def author_context(author: str, title: str | None) -> str:
    """The `context` of a document whose sink names the instance's author (`with_author`): who
    talked to the AI, then the chat's title if it has one."""
    who = f'Conversation between {author} ("User") and an AI assistant'
    return f"{who}: {title}" if title else who
