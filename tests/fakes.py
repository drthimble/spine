# tests/fakes.py
"""In-memory test doubles of the two seams: a Sink and a ChatClient."""
from __future__ import annotations

from spine.enrich.llm import Completion
from spine.sink.base import SinkDocument


class FakeSink:
    """In-memory reference Sink for tests. Models replace-on-document_id semantics."""

    def __init__(self, namespace: str = "") -> None:
        self.namespace = namespace
        self.docs: dict[str, str] = {}
        self.async_by_doc: dict[str, bool] = {}   # records the async_ flag per upsert
        self.tags_by_doc: dict[str, tuple[str, ...]] = {}
        self.calls = 0
        self.deleted: list[str] = []              # every id passed to delete(), in order
        self.finish_calls = 0

    def upsert(self, doc: SinkDocument, *, async_: bool = False) -> None:
        self.docs[doc.document_id] = doc.content
        self.async_by_doc[doc.document_id] = async_
        self.tags_by_doc[doc.document_id] = doc.tags
        self.calls += 1

    def delete(self, document_ids: list[str]) -> None:
        for document_id in document_ids:
            # A document this sink never got counts as deleted (the provider's 404).
            self.docs.pop(document_id, None)
            self.async_by_doc.pop(document_id, None)
            self.tags_by_doc.pop(document_id, None)
            self.deleted.append(document_id)

    def finish(self) -> None:
        self.finish_calls += 1


class NoDeleteSink:
    """A sink without the optional delete hook (like RadarSink)."""

    def __init__(self, namespace: str = "") -> None:
        self.namespace = namespace

    def upsert(self, doc: SinkDocument, *, async_: bool = False) -> None:
        pass


class FailingDeleteSink(NoDeleteSink):
    """A sink whose delete always fails, as a server answering HTTP 500 would."""

    def delete(self, document_ids: list[str]) -> None:
        raise RuntimeError("HTTP 500")


class FakeChatClient:
    """In-memory ChatClient for tests. Each call takes the next of `replies`: a str becomes
    Completion(s, "stop", 100, 10), a Completion is returned as is, an Exception is raised.
    `calls` records (a copy of messages, response_format) per call, since the caller may extend
    the list afterwards (the repair round)."""

    def __init__(self, replies: list, model: str = "fake-model"):
        self.model = model
        self._replies = list(replies)
        self.calls: list[tuple[list[dict], dict | None]] = []

    def probe(self) -> str:
        """The probe hook (spine/probe.py) without an endpoint to check."""
        return "fake client (no endpoint)"

    def complete(self, messages: list[dict], response_format: dict | None) -> Completion:
        self.calls.append((list(messages), response_format))
        if not self._replies:
            raise AssertionError("FakeChatClient: no reply left")
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, str):
            return Completion(reply, "stop", 100, 10)
        if isinstance(reply, Completion):
            return reply
        raise TypeError(f"FakeChatClient: unsupported reply {reply!r}")
