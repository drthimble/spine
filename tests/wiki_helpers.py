"""Shared fixtures for the wiki tests."""
from __future__ import annotations

from spine.wiki.topics import ChatRecord


def record(chat_id: str, chat_date: str, *labels: str) -> ChatRecord:
    """A chat as the wiki reads it back from its chat file: `labels` are its raw topic labels in
    their order, the title is the chat id."""
    return ChatRecord(chat_id=chat_id,
                      path=f"chats/{chat_date[:4]}/{chat_id.replace(':', '-')[:20]}.md",
                      title=chat_id, chat_date=chat_date, labels=labels)
