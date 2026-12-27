"""The page of the unconfirmed facts: per wiki sink of one spine.toml whose facts this instance
decides (decides_facts_in: facts in its accepts, its maintainer spine.toml's author; a former
maintainer's proposals stay in the SSOT, unseen), its open proposals (exact edits of a human
page of the wiki, kept in the SSOT by FactStore) grouped by page, each with its edit as a
diff of its place (spine.facts.decide.diff, 5 lines of context, of which the page shows by
default only the changed lines and 1 line around them: the rest is `far`) against the page in
the sink's clone as it is now, and per fact the evidence of its chat (ChatLink). The SSOT is
opened read-only: reading never writes it, nor waits for a CLI run that writes it, and never
creates it; the clone is only read. Deciding stays with
the CLI (`spine facts confirm|reject|release`), which the page runs as a job; open_ids names the
proposals it may send there."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from spine.config import SinkConfig
from spine.facts import decide
from spine.facts.decide import FactsError
from spine.facts.store import Entry, FactStore, Proposal
from spine.log import EventLog
from spine.wiki.forge import Forge
from spine.wiki.forges import FORGES
from spine.wiki.pagefile import REF
from spine.wiki.settings import decides_facts_in
from spine_app.queries.ssot import DB_ERRORS, ConfigUnusable, checked_ssot, db_message, read_only

log = logging.getLogger(__name__)

# A chat file's path in a wiki (pagefile.REF): only such a `chat_path` of a facts file,
# which anyone with push rights may have written, becomes a forge link.
_CHAT_PATH = re.compile(rf"chats/{REF}\.md")


@dataclass(frozen=True)
class ChatLink:
    """The evidence of one fact of a proposal: its chat's title, the day of the chat, the user
    who said it (the author of its facts file) and where its chat is shown: `url`, the chat
    file on the forge (its `chat_path` in a wiki with a forge), else `own` for the app's own
    chat page (a chat in this instance's SSOT: url_for('chats.chat', id=document_id); a chat
    another instance of the same author shared is not there), else neither: the title as
    text."""
    document_id: str
    title: str
    day: str
    user: str
    url: str = ""
    own: bool = False
    other: bool = False                    # said by another user than this instance's author


@dataclass(frozen=True)
class ProposalView:
    """One open proposal and its edit as a diff of `(" "|"-"|"+", line)` pairs; None when its
    place changed (the page is gone, unreadable, or `old` is not exactly once in it). `chats`
    holds the evidence of each of its entries, in their order."""
    proposal: Proposal
    diff: list[tuple[str, str]] | None
    far: frozenset[int] = frozenset()      # diff rows more than 1 line from a change
    chats: tuple[ChatLink, ...] = ()


@dataclass(frozen=True)
class PageFacts:
    """The open proposals of one page of the wiki, the newest chat first; `url` shows the page
    on the forge (its branch as spine.toml names it), "" for a local wiki."""
    page: str
    proposals: tuple[ProposalView, ...]
    url: str = ""


@dataclass(frozen=True)
class SinkFacts:
    """One wiki sink whose facts this instance decides, as the page shows it: its open
    proposals by page."""
    name: str
    open: int = 0
    pages: tuple[PageFacts, ...] = ()


@dataclass(frozen=True)
class FactsView:
    config_error: str | None = None
    db_path: Path | None = None
    db_missing: bool = False
    db_error: str | None = None
    sinks: tuple[SinkFacts, ...] = ()       # the wikis whose facts it decides, in spine.toml's order

    @property
    def total(self) -> int:
        """The open proposals of all these wikis: the navigation's number."""
        return sum(sink.open for sink in self.sinks)


def read_facts(config_path: Path, *, with_diffs: bool = True) -> FactsView:
    """The wiki sinks of the spine.toml at `config_path` whose facts this instance decides
    (decides_facts_in, their settings read from their clones) with their open proposals, each with
    its diff (`with_diffs`; without, the pages are not read and every diff is None). A spine.toml
    the core rejects gives only config_error. Without an SSOT file nothing is open (db_missing);
    a file the core cannot read gives db_error."""
    try:
        ssot = checked_ssot(config_path)
    except ConfigUnusable as exc:
        return FactsView(config_error=str(exc))
    author = ssot.config.author
    sinks = [sink for sink in ssot.config.sinks.values()
             if sink.provider == "wiki" and decides_facts_in(Path(sink.repo), author)]
    empty = tuple(SinkFacts(sink.name) for sink in sinks)
    if not sinks:
        return FactsView()
    if not ssot.exists:
        return FactsView(db_path=ssot.path, db_missing=True, sinks=empty)
    try:
        with read_only(EventLog, ssot.path) as log:
            local = frozenset(log.document_ids())
        with read_only(FactStore, ssot.path) as store:
            listed = tuple(_listed(sink, store.open(sink.name), with_diffs, author, local)
                           for sink in sinks)
    except DB_ERRORS as exc:
        return FactsView(db_path=ssot.path, db_error=db_message(exc), sinks=empty)
    return FactsView(db_path=ssot.path, sinks=listed)


def _listed(sink: SinkConfig, proposals: list[Proposal], with_diffs: bool,
            author: str | None, local: frozenset[str]) -> SinkFacts:
    # Only for links: no token, no API call; a local wiki has no forge and so no links.
    forge = None if sink.forge is None else FORGES[sink.forge](sink.web_url, None)
    pages: dict[str, list[ProposalView]] = {}
    for proposal in proposals:      # FactStore.open: by page, then the newest chat first
        diff = _diff(sink, proposal) if with_diffs else None
        chats = tuple(_chat(entry, forge, sink.branch, author, local)
                      for entry in proposal.entries)
        pages.setdefault(proposal.page, []).append(ProposalView(proposal, diff, _far(diff),
                                                                chats))
    return SinkFacts(sink.name, len(proposals),
                     tuple(PageFacts(page, tuple(views),
                                     "" if forge is None else forge.view_url(sink.branch, page))
                           for page, views in pages.items()))


def _chat(entry: Entry, forge: Forge | None, branch: str | None, author: str | None,
          local: frozenset[str]) -> ChatLink:
    """The evidence of `entry`: its chat file on the forge when the wiki has a forge and the
    chat a file there (chat_path, of the shape `chats/<year>/<name>.md`: anything else is
    taken for none); else the app's own chat page for a chat of `author` that is in this
    instance's SSOT (`local`: another instance of the same author may have shared it); else
    text."""
    fact = entry.fact
    mine = fact.user == author
    url = ""
    if forge is not None and fact.chat_path and _CHAT_PATH.fullmatch(fact.chat_path):
        url = forge.view_url(branch, fact.chat_path)
    return ChatLink(fact.document_id, fact.title, fact.chat_date[:10], fact.user, url,
                    own=not url and mine and fact.document_id in local, other=not mine)


def _far(diff: list[tuple[str, str]] | None) -> frozenset[int]:
    """The rows of `diff` that are context and more than 1 row away from a changed row (a gap
    between two places, "@", is never folded: it keeps them apart)."""
    rows = diff or []
    changed = [i for i, (kind, _) in enumerate(rows) if kind in ("-", "+")]
    return frozenset(i for i, (kind, _) in enumerate(rows) if kind == " " and changed
                     and min(abs(i - c) for c in changed) > 1)


def _diff(sink: SinkConfig, proposal: Proposal) -> list[tuple[str, str]] | None:
    """decide.diff; a page that cannot be read is shown as if its place had changed (the page
    offers "Match again" and "No"), and logged for whoever runs the app."""
    try:
        return decide.diff(sink, proposal)
    except FactsError as exc:
        log.warning("wiki %r, proposal %d: %s", sink.name, proposal.id, exc)
        return None


def open_ids(config_path: Path, name: str) -> frozenset[str]:
    """The ids (as the CLI takes them) of the open proposals of the wiki sink `name`; empty for
    no such wiki whose facts this instance decides, or without an SSOT file. Raises ConfigUnusable,
    or one of DB_ERRORS."""
    view = read_facts(config_path, with_diffs=False)
    if view.config_error is not None:
        raise ConfigUnusable(view.config_error)
    if view.db_error is not None:
        raise ValueError(view.db_error)
    return frozenset(str(view_.proposal.id) for sink in view.sinks if sink.name == name
                     for page in sink.pages for view_ in page.proposals)
