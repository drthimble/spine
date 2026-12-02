# spine/facts/decide.py
"""A human decides a proposal of the facts sink (spec 2026-12-01-fakten-abgleich §8, §9).
confirm writes exactly its edit into the facts wiki: pull, apply, commit that page alone, push
straight to the branch (never a pull request); then the proposal is gone and its entries stay
in the inbox settled (FactStore.resolve: the same fact delivered again is not proposed again)
until they age out. reject does the same and leaves the facts wiki alone. The facts wiki is curated data: a
failure after the pull leaves Spine's clone as origin has it, nothing ahead, nothing changed,
and the proposal open."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from spine import wiring
from spine.config import Config, SinkConfig
from spine.errtext import os_reason
from spine.facts.edits import apply, context, with_line_ends
from spine.facts.store import Entry, FactStore, Proposal
from spine.wiki import git
from spine.wiki.forge import read_token, token_hint
from spine.wiki.git import Author, WikiRepoError
from spine.wiki.publish import Publisher
from spine.wiki.remote import auth_refused, behind, push
from spine.wiki.repo import commit_paths, read_wiki_file, write_file


@dataclass(frozen=True)
class Decided:
    """What became of a proposal: "confirmed" (written and pushed), "rejected", or "changed"
    (its place in the page is gone: nothing written, its entries back in the inbox without a
    proposal). `message` says more, "" when there is nothing to say."""
    id: int
    outcome: Literal["confirmed", "rejected", "changed"]
    message: str


class FactsError(Exception):
    """A decision that could not be made: an unknown id, a missing `author`, a failed pull (a
    conflict), a refused push. The proposal stays open; the CLI makes it rc 2."""


def fact_line(entry: Entry) -> str:
    """`<topic key> = <value>, chat <document_id> (<day of chat_date>)`."""
    return f"{key_value(entry)}, chat {entry.fact.document_id} ({entry.fact.chat_date[:10]})"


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
    return context(text, proposal.kind, *with_line_ends(text, proposal.kind, proposal.old,
                                                        proposal.new))


def get(store: FactStore, sink: SinkConfig, proposal_id: int) -> Proposal:
    """The open proposal `proposal_id` of `sink`; FactsError when it has none such."""
    proposal = store.get(sink.name, proposal_id)
    if proposal is None:
        raise FactsError(f"no open proposal {proposal_id} for sink {sink.name!r}")
    return proposal


def reject(cfg: Config, sink: SinkConfig, store: FactStore, id: int) -> Decided:
    """Delete the proposal `id`, its entries settled as "rejected" (FactStore.resolve); the facts
    wiki is not touched. FactsError for an unknown id."""
    get(store, sink, id)
    store.resolve(sink.name, id, "rejected")
    return Decided(id, "rejected", "")


def confirm(cfg: Config, sink: SinkConfig, store: FactStore, id: int, *,
            author: Author | None) -> Decided:
    """Write the edit of the proposal `id` into the facts wiki of `sink` (its clone, `repo`):
    1. the proposal (unknown: FactsError) and spine.toml's `author` (missing: FactsError),
       before anything is pulled or written; then the pull (_pull: a conflict, any other
       failure and a clone with commits origin lacks are a FactsError, nothing written);
    2. apply the edit to the page's text (edits.apply); its `old` not exactly once there (or
       the page gone): the proposal is released, its entries stay in the inbox: "changed";
       an edit that would touch the front matter is a FactsError;
    3. write the page and commit it alone, with `author` (git.Author) as the commit's author
       (_message);
    4. push to the branch. Refused because origin moved on (remote.behind): the clone is reset
       to origin/<branch>, pulled once more and steps 2 to 4 run again. Refused otherwise, or
       again: the clone is reset to origin/<branch>, the proposal stays, FactsError with git's
       report;
    5. the proposal is deleted, its entries settled as "confirmed" (FactStore.resolve).
    Raises wiring.SinkSetupError when the token cannot be read."""
    proposal = get(store, sink, id)
    if cfg.author is None:
        raise FactsError("confirm needs `author` in spine.toml (the author of the commit)")
    publisher = wiring.facts_publisher(sink, author=author)
    try:
        token = read_token(sink.token_env, sink.token_file)
    except ValueError as exc:
        raise wiring.SinkSetupError(f"sink {sink.name!r}: {exc}")
    repo, branch = Path(sink.repo), sink.branch
    _pull(publisher, repo, branch)
    for attempt in (1, 2):
        text = _page_text(repo, proposal.page)
        after = None if text is None else apply(
            text, proposal.kind, *with_line_ends(text, proposal.kind, proposal.old, proposal.new))
        if after is None:
            store.release(sink.name, id)
            return Decided(id, "changed", "the place changed; its facts go back to the inbox")
        if _front_matter(after) != _front_matter(text):
            raise FactsError(f"proposal {id} would change the front matter of "
                             f"{proposal.page}; reject it")
        try:
            write_file(repo / proposal.page, after, repo=repo)
            committed = commit_paths(repo, [f":(literal){proposal.page}"],
                                     _message(cfg.author, proposal), author=author)
        except (OSError, WikiRepoError) as exc:
            failure = f"writing {proposal.page} failed: {_reason(exc)}"
            _reset(repo, branch, failure)
            raise FactsError(failure) from None
        if not committed:
            done = f"{proposal.page} says so already"
            break
        pushed = push(repo, branch, token)
        if pushed.ok:
            done = f"{proposal.page}, pushed to {branch}"
            break
        failure = f"git push to {branch} failed: {pushed.stderr}"
        if auth_refused(failure):
            failure += f" ({token_hint(wiring.token_source(sink))})"
        _reset(repo, branch, failure)
        if not behind(pushed) or attempt == 2:
            raise FactsError(failure)
        _pull(publisher, repo, branch)                # another push came first
    store.resolve(sink.name, id, "confirmed")
    return Decided(id, "confirmed", done)


def _pull(publisher: Publisher, repo: Path, branch: str) -> None:
    """Publisher.pull, then make sure the clone has no commit origin/<branch> lacks: the push
    must carry the confirmed edit alone (Publisher.pull commits what an aborted run left, and a
    commit made by hand would go along), and that no tracked file has uncommitted changes,
    before the pull and after it: Publisher.pull would commit some of them, commit_paths would
    take a hand edit of the page along, and a reset after a failure would throw them away. Any
    failure is a FactsError, nothing written."""
    try:
        _refuse_dirty(repo)
        publisher.pull()
        _refuse_dirty(repo)
        ahead = git.output(repo, "rev-list", "--count", f"origin/{branch}..HEAD").strip()
    except WikiRepoError as exc:
        raise FactsError(str(exc)) from None
    if ahead != "0":
        raise FactsError(f"the clone {repo} has {ahead} commit(s) that origin/{branch} lacks; "
                         f"push or drop them by hand first")


def _refuse_dirty(repo: Path) -> None:
    """FactsError naming the files when a tracked file of the clone has uncommitted changes
    (staged or not); untracked files do not count."""
    status = git.output(repo, "status", "--porcelain", "-z", "--untracked-files=no")
    files = [entry[3:] for entry in status.split("\0") if len(entry) > 3]
    if files:
        raise FactsError(f"the clone {repo} has uncommitted changes ({', '.join(files)}); "
                         f"commit or drop them by hand first")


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


def _front_matter(text: str) -> str:
    """The front matter block of `text`, its `---` lines included; "" without one."""
    lines = text.splitlines(keepends=True)
    if lines and lines[0].strip() == "---":
        for number, line in enumerate(lines[1:], start=1):
            if line.strip() == "---":
                return "".join(lines[:number + 1])
    return ""


def _reset(repo: Path, branch: str, failure: str) -> None:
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
