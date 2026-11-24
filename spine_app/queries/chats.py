"""The page "Chats": every chat of the SSOT of one spine.toml, whatever its sinks, with the title of
its enrichment and whether the home wiki has its summary (read_chats), and one chat with that
summary to correct with that summary's earlier versions, its main branch as text, its state for each
sink with approval = "manual" and what one of them would get (read_chat_page). The list comes from
the SSOT, not from the wiki, so a chat without a summary (waiting for its enrichment, or an instance
without [enrich]) is there too. The SSOT is opened read-only, as for the overview: reading never
writes it, nor waits for a CLI run that writes it, and never creates it. A chat on the delete list
whose events are still there (`spine delete` could not delete it from every sink) is listed, marked
with the sinks that still have it, from the run log. Correcting and deleting stay with the CLI
(`spine wiki edit`, `spine delete`), which the page runs; deletable and delete_targets say what it
may send to `spine delete`."""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path

from spine.approval_view import (ApprovalChat, ApprovalError, SinkError, chat_error, list_chats,
                                 preview)
from spine.branches import enumerate_branches
from spine.config import Config, home_wiki
from spine.enrich.store import EnrichStore
from spine.log import EventLog, document_title
from spine.messages import Message, coded, coded_text
from spine.runlog import RunLog
from spine.schema import Event
from spine.sink import DELETING_PROVIDERS
from spine.wiki.chatfile import (READ_ERRORS, chat_file_body, find_chat_file, home_chat_file,
                                 read_front_matter)
from spine.wiki.git import WikiRepoError
from spine.wiki.versions import ChatVersions, chat_versions
from spine.wiring import SinkSetupError, sink_for
from spine_app.app_table import DEFAULT_SUMMARY_VERSIONS
from spine_app.queries.ssot import (DB_ERRORS, ConfigUnusable, Ssot, checked_ssot, db_message,
                                    missing_table, read_only)

MAX_ROWS = 200      # the chats the list shows at most (the newest); the filter narrows the rest
DELETE_RUNS = 1000  # the newest `delete` runs searched for the sinks that still have a chat


@dataclass(frozen=True)
class ChatRow:
    """One chat of the SSOT as the list shows it. `title` is its own (DocumentInfo.title),
    `enrich_title` that of its stored enrichment, current or not, on one line (None without
    one), `last_ts` the time of its newest turn, `has_summary` whether the home wiki has its chat
    file of the chat as it is now. `pending` is None for a chat that is not deleted; for one on
    the delete list whose events are still there (an incomplete deletion), the sinks that still
    have it, from the newest `delete` run that names it (() without such a run)."""
    document_id: str
    source: str
    title: str
    enrich_title: str | None
    last_ts: str
    has_summary: bool
    pending: tuple[str, ...] | None


@dataclass(frozen=True)
class ChatsView:
    config_error: str | None = None
    db_missing: bool = False
    db_error: str | None = None
    db_path: Path | None = None             # the SSOT the page reads (for db_error)
    rows: tuple[ChatRow, ...] = ()          # newest activity first, at most MAX_ROWS
    listed: int = 0                         # the chats that match, before MAX_ROWS cut them


@dataclass(frozen=True)
class ChatTarget:
    """The chat as one sink with approval = "manual" has it (approval_view.list_chats, the
    decided ones included): `chat` with its status, None while the sink does not list it (it
    waits for a precondition, or the tags filter keeps it away); `error` why the sink cannot say
    (it cannot be built, the SSOT cannot be read)."""
    name: str
    provider: str                           # "wiki", "hindsight", "radar"
    chat: ApprovalChat | None = None
    error: str | None = None


@dataclass(frozen=True)
class ChatPreview:
    """What the manual sink `sink` would get for the chat (approval_view.preview's texts), or
    why that cannot be shown: `missing` the core's message for a sink that takes no approvals
    or a chat it does not know, `error` that of a sink that cannot be built or an SSOT that
    cannot be read."""
    sink: str
    texts: tuple[str, ...] = ()
    missing: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class Editable:
    """The summary of a chat, as its page lets you correct it: `body` is the body of the home
    wiki's chat file (chat_file_body), `fingerprint` its `content_fingerprint`, which `spine wiki
    edit --fingerprint` checks before it writes a corrected body."""
    body: str
    fingerprint: str


@dataclass(frozen=True)
class ChatPage:
    """One chat: its row, the summary to correct (None without a home wiki, without a current
    chat file there, and for a deleted chat), the earlier versions of that summary in the home
    wiki's git history (`versions`; with `editable` only, else None) or why they cannot be read
    (`versions_error`, the field stays), the turns of its main branch in order, as
    (role, content); role "" for a turn without one; its state for each manual sink of
    spine.toml (`targets`, in its order; none for a deleted chat) and what the sink the page
    asks for would get (`preview`, None when it asks for none). `missing` is why there is no
    such chat; `error` why the SSOT cannot be read."""
    config_error: str | None = None
    missing: str | None = None
    row: ChatRow | None = None
    editable: Editable | None = None
    versions: ChatVersions | None = None
    versions_error: str | None = None
    transcript: tuple[tuple[str, str], ...] = ()
    error: str | None = None
    db_path: Path | None = None             # the SSOT the page reads (for error)
    targets: tuple[ChatTarget, ...] = ()
    preview: ChatPreview | None = None


def read_chats(config_path: Path, *, match: str | None = None) -> ChatsView:
    """The chats of the SSOT of the spine.toml at `config_path` (EventLog.document_overview,
    newest activity first), cut to MAX_ROWS. `match` keeps the chats whose title, enrichment
    title, document_id or summary (the body of the home wiki's chat file, chat_file_body, also
    one of an older state of the chat: _summary_matches) contains it, in any case and Unicode
    form (_folded). A spine.toml the core rejects gives
    only config_error; without an SSOT file it is db_missing; a file without an events table has
    no chats; any other file the core cannot read, or a stored JSON value that is broken, gives
    db_error."""
    try:
        ssot = checked_ssot(config_path)
    except ConfigUnusable as exc:
        return ChatsView(config_error=str(exc))
    if not ssot.exists:
        return ChatsView(db_missing=True)
    home_repo = _home_repo(ssot)
    needle = None if match is None else _folded(match)
    try:
        with read_only(EventLog, ssot.path) as log, \
                read_only(EnrichStore, ssot.path) as enrich_store:
            pending = _Pending(ssot.path)
            rows: list[ChatRow] = []
            listed = 0
            for info in log.document_overview():
                enrich_title = _enrich_title(enrich_store, info.document_id)
                if needle is not None and not any(
                        needle in _folded(s) for s in (info.title, info.document_id,
                                                       enrich_title or "")) \
                        and not _summary_matches(home_repo, log, info.document_id, needle):
                    continue
                listed += 1
                if len(rows) == MAX_ROWS:
                    continue
                rows.append(ChatRow(
                    info.document_id, info.source, info.title, enrich_title, info.last_ts,
                    _home_text(home_repo, log, info.document_id) is not None,
                    pending.of(info.document_id) if log.is_deleted(info.document_id) else None))
    except DB_ERRORS as exc:
        if missing_table(exc, "events"):
            return ChatsView()
        return ChatsView(db_error=db_message(exc), db_path=ssot.path)
    return ChatsView(rows=tuple(rows), listed=listed)


def read_chat_page(config_path: Path, document_id: str, sink: str | None = None, *,
                   versions_limit: int = DEFAULT_SUMMARY_VERSIONS) -> ChatPage:
    """The chat `document_id` of the SSOT of the spine.toml at `config_path`: its row (as
    read_chats has it), its main branch (the branch that carries the chat's own id,
    enumerate_branches) and, for a chat not deleted, the summary of the home wiki's chat file
    of the chat as it is now, to correct (`spine wiki edit --fingerprint`), at most
    `versions_limit` of its earlier versions (_versions), and its state for each manual sink
    (_targets). With `sink`, what that sink would get for it (_preview).
    `missing` names an unknown chat (also without an SSOT file) or one deleted whose events are
    gone."""
    try:
        ssot = checked_ssot(config_path)
    except ConfigUnusable as exc:
        return ChatPage(config_error=str(exc))
    # The core's texts for them, coded (the page shows them in its language).
    unknown = coded_text(Message("chat.unknown", {"document_id": document_id}))
    if not ssot.exists:
        return ChatPage(missing=unknown)
    home_repo = _home_repo(ssot)
    try:
        with read_only(EventLog, ssot.path) as log, \
                read_only(EnrichStore, ssot.path) as enrich_store:
            events = log.events_for_document(document_id)
            deleted = log.is_deleted(document_id)
            if not events:
                return ChatPage(missing=coded_text(Message("chat.deleted", {
                    "document_id": document_id})) if deleted else unknown)
            text = (None if home_repo is None
                    else home_chat_file(home_repo, document_id, events)[0])
            first = events[0]               # the oldest by offset, as document_overview's
            row = ChatRow(document_id, first.source, document_title(first.meta, first.content),
                          _enrich_title(enrich_store, document_id),
                          max(event.ts for event in events), text is not None,
                          _Pending(ssot.path).of(document_id) if deleted else None)
    except DB_ERRORS as exc:
        if missing_table(exc, "events"):
            return ChatPage(missing=unknown)
        return ChatPage(error=db_message(exc), db_path=ssot.path)
    branches = enumerate_branches(events)
    main = next((b for b in branches if b.fork_doc_id == document_id), branches[0])
    editable = (None if deleted or text is None
                else Editable(chat_file_body(text), read_front_matter(text)["content_fingerprint"]))
    versions, versions_error = (
        (None, None) if editable is None
        else _versions(home_repo, document_id, events, editable.body, versions_limit))
    return ChatPage(row=row, editable=editable, versions=versions, versions_error=versions_error,
                    transcript=tuple((turn.role or "", turn.content) for turn in main.turns),
                    targets=() if deleted else _targets(ssot.config, ssot.path, document_id),
                    preview=None if sink is None else _preview(ssot.config, ssot.path, sink,
                                                               document_id))


def _targets(cfg: Config, db_path: Path, document_id: str) -> tuple[ChatTarget, ...]:
    """The chat as each sink with approval = "manual" of `cfg` lists it, in spine.toml's order
    (approval_view.list_chats with the decided ones, the SSOT read-only)."""
    targets = []
    for sink_cfg in cfg.sinks.values():
        if sink_cfg.approval != "manual":
            continue
        target = ChatTarget(sink_cfg.name, sink_cfg.provider)
        try:
            listed = list_chats(cfg, sink_cfg.name, db_path, match=document_id,
                                include_decided=True, readonly=True)
        except SinkError as exc:
            target = replace(target, error=exc.args[0])     # a coded one's CodedText
        except DB_ERRORS as exc:
            target = replace(target, error=db_message(exc))
        else:
            target = replace(target, chat=next(
                (chat for chat in listed if chat.document_id == document_id), None))
        targets.append(target)
    return tuple(targets)


def _preview(cfg: Config, db_path: Path, sink: str, document_id: str) -> ChatPreview:
    """What the manual sink `sink` would get for the chat (approval_view.preview, the SSOT
    read-only), or why that cannot be shown."""
    try:
        texts = preview(cfg, sink, db_path, document_id, readonly=True)
    except SinkError as exc:
        return ChatPreview(sink, error=exc.args[0])         # a coded one's CodedText
    except ApprovalError as exc:
        return ChatPreview(sink, missing=exc.args[0])       # chat_error's CodedText, or text
    except DB_ERRORS as exc:
        return ChatPreview(sink, error=db_message(exc))
    return ChatPreview(sink, texts=tuple(texts))


def editable_chat(config_path: Path, document_id: str) -> bool:
    """Whether the page may send `document_id` to `spine wiki edit`: a chat of the SSOT that is
    not deleted (the core checks the rest: the home wiki, the fingerprint, the text). Raises
    ConfigUnusable, or one of DB_ERRORS (the SSOT cannot be read)."""
    ssot = checked_ssot(config_path)
    if not ssot.exists:
        return False
    try:
        with read_only(EventLog, ssot.path) as log:
            return chat_error(log, document_id) is None
    except DB_ERRORS as exc:
        if missing_table(exc, "events"):
            return False
        raise


@dataclass(frozen=True)
class DeleteTarget:
    """One sink ([sinks.<name>]) of spine.toml as `spine delete` meets it: `can_delete` whether it deletes a
    chat (a radar sink cannot), `error` why it cannot be built (no token, no working copy, …;
    None when it can), as the core's preview has it after "cannot be reached: "."""
    name: str
    can_delete: bool
    error: str | None


def delete_targets(config_path: Path) -> tuple[DeleteTarget, ...]:
    """Each sink of the spine.toml at `config_path`, in its order, built as `spine delete`
    builds it (wiring.sink_for, the build to delete with: no enrichment read, nothing on the
    network). One that cannot
    be built has its error and can_delete by its provider (DELETING_PROVIDERS). () without
    a sink. Raises ConfigUnusable."""
    cfg = checked_ssot(config_path).config
    targets = []
    for sink_cfg in cfg.sinks.values():
        try:
            _, sink = sink_for(cfg, sink_cfg)
        except SinkSetupError as exc:
            targets.append(DeleteTarget(sink_cfg.name, sink_cfg.provider in DELETING_PROVIDERS,
                                        coded(exc.text.removeprefix(f"sink {sink_cfg.name!r}: "),
                                              exc.text)))
        else:
            targets.append(DeleteTarget(sink_cfg.name, hasattr(sink, "delete"), None))
    return tuple(targets)


def deletable(config_path: Path) -> frozenset[str]:
    """The chats the page may send to `spine delete`: every chat with events in the SSOT, also
    one on the delete list whose deletion is incomplete (a new run deletes the rest). Raises
    ConfigUnusable, or one of DB_ERRORS (the SSOT cannot be read)."""
    ssot = checked_ssot(config_path)
    if not ssot.exists:
        return frozenset()
    try:
        with read_only(EventLog, ssot.path) as log:
            return frozenset(log.document_ids())
    except DB_ERRORS as exc:
        if missing_table(exc, "events"):
            return frozenset()
        raise


class _Pending:
    """The sinks that still have a chat of an incomplete deletion: per chat, the `pending` of
    the newest `delete` run whose details name it under "chats" (a preview names its chats under
    "document_ids" and deletes nothing: it is skipped). The run log is read once, at the first
    question, and only then: most lists have no deleted chat. The details are what a run
    recorded: a value of an unexpected type (a row written by hand) counts as absent, a chat
    entry without a str document_id names no chat, and of `pending` only the str entries of a
    list count."""

    def __init__(self, db_path: Path):
        self._db_path = db_path
        self._found: dict[str, tuple[str, ...]] | None = None

    def of(self, document_id: str) -> tuple[str, ...]:
        if self._found is None:
            self._found = {}
            for run in self._runs():                        # newest first
                for chat in _deleted_chats(run.details):
                    pending = chat.get("pending")
                    self._found.setdefault(chat["document_id"], tuple(
                        sink for sink in (pending if isinstance(pending, list) else ())
                        if isinstance(sink, str)))
        return self._found.get(document_id, ())

    def _runs(self):
        try:
            with read_only(RunLog, self._db_path) as runs:
                return runs.last(DELETE_RUNS, command="delete")
        except DB_ERRORS as exc:
            if missing_table(exc, "runs"):
                return []
            raise


def _deleted_chats(details: object) -> list[dict]:
    """The chat entries of a `delete` run's details (details["delete"]["chats"]) that name a chat
    by a str document_id; [] for details of another shape."""
    delete = details.get("delete") if isinstance(details, dict) else None
    chats = delete.get("chats") if isinstance(delete, dict) else None
    return [chat for chat in (chats if isinstance(chats, list) else ())
            if isinstance(chat, dict) and isinstance(chat.get("document_id"), str)]


def _home_repo(ssot: Ssot) -> Path | None:
    """The working copy of the home wiki of `ssot`'s spine.toml (home_wiki); None without one."""
    home = home_wiki(ssot.config)
    return None if home is None else Path(home.repo)


def _versions(home_repo: Path, document_id: str, events: list[Event], current_body: str,
              limit: int) -> tuple[ChatVersions | None, str | None]:
    """The earlier versions of the home wiki's chat file of the chat (chat_versions of the path
    find_chat_file finds; `current_body` its body as it is now), else (None, why not): git
    fails (WikiRepoError: no git, no commit yet), or the file cannot be read again (READ_ERRORS:
    it changed since it was read, the coded chat_file.unreadable). (None, None) when the file
    is gone since."""
    try:
        found = find_chat_file(home_repo, document_id, min(event.ts for event in events))
        if found is None:
            return None, None
        return chat_versions(home_repo, found[0], current_body, limit), None
    except WikiRepoError as exc:
        return None, str(exc)
    except READ_ERRORS as exc:
        return None, coded_text(Message("chat_file.unreadable", {"why": exc}))


def _home_text(home_repo: Path | None, log: EventLog, document_id: str) -> str | None:
    """The text of the home wiki's chat file of the chat as it is now (home_chat_file); None
    without a home wiki, and while it has no readable file of the chat as it is now."""
    if home_repo is None:
        return None
    events = log.events_for_document(document_id)
    return home_chat_file(home_repo, document_id, events)[0] if events else None


def _summary_matches(home_repo: Path | None, log: EventLog, document_id: str,
                     needle: str) -> bool:
    """Whether the body of the home wiki's chat file of the chat contains `needle` (already
    _folded). Unlike _home_text this takes the file of an older state of the chat as well (the
    chat grew since its summary was written): its text is in the wiki all the same, and the
    filter is how a sensitive chat is found. A file that cannot be read (find_chat_file's
    READ_ERRORS) is no match, so one bad file never breaks the list."""
    if home_repo is None:
        return False
    events = log.events_for_document(document_id)
    if not events:
        return False
    try:
        found = find_chat_file(home_repo, document_id, min(event.ts for event in events))
        return found is not None and needle in _folded(chat_file_body(found[1]))
    except READ_ERRORS:
        return False


def _enrich_title(enrich_store: EnrichStore, document_id: str) -> str | None:
    """The title of the chat's stored enrichment, current or not, on one line (as approval_view
    has it for the approvals page); None without an enrichment."""
    enrichment = enrich_store.get(document_id)
    return None if enrichment is None else " ".join(enrichment.title.split())


def _folded(text: str) -> str:
    """`text` for a comparison that ignores case and Unicode form: NFC (an "Ä" written as "A"
    and a combining diaeresis, as some file systems and editors store it, is the one "Ä"), then
    casefold ("ÄRZTIN" is "ärztin", "STRASSE" is "straße"'s fold)."""
    return unicodedata.normalize("NFC", text).casefold()
