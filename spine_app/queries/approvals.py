"""The approvals page: per sink with approval = "manual" of one spine.toml, how many chats wait
for a decision and which (the open ones, on request the decided ones as well); what a sink would
get for one chat is on the chat's page (queries.chats.read_chat_page). Read through
spine.approval_view, which gates the chats as sync does and as `spine approvals` lists them, with
the SSOT opened read-only: reading never writes it, nor waits for a CLI run that writes it, and
never creates it. Deciding stays with the CLI (`spine approve`, `spine reject`), which the page
runs as a job; decidable() names the chats it may send there."""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from spine.approval_view import ApprovalChat, SinkError, list_chats, manual_sink, open_counts
from spine.config import Config
from spine_app.queries.ssot import (DB_ERRORS, ConfigUnusable, checked_ssot, db_message,
                                    missing_table)

MAX_ROWS = 200      # the chats a card lists at most (the newest); the filter narrows the rest


@dataclass(frozen=True)
class SinkApprovals:
    """One sink with approval = "manual" as the page shows it."""
    name: str
    provider: str                           # "wiki", "hindsight", "radar"
    open: int | None = None                 # its open chats; None when they cannot be counted
    error: str | None = None                # why not: the core's message (the sink cannot be built)
    chats: tuple[ApprovalChat, ...] = ()    # the chats listed, newest first, at most MAX_ROWS
    listed: int = 0                         # the chats of the list before MAX_ROWS cut it


@dataclass(frozen=True)
class ApprovalsView:
    config_error: str | None = None
    db_path: Path | None = None
    db_missing: bool = False
    db_error: str | None = None
    sinks: tuple[SinkApprovals, ...] = ()   # the manual sinks, in spine.toml's order

    @property
    def total(self) -> int:
        """The open chats of the sinks that could be counted: the navigation's number."""
        return sum(sink.open for sink in self.sinks if sink.open is not None)

    def open_of(self, name: str) -> int | str | None:
        """The open chats of the manual sink `name`, or why they cannot be counted (the sink's
        message, or the database's); None when the view has no such sink (none of that name
        with approval = "manual", or a spine.toml the core rejects)."""
        sink = next((sink for sink in self.sinks if sink.name == name), None)
        if sink is None:
            return None
        return sink.open if sink.open is not None else sink.error or self.db_error


def read_approvals(config_path: Path, *, match: str | None = None, include_decided: bool = False,
                   with_chats: bool = True) -> ApprovalsView:
    """The manual sinks of the spine.toml at `config_path`, each with its open count
    (approval_view.open_counts, read once) and, `with_chats`, its list (list_chats with `match`
    and `include_decided`, cut to MAX_ROWS). A spine.toml the core rejects gives only
    config_error (checked_ssot). The SSOT is the overview's (the Config's `db`): without a file
    there it is db_missing and nothing is open; a file without an events table (a first run that
    failed before it read anything in) has no chats; any other file the core cannot read, or a
    stored JSON value that is broken, gives db_error, and nothing is counted. A sink that
    cannot be built has its error and no count."""
    try:
        ssot = checked_ssot(config_path)
    except ConfigUnusable as exc:
        return ApprovalsView(config_error=str(exc))
    cfg, db_path = ssot.config, ssot.path
    sinks = tuple(SinkApprovals(sink.name, sink.provider) for sink in cfg.sinks.values()
                  if sink.approval == "manual")
    if not sinks:
        return ApprovalsView()
    none_open = tuple(replace(sink, open=0) for sink in sinks)
    if not ssot.exists:
        return ApprovalsView(db_path=db_path, db_missing=True, sinks=none_open)
    try:
        counts = open_counts(cfg, db_path)
        sinks = tuple(_listed(cfg, db_path, sink, counts[sink.name], match, include_decided,
                              with_chats) for sink in sinks)
    except DB_ERRORS as exc:
        if missing_table(exc, "events"):
            return ApprovalsView(db_path=db_path, sinks=none_open)
        return ApprovalsView(db_path=db_path, db_error=db_message(exc), sinks=sinks)
    return ApprovalsView(db_path=db_path, sinks=sinks)


def _listed(cfg: Config, db_path: Path, sink: SinkApprovals, count: int | str,
            match: str | None, include_decided: bool, with_chats: bool) -> SinkApprovals:
    """`sink` with its count (open_counts': a str is the sink's error) and, `with_chats`, its
    list."""
    if isinstance(count, str):
        return replace(sink, error=count)
    if not with_chats:
        return replace(sink, open=count)
    try:
        chats = list_chats(cfg, sink.name, db_path, match=match, include_decided=include_decided,
                           readonly=True)
    except SinkError as exc:                # built a moment ago: the sink's files changed since
        return replace(sink, error=exc.args[0])     # the message, a coded one's CodedText
    return replace(sink, open=count, chats=tuple(chats[:MAX_ROWS]), listed=len(chats))


def decidable(config_path: Path, name: str) -> frozenset[str]:
    """The chats the page may send to `spine approve|reject --sink <name>`: those the manual
    sink `name` lists, the decided ones included (none without an SSOT file). Raises
    ConfigUnusable, ApprovalError (no manual sink of that name), SinkError (it cannot be built),
    or one of DB_ERRORS (the SSOT cannot be read)."""
    ssot = checked_ssot(config_path)
    manual_sink(ssot.config, name)
    if not ssot.exists:
        return frozenset()
    return frozenset(chat.document_id for chat in list_chats(ssot.config, name, ssot.path,
                                                             include_decided=True,
                                                             readonly=True))
