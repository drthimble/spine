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
    Optional hooks, duck-typed (the runner checks with getattr):
    - `render(branch, tags)`: a sink that needs another shape than render_branch's one transcript
      per branch; the runner then hands upsert whatever render returns (RadarSink: the branch's
      user turns) instead of a SinkDocument. It may also return render_branch's SinkDocument
      with one field changed (HindsightSink with an author: the context).
    - `render_chat(document_id, events, tags) -> list`: a sink that takes the whole chat instead
      of one item per branch (WikiSink: one chat file per chat; HindsightSummarySink: one
      summary document per chat). The runner hands it all of the chat's events and hands upsert
      each item it returns; it wins over `render`. A raise counts the chat as failed, like a
      failed upsert.
    - `delete(document_ids: list[str]) -> None`: remove these provider documents (branch ids). An
      id the provider does not have counts as done; raise on a real failure. Called by deletion
      and rejection, never by the sync runner. WikiSink removes the chat's file (the main branch
      id is the chat's `chat_id`) and commits; the pages that lose it are rebuilt by its next
      run. HindsightSink (a summary sink too) removes the branch documents and the chat's
      summary document (`<chat id>#summary`), whatever its content.
    - `delivered() -> dict[str, str]` and `outdated(doc, content_hash) -> bool`: what the provider
      holds, {chat id: content hash}, and whether its copy of a rendered `doc` differs from it
      (HindsightSummarySink: the summary documents of its bank). SinkRunner.sync's correction
      pass calls them at the end of every run, after the cursor and before finish(): an item
      that differs is upserted again (SinkRunner._sync_delivered).
    - `finish() -> dict | None`: called once at the end of every SinkRunner.sync()/replay(),
      after the cursor has advanced. A dict it returns (WikiSink: the counts of the run) lands in
      SyncSummary.finish. A raise is reported (SyncSummary.finish_error), not retried
      here; the sink catches up on its next run.
    - `pull() -> str`: called by the CLI (wiring.pull) before every command step that writes into
      the sink (sync, delete, reject, spine wiki), never by the runner. WikiSink brings its
      forge's branch in (without a forge it does nothing). A WikiRepoError it raises is the
      sink's error: sync skips the sink, the other commands stop before they change anything.
    Optional attribute `home` (read with getattr, default None): the home wiki's working copy of
    a sink that takes the home wiki's chat files (WikiSink of another wiki, HindsightSummarySink);
    wiring.runner_for then gives its runner HomeWikiCurrent as a delivery precondition.
    Optional class attributes (read with getattr, default: empty) naming the parts of the
    enrichment the sink type depends on, from ENRICHMENT_PARTS ("areas", "topics", "summary"):
    - `requires: frozenset[str]`: the sink cannot work without them; with no [enrich]
      configured the CLI refuses to sync it (non-LLM mode).
    - `uses: frozenset[str]`: the sink uses them when they exist; with [enrich] configured, a
      conversation waits until its enrichment is current (HindsightSink: uses {"areas"})."""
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
