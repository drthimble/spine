# spine/facts/decide.py
"""A human decides a proposal of a wiki sink whose facts this instance decides (spec
2026-12-01-fakten-abgleich §8, §9; spine.wiki.settings.decides_facts_in): confirm writes exactly
its edit into the wiki: pull fast-forward, apply, commit that page alone, push straight to the
branch (a local wiki without a forge only commits); then the proposal is
gone and its entries stay in the basket settled (FactStore.resolve: the same fact delivered
again is not proposed again) until they age out. reject does the same and leaves the wiki
alone. release (Match again) deletes the proposal and puts its entries back unassigned, for the
next run to match against the page anew; it pulls nothing and writes nothing into the wiki.
A human page is curated data: a failure after the pull leaves Spine's clone as origin has it,
nothing ahead, nothing changed, and the proposal open. A clone that holds work origin lacks
(what a run could not publish, chat files among it) is refused, never reset."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from spine import wiring
from spine.config import Config, SinkConfig
from spine.errtext import os_reason
from spine.facts.edits import apply, context, front_matter_length, with_line_ends
from spine.facts.store import Entry, FactStore, Proposal
from spine.wiki import git
from spine.wiki.forge import read_token, token_hint
from spine.wiki.git import Author, WikiRepoError
from spine.wiki.publish import CommitsAhead, Publisher, push_rights_hint
from spine.wiki.remote import auth_refused, behind, push, remote_rejected
from spine.wiki.repo import commit_paths, read_wiki_file, write_file
from spine.wiki.settings import decides_facts


@dataclass(frozen=True)
class Decided:
    """What became of a proposal: "confirmed" (written, committed and pushed; a local wiki
    only committed), "rejected", "changed" (its
    place in the page is gone: nothing written, its entries back in the basket without a
    proposal) or "released" (release: the same, asked for). `message` says more, "" when there
    is nothing to say."""
    id: int
    outcome: Literal["confirmed", "rejected", "changed", "released"]
    message: str


class FactsError(Exception):
    """A decision that could not be made: an unknown id, a missing `author`, a failed pull (a
    conflict), a refused push. The proposal stays open; the CLI makes it rc 2."""


def fact_line(entry: Entry) -> str:
    """`<topic key> = <value>, chat <document_id> of <user> (<day of chat_date>)`; without a
    user `<topic key> = <value>, chat <document_id> (<day of chat_date>)`."""
    fact = entry.fact
    user = f" of {fact.user}" if fact.user else ""
    return f"{key_value(entry)}, chat {fact.document_id}{user} ({fact.chat_date[:10]})"


def key_value(entry: Entry) -> str:
    """`<topic key> = <value>` of an entry's fact, on one line."""
    fact = entry.fact
    return _line(f"{' '.join(p for p in (fact.topic, fact.key) if p)} = {fact.value}")


def summary(proposal: Proposal) -> str:
    """`<topic key> = <value>` of the proposal's first entry, `+N` after it for N more; "" without
    an entry."""
    if not proposal.entries:
        return ""
    first, *more = proposal.entries
    return key_value(first) + (f" +{len(more)}" if more else "")


def diff(sink: SinkConfig, proposal: Proposal) -> list[tuple[str, str]] | None:
    """The proposal's edit as edits.context gives it, against its page in the clone as it is
    now (nothing pulled, nothing written); None when its place changed (`old` not exactly once
    there, or the page gone). FactsError when the page cannot be read."""
    text = _page_text(Path(sink.repo), proposal.page)
    if text is None:
        return None
    return context(text, proposal.kind, *with_line_ends(text, proposal.old, proposal.new))


def get(store: FactStore, sink: SinkConfig, proposal_id: int) -> Proposal:
    """The open proposal `proposal_id` of `sink`; FactsError when it has none such."""
    proposal = store.get(sink.name, proposal_id)
    if proposal is None:
        raise FactsError(f"no open proposal {proposal_id} for sink {sink.name!r}")
    return proposal


def reject(cfg: Config, sink: SinkConfig, store: FactStore, id: int, *,
           facts: Sequence[int] = ()) -> Decided:
    """Delete the proposal `id`, its entries settled as "rejected" (FactStore.resolve); the wiki
    is not touched. With `facts` (entries of the proposal) only those facts are rejected
    and the others go back to be matched again (FactStore.reject_facts): the edit was written
    for all of them, so no part of it is kept. FactsError for an unknown id or a fact not in
    it."""
    proposal = get(store, sink, id)
    if not facts:
        store.resolve(sink.name, id, "rejected")
        return Decided(id, "rejected", "")
    facts = list(dict.fromkeys(facts))
    own = {entry.id for entry in proposal.entries}
    for fact in facts:
        if fact not in own:
            raise FactsError(f"proposal {id} has no fact {fact}")
    store.reject_facts(sink.name, id, facts)
    named = f"fact {facts[0]}" if len(facts) == 1 else "facts " + ", ".join(map(str, facts))
    others = "; the other facts go back to be matched again" if own - set(facts) else ""
    return Decided(id, "rejected", f"{named}{others}")


def release(cfg: Config, sink: SinkConfig, store: FactStore, id: int) -> Decided:
    """Delete the proposal `id`, its entries back in the basket unassigned (FactStore.release):
    the next run matches them against the page as it is then. Nothing is pulled, no `author`
    needed, the wiki is not touched (Spine writes there only an edit a human saw).
    FactsError for an unknown id."""
    get(store, sink, id)
    store.release(sink.name, id)
    return Decided(id, "released", "")


def confirm(cfg: Config, sink: SinkConfig, store: FactStore, id: int, *,
            author: Author | None) -> Decided:
    """Write the edit of the proposal `id` into the wiki of `sink` (its clone, `repo`):
    1. the proposal (unknown: FactsError) and spine.toml's `author` (missing: FactsError),
       before anything is pulled or written; then, with a forge (wiring.wiki_publisher), the
       pull (_pull: fast-forward only; uncommitted changes, commits origin lacks and any other
       failure are a FactsError, nothing written, nothing reset); a local wiki (no forge)
       pulls nothing but refuses a page with uncommitted changes (a human's draft must not go
       into the commit), the same FactsError. Then the wiki's settings as pulled
       (wiring.wiki_settings: without a valid _meta/wiki.toml its SinkSetupError, coded
       wiki.settings_missing for a missing one): when this instance no longer decides its facts
       (decides_facts: the maintainer handed over on the forge), a FactsError; nothing
       written;
    2. apply the edit to the page's text (edits.apply); its `old` not exactly once there (or
       the page gone): the proposal is released, its entries stay in the basket: "changed";
       an edit that would touch the front matter is a FactsError;
    3. write the page and commit it alone, with `author` (git.Author) as the commit's author
       (_message). A failure: with a forge the clone is reset to origin/<branch>; a local wiki
       gets the page's text back and the page unstaged (_restore), so a retry applies the
       edit once;
    4. with a forge, push to the branch. Refused because origin moved on (remote.behind): the
       clone is reset to origin/<branch> (the pull left nothing else ahead), pulled once more
       and steps 2 to 4 run again. Refused otherwise, or again: the clone is reset to
       origin/<branch>, the proposal stays, FactsError with git's report (a refused token with
       the hint at it, a push the remote rejected with publish's push_rights_hint, as a run's
       push). A local wiki (no
       forge) pulls and pushes nothing: "<page>, committed";
    5. the proposal is deleted, its entries settled as "confirmed" (FactStore.resolve).
    Raises wiring.SinkSetupError when the token cannot be read."""
    proposal = get(store, sink, id)
    if cfg.author is None:
        raise FactsError("confirm needs `author` in spine.toml (the author of the commit)")
    publisher = wiring.wiki_publisher(sink, author=author)
    repo, branch = Path(sink.repo), sink.branch
    if publisher is not None:
        try:
            token = read_token(sink.token_env, sink.token_file)
        except ValueError as exc:
            raise wiring.SinkSetupError(f"sink {sink.name!r}: {exc}")
        _pull(publisher)
    else:
        _refuse_dirty(repo, proposal.page)
    if not decides_facts(wiring.wiki_settings(sink), cfg.author):
        raise FactsError(f"{sink.name} is no wiki whose facts this instance decides (facts in "
                         f"accepts, maintainer = {cfg.author})")
    for attempt in (1, 2):
        text = _page_text(repo, proposal.page)
        after = None if text is None else apply(
            text, proposal.kind, *with_line_ends(text, proposal.old, proposal.new))
        if after is None:
            store.release(sink.name, id)
            return Decided(id, "changed", "the place changed; its facts go back to the basket")
        if after[:front_matter_length(after)] != text[:front_matter_length(text)]:
            raise FactsError(f"proposal {id} would change the front matter of "
                             f"{proposal.page}; reject it")
        try:
            write_file(repo / proposal.page, after, repo=repo)
            committed = commit_paths(repo, [f":(literal){proposal.page}"],
                                     _message(cfg.author, proposal), author=author)
        except (OSError, WikiRepoError) as exc:
            failure = f"writing {proposal.page} failed: {_reason(exc)}"
            if publisher is not None:
                reset_clone(repo, branch, failure)
            else:
                _restore(repo, proposal.page, text, failure)
            raise FactsError(failure) from None
        if not committed:
            done = f"{proposal.page} says so already"
            break
        if publisher is None:
            done = f"{proposal.page}, committed"
            break
        pushed = push(repo, branch, token)
        if pushed.ok:
            done = f"{proposal.page}, pushed to {branch}"
            break
        failure = f"git push to {branch} failed: {pushed.stderr}"
        if auth_refused(failure):
            failure += f" ({token_hint(wiring.token_source(sink))})"
        elif remote_rejected(pushed):
            failure += f" {push_rights_hint(branch, has_token=token is not None)}"
        reset_clone(repo, branch, failure)
        if not behind(pushed) or attempt == 2:
            raise FactsError(failure)
        _pull(publisher)                              # another push came first
    store.resolve(sink.name, id, "confirmed")
    return Decided(id, "confirmed", done)


# What a pull refused for commits origin lacks adds: only a run may publish them.
SYNC_FIRST = "; run spine sync first (it publishes what a run left)"


def _refuse_dirty(repo: Path, page: str) -> None:
    """A local wiki's page with uncommitted changes (staged or not, or not tracked at all) is a
    FactsError, worded as Publisher.fast_forward's refusal: the commit would take a human's
    draft along, a restore after a failure would throw it away."""
    try:
        dirty = git.output(repo, "status", "--porcelain", "--", f":(literal){page}")
    except WikiRepoError as exc:
        raise FactsError(str(exc)) from None
    if dirty.strip():
        raise FactsError(f"the clone {repo} has uncommitted changes ({page}); commit or drop "
                         f"them by hand first")


def _restore(repo: Path, page: str, text: str, failure: str) -> None:
    """Put a local wiki's `page` back as it was before a failed write or commit (`failure`): its
    text `text` written back and the page unstaged (it was clean: _refuse_dirty). When that
    fails too, a FactsError names both."""
    try:
        write_file(repo / page, text, repo=repo)
        git.output(repo, "reset", "-q", "--", f":(literal){page}")
    except (OSError, WikiRepoError) as exc:
        raise FactsError(f"{failure}; then restoring it failed: {_reason(exc)}; put {page} "
                         f"back by hand") from None


def _pull(publisher: Publisher) -> None:
    """Publisher.fast_forward: fetch and fast-forward only. A tracked file with uncommitted
    changes is refused (commit_paths would take a hand edit of the page along, a reset after a
    failure would throw it away), so is a commit origin lacks (the push must carry the confirmed
    edit alone; a reset would throw away what a run could not publish, chat files among it):
    both a FactsError, the commits' ending in SYNC_FIRST (a hand edit is no run's to publish).
    Nothing is ever committed, merged or reset. Any
    other failure is a FactsError too, nothing written; so is a branch the forge lacks yet (a
    failed push could not be undone: there is no origin/<branch> to reset to)."""
    try:
        result = publisher.fast_forward()
    except CommitsAhead as exc:
        raise FactsError(f"{exc}{SYNC_FIRST}") from None
    except WikiRepoError as exc:
        raise FactsError(str(exc)) from None
    if result == "no remote branch":
        raise FactsError("the forge has no branch of the wiki yet; push its first commit by "
                         "hand")


def _page_text(repo: Path, page: str) -> str | None:
    """The page's text as its bytes are (UTF-8); None when it is gone. Any other failure to
    read it (a symbolic link, not UTF-8) is a FactsError."""
    try:
        return read_wiki_file(repo, repo / page)
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise FactsError(f"{page} cannot be read: {_reason(exc)}") from None


def _reason(exc: Exception) -> str:
    return os_reason(exc) if isinstance(exc, OSError) else str(exc)


def reset_clone(repo: Path, branch: str, failure: str) -> None:
    """Put the clone back to origin/<branch> as last fetched, after `failure`: the local commit
    and the written page are gone (files git does not track stay). When that fails too, a
    FactsError names both."""
    try:
        git.output(repo, "reset", "-q", "--hard", f"origin/{branch}")
    except WikiRepoError as exc:
        raise FactsError(f"{failure}; then {exc}; put {repo} back to origin/{branch} by "
                         f"hand") from None


def _line(text: str) -> str:
    return " ".join(text.splitlines())


def _message(author: str, proposal: Proposal) -> str:
    """`spine: facts: <page>: <topic key> = <value>` (summary), then `Confirmed by <author>`
    and one line per entry (fact_line)."""
    subject = f"spine: facts: {proposal.page}"
    if proposal.entries:
        subject += f": {summary(proposal)}"
    lines = "\n".join(fact_line(entry) for entry in proposal.entries)
    return f"{subject}\n\nConfirmed by {author}\n\n{lines}"
