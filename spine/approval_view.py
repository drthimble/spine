# spine/approval_view.py
"""What `spine approvals` shows, for the CLI and the app: the chats a sink with approval =
"manual" waits to have decided (list_chats, with the decided ones on request), the number of
open ones of every manual sink (open_counts) and what the sink would get for one chat (preview).
Listing gates every chat as sync does, without building the sink (wiring.gate_runner: no key,
token, own repo, template or LLM client is read; `spine approvals` builds it all the same, to
refuse a sink sync could not run); the preview builds it (wiring.runner_for: its key or token,
templates and repos are read, nothing goes on the network). With `readonly` the SSOT
file is only read (spine.log.connect): no table, cursor, retry list entry or decision is written,
no write lock taken, so the app reads while a CLI run writes. Deciding stays with `spine approve`
and `spine reject`."""
from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from spine import wiring
from spine.approvals import ApprovalStore
from spine.config import Config, SinkConfig
from spine.enrich import EnrichStore
from spine.log import EventLog
from spine.sink import SinkDocument, SinkRunner
from spine.sink.preconditions import EnrichmentCurrent, HomeWikiCurrent
from spine.wiki.chatfile import ChatFile

# The statuses of a chat that waits for a decision; "approved" and "rejected" are decided.
OPEN_STATUSES = ("new", "changed")


class ApprovalError(Exception):
    """Why the approvals of a sink, or the preview of a chat, cannot be shown: the sink is no
    manual one or unknown, the chat unknown or deleted. The message is the one `spine approvals`
    prints after `approvals: `."""


class SinkError(ApprovalError):
    """The sink cannot be gated or built: wiring's message (`sink '<name>': …`), which `spine
    approvals` prints as it is."""


@dataclass(frozen=True)
class ApprovalChat:
    """One chat of a manual sink's approvals, as `spine approvals` prints its line. `status` is
    "new" (never decided), "changed" (decided on an older state of the chat), "approved" or
    "rejected"."""
    document_id: str
    source: str
    last_ts: str
    n_events: int
    status: str
    title: str

    @property
    def is_open(self) -> bool:
        """It waits for a decision (OPEN_STATUSES)."""
        return self.status in OPEN_STATUSES


def manual_sink(cfg: Config, name: str) -> SinkConfig:
    """The [[sink]] `name` of `cfg`; ApprovalError when there is none, or when its approval is
    "auto" (only a manual sink takes approvals)."""
    sink = cfg.sinks.get(name)
    if sink is None:
        raise ApprovalError(f"unknown sink {name!r}; defined: {', '.join(cfg.sinks) or 'none'}")
    if sink.approval != "manual":
        raise ApprovalError(f'sink {name!r} has approval = "auto"; only sinks with '
                            f'approval = "manual" take approvals')
    return sink


def chat_error(log: EventLog, document_id: str) -> str | None:
    """Why an approval command cannot take this chat (`unknown document: <id>`, `<id> is
    deleted`), or None. "Deleted" is checked first: a deleted chat whose events are purged
    already is not unknown."""
    if log.is_deleted(document_id):
        return f"{document_id} is deleted"
    if not log.event_ids_for_document(document_id):
        return f"unknown document: {document_id}"
    return None


def list_chats(cfg: Config, name: str, db: str | Path, *, match: str | None = None,
               source: str | None = None, include_decided: bool = False,
               readonly: bool = False, build_sink: bool = False) -> list[ApprovalChat]:
    """The chats the manual sink `name` waits to have decided (status "new" or "changed"),
    newest activity first (EventLog.document_overview, which also applies `match` and
    `source`); `include_decided` adds the decided ones ("approved", "rejected"). Only a chat
    sync would deliver once approved is listed: one deleted, waiting for a precondition or
    routed elsewhere by the tags filter is not. The chats are gated without building the sink
    (wiring.gate_runner); with `build_sink` (`spine approvals`) the sink is built first, as sync
    builds it (wiring.runner_for: its key or token, repos and templates read), and gated by that
    runner, so a sink sync could not run is refused with sync's error. The SSOT is the file
    `db`, opened read-only with `readonly`; a file the stores cannot open is an sqlite3 error,
    as theirs. Raises ApprovalError (manual_sink), SinkError (the sink cannot be gated or
    built)."""
    sink = manual_sink(cfg, name)
    with _stores(db, readonly) as (log, enrich_store, approval_store):
        runner = (_built_runner if build_sink else _gate_runner)(cfg, sink, log, enrich_store,
                                                                 approval_store)
        chats = []
        for info in log.document_overview(match=match, source=source):
            status = _status(runner, info.document_id)
            if status is None or not (include_decided or status in OPEN_STATUSES):
                continue
            chats.append(ApprovalChat(info.document_id, info.source, info.last_ts, info.n_events,
                                      status, info.title))
        return chats


def open_counts(cfg: Config, db: str | Path) -> dict[str, int | None]:
    """The number of open chats (those list_chats gives by default) of every manual sink of
    `cfg`, by name in spine.toml's order; None for a sink that cannot be gated (list_chats
    raises its SinkError). The SSOT file `db` is always opened read-only, and not at all
    without a manual sink ({})."""
    manual = [sink for sink in cfg.sinks.values() if sink.approval == "manual"]
    if not manual:
        return {}
    counts: dict[str, int | None] = {}
    with _stores(db, True) as (log, enrich_store, approval_store):
        document_ids = log.document_ids()
        areas, area_error = wiring.area_list(cfg.enrich)
        for sink in manual:
            runner, error = wiring.gate_runner(cfg, sink, log=log, enrich_store=enrich_store,
                                               approval_store=approval_store, areas=areas,
                                               area_error=area_error)
            counts[sink.name] = None if error is not None else sum(
                _status(runner, document_id) in OPEN_STATUSES for document_id in document_ids)
    return counts


def preview(cfg: Config, name: str, db: str | Path, document_id: str, *,
            readonly: bool = False) -> list[str]:
    """Exactly what the manual sink `name` would get for the chat, one text per item, each as
    `spine approvals --show` prints it, ending in a newline (the CLI puts a blank line between
    them): one per branch, the wiki's one chat file as its text, another wiki's its copy of the
    home wiki's file, a summary sink's one document (its content the body of the home wiki's
    file), an item of a sink's own shape (the radar's turns) as JSON. A document is given with
    `=== <id> ===`, `context:`, `timestamp:` and `tags:` lines, a blank line and its content as
    it is. A chat that waits ("deferred") is shown as what it waits for (the verdict's
    `waiting`): while it waits for its enrichment its tags are not known yet, and the tags line
    says so; a chat file is made from the enrichment alone, so it is not shown then: one text
    `(waiting for the enrichment: …)` instead, also when the sink cannot render the chat
    without an enrichment (RuntimeError, WikiSink.render_chat), and for every sink with a
    `home` (another wiki, a summary sink), whose item follows the enrichment through the home
    wiki; the enrichment's state is read from the runner's EnrichmentCurrent, so it needs
    nothing of the sink. While such a sink's chat waits for the home wiki: `(waiting for the
    home wiki: <reason>)`, the reason render_chat gives (no file there yet, one that cannot be
    read, or one of an older state of the chat). The sink is built (wiring.runner_for) before
    the chat is looked at. Raises ApprovalError (manual_sink, chat_error), SinkError (the sink
    cannot be built or gated)."""
    sink = manual_sink(cfg, name)
    with _stores(db, readonly) as (log, enrich_store, approval_store):
        runner = _built_runner(cfg, sink, log, enrich_store, approval_store)
        error = chat_error(log, document_id)
        if error is not None:
            raise ApprovalError(error)
        return _texts(runner, document_id)


@contextmanager
def _stores(db: str | Path,
            readonly: bool) -> Iterator[tuple[EventLog, EnrichStore, ApprovalStore]]:
    """The stores a listing or preview reads, on the SSOT file `db`; closed on every path."""
    with ExitStack() as stack:
        yield (stack.enter_context(closing(EventLog(db, readonly=readonly))),
               stack.enter_context(closing(EnrichStore(db, readonly=readonly))),
               stack.enter_context(closing(ApprovalStore(db, readonly=readonly))))


def _gate_runner(cfg: Config, sink: SinkConfig, log: EventLog, enrich_store: EnrichStore,
                 approval_store: ApprovalStore) -> SinkRunner:
    """wiring.gate_runner of `sink`, with [enrich]'s area list read; SinkError instead of its
    error message."""
    areas, area_error = wiring.area_list(cfg.enrich)
    runner, error = wiring.gate_runner(cfg, sink, log=log, enrich_store=enrich_store,
                                       approval_store=approval_store, areas=areas,
                                       area_error=area_error)
    if error is not None:
        raise SinkError(error)
    return runner


def _built_runner(cfg: Config, sink: SinkConfig, log: EventLog, enrich_store: EnrichStore,
                  approval_store: ApprovalStore) -> SinkRunner:
    """wiring.runner_for of `sink` (built as sync builds it, no sink flags, no cursor), with
    [enrich]'s area list read; SinkError instead of its error message."""
    areas, area_error = wiring.area_list(cfg.enrich)
    _, runner, error = wiring.runner_for(cfg, sink, None, log=log, cursor=None,
                                         enrich_store=enrich_store,
                                         approval_store=approval_store, areas=areas,
                                         area_error=area_error)
    if error is not None:
        raise SinkError(error)
    return runner


def _status(runner: SinkRunner, document_id: str) -> str | None:
    """The chat's status for a manual sink's list, or None when it is not listed (its gate is
    neither "unapproved" nor "deliver"). A chat to deliver is approved; the approval is read
    only for one not approved."""
    kind = runner.gate(document_id).kind
    if kind == "deliver":
        return "approved"
    if kind == "unapproved":
        return runner.approvals.status(document_id)
    return None


def _texts(runner: SinkRunner, document_id: str) -> list[str]:
    """preview's texts of the chat, with the runner of the built sink."""
    verdict = runner.gate(document_id)
    if (EnrichmentCurrent.name in verdict.waiting
            and getattr(runner.sink, "home", None) is not None):
        # The item would fail on the home wiki's file, which waits for the enrichment as well:
        # name the enrichment's state, as for the home wiki. The chat waits for it, so the
        # runner has an EnrichmentCurrent, holding the store the enrichment is read from.
        enrichment = next(p for p in runner.preconditions if isinstance(p, EnrichmentCurrent))
        why = ("no enrichment to write" if enrichment.store.get(document_id) is None
               else "the stored enrichment is not current")
        return [f"(waiting for the enrichment: {document_id}: {why})\n"]
    try:
        items = runner.documents(document_id, verdict.tags)
    except RuntimeError as exc:
        what = "the home wiki" if HomeWikiCurrent.name in verdict.waiting else "the enrichment"
        return [f"(waiting for {what}: {exc})\n"]
    return [_text(item, deferred=verdict.kind == "deferred") for item in items]


def _text(item, *, deferred: bool) -> str:
    """One item as preview gives it (`deferred`: its chat waits for a precondition)."""
    if isinstance(item, SinkDocument):
        shown = "(waiting for the enrichment)" if deferred else ", ".join(item.tags) or "(none)"
        text = (f"=== {item.document_id} ===\ncontext: {item.context}\n"
                f"timestamp: {item.timestamp}\ntags: {shown}\n\n{item.content}")
        return text if item.content.endswith("\n") else text + "\n"
    if isinstance(item, ChatFile):
        if deferred:
            # Made from the stored enrichment, which is stale: never its old summary.
            return (f"(waiting for the enrichment: {item.chat_id}: the stored enrichment is not "
                    f"current)\n")
        return item.text if item.text.endswith("\n") else item.text + "\n"
    return json.dumps(item, ensure_ascii=False, indent=2) + "\n"
