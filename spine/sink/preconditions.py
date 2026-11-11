# spine/sink/preconditions.py
from __future__ import annotations

from typing import Protocol

from spine.log import EventLog
from spine.tagger.store import TagStore, content_fingerprint


class Precondition(Protocol):
    """Something a conversation needs before a sink may receive it. `name` is the enrichment it
    stands for (a sink type lists those names in its `requires`/`uses`); `ready` says whether
    that enrichment is current for one conversation. SinkRunner defers a conversation while any
    of its preconditions is not ready."""
    name: str
    def ready(self, document_id: str) -> bool: ...


class TagsSettled:
    """The conversation's tags ("areas") are settled: the tagger would not re-tag it, because its
    state row still matches both the content fingerprint and the current taxonomy fingerprint.
    A settled tagging may be empty (no tags at all)."""
    name = "areas"

    def __init__(self, log: EventLog, tag_store: TagStore, taxonomy_fp: str) -> None:
        self.log = log
        self.tag_store = tag_store
        self.taxonomy_fp = taxonomy_fp

    def ready(self, document_id: str) -> bool:
        content_fp = content_fingerprint(self.log.event_ids_for_document(document_id))
        return self.tag_store.is_settled(document_id, content_fp, self.taxonomy_fp)
