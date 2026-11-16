"""The approvals page: per sink with approval = "manual" of one spine.toml, how many chats wait
for a decision and which (the open ones, on request the decided ones as well), and what the sink
would get for one chat. Read through spine.approval_view, which gates the chats as sync does and
as `spine approvals` lists them, with the SSOT opened read-only: reading never writes it, nor
waits for a CLI run that writes it, and never creates it. Deciding stays with the CLI (`spine
approve`, `spine reject`), which the page runs as a job; decidable() names the chats it may send
there."""
from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path

from spine.approval_view import (ApprovalChat, ApprovalError, Editable, SinkError, editable,
                                 list_chats, manual_sink, open_counts, preview)
from spine.config import Config
from spine.log import no_such_table
from spine_app.queries.overview import load_checked, ssot_path

MAX_ROWS = 200      # the chats a card lists at most (the newest); the filter narrows the rest


class ConfigUnusable(Exception):
    """The core rejects spine.toml, or it cannot be read; the message says why."""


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


@dataclass(frozen=True)
class ChatView:
    """One chat of a manual sink: what the sink would get for it."""
    config_error: str | None = None
    db_missing: bool = False                # no SSOT file yet: no chat at all
    missing: str | None = None              # why there is no such chat for such a sink
    error: str | None = None                # the sink cannot be built, the SSOT cannot be read
    chat: ApprovalChat | None = None        # the chat as the sink's list has it; None: not listed
    texts: tuple[str, ...] = ()             # approval_view.preview's texts
    provider: str | None = None             # the sink's ("wiki", "hindsight", "radar"), with texts
    # The summary the page lets you correct (approval_view.editable), for a listed chat of a
    # sink of summaries only; None for any other.
    editable: Editable | None = None

    @property
    def head(self) -> str | None:
        """With `editable`: the one text without the summary's body it ends in (a chat file's
        front matter, a document's head lines), LF line ends, ending in one newline; the page
        shows it above the field. None without `editable`, and when the texts are not one that
        ends in the body (the home wiki's file changed between the two reads)."""
        if self.editable is None or len(self.texts) != 1:
            return None
        text = self.texts[0].replace("\r\n", "\n").rstrip()
        body = self.editable.body.rstrip()
        if not body or not text.endswith(body):
            return None
        return text[:-len(body)].rstrip() + "\n"


def read_approvals(config_path: Path, *, match: str | None = None, include_decided: bool = False,
                   with_chats: bool = True) -> ApprovalsView:
    """The manual sinks of the spine.toml at `config_path`, each with its open count
    (approval_view.open_counts, read once) and, `with_chats`, its list (list_chats with `match`
    and `include_decided`, cut to MAX_ROWS). A spine.toml the core rejects gives only
    config_error (load_checked). The SSOT is the overview's (ssot_path): without a file there
    it is db_missing and nothing is open; a file without an events table (a first run that
    failed before it read anything in) has no chats; any other file the core cannot read, or a
    stored JSON value that is broken, gives db_error, and nothing is counted. A sink that
    cannot be built has its error and no count."""
    cfg, error = load_checked(config_path)
    if cfg is None:
        return ApprovalsView(config_error=error)
    sinks = tuple(SinkApprovals(sink.name, sink.provider) for sink in cfg.sinks.values()
                  if sink.approval == "manual")
    if not sinks:
        return ApprovalsView()
    db_path = ssot_path(cfg, config_path)
    none_open = tuple(replace(sink, open=0) for sink in sinks)
    if not os.path.exists(db_path):         # never raises, unlike Path.exists
        return ApprovalsView(db_path=db_path, db_missing=True, sinks=none_open)
    try:
        counts = open_counts(cfg, db_path)
        sinks = tuple(_listed(cfg, db_path, sink, counts[sink.name], match, include_decided,
                              with_chats) for sink in sinks)
    except sqlite3.OperationalError as exc:
        if no_such_table(exc, "events"):
            return ApprovalsView(db_path=db_path, sinks=none_open)
        return ApprovalsView(db_path=db_path, db_error=str(exc), sinks=sinks)
    except sqlite3.Error as exc:
        return ApprovalsView(db_path=db_path, db_error=str(exc), sinks=sinks)
    except ValueError as exc:               # a stored JSON value (meta) that is broken
        return ApprovalsView(db_path=db_path, db_error=f"malformed data in the database: {exc}",
                             sinks=sinks)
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
        return replace(sink, error=str(exc))
    return replace(sink, open=count, chats=tuple(chats[:MAX_ROWS]), listed=len(chats))


def read_chat(config_path: Path, name: str, document_id: str) -> ChatView:
    """What the manual sink `name` of the spine.toml at `config_path` would get for the chat
    (approval_view.preview), and the chat as the sink's list has it, the decided ones included
    (None when the list has it not: it waits for a precondition, or the tags filter keeps it
    away), and for a listed chat the summary to correct (approval_view.editable). `missing` is
    the core's message for a sink that takes no approvals or a chat that is unknown or deleted
    (db_missing: there is no SSOT file yet); `error` the message of a sink that cannot be built
    or of an SSOT the core cannot read."""
    cfg, error = load_checked(config_path)
    if cfg is None:
        return ChatView(config_error=error)
    try:
        provider = manual_sink(cfg, name).provider
    except ApprovalError as exc:
        return ChatView(missing=str(exc))
    db_path = ssot_path(cfg, config_path)
    if not os.path.exists(db_path):
        return ChatView(db_missing=True)
    try:
        texts = preview(cfg, name, db_path, document_id, readonly=True)
        listed = list_chats(cfg, name, db_path, match=document_id, include_decided=True,
                            readonly=True)
        chat = next((chat for chat in listed if chat.document_id == document_id), None)
        summary = (editable(cfg, name, db_path, document_id, readonly=True)
                   if chat is not None else None)
    except SinkError as exc:
        return ChatView(error=str(exc))
    except ApprovalError as exc:
        return ChatView(missing=str(exc))
    except sqlite3.Error as exc:
        return ChatView(error=str(exc))
    except ValueError as exc:
        return ChatView(error=f"malformed data in the database: {exc}")
    return ChatView(provider=provider, chat=chat, texts=tuple(texts), editable=summary)


def decidable(config_path: Path, name: str) -> frozenset[str]:
    """The chats the page may send to `spine approve|reject --sink <name>`: those the manual
    sink `name` lists, the decided ones included (none without an SSOT file). Raises
    ConfigUnusable, ApprovalError (no manual sink of that name), SinkError (it cannot be built),
    sqlite3.Error or ValueError (the SSOT cannot be read)."""
    cfg, error = load_checked(config_path)
    if cfg is None:
        raise ConfigUnusable(error)
    manual_sink(cfg, name)
    db_path = ssot_path(cfg, config_path)
    if not os.path.exists(db_path):
        return frozenset()
    return frozenset(chat.document_id for chat in list_chats(cfg, name, db_path,
                                                             include_decided=True,
                                                             readonly=True))
