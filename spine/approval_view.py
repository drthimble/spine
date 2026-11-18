# spine/approval_view.py
"""What `spine approvals` shows, for the CLI and the app: the chats a sink with approval =
"manual" waits to have decided (list_chats, with the decided ones on request), the number of
open ones of every manual sink (open_counts), what the sink would get for one chat (preview) and
the summary of the chat it would get, to correct before deciding (editable, which only reads the
home wiki's file). The others build the sink and gate the chats as sync does (wiring.gate_for:
its key or token, templates and repos are read, nothing goes on the network), so the app shows
what `spine approvals` prints and refuses a sink where it does. With `readonly` the SSOT file is
only read (spine.log.connect): no table, cursor, retry list entry or decision is written, no
write lock taken, so the app reads while a CLI run writes. Deciding stays with `spine approve`
and `spine reject`."""
from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from spine import wiring
from spine.approvals import ApprovalStore
from spine.config import Config, SinkConfig, home_wiki, is_summary_sink
from spine.enrich import EnrichStore
from spine.enrich.areas import area_list
from spine.log import DocumentInfo, EventLog
from spine.sink import Gate, SinkDocument
from spine.sink.runner import render_items
from spine.sink.preconditions import EnrichmentCurrent, HomeWikiCurrent
from spine.wiki.chatfile import ChatFile, chat_file_body, home_chat_file, read_front_matter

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
    "rejected". `title` is the chat's own title (DocumentInfo.title), the one it has where it was
    made; `summary_title` the title of its stored enrichment (current or not), on one line as
    `title`, else None."""
    document_id: str
    source: str
    last_ts: str
    n_events: int
    status: str
    title: str
    summary_title: str | None

    @property
    def is_open(self) -> bool:
        """It waits for a decision (OPEN_STATUSES)."""
        return self.status in OPEN_STATUSES


@dataclass(frozen=True)
class Editable:
    """The summary of a chat a manual sink would get, as it can be corrected: `body` is the body
    of the home wiki's chat file (chat_file_body), `fingerprint` its `content_fingerprint`, which
    `spine wiki edit --fingerprint` checks before it writes a corrected body."""
    body: str
    fingerprint: str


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
               readonly: bool = False) -> list[ApprovalChat]:
    """The chats the manual sink `name` waits to have decided (status "new" or "changed"),
    newest activity first (EventLog.document_overview, which also applies `source`);
    `include_decided` adds the decided ones ("approved", "rejected"). Each has its own title and
    the title of its stored enrichment, current or not (_summary_title); `match` keeps the chats
    whose own title, enrichment title or document_id contains it, in any case.
    Only a chat sync would deliver once approved is listed: one deleted, waiting for a
    precondition or routed elsewhere by the tags filter is not. The SSOT is the file `db`,
    opened read-only with `readonly`; a file the stores cannot open is an sqlite3 error, as
    theirs. Raises ApprovalError (manual_sink), SinkError (the sink cannot be built or
    gated)."""
    sink = manual_sink(cfg, name)
    with _stores(db, readonly) as (log, enrich_store, approval_store):
        _, gate = _built(cfg, sink, log, enrich_store, approval_store)
        titled = [(info, _summary_title(info.document_id, enrich_store))
                  for info in log.document_overview(source=source)]
        if match is not None:
            needle = match.casefold()
            titled = [(info, summary) for info, summary in titled
                      if info.matches(match) or needle in (summary or "").casefold()]
        summaries = {info.document_id: summary for info, summary in titled}
        return [ApprovalChat(info.document_id, info.source, info.last_ts, info.n_events, status,
                             info.title, summaries[info.document_id])
                for info, status in _listed(gate, (info for info, _ in titled))
                if include_decided or status in OPEN_STATUSES]


def open_counts(cfg: Config, db: str | Path) -> dict[str, int | str]:
    """Per manual sink of `cfg`, by name in spine.toml's order: the number of its open chats
    (int: those list_chats gives by default), or why they cannot be counted (str: the message of
    the SinkError list_chats raises, as `spine approvals` prints it). The SSOT file `db` is
    always opened read-only, and not at all without a manual sink ({})."""
    manual = [sink for sink in cfg.sinks.values() if sink.approval == "manual"]
    if not manual:
        return {}
    counts: dict[str, int | str] = {}
    with _stores(db, True) as (log, enrich_store, approval_store):
        for sink in manual:
            try:
                _, gate = _built(cfg, sink, log, enrich_store, approval_store)
            except SinkError as exc:
                counts[sink.name] = str(exc)
                continue
            counts[sink.name] = sum(status in OPEN_STATUSES
                                    for _, status in _listed(gate, log.document_overview()))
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
    wiki; the enrichment's state is read from the gate's EnrichmentCurrent, so it needs
    nothing of the sink. While such a sink's chat waits for the home wiki: `(waiting for the
    home wiki: <reason>)`, the reason render_chat gives (no file there yet, one that cannot be
    read, or one of an older state of the chat). The sink is built (wiring.gate_for) before
    the chat is looked at. Raises ApprovalError (manual_sink, chat_error), SinkError (the sink
    cannot be built or gated), as list_chats."""
    sink = manual_sink(cfg, name)
    with _stores(db, readonly) as (log, enrich_store, approval_store):
        built, gate = _built(cfg, sink, log, enrich_store, approval_store)
        error = chat_error(log, document_id)
        if error is not None:
            raise ApprovalError(error)
        return _texts(built, gate, log, document_id)


def editable(cfg: Config, name: str, db: str | Path, document_id: str, *,
             readonly: bool = False) -> Editable | None:
    """The summary of the chat the manual sink `name` would get, to correct before deciding: the
    home wiki's chat file of the chat as it is now (home_chat_file), which another wiki copies
    and a summary sink sends. None for a sink that gets no summary (neither a wiki nor a summary
    sink), without a home wiki, for a chat that is unknown or deleted (chat_error), and while
    the home wiki has no readable file of the chat as it is now. Only the SSOT file `db` (read
    only with `readonly`) and the home wiki's file are read; the sink is not built. Raises
    ApprovalError (manual_sink)."""
    sink = manual_sink(cfg, name)
    home = home_wiki(cfg)
    if home is None or not (sink.provider == "wiki" or is_summary_sink(sink)):
        return None
    with closing(EventLog(db, readonly=readonly)) as log:
        if chat_error(log, document_id) is not None:
            return None
        events = log.events_for_document(document_id)
    text, _ = home_chat_file(Path(home.repo), document_id, events)
    if text is None:
        return None
    return Editable(chat_file_body(text), read_front_matter(text)["content_fingerprint"])


@contextmanager
def _stores(db: str | Path,
            readonly: bool) -> Iterator[tuple[EventLog, EnrichStore, ApprovalStore]]:
    """The stores a listing or preview reads, on the SSOT file `db`; closed on every path."""
    with ExitStack() as stack:
        yield (stack.enter_context(closing(EventLog(db, readonly=readonly))),
               stack.enter_context(closing(EnrichStore(db, readonly=readonly))),
               stack.enter_context(closing(ApprovalStore(db, readonly=readonly))))


def _built(cfg: Config, sink: SinkConfig, log: EventLog, enrich_store: EnrichStore,
           approval_store: ApprovalStore) -> tuple[object, Gate]:
    """The built sink and its Gate, as wiring.gate_for makes them for sync (no sink flags), with
    the effective area list read (its warnings not shown here); SinkError instead of its error
    message."""
    _, built, gate, error = wiring.gate_for(cfg, sink, None, log=log, enrich_store=enrich_store,
                                            approval_store=approval_store,
                                            area_error=area_list(cfg).error)
    if error is not None:
        raise SinkError(error)
    return built, gate


def _summary_title(document_id: str, enrich_store: EnrichStore) -> str | None:
    """The title of the chat's stored enrichment, current or not (a readable title even while a
    new one is due), on one line as DocumentInfo.title; None without an enrichment."""
    enrichment = enrich_store.get(document_id)
    return None if enrichment is None else " ".join(enrichment.title.split())


def _listed(gate: Gate, infos: Iterable[DocumentInfo]) -> Iterator[tuple[DocumentInfo, str]]:
    """The chats of `infos` a manual sink lists, with their status, in the order of `infos`
    (the caller's EventLog.document_overview, filtered by list_chats, as it is for
    open_counts): those whose verdict is "unapproved" or "deliver"; a chat to deliver is
    "approved", the approval is read only for one not approved. list_chats and open_counts
    both count from here."""
    for info in infos:
        kind = gate.verdict(info.document_id).kind
        if kind == "deliver":
            yield info, "approved"
        elif kind == "unapproved":
            yield info, gate.approvals.status(info.document_id)


def _texts(sink, gate: Gate, log: EventLog, document_id: str) -> list[str]:
    """preview's texts of the chat, for the built `sink` and its `gate`."""
    verdict = gate.verdict(document_id)
    if (EnrichmentCurrent.name in verdict.waiting
            and getattr(sink, "home", None) is not None):
        # The item would fail on the home wiki's file, which waits for the enrichment as well:
        # name the enrichment's state, as for the home wiki. The chat waits for it, so the
        # gate has an EnrichmentCurrent, holding the store the enrichment is read from.
        enrichment = next(p for p in gate.preconditions if isinstance(p, EnrichmentCurrent))
        why = ("no enrichment to write" if enrichment.store.get(document_id) is None
               else "the stored enrichment is not current")
        return [f"(waiting for the enrichment: {document_id}: {why})\n"]
    try:
        items = render_items(sink, document_id, log.events_for_document(document_id),
                             verdict.tags)
    except RuntimeError as exc:
        what = "the home wiki" if HomeWikiCurrent.name in verdict.waiting else "the enrichment"
        return [f"(waiting for {what}: {exc})\n"]
    return [_text(item, deferred=verdict.kind == "deferred") for item in items]


def _text(item, *, deferred: bool) -> str:
    """One item as preview gives it (`deferred`: its chat waits for a precondition)."""
    if isinstance(item, SinkDocument):
        shown = "(waiting for the enrichment)" if deferred else ", ".join(item.tags) or "(none)"
        # "(none)" as on the tags line: an empty context is left out of the entry
        # (HindsightSink.upsert), so the bank gets none; never Python's "None".
        context = item.context or "(none)"
        text = (f"=== {item.document_id} ===\ncontext: {context}\n"
                f"timestamp: {item.timestamp}\ntags: {shown}\n\n{item.content}")
        return text if item.content.endswith("\n") else text + "\n"
    if isinstance(item, ChatFile):
        if deferred:
            # Made from the stored enrichment, which is stale: never its old summary.
            return (f"(waiting for the enrichment: {item.chat_id}: the stored enrichment is not "
                    f"current)\n")
        return item.text if item.text.endswith("\n") else item.text + "\n"
    return json.dumps(item, ensure_ascii=False, indent=2) + "\n"
