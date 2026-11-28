# spine/sink/render.py
from __future__ import annotations

from spine.branches import Branch, label_turn
from spine.sink.base import SinkDocument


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


def summary_context(author: str | None, title: str | None) -> str:
    """The `context` of a summary document (HindsightSummarySink): it tells the bank's extraction
    that it reads a summary and who "User" is (the instance's `author` of a `with_author` sink,
    else a user), then the chat's title if it has one."""
    who = f'{author} ("User")' if author is not None else "a user"
    what = f"Summary of a conversation between {who} and an AI assistant"
    return f"{what}: {title}" if title else what
