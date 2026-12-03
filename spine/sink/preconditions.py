# spine/sink/preconditions.py
from __future__ import annotations

from pathlib import Path
from typing import Protocol

from spine.enrich.store import EnrichStore, is_current
from spine.log import EventLog, content_fingerprint
from spine.wiki.chatfile import home_chat_file, not_deliverable


class Precondition(Protocol):
    """Something a conversation needs before a sink may receive it. `name` says what it waits
    for; `waiting` is sync's warning when conversations wait for it and none was delivered
    (`{n}`: the number of them); `ready` says whether it is there for one conversation.
    SinkRunner defers a conversation while any of its preconditions is not ready."""
    name: str
    waiting: str
    def ready(self, document_id: str) -> bool: ...


class EnrichmentCurrent:
    """The conversation's enrichment is current: it was made from the conversation as it is now
    (its content fingerprint) with the current code version (ENRICH_VERSION: what the code
    decides; a changed prompt file is configuration and needs `spine enrich --all`). One call
    yields all of it (tags, topics, summary), so this one precondition stands for every sink
    that requires or uses it. An enrichment without any tags is current too."""
    name = "enrichment"
    waiting = ("{n} conversation(s) wait for a current enrichment and none were pushed — run "
               "`spine enrich` (or `run --enrich`).")

    def __init__(self, log: EventLog, store: EnrichStore) -> None:
        self.log = log
        self.store = store

    def ready(self, document_id: str) -> bool:
        content_fp = content_fingerprint(self.log.event_ids_for_document(document_id))
        return is_current(self.store.get(document_id), content_fp)


class HomeWikiCurrent:
    """A precondition of every sink that takes the home wiki's chat files (a built sink with
    `home`: another wiki, §5.5.5, and a summary sink): the home wiki at `home` has the chat's
    file for the chat as it is now. Ready exactly when the sink's render_chat finds it
    (home_chat_file): find_chat_file finds a file of the chat under its names (chat_paths of
    its oldest event), the file can be read, and its content fingerprint is the chat's current
    one. An unreadable file is not ready, never an exception: the chat waits, and render_chat
    names the reason. A file that is not spine's (a person adopted it, or it has no `author`)
    is ready too: it will never be current, so the chat does not wait for it; render_chat
    refuses it (ChatNotDeliverable) and the runner names it once."""
    name = "home wiki"
    waiting = ("{n} conversation(s) wait for the home wiki (no chat file there for their current "
               "state): run `spine sync` with the home wiki first.")

    def __init__(self, log: EventLog, home: Path) -> None:
        self.log = log
        self.home = Path(home)

    def ready(self, document_id: str) -> bool:
        events = self.log.events_for_document(document_id)
        if not events:
            return False
        text, reason = home_chat_file(self.home, document_id, events)
        return text is not None or not_deliverable(reason)
