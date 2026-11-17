"""The overview: chat counts, the last run, the topics with a page, the sources and the sinks of
one spine.toml, read through the core's classes."""
from __future__ import annotations

import os
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from spine.config import Config, ConfigError, KnowledgeEntry, SinkConfig, load_config
from spine.log import EventLog
from spine.runlog import RunLog, RunRecord
from spine.wiki.forge import DEFAULT_BRANCH
from spine.wiring import maintains_pages
from spine_app.queries.settings import FORMAT_NAMES, in_instance_folder


@dataclass(frozen=True)
class SourceInfo:
    format: str
    path: str            # as written in [[knowledge]]
    # A relative path against the config file's folder: the app runs the CLI there (spec §5.3).
    resolved: Path
    exists: bool
    name: str            # the format's name on the page (FORMAT_NAMES), else as written
    in_instance: bool    # in_instance_folder: the page shows no folder for it


@dataclass(frozen=True)
class SinkInfo:
    name: str
    provider: str
    # hindsight/radar: "<base_url> · <bank>" (a missing part as "?"); wiki: web_url, else repo.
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


@dataclass(frozen=True)
class SinkRunInfo:
    """What one sink did in a run: counts of chats, from details["sinks"][name], and for a wiki
    what its finish recorded of the pages and of publishing (its "finish")."""
    name: str
    # sent: the processed chats that were not deferred, excluded, unapproved or failed, plus
    # those the correction pass sent again (n_synced). A failure of the correction pass also
    # counts in n_failed, so this can be a little low then (never below 0). The run's unapproved
    # chats are not shown: the sinks show the chats open for approval now (plan R2).
    delivered: int
    waiting: int          # n_deferred: held back until a precondition is ready, not an error
    failed: int           # n_failed
    error: str | None     # "error" (the sink could not be set up), else "finish_error"
    pushed: str | None = None         # the branch it pushed to
    pull_request: str | None = None   # the address of the pull request it opened or updated
    fallback: bool = False            # the push to a protected branch became that pull request
    publish_error: str | None = None  # why publishing failed (the next run tries again)
    pages_failed: int = 0             # the pages that failed, each once
    page_failures: tuple[str, ...] = ()   # every failure, "<topic>: <reason>"
    # The forge of the sink of this name in spine.toml now (what it calls its pull request);
    # None without one, also for a sink no longer there.
    forge: str | None = None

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
    n_warnings: int      # len(details.get("warnings", []))
    # The run's enrichment (details["enrich"]): chats enriched in this run, and the stale ones it
    # left for a later run; None when the run did not enrich (or an older run did not record it).
    enriched: int | None = None
    left: int | None = None
    sinks: tuple[SinkRunInfo, ...] = ()   # details["sinks"], in the order the run took them

    @property
    def state(self) -> str:
        """The run's state: "unfinished" (still going on, or killed), "ok" (rc 0) or "issues"
        (any other rc)."""
        if self.finished_at is None:
            return "unfinished"
        return "ok" if self.rc == 0 else "issues"


@dataclass(frozen=True)
class Overview:
    config_error: str | None = None
    db_path: Path | None = None
    db_missing: bool = False
    db_error: str | None = None
    chats_total: int = 0
    chats_this_week: int = 0
    chats_by_source: dict[str, int] = field(default_factory=dict)
    # Page data files of the first wiki of spine.toml that maintains pages; None without one.
    topics: int | None = None
    last_run: RunInfo | None = None
    sources: tuple[SourceInfo, ...] = ()
    sinks: tuple[SinkInfo, ...] = ()
    enrich: bool = False                # whether spine.toml has [enrich]
    # The first wiki of spine.toml with a forge whose working copy is not there yet (`spine wiki
    # init` clones it: "Arbeitskopie anlegen"), by name; None when every one has its copy.
    wiki_without_copy: str | None = None
    # [enrich] is set (summaries are made), and no wiki has home = true, or the home wiki without
    # a forge lacks its working copy: the app sets it up at its start (spine_app.home_wiki).
    home_missing: bool = False


def ssot_path(cfg: Config, config_path: Path) -> Path:
    """The SSOT file of the spine.toml at `config_path`, loaded as `cfg`: its `db` (anchored by
    the core), else the core's default knowledge/spine.db below the config's folder, where the app
    runs the CLI."""
    if cfg.db is not None:
        return Path(cfg.db)
    return config_path.parent / "knowledge" / "spine.db"


def load_checked(config_path: Path) -> tuple[Config | None, str | None]:
    """(the Config, None) of the spine.toml at `config_path`, or (None, why not): the core's
    message for a file it rejects, or that the file cannot be read or is no UTF-8 text."""
    try:
        return load_config(config_path), None
    except ConfigError as exc:
        return None, str(exc)
    except OSError as exc:                  # no permission, an I/O error: load_config lets it by
        return None, f"cannot read {config_path}: {exc.strerror or exc}"
    except UnicodeDecodeError:
        return None, f"{config_path} is not UTF-8 text"


def read_overview(config_path: Path, *, today: date) -> Overview:
    """The overview of the spine.toml at `config_path`. A spine.toml the core rejects, or one
    that cannot be read or is no UTF-8 text, gives only a message (config_error, load_checked).
    The database is `db` (anchored by the core), else the core's default knowledge/spine.db
    below the config's folder, where the app runs the CLI. With nothing at that path it is
    db_missing and stays unopened. An existing one is opened read-only, so reading never writes
    the SSOT nor waits for a run that writes it. A database the core cannot read, or one holding
    a stored JSON value that is broken, gives db_error; one from before the run log (no runs
    table) only lacks last_run, and one without an events table (a first run that failed before
    it read anything in) counts as one without chats. The sources, the sinks and the topics are
    filled either way. "This week" is `today` and the six days before it."""
    cfg, error = load_checked(config_path)
    if cfg is None:
        return Overview(config_error=error)
    config_dir = config_path.parent
    db_path = ssot_path(cfg, config_path)
    sources = tuple(_source_info(entry, config_dir) for entry in cfg.knowledge)
    wikis = [sink for sink in cfg.sinks.values() if sink.provider == "wiki"]
    home = next((wiki for wiki in wikis if wiki.home), None)     # home = true as written
    common = dict(db_path=db_path,
                  topics=_count_topics(next((w for w in wikis if maintains_pages(w)), None)),
                  sources=sources, sinks=tuple(_sink_info(sink) for sink in cfg.sinks.values()),
                  enrich=cfg.enrich is not None,
                  wiki_without_copy=next((w.name for w in wikis
                                          if w.forge is not None and _without_copy(w)), None),
                  home_missing=cfg.enrich is not None and (
                      home is None or (home.forge is None and _without_copy(home))))
    if not os.path.exists(db_path):         # never raises, unlike Path.exists
        return Overview(db_missing=True, **common)
    try:
        chats = _chats(db_path)
        last_run = _last_run(db_path, {name: sink.forge for name, sink in cfg.sinks.items()})
    except sqlite3.Error as exc:
        return Overview(db_error=str(exc), **common)
    except ValueError as exc:               # a stored JSON value (meta, details) that is broken
        return Overview(db_error=f"malformed data in the database: {exc}", **common)
    week_start = (today - timedelta(days=6)).isoformat()
    return Overview(
        chats_total=len(chats),
        chats_this_week=sum(1 for chat in chats if chat.last_ts[:10] >= week_start),
        chats_by_source=dict(sorted(Counter(chat.source for chat in chats).items())),
        last_run=last_run,
        **common)


def _source_info(entry: KnowledgeEntry, config_dir: Path) -> SourceInfo:
    resolved = config_dir / entry.path      # an absolute path stays as it is
    return SourceInfo(format=entry.format, path=entry.path, resolved=resolved,
                      exists=os.path.exists(resolved),
                      name=FORMAT_NAMES.get(entry.format, entry.format),
                      in_instance=in_instance_folder(entry.format, entry.path))


def _sink_info(sink: SinkConfig) -> SinkInfo:
    if sink.provider == "wiki":
        target = sink.web_url or sink.repo
    else:
        target = f"{sink.base_url or '?'} · {sink.bank or '?'}"
    mode = branch = None
    if sink.provider == "wiki" and sink.forge is not None:    # the Publisher's defaults
        mode, branch = sink.mode or "direct_write", sink.branch or DEFAULT_BRANCH
    return SinkInfo(name=sink.name, provider=sink.provider, target=target,
                    approval=sink.approval, content=sink.content, mode=mode,
                    publish_branch=branch, forge=sink.forge, tags=sink.tags,
                    include_untagged=sink.include_untagged, with_author=sink.with_author)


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


def _chats(db_path: Path) -> list:
    """The chats of `db_path` (EventLog.document_overview), opened read-only; [] when it has no
    events table yet: a first run that failed before it read anything in leaves only the run log,
    and a read-only EventLog cannot create the table. Any other sqlite3.Error goes on."""
    try:
        with closing(EventLog(db_path, readonly=True)) as log:
            return log.document_overview()
    except sqlite3.OperationalError as exc:
        if str(exc).startswith("no such table: events"):
            return []
        raise


def _last_run(db_path: Path, forges: dict[str, str | None]) -> RunInfo | None:
    """The last run in the run log of `db_path` that _shown keeps, opened read-only, its sinks
    with their forge in `forges` (by name); None when there is none, also in a database from
    before the run log, whose runs table a read-only RunLog cannot create. Any other
    sqlite3.Error goes on."""
    try:
        with closing(RunLog(db_path, readonly=True)) as runs:
            n = 20
            while True:                 # a few more each round: previews are seldom many
                last = runs.last(n)
                shown = next((run for run in last if _shown(run)), None)
                if shown is not None or len(last) < n:
                    break
                n *= 4
    except sqlite3.OperationalError as exc:
        if str(exc).startswith("no such table: runs"):
            return None
        raise
    return _run_info(shown, forges) if shown is not None else None


def _shown(run: RunRecord) -> bool:
    """Whether the overview shows `run` as the last run: not a `backup` and not the preview of a
    `spine delete` (rc 2 as it asks for --yes), which change nothing the overview is about."""
    if run.command == "backup":
        return False
    details = run.details if isinstance(run.details, dict) else {}
    delete = details.get("delete")
    return not (run.command == "delete" and isinstance(delete, dict) and delete.get("preview"))


def _run_info(run: RunRecord, forges: dict[str, str | None]) -> RunInfo:
    """The run as the overview shows it. The details are what the run recorded: an older run
    lacks keys, and a value of an unexpected type (a hand-edited row) counts as absent."""
    details = run.details if isinstance(run.details, dict) else {}
    error = details.get("error")
    warnings = details.get("warnings")
    enrich = details.get("enrich")
    enrich = enrich if isinstance(enrich, dict) else {}
    sinks = details.get("sinks")
    sinks = sinks if isinstance(sinks, dict) else {}
    return RunInfo(command=run.command, started_at=run.started_at, finished_at=run.finished_at,
                   rc=run.rc, error=error if isinstance(error, str) else None,
                   n_warnings=len(warnings) if isinstance(warnings, list) else 0,
                   enriched=_count(enrich, "n_enriched"), left=_count(enrich, "n_left"),
                   sinks=tuple(_sink_run_info(name, value, forges.get(name))
                               for name, value in sinks.items() if isinstance(value, dict)))


def _count(values: dict, key: str) -> int | None:
    value = values.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _sink_run_info(name: str, values: dict, forge: str | None) -> SinkRunInfo:
    """One entry of details["sinks"]: a SyncSummary as a dict, or {"error": ...} for a sink
    the run could not set up. Of its "finish" (a wiki's, spine.sink.wiki) the values of
    publishing and the failed pages; a finish that is no dict, as of an older run, has none."""
    def count(key: str) -> int:
        return _count(values, key) or 0

    error = values.get("error")
    if not isinstance(error, str):
        error = values.get("finish_error")
    held_back = count("n_deferred") + count("n_excluded") + count("n_unapproved")
    delivered = max(0, count("n_conversations") - held_back - count("n_failed"))
    finish = values.get("finish")
    finish = finish if isinstance(finish, dict) else {}
    failures = finish.get("page_failures")
    failures = tuple(entry for entry in failures if isinstance(entry, str)) \
        if isinstance(failures, list) else ()
    pages_failed = _count(finish, "pages_failed")
    return SinkRunInfo(name=name, delivered=delivered + count("n_synced"),
                       waiting=count("n_deferred"), failed=count("n_failed"),
                       error=_text(error), pushed=_text(finish.get("pushed")),
                       pull_request=_text(finish.get("pull_request")),
                       fallback=finish.get("fallback") is True,
                       publish_error=_text(finish.get("publish_error")),
                       pages_failed=len(failures) if pages_failed is None else pages_failed,
                       page_failures=failures, forge=forge)


def _text(value: object) -> str | None:
    """`value` when it is a str that is not empty, else None."""
    return value if isinstance(value, str) and value else None
