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
from urllib.parse import urlsplit, urlunsplit

from spine.config import ConfigError, KnowledgeEntry, SinkConfig, home_wiki, load_config
from spine.log import EventLog
from spine.runlog import RunLog, RunRecord


@dataclass(frozen=True)
class SourceInfo:
    format: str
    path: str            # as written in [[knowledge]]
    # A relative path against the config file's folder: the app runs the CLI there (spec §5.3).
    resolved: Path
    exists: bool


@dataclass(frozen=True)
class SinkInfo:
    name: str
    provider: str
    # hindsight/radar: "<base_url> · <bank>" (a missing part as "?"; base_url without user and
    # password); wiki: web_url (the core refuses one with credentials), else repo
    target: str
    approval: str
    content: str | None  # hindsight only; None means "chat"


@dataclass(frozen=True)
class RunInfo:
    command: str
    started_at: str
    finished_at: str | None
    rc: int | None
    error: str | None    # details["error"]
    n_warnings: int      # len(details.get("warnings", []))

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
    topics: int | None = None          # page data files of the home wiki; None without one
    last_run: RunInfo | None = None
    sources: tuple[SourceInfo, ...] = ()
    sinks: tuple[SinkInfo, ...] = ()


def read_overview(config_path: Path, *, today: date) -> Overview:
    """The overview of the spine.toml at `config_path`. A spine.toml the core rejects, or one
    that cannot be read or is no UTF-8 text, gives only a message (config_error). The database
    is `db` (anchored by the core), else the core's default knowledge/spine.db below the
    config's folder, where the app runs the CLI. With nothing at that path it is db_missing and
    stays unopened. An existing one is opened read-only, so reading never writes the SSOT nor
    waits for a run that writes it. A database the core cannot read, or one holding a stored
    JSON value that is broken, gives db_error; one from before the run log (no runs table) only
    lacks last_run. The sources, the sinks and the topics are filled either way. "This week" is
    `today` and the six days before it."""
    try:
        cfg = load_config(config_path)
    except ConfigError as exc:
        return Overview(config_error=str(exc))
    except OSError as exc:                  # no permission, an I/O error: load_config lets it by
        return Overview(config_error=f"cannot read {config_path}: {exc.strerror or exc}")
    except UnicodeDecodeError:
        return Overview(config_error=f"{config_path} is not UTF-8 text")
    config_dir = config_path.parent
    db_path = Path(cfg.db) if cfg.db is not None else config_dir / "knowledge" / "spine.db"
    sources = tuple(_source_info(entry, config_dir) for entry in cfg.knowledge)
    common = dict(db_path=db_path, topics=_count_topics(home_wiki(cfg)), sources=sources,
                  sinks=tuple(_sink_info(sink) for sink in cfg.sinks.values()))
    if not os.path.exists(db_path):         # never raises, unlike Path.exists
        return Overview(db_missing=True, **common)
    try:
        with closing(EventLog(db_path, readonly=True)) as log:
            chats = log.document_overview()
        last_run = _last_run(db_path)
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
                      exists=os.path.exists(resolved))


def _sink_info(sink: SinkConfig) -> SinkInfo:
    if sink.provider == "wiki":
        target = sink.web_url or sink.repo
    else:
        base_url = _without_userinfo(sink.base_url) if sink.base_url else "?"
        target = f"{base_url} · {sink.bank or '?'}"
    return SinkInfo(name=sink.name, provider=sink.provider, target=target,
                    approval=sink.approval, content=sink.content)


def _without_userinfo(url: str) -> str:
    """`url` without the user and password of its authority (http://user:pass@host:1 gives
    http://host:1), which must not reach a page; "?" for a URL urlsplit cannot take apart, and
    for one with an "@" but no authority ("user:pass@host:1" has no "//")."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "?"
    if not parts.netloc and "@" in url:
        return "?"
    if "@" not in parts.netloc:
        return url
    return urlunsplit(parts._replace(netloc=parts.netloc.rpartition("@")[2]))


def _count_topics(wiki: SinkConfig | None) -> int | None:
    """The page data files of `wiki` (_meta/pages/**/*.json: a topic id is a path, as the core's
    PageStore reads them); None without a wiki or without that folder."""
    if wiki is None:
        return None
    pages = Path(wiki.repo) / "_meta" / "pages"
    if not os.path.isdir(pages):
        return None
    return sum(1 for _ in pages.glob("**/*.json"))


def _last_run(db_path: Path) -> RunInfo | None:
    """The last run in the run log of `db_path`, opened read-only; None when there is none, also
    in a database from before the run log, whose runs table a read-only RunLog cannot create.
    Any other sqlite3.Error goes on."""
    try:
        with closing(RunLog(db_path, readonly=True)) as runs:
            last = runs.last(1)
    except sqlite3.OperationalError as exc:
        if str(exc).startswith("no such table: runs"):
            return None
        raise
    return _run_info(last[0]) if last else None


def _run_info(run: RunRecord) -> RunInfo:
    return RunInfo(command=run.command, started_at=run.started_at, finished_at=run.finished_at,
                   rc=run.rc, error=run.details.get("error"),
                   n_warnings=len(run.details.get("warnings", [])))
