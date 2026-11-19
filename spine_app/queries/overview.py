"""The overview: chat counts, the last run, the topics with a page, the sources and the sinks of
one spine.toml, read through the core's classes."""
from __future__ import annotations

import os
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from spine.config import KnowledgeEntry, SinkConfig
from spine.log import EventLog
from spine.messages import recorded_text
from spine.runlog import RunLog, RunRecord
from spine_app.queries.settings import in_instance_folder
from spine_app.queries.ssot import (DB_ERRORS, ConfigUnusable, checked_ssot, db_message,
                                    missing_table, read_only)


@dataclass(frozen=True)
class SourceInfo:
    format: str
    path: str            # as written in [[knowledge]]
    # A relative path against the config file's folder: the app runs the CLI there (spec §5.3).
    resolved: Path
    exists: bool
    in_instance: bool    # in_instance_folder: the page shows no folder for it


@dataclass(frozen=True)
class SinkInfo:
    name: str
    provider: str
    # hindsight/radar: "<base_url> · <bank>" (spine.toml names both); wiki: web_url, else repo.
    # The core refuses a base_url or web_url with credentials.
    target: str
    approval: str        # "auto": every chat; "manual": only the chats approved for it
    content: str | None  # hindsight only; None means "chat"
    # A wiki with a forge: how it publishes, "direct_write" (push to publish_branch) or "pr_only"
    # (a pull request into it), and that branch (the core's DEFAULT_BRANCH when it names none).
    # Both None for any other sink: a wiki without a forge publishes nowhere.
    mode: str | None = None
    publish_branch: str | None = None
    forge: str | None = None         # a wiki's forge (its key in FORGES), else None
    tags: tuple[str, ...] = ()       # the areas it takes; () takes every chat
    include_untagged: bool = False   # with tags: also the chats without an area
    with_author: bool = False        # its chats name the top-level author
    home: bool = False               # the home wiki (a wiki with home = true)


@dataclass(frozen=True)
class Failure:
    """A chat that failed in a run, and why."""
    title: str     # the chat's title (document_overview), else its document_id (no longer there)
    reason: str    # as the run recorded it, with its codes (recorded_text) when it kept them


@dataclass(frozen=True)
class SinkRunInfo:
    """What one sink did in a run: counts of chats, from details["sinks"][name], why it held
    chats back and which failed, and for a wiki what its finish recorded of the pages and of
    publishing (its "finish")."""
    name: str
    # sent: the processed chats that were not deferred, excluded, unapproved or failed, plus
    # those the correction pass sent again (n_synced). A failure of the correction pass also
    # counts in n_failed, so this can be a little low then (never below 0).
    delivered: int
    held: int             # n_deferred: held back until a precondition is ready, not an error
    failed: int           # n_failed
    error: str | None     # "error": the sink could not be set up
    # n_waiting: each precondition that held back chats, with how many, as the run recorded them;
    # () for a run from before it (or one broken by hand): `held` then names no reason.
    held_by: tuple[tuple[str, int], ...] = ()
    unapproved: int = 0   # n_unapproved: the run's chats not sent, their approval open
    failures: tuple[Failure, ...] = ()   # "failed": each chat once, with its last reason
    finish_error: str | None = None      # the finish or the correction pass failed
    pushed: str | None = None         # the branch it pushed to
    pull_request: str | None = None   # the address of the pull request it opened or updated
    fallback: bool = False            # the push to a protected branch became that pull request
    publish_error: str | None = None  # why publishing failed (the next run tries again)
    pages_failed: int = 0             # the pages that failed, each once
    page_failures: tuple[str, ...] = ()   # every failure, "<topic>: <reason>"
    # The forge, the provider and whether it is the home wiki, of the sink of this name in
    # spine.toml now (the forge: what it calls its pull request); None (False) without one, also
    # for a sink no longer there.
    forge: str | None = None
    provider: str | None = None
    home: bool = False

    @property
    def pull_request_link(self) -> str | None:
        """The pull request's address when it is one to link: http or https with a host. It
        comes from the forge's answer, so anything else (javascript:, a relative path, one
        urlsplit refuses such as a malformed bracketed host) is shown without a link."""
        if self.pull_request is None:
            return None
        try:
            parts = urlsplit(self.pull_request)
        except ValueError:
            return None
        return self.pull_request if parts.scheme in ("http", "https") and parts.netloc else None


@dataclass(frozen=True)
class RunInfo:
    command: str
    started_at: str
    finished_at: str | None
    rc: int | None
    error: str | None    # details["error"]
    warnings: tuple[str, ...] = ()        # details["warnings"], with their codes (recorded_text)
    # The run's enrichment (details["enrich"]): chats enriched in this run, and the stale ones it
    # left for a later run; None when the run did not enrich (or an older run did not record it).
    enriched: int | None = None
    left: int | None = None
    sinks: tuple[SinkRunInfo, ...] = ()   # details["sinks"], in the order the run took them
    # finished_at - started_at in whole seconds; None while it goes on, or for a time that cannot
    # be read (or compared: one without a zone)
    seconds: int | None = None
    enrich_failures: tuple[Failure, ...] = ()   # details["enrich"]["failed"], as `failures`
    outcome: str = "ok"                         # run_outcome

    @property
    def state(self) -> str:
        """The run's state: "unfinished" (still going on, or killed), else its outcome: "ok",
        "warnings" or "errors" (run_outcome)."""
        if self.finished_at is None:
            return "unfinished"
        return self.outcome


@dataclass(frozen=True)
class Overview:
    config_error: str | None = None
    db_path: Path | None = None
    db_missing: bool = False
    db_error: str | None = None
    chats_total: int = 0
    chats_this_week: int = 0
    # Page data files of the first wiki of spine.toml that maintains pages; None without one.
    topics: int | None = None
    topics_wiki: str | None = None      # the name of that wiki; None without one
    last_run: RunInfo | None = None
    sources: tuple[SourceInfo, ...] = ()
    sinks: tuple[SinkInfo, ...] = ()
    enrich: bool = False                # whether spine.toml has [enrich]
    # The first wiki of spine.toml with a forge whose working copy is not there yet (`spine wiki
    # init` clones it: "Create working copy"), by name; None when every one has its copy.
    wiki_without_copy: str | None = None
    # [enrich] is set (summaries are made), and no wiki has home = true, or the home wiki without
    # a forge lacks its working copy: the app sets it up at its start (spine_app.home_wiki).
    home_missing: bool = False
    # With home_missing: the name of the home wiki that lacks its working copy; None when no wiki
    # has home = true.
    home_name: str | None = None


def read_overview(config_path: Path, *, today: date) -> Overview:
    """The overview of the spine.toml at `config_path`. A spine.toml the core rejects or cannot
    read gives only a message (config_error, checked_ssot). The database is the Config's `db`
    (anchored by the core, its default below the config's folder). With nothing at that path it is
    db_missing and stays unopened. An existing one is opened read-only, so reading never writes
    the SSOT nor waits for a run that writes it. A database the core cannot read, or one holding
    a stored JSON value that is broken, gives db_error; one from before the run log (no runs
    table) only lacks last_run, and one without an events table (a first run that failed before
    it read anything in) counts as one without chats. The sources, the sinks and the topics are
    filled either way. "This week" is `today` and the six days before it."""
    try:
        ssot = checked_ssot(config_path)
    except ConfigUnusable as exc:
        return Overview(config_error=str(exc))
    cfg, db_path = ssot.config, ssot.path
    sources = tuple(map(_source_info, cfg.knowledge))
    wikis = [sink for sink in cfg.sinks.values() if sink.provider == "wiki"]
    home = next((wiki for wiki in wikis if wiki.home), None)     # home = true as written
    topics_wiki = next((w for w in wikis if w.maintain_pages), None)
    home_missing = cfg.enrich is not None and (
        home is None or (home.forge is None and _without_copy(home)))
    common = dict(db_path=db_path,
                  topics=_count_topics(topics_wiki),
                  topics_wiki=topics_wiki.name if topics_wiki is not None else None,
                  sources=sources, sinks=tuple(_sink_info(sink) for sink in cfg.sinks.values()),
                  enrich=cfg.enrich is not None,
                  wiki_without_copy=next((w.name for w in wikis
                                          if w.forge is not None and _without_copy(w)), None),
                  home_missing=home_missing,
                  home_name=home.name if home_missing and home is not None else None)
    if not ssot.exists:
        return Overview(db_missing=True, **common)
    try:
        chats = _chats(db_path)
        last_run = _last_run(db_path, cfg.sinks, {c.document_id: c.title for c in chats})
    except DB_ERRORS as exc:
        return Overview(db_error=db_message(exc), **common)
    week_start = (today - timedelta(days=6)).isoformat()
    return Overview(
        chats_total=len(chats),
        chats_this_week=sum(1 for chat in chats if chat.last_ts[:10] >= week_start),
        last_run=last_run,
        **common)


def _source_info(entry: KnowledgeEntry) -> SourceInfo:
    resolved = Path(entry.resolved)
    return SourceInfo(format=entry.format, path=entry.path, resolved=resolved,
                      exists=os.path.exists(resolved),
                      in_instance=in_instance_folder(entry.format, entry.path))


def _sink_info(sink: SinkConfig) -> SinkInfo:
    if sink.provider == "wiki":
        target = sink.web_url or sink.repo
    else:
        target = f"{sink.base_url} · {sink.bank}"
    mode = branch = None
    if sink.provider == "wiki" and sink.forge is not None:    # effective: load_config's
        mode, branch = sink.mode, sink.branch
    return SinkInfo(name=sink.name, provider=sink.provider, target=target,
                    approval=sink.approval, content=sink.content, mode=mode,
                    publish_branch=branch, forge=sink.forge, tags=sink.tags,
                    include_untagged=sink.include_untagged, with_author=sink.with_author,
                    home=_is_home(sink))


def _is_home(sink: SinkConfig) -> bool:
    return sink.provider == "wiki" and bool(sink.home)


def _without_copy(wiki: SinkConfig) -> bool:
    """Whether the working copy of `wiki` is missing, as the core's check_repo tells it (a
    dangling link is not missing)."""
    return not os.path.lexists(wiki.repo)


def _count_topics(wiki: SinkConfig | None) -> int | None:
    """The page data files of `wiki` (_meta/pages/**/*.json: a topic id is a path, as the core's
    PageStore reads them); None without a wiki or without that folder."""
    if wiki is None:
        return None
    pages = Path(wiki.repo) / "_meta" / "pages"
    if not os.path.isdir(pages):
        return None
    return sum(1 for _ in pages.glob("**/*.json"))


def chat_titles(config_path: Path, document_ids: Collection[str]) -> dict[str, str]:
    """The titles of the chats `document_ids` (document_overview) in the SSOT of the spine.toml at
    `config_path`, read only; a chat it does not hold is left out. {} when the core rejects the
    spine.toml, there is no database, or one it cannot read (DB_ERRORS)."""
    wanted = set(document_ids)
    try:
        ssot = checked_ssot(config_path)
        if not ssot.exists or not wanted:
            return {}
        return {chat.document_id: chat.title for chat in _chats(ssot.path)
                if chat.document_id in wanted}
    except (ConfigUnusable, *DB_ERRORS):
        return {}


def _chats(db_path: Path) -> list:
    """The chats of `db_path` (EventLog.document_overview), opened read-only; [] when it has no
    events table yet: a first run that failed before it read anything in leaves only the run log,
    and a read-only EventLog cannot create the table. Any other error goes on."""
    try:
        with read_only(EventLog, db_path) as log:
            return log.document_overview()
    except DB_ERRORS as exc:
        if missing_table(exc, "events"):
            return []
        raise


def _last_run(db_path: Path, sinks: dict[str, SinkConfig],
              titles: dict[str, str]) -> RunInfo | None:
    """The last run in the run log of `db_path` that _shown keeps, opened read-only, its sinks
    with what spine.toml says of the sink of that name now (`sinks`), its failed chats by their
    `titles` (document_id -> title); None when there is none, also in a database from before the
    run log, whose runs table a read-only RunLog cannot create. Any other error goes on."""
    try:
        with read_only(RunLog, db_path) as runs:
            n = 20
            while True:                 # a few more each round: previews are seldom many
                last = runs.last(n)
                shown = next((run for run in last if _shown(run)), None)
                if shown is not None or len(last) < n:
                    break
                n *= 4
    except DB_ERRORS as exc:
        if missing_table(exc, "runs"):
            return None
        raise
    return _run_info(shown, sinks, titles) if shown is not None else None


def _shown(run: RunRecord) -> bool:
    """Whether the overview shows `run` as the last run: not a `backup` and not the preview of a
    `spine delete` (rc 2 as it asks for --yes), which change nothing the overview is about, and
    not a successful approval decision (`approve`, `reject`): the page "Approvals" shows its
    outcome, and as the last run it would hide the outcome of the last update behind it. A
    decision that failed is shown (a reject whose removal failed leaves the chat in the bank)."""
    if run.command == "backup" or (run.command in ("approve", "reject") and run.rc == 0):
        return False
    details = run.details if isinstance(run.details, dict) else {}
    delete = details.get("delete")
    return not (run.command == "delete" and isinstance(delete, dict) and delete.get("preview"))


def _run_info(run: RunRecord, sinks: dict[str, SinkConfig], titles: dict[str, str]) -> RunInfo:
    """The run as the overview shows it. The details are what the run recorded: an older run
    lacks keys, and a value of an unexpected type (a hand-edited row) counts as absent. Each text
    it stored gets its codes back from the run's "messages" (recorded_text)."""
    details = run.details if isinstance(run.details, dict) else {}
    messages = details.get("messages")
    error = details.get("error")
    warnings = details.get("warnings")
    warnings = warnings if isinstance(warnings, list) else []
    enrich = _dict(details.get("enrich"))
    run_sinks = _dict(details.get("sinks"))
    return RunInfo(command=run.command, started_at=run.started_at, finished_at=run.finished_at,
                   rc=run.rc, error=error if isinstance(error, str) else None,
                   warnings=tuple(recorded_text(w, messages) for w in warnings
                                  if isinstance(w, str)),
                   enriched=_count(enrich, "n_enriched"), left=_count(enrich, "n_left"),
                   sinks=tuple(_sink_run_info(name, value, sinks.get(name), titles, messages)
                               for name, value in run_sinks.items() if isinstance(value, dict)),
                   seconds=_seconds(run.started_at, run.finished_at),
                   enrich_failures=_failures(enrich.get("failed"), titles, messages),
                   outcome=run_outcome(run.rc, run.details))


def run_outcome(rc: int | None, details: object) -> str:
    """How a run ended: "ok" with rc 0; else "errors" when its `details` (a run record's) name an
    error (_has_errors), "warnings" when they name only warnings (a "warnings" list, a sink's
    "stale_tags"), and "errors" when they name neither: a run that failed without saying why
    (a `spine check`'s rc 2) is not taken lightly."""
    if rc == 0:
        return "ok"
    if not isinstance(details, dict) or _has_errors(details):
        return "errors"
    sinks = _dict(details.get("sinks")).values()
    if _filled(details.get("warnings")) or any(_filled(_dict(sink).get("stale_tags"))
                                               for sink in sinks):
        return "warnings"
    return "errors"


def _has_errors(details: dict) -> bool:
    """Whether a run's `details` name an error: its "error"; a chat that failed to enrich; a file
    ingest rejected or could not archive; per sink a failed set-up or finish, a failed chat, a
    failed publish or page; a decision (approve, reject) whose removal failed."""
    enrich, ingest = _dict(details.get("enrich")), _dict(details.get("ingest"))
    if (details.get("error") or _positive(enrich, "n_failed") or _positive(ingest, "n_rejected")
            or _filled(ingest.get("unarchived"))):
        return True
    for sink in map(_dict, _dict(details.get("sinks")).values()):
        finish = _dict(sink.get("finish"))
        if (sink.get("error") or sink.get("finish_error") or _positive(sink, "n_failed")
                or finish.get("publish_error") or _positive(finish, "pages_failed")
                or _filled(finish.get("page_failures"))):
            return True
    return any(_filled(_dict(details.get(command)).get("failed"))
               for command in ("approve", "reject"))


def _dict(value: object) -> dict:
    """`value` when it is a dict, else {} (a key a run did not record, or one broken by hand)."""
    return value if isinstance(value, dict) else {}


def _filled(value: object) -> bool:
    """Whether `value` is a list with an entry."""
    return isinstance(value, list) and bool(value)


def _positive(values: dict, key: str) -> bool:
    return (_count(values, key) or 0) > 0


def _count(values: dict, key: str) -> int | None:
    value = values.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _seconds(started_at: object, finished_at: object) -> int | None:
    """finished_at - started_at in whole seconds; None without an end, or for a time that is no
    ISO time or cannot be compared with the other (one with a zone, one without)."""
    if not isinstance(started_at, str) or not isinstance(finished_at, str):
        return None
    try:
        delta = datetime.fromisoformat(finished_at) - datetime.fromisoformat(started_at)
    except (ValueError, TypeError):
        return None
    return int(delta.total_seconds())


def _failures(failed: object, titles: dict[str, str], messages: object) -> tuple[Failure, ...]:
    """The chats of a recorded "failed" list ([document_id, reason] pairs), each once with its
    last reason, in the order they first failed; by their title in `titles`, else their id. An
    entry that is no pair of str is left out."""
    if not isinstance(failed, list):
        return ()
    reasons: dict[str, str] = {}
    for entry in failed:
        if (isinstance(entry, list) and len(entry) == 2
                and all(isinstance(part, str) for part in entry)):
            reasons[entry[0]] = entry[1]
    return tuple(Failure(titles.get(doc) or doc, recorded_text(reason, messages))
                 for doc, reason in reasons.items())


def _held_by(n_waiting: object) -> tuple[tuple[str, int], ...]:
    """The preconditions of a recorded n_waiting that held back chats, with how many, in the
    recorded order; () unless it is a dict of str to int (no bool)."""
    if not isinstance(n_waiting, dict) or not all(
            isinstance(name, str) and isinstance(n, int) and not isinstance(n, bool)
            for name, n in n_waiting.items()):
        return ()
    return tuple((name, n) for name, n in n_waiting.items() if n > 0)


def _sink_run_info(name: str, values: dict, sink: SinkConfig | None, titles: dict[str, str],
                   messages: object) -> SinkRunInfo:
    """One entry of details["sinks"]: a SyncSummary as a dict, or {"error": ...} for a sink
    the run could not set up; `sink` is the sink of this name in spine.toml now (None when it is
    gone). Of its "finish" (a wiki's, spine.sink.wiki) the values of publishing and the failed
    pages; a finish that is no dict, as of an older run, has none."""
    def count(key: str) -> int:
        return _count(values, key) or 0

    held_back = count("n_deferred") + count("n_excluded") + count("n_unapproved")
    delivered = max(0, count("n_conversations") - held_back - count("n_failed"))
    finish = _dict(values.get("finish"))
    failures = finish.get("page_failures")
    failures = tuple(entry for entry in failures if isinstance(entry, str)) \
        if isinstance(failures, list) else ()
    pages_failed = _count(finish, "pages_failed")
    return SinkRunInfo(name=name, delivered=delivered + count("n_synced"),
                       held=count("n_deferred"), failed=count("n_failed"),
                       error=_text(values.get("error")),
                       held_by=_held_by(values.get("n_waiting")),
                       unapproved=count("n_unapproved"),
                       failures=_failures(values.get("failed"), titles, messages),
                       finish_error=_text(values.get("finish_error")),
                       pushed=_text(finish.get("pushed")),
                       pull_request=_text(finish.get("pull_request")),
                       fallback=finish.get("fallback") is True,
                       publish_error=_text(finish.get("publish_error")),
                       pages_failed=len(failures) if pages_failed is None else pages_failed,
                       page_failures=failures,
                       forge=sink.forge if sink is not None else None,
                       provider=sink.provider if sink is not None else None,
                       home=sink is not None and _is_home(sink))


def _text(value: object) -> str | None:
    """`value` when it is a str that is not empty, else None."""
    return value if isinstance(value, str) and value else None
