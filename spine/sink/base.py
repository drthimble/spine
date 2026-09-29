# spine/sink/base.py
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class SinkDocument:
    """A rendered conversation branch, ready to write to a memory provider.
    document_id is the provider-side upsert key (stable per branch)."""
    document_id: str
    content: str
    context: str | None
    timestamp: str | None
    tags: tuple[str, ...] = ()


class Sink(Protocol):
    """Per-provider seam (analog of normalizer.Normalizer). A provider implements
    upsert: write/replace one document under its document_id. `namespace` is the provider's
    cursor sub-identity (e.g. a Hindsight bank); '' for sinks without a sub-target.
    `async_` is a per-document hint to submit without blocking on processing (the runner
    sets it for sources listed in [[sink]].async_sources).
    Optional: a sink that needs another shape than render_branch's one transcript per branch
    defines `render(branch, tags)`; the runner then hands upsert whatever render returns
    (RadarSink: the branch's user turns) instead of a SinkDocument."""
    namespace: str
    def upsert(self, doc: SinkDocument, *, async_: bool = False) -> None: ...


class FakeSink:
    """In-memory reference Sink for tests. Models replace-on-document_id semantics."""

    def __init__(self, namespace: str = "") -> None:
        self.namespace = namespace
        self.docs: dict[str, str] = {}
        self.async_by_doc: dict[str, bool] = {}   # records the async_ flag per upsert
        self.tags_by_doc: dict[str, tuple[str, ...]] = {}
        self.calls = 0

    def upsert(self, doc: SinkDocument, *, async_: bool = False) -> None:
        self.docs[doc.document_id] = doc.content
        self.async_by_doc[doc.document_id] = async_
        self.tags_by_doc[doc.document_id] = doc.tags
        self.calls += 1
