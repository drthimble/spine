# spine/delete.py
from __future__ import annotations

from dataclasses import dataclass

from spine.approvals import ApprovalStore
from spine.enrich.store import EnrichStore
from spine.log import EventLog
from spine.sink.branches import enumerate_branches
from spine.tagger.store import TagStore

_V1_TRIGGER_MESSAGE = ("this SSOT still has the V1 append-only trigger; "
                       "import it into a fresh V2 database first")


@dataclass
class DeleteReport:
    document_id: str
    branch_ids: tuple[str, ...]
    n_events_purged: int
    sinks: dict[str, str]        # sink name -> "deleted" | "unsupported" | "failed: <reason>"

    @property
    def ok(self) -> bool:
        return not any(status.startswith("failed") for status in self.sinks.values())


def refuse_v1_database(log: EventLog) -> None:
    """Raise RuntimeError for a V1 SSOT opened directly. Its trigger would refuse the purge only
    after the sinks had deleted, so a deletion (and its preview) checks first."""
    if log.has_v1_delete_trigger():
        raise RuntimeError(_V1_TRIGGER_MESSAGE)


def branch_ids_to_delete(document_id: str, log: EventLog) -> tuple[str, ...]:
    """The provider-side branch ids a deletion of this chat removes. For a chat already on the
    delete list these are the ids stored there (its events may be gone already); otherwise they
    are computed from its events. Raises LookupError for a chat the SSOT does not know."""
    listed = log.get_deleted(document_id)
    if listed is not None:
        return listed.branch_ids
    events = log.events_for_document(document_id)
    if not events:
        raise LookupError(f"unknown document: {document_id}")
    return tuple(b.fork_doc_id for b in enumerate_branches(events))


def delete_document(document_id: str, *, log: EventLog, sinks: list[tuple[str, object]],
                    deleted_at: str, tag_store: TagStore | None = None,
                    enrichments: EnrichStore | None = None,
                    approvals: ApprovalStore | None = None) -> DeleteReport:
    """Delete one whole chat: list it, delete its branch documents in every sink that can,
    purge its events, then drop its tags, its enrichment and its approvals. The order matters:
    listing first records the branch ids while the events still exist and stops ingest and sync
    from bringing the chat back, so a run that fails halfway (a sink down, the purge failing) can
    simply be re-run. A V1 SSOT is refused before anything is touched."""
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
        except Exception as exc:      # one failing sink must not stop the others or the purge
            statuses[name] = f"failed: {str(exc) or type(exc).__name__}"
        else:
            statuses[name] = "deleted"

    # 3. Remove the events.
    n_purged = log.purge_document(document_id)

    # 4. Tags of chats that are no longer in the log (this one included).
    if tag_store is not None:
        tag_store.prune_orphans(set(log.document_ids()))

    # 5. Its enrichment.
    if enrichments is not None:
        enrichments.forget(document_id)

    # 6. Its approvals, for every sink.
    if approvals is not None:
        approvals.forget(document_id)

    return DeleteReport(document_id, branch_ids, n_purged, statuses)
