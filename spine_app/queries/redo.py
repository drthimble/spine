"""What the confirmation page of "Redo every summary" (web.settings.processing.redo) shows of the
instance: whether it has a language model, how many chats it would summarize anew, and what the
job does after that (actions.redo_steps), read read-only from spine.toml and the SSOT."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from spine.config import home_wiki, is_summary_sink
from spine.log import EventLog
from spine.wiki.settings import builds_pages_in
from spine_app.queries.ssot import (DB_ERRORS, ConfigUnusable, checked_ssot, db_message,
                                    read_only)


@dataclass(frozen=True)
class RedoView:
    enrich: bool            # [enrich]: without it there is nothing to summarize
    chats: int              # the chats of the SSOT not on the delete list (what enrich --all sends)
    home_wiki: bool         # a home wiki: `wiki rewrite` writes its chat files anew
    followers: bool         # a wiki besides the home wiki or a bank of summaries: the `sync`
                            # at the end passes the new texts on to them
    error: str | None = None    # why spine.toml or the SSOT cannot be read (the page's message)
    # A wiki whose pages this instance builds (builds_pages_in): those of changed chats are
    # rebuilt.
    pages: bool = False


def read_redo(config_path: Path) -> RedoView:
    """The RedoView of the spine.toml at `config_path`. A spine.toml the core rejects gives only
    its message (`error`, nothing else known); without an SSOT file or its events table there
    are no chats; an SSOT the core cannot read gives its message (db_message) with no chats."""
    try:
        ssot = checked_ssot(config_path)
    except ConfigUnusable as exc:
        return RedoView(enrich=False, chats=0, home_wiki=False, followers=False,
                        error=str(exc))
    cfg = ssot.config
    home = home_wiki(cfg)
    known = dict(enrich=cfg.enrich is not None, home_wiki=home is not None,
                 followers=any((sink.provider == "wiki" and sink is not home)
                               or is_summary_sink(sink) for sink in cfg.sinks.values()),
                 pages=any(sink.provider == "wiki"
                           and builds_pages_in(Path(sink.repo), cfg.author)
                           for sink in cfg.sinks.values()))
    if not ssot.exists:
        return RedoView(chats=0, **known)
    try:
        with read_only(EventLog, ssot.path) as log:
            chats = sum(1 for info in log.document_overview()
                        if not log.is_deleted(info.document_id))
    except DB_ERRORS as exc:
        return RedoView(chats=0, error=db_message(exc), **known)
    return RedoView(chats=chats, **known)
