"""A wiki's forge (v2-wiki-team-app-design §5.5.4): pull its branch before a run, publish after
every commit (the push and its retry) and the forge links.
git goes over spine/wiki/remote.py, the forge's API over spine/wiki/forge.py."""
from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path

from spine.wiki import git
from spine.wiki.forge import DEFAULT_BRANCH, DEFAULT_PUSH_ATTEMPTS, Forge, token_hint
from spine.wiki.git import Author, WikiRepoError
from spine.wiki.remote import (auth_refused, behind, check_branch, check_origin, commit_pending,
                               commits_ahead, differs, fetch, head_commit, merge_remote, push,
                               remote_commit, remote_rejected, require_origin, uncommitted)
from spine.wiki.repo import check_repo

# The message of the commit of what an aborted run left.
_UNFINISHED = "spine: changes from an unfinished run"


def push_rights_hint(branch: str, *, has_token: bool = True) -> str:
    """The hint after a push the forge refused on `branch` for want of rights (publish, a
    confirmed fact's push, and `spine check` when the forge says so): spine only ever pushes
    there. Without a token (`has_token` false) git pushes with the user's own credentials, whose
    rights spine cannot check: the hint says so."""
    if has_token:
        return f"(spine pushes straight to {branch}: give the token push rights there)"
    return (f"(spine pushes straight to {branch} with your own git credentials, which need push "
            f"rights there; without a token spine cannot check them)")


class CommitsAhead(WikiRepoError):
    """Publisher.fast_forward's refusal of a clone with commits origin/<branch> lacks (what a
    run could not publish)."""


class PushBehind(WikiRepoError):
    """Publisher.push_once's push that git refused because origin moved on since the fetch
    (remote.behind): `git push to <branch> failed: <report>`."""


class Publisher:
    """The `forge` of the wiki repo `repo` (v2-wiki-team-app-design §5.5.4): the repo is a clone of
    `clone_url`, the forge's repo (`origin`, exactly that URL). `pull()` brings the forge's
    `branch` in before a run, and every commit of the wiki (WikiSink's `finish` and `delete`) is
    published (`publish`): pushed to `branch` (merged and pushed again while origin moved on
    before the push, up to `push_attempts` pushes in all). Spine only pushes: the maintainer's
    proposals are the review, and a branch the token may not push to is an error. `token` goes to
    git and `token_source` ("token_env NAME" or "token_file PATH") names it in messages; neither is
    ever part of one. `author` (git.Author; None: git's identity) is the author of the commits it
    makes: what an aborted run left, a merge of `branch`. `links` are (edit_url, history_url) of a
    path: the unreadable chat files in review.md link the forge's editor, the pages written in
    review.md their history, always on `branch`. `push_attempts` is taken as load_config checked
    it."""

    def __init__(self, repo: str | Path, forge: Forge, *, clone_url: str,
                 token: str | None = None, token_source: str = "", branch: str = DEFAULT_BRANCH,
                 push_attempts: int = DEFAULT_PUSH_ATTEMPTS,
                 author: Author | None = None) -> None:
        self.repo = Path(repo)
        self._forge = forge
        self._clone_url = clone_url
        self._token = token
        self._token_source = token_source
        self._branch = branch
        self._push_attempts = push_attempts
        self._author = author
        self.links: tuple[Callable[[str], str], Callable[[str], str]] = (
            partial(forge.edit_url, branch), partial(forge.history_url, branch))
        # Whether origin was fetched in this process (by pull, or once by publish itself).
        self._fetched = False
        # The facts files whose merge conflict took this side (merge_remote), until taken.
        self.facts_kept: list[str] = []

    @property
    def forge(self) -> Forge:
        """The forge it publishes to (`spine check` asks it about the branch)."""
        return self._forge

    @property
    def clone_url(self) -> str:
        """The URL origin must be (remote.check_origin)."""
        return self._clone_url

    @property
    def branch(self) -> str:
        """The forge branch it pulls and publishes."""
        return self._branch

    @property
    def has_token(self) -> bool:
        """Whether it has a token; without one git pushes with the user's own credentials."""
        return bool(self._token)

    def pull(self) -> str:
        """Bring the forge's branch in before a run: check the repo, that it has a remote origin
        and is on `branch` (an unborn HEAD is pointed at it, remote.check_branch), commit what an
        aborted run left (remote.commit_pending), check that origin is clone_url
        (remote.check_origin), fetch, and merge origin/`branch`; returns merge_remote's "no
        remote branch", "up to date" or "merged" (a conflict in spine's generated files alone
        takes spine's side). Raises WikiRepoError on any failure, any other conflict too (the
        merge is aborted, the tree left clean); a refused token's message names token_source."""
        root = check_repo(self.repo)
        require_origin(root)
        check_branch(root, self._branch)
        commit_pending(root, _UNFINISHED, author=self._author)
        self._fetch(root)
        return merge_remote(root, self._branch, author=self._author, facts_kept=self.facts_kept)

    def fast_forward(self) -> str:
        """Bring the forge's branch into a clone before a commit that must go out alone (a
        confirmed fact, spine/facts/decide.py): check the repo, origin and branch as pull does,
        then refuse, before fetching, a tracked file with uncommitted changes (staged or not;
        untracked files do not count), fetch, refuse commits that origin/`branch` lacks, and
        fast-forward to origin/`branch`. It never commits, merges or takes a side: what a human
        or a run left in the clone stays as it is. Returns "no remote branch", "up to date" or
        "fast-forwarded"; every refusal and failure is a WikiRepoError (`the clone <repo> has
        uncommitted changes (<files>); …`), the refusal of commits a CommitsAhead (`the clone
        <repo> has <n> commit(s) that origin/<branch> lacks; …`)."""
        root = check_repo(self.repo)
        require_origin(root)
        check_branch(root, self._branch)
        files = uncommitted(root)
        if files:
            raise WikiRepoError(f"the clone {root} has uncommitted changes ({', '.join(files)}); "
                                f"commit or drop them by hand first")
        self._fetch(root)
        ahead = commits_ahead(root, self._branch)
        if ahead:
            raise CommitsAhead(f"the clone {root} has {ahead} commit(s) that "
                               f"origin/{self._branch} lacks; push or drop them by hand first")
        remote = remote_commit(root, self._branch)
        if remote is None:
            return "no remote branch"
        if head_commit(root) == remote:
            return "up to date"
        git.output(root, "merge", "--ff-only", "--quiet", f"origin/{self._branch}")
        return "fast-forwarded"

    def publish(self) -> dict:
        """Publish `HEAD` to the forge after a commit, or one that an earlier run could not
        publish: {} without a commit and with nothing to publish. Decides by origin as last
        fetched (by pull; without pull in this process it fetches once itself), by the content:
        there is nothing to publish when HEAD's tree is origin/`branch`'s. Then pushes (_push).
        Every failure is a WikiRepoError; a refusal of the token (401, 403) names
        token_source."""
        root = check_repo(self.repo)
        if head_commit(root) is None:
            return {}
        if not self._fetched:
            self._fetch(root)
        return self._push(root)

    def push_once(self) -> None:
        """Push HEAD of the clone to `branch` once, with the token. A push git refuses because
        origin moved on since the fetch (remote.behind) is a PushBehind; any other failure a
        WikiRepoError with git's report: for a refused token with the hint at it (token_hint),
        for a push the remote rejected (remote_rejected: a protected branch the token may not
        push to) with push_rights_hint; the forge is not asked, `spine check` does that."""
        pushed = push(self.repo, self._branch, self._token)
        if pushed.ok:
            return
        failure = f"git push to {self._branch} failed: {pushed.stderr}"
        if behind(pushed):
            raise PushBehind(failure)
        if auth_refused(failure):
            raise WikiRepoError(self._hinted(failure))
        if remote_rejected(pushed):
            raise WikiRepoError(
                f"{failure} {push_rights_hint(self._branch, has_token=self.has_token)}")
        raise WikiRepoError(failure)

    def _push(self, root: Path) -> dict:
        """Push to `branch` (push_once): {"pushed": branch}, {} with nothing to publish. A push
        behind (PushBehind) is tried again, `push_attempts` pushes in all: fetch, merge
        origin/`branch` as pull does (a conflict is merge_remote's WikiRepoError; no page is
        computed again), then decide again whether there is something to publish. After a retry
        the result has "push_retries": n ({"push_retries": n} alone when the merge left nothing
        to publish); without one the key is missing. The last push behind too is a
        WikiRepoError "git push to <branch> failed: <report> (origin/<branch> kept moving:
        <push_attempts> attempts)"; any other failure is push_once's."""
        head, retries = head_commit(root), 0
        while True:
            retried = {"push_retries": retries} if retries else {}
            if head == remote_commit(root, self._branch) or not differs(root, self._branch):
                return retried
            try:
                self.push_once()
            except PushBehind as exc:
                if retries + 1 == self._push_attempts:
                    raise WikiRepoError(f"{exc} (origin/{self._branch} kept moving: "
                                        f"{self._push_attempts} attempts)") from None
                # Another push came first: bring it in and push again.
                self._fetch(root)
                merge_remote(root, self._branch, author=self._author,
                             facts_kept=self.facts_kept)
                head = head_commit(root)
                retries += 1
                continue
            return {"pushed": self._branch, **retried}

    def _fetch(self, root: Path) -> None:
        """Fetch origin with the token, once origin is checked to be the forge's repository
        (remote.check_origin: else the token would go to another one, and publishing split
        between the two); a refused token's message names its source."""
        check_origin(root, self._clone_url)
        try:
            fetch(root, self._token)
        except WikiRepoError as exc:
            raise WikiRepoError(self._hinted(str(exc))) from None
        self._fetched = True

    def _hinted(self, message: str) -> str:
        """`message` (git's, or the forge API's), with a hint at the token when the forge
        refused it (remote.auth_refused)."""
        if not auth_refused(message):
            return message
        return f"{message} ({token_hint(self._token_source)})"
