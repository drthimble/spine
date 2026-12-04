# spine/delete.py
from __future__ import annotations

from dataclasses import dataclass

from spine.approvals import ApprovalStore
from spine.branches import enumerate_branches
from spine.enrich.store import EnrichStore
from spine.errtext import exc_text
from spine.facts.store import FactStore
from spine.log import EventLog
from spine.messages import CodedError, Message

# The question that ends the preview of `spine delete` without --yes, its last line: the app
# knows the preview by its code (in the messages of the run), not by its text.
DELETE_ASK = Message("delete.ask", {})


class V1Database(CodedError, RuntimeError):
    """A V1 SSOT, which a deletion and a restore refuse: the coded delete.v1_database."""

    def __init__(self) -> None:
        super().__init__("delete.v1_database")


class UnknownDocument(CodedError, LookupError):
    """A chat the SSOT does not know: the coded chat.unknown."""

    def __init__(self, document_id: str) -> None:
        super().__init__("chat.unknown", document_id=document_id)


@dataclass
class DeleteReport:
    document_id: str
    branch_ids: tuple[str, ...]
    n_events_purged: int         # 0 when not purged
    # sink name -> "deleted" | "deleted (kept, not spine's: <paths>)" | "unsupported" |
    # "failed: <reason>"
    sinks: dict[str, str]
    purged: bool                 # events, enrichment, approvals, facts removed from the SSOT

    @property
    def failed(self) -> list[str]:
        """The sinks whose deletion failed, in the order of `sinks`."""
        return [name for name, status in self.sinks.items() if status.startswith("failed")]

    @property
    def ok(self) -> bool:
        return not self.failed


def deleted_status(sink: object) -> str:
    """The status of a sink whose delete went through: "deleted", or "deleted (kept, not
    spine's: <paths>)" when it left files a human adopted (WikiSink.last_kept)."""
    kept = getattr(sink, "last_kept", ())
    return f"deleted (kept, not spine's: {', '.join(kept)})" if kept else "deleted"


def refuse_v1_database(log: EventLog) -> None:
    """Raise V1Database (a RuntimeError) for a V1 SSOT opened directly. Its trigger would refuse
    the purge only after the sinks had deleted, so a deletion (and its preview) checks first."""
    if log.has_v1_delete_trigger():
        raise V1Database()


def branch_ids_to_delete(document_id: str, log: EventLog) -> tuple[str, ...]:
    """The provider-side branch ids a deletion of this chat removes. For a chat already on the
    delete list these are the ids stored there (its events may be gone already); otherwise they
    are computed from its events. Raises UnknownDocument (a LookupError) for a chat the SSOT
    does not know."""
    listed = log.get_deleted(document_id)
    if listed is not None:
        return listed.branch_ids
    events = log.events_for_document(document_id)
    if not events:
        raise UnknownDocument(document_id)
    return tuple(b.fork_doc_id for b in enumerate_branches(events))


def delete_document(document_id: str, *, log: EventLog, sinks: list[tuple[str, object]],
                    deleted_at: str, enrichments: EnrichStore | None = None,
                    approvals: ApprovalStore | None = None, facts: FactStore | None = None,
                    every_sink: bool = True) -> DeleteReport:
    """Delete one whole chat: list it, delete its branch documents in every sink of `sinks`
    that can, then purge its events and drop its enrichment, its approvals and its facts in this
    instance's basket (FactStore.forget: with the proposals they are part of; another
    maintainer's basket follows at its next run, settled entries when they age out). The purge comes
    only when `every_sink` (`sinks` holds every configured sink that can delete, not a --sink
    selection) and no sink failed; otherwise the chat stays on the delete list with its events,
    which ingest, sync, the enrichment and the approvals skip, until a later run has deleted it
    everywhere. The order matters: listing first records the branch ids while the events still
    exist and stops ingest and sync from bringing the chat back, so a run that fails halfway (a
    sink down, the purge failing) can simply be re-run. A V1 SSOT is refused before anything is
    touched."""
    refuse_v1_database(log)

    # 1. Put it on the delete list. A re-run finds it there and reuses the stored branch ids;
    #    mark_deleted keeps the first entry, so calling it again changes nothing.
    branch_ids = branch_ids_to_delete(document_id, log)
    log.mark_deleted(document_id, list(branch_ids), deleted_at)

    # 2. Every sink that has the optional delete hook removes all branch documents.
    statuses: dict[str, str] = {}
    for name, sink in sinks:
        delete = getattr(sink, "delete", None)
        if delete is None:
            statuses[name] = "unsupported"
            continue
        try:
            delete(list(branch_ids))
        except Exception as exc:      # one failing sink must not stop the others
            statuses[name] = f"failed: {exc_text(exc)}"
        else:
            statuses[name] = deleted_status(sink)

    # 3. Only once every sink that can delete has deleted: the events, the enrichment, the
    #    approvals and the facts (for every sink).
    report = DeleteReport(document_id, branch_ids, 0, statuses, purged=False)
    if every_sink and report.ok:
        report.n_events_purged = log.purge_document(document_id)
        report.purged = True
        if enrichments is not None:
            enrichments.forget(document_id)
        if approvals is not None:
            approvals.forget(document_id)
        if facts is not None:
            facts.forget(document_id)
    return report
