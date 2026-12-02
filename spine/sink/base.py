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
    cursor sub-identity (e.g. a Hindsight `<connection>/<bank>`, spine.config.cursor_namespace);
    '' for sinks without a sub-target.
    `async_` is a per-document hint to submit without blocking on processing (the runner
    sets it for sources listed in its async_sources).
    Optional hooks, duck-typed (the runner checks with getattr):
    - `render_chat(document_id, events, tags) -> list`: what upsert gets for the chat, when it
      is not render_branch's one SinkDocument per branch. The runner hands it all of the chat's
      events and hands upsert each item it returns: one per branch in another shape (RadarSink:
      the branch's user turns; HindsightSink with an author: render_branch's document with
      another context) or one per chat (WikiSink: the chat file; HindsightSummarySink: the
      summary document). A raise counts the chat as failed, like a failed upsert.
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
    - `extracting() -> set[str]`: with `delivered`, the ids of the items the provider is still
      writing (an async upload being extracted; HindsightSink: its bank's open operations). The
      correction pass of a sink with async_sources asks it first and leaves those items alone:
      their listed hash may be old.
    - `finish() -> dict | None`: called once at the end of every SinkRunner.sync()/replay(),
      after the cursor has advanced. A dict it returns (WikiSink: the counts of the run) lands in
      SyncSummary.finish. A raise is reported (SyncSummary.finish_error), not retried
      here; the sink catches up on its next run.
    - `pull() -> str`: called by the CLI (wiring.pull) before every command step that writes into
      the sink (sync, delete, reject, spine wiki), never by the runner. WikiSink brings its
      forge's branch in (without a forge it does nothing); FactsSink fast-forwards its clone of
      the facts wiki (Publisher.fast_forward). A WikiRepoError it raises is the
      sink's error: sync skips the sink, the other commands stop before they change anything.
    - `ready() -> None`: called by the CLI (wiring.ready) before a sync writes into the sink, after
      `pull`, never by the runner nor by delete or reject. HindsightSink with create_bank = False
      checks that its bank exists (BankMissing otherwise). A RuntimeError or OSError it raises is
      the sink's error: the sync skips the sink and its cursor stays.
    - `close() -> None`: called by the CLI (wiring.close_sink) once it is done with a sink it
      built to deliver, never by the runner. FactsSink closes its inbox's store.
    Optional attribute `home` (read with getattr, default None): the home wiki's working copy of
    a sink that takes the home wiki's chat files (WikiSink of another wiki, HindsightSummarySink);
    wiring.gate_for then gives its gate HomeWikiCurrent as a delivery precondition.
    Optional class attribute `enrichment` (read with getattr; default None: the sink does not
    depend on it), how the sink type depends on the chat's enrichment, which one call makes
    whole (tags, topics, summary), so it is all or nothing:
    - "required": the sink cannot work without it (WikiSink, HindsightSummarySink); with no
      [enrich] configured the CLI refuses to sync it (non-LLM mode).
    - "used": the sink uses it when it exists (HindsightSink: the tags); with [enrich]
      configured, a conversation waits until its enrichment is current."""
    namespace: str
    def upsert(self, doc: SinkDocument, *, async_: bool = False) -> None: ...
