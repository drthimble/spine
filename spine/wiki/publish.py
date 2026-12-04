"""A wiki's forge (v2-wiki-team-app-design §5.5.4): pull its branch before a run, publish after
every commit (the push and its retry, the pull request and the fallback to it) and the forge links.
git goes over spine/wiki/remote.py, the forge's API over spine/wiki/forge.py."""
from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path

from spine.wiki import git
from spine.wiki.forge import (DEFAULT_BRANCH, DEFAULT_MODE, DEFAULT_PUSH_ATTEMPTS, Forge,
                              ForgeError, token_hint)
from spine.wiki.git import Author, WikiRepoError
from spine.wiki.remote import (auth_refused, behind, check_branch, check_origin, commit_pending,
                               commits_ahead, differs, fetch, head_commit, merge_remote, push,
                               remote_commit, require_origin, uncommitted)
from spine.wiki.repo import check_repo

# The message of the commit of what an aborted run left.
_UNFINISHED = "spine: changes from an unfinished run"


class CloneNotClean(WikiRepoError):
    """Publisher.fast_forward's refusal of a clone that holds work origin lacks: a tracked file
    with uncommitted changes or commits origin/<branch> lacks."""


class Publisher:
    """The `forge` of the wiki repo `repo` (v2-wiki-team-app-design §5.5.4): the repo is a clone of
    `clone_url`, the forge's repo (`origin`, exactly that URL). `pull()` brings the forge's
    `branch` in before a run, and every commit of the wiki (WikiSink's `finish` and `delete`) is
    published (`publish`): with `mode`
    "direct_write" pushed to `branch` (merged and pushed again while origin moved on before the
    push, up to `push_attempts` pushes in all), falling back to a pull request when the forge
    refuses the push on a protected branch; with "pr_only" always as a pull request from the
    branch `spine/<name>`, which is spine's own (`name`: the sink's). `token` goes to git and
    `token_source` ("token_env NAME" or "token_file PATH") names it in messages; neither is ever
    part of one. `author` (git.Author; None: git's identity) is the author of the commits it
    makes: what an aborted run left, a merge of `branch`.
    `links` are (edit_url, history_url) of a path: the unreadable chat files in review.md link
    the forge's editor, the pages written in review.md their history, always on `branch` (also
    with "pr_only"). `mode` and `push_attempts` are taken as load_config checked them."""

    def __init__(self, repo: str | Path, forge: Forge, *, name: str, clone_url: str,
                 token: str | None = None, token_source: str = "", branch: str = DEFAULT_BRANCH,
                 mode: str = DEFAULT_MODE, push_attempts: int = DEFAULT_PUSH_ATTEMPTS,
                 author: Author | None = None) -> None:
        self.repo = Path(repo)
        self._forge = forge
        self._clone_url = clone_url
        self._token = token
        self._token_source = token_source
        self._branch = branch
        self._mode = mode
        self._name = name
        self._push_attempts = push_attempts
        self._author = author
        self.links: tuple[Callable[[str], str], Callable[[str], str]] = (
            partial(forge.edit_url, branch), partial(forge.history_url, branch))
        # Whether origin was fetched in this process (by pull, or once by publish itself).
        self._fetched = False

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
    def mode(self) -> str:
        """How it publishes: "direct_write" or "pr_only"."""
        return self._mode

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
        return merge_remote(root, self._branch, author=self._author)

    def fast_forward(self) -> str:
        """Bring the forge's branch into a clone before a commit that must go out alone (a
        confirmed fact, spine/facts/decide.py): check the repo, origin and branch as pull does,
        then refuse, before fetching, a tracked file with uncommitted changes (staged or not;
        untracked files do not count), fetch, refuse commits that origin/`branch` lacks, and
        fast-forward to origin/`branch`. It never commits, merges or takes a side: what a human
        or a run left in the clone stays as it is. Returns "no remote branch", "up to date" or
        "fast-forwarded"; every refusal and failure is a WikiRepoError, those two refusals a
        CloneNotClean (`the clone <repo> has uncommitted changes (<files>); …`, `the clone
        <repo> has <n> commit(s) that origin/<branch> lacks; …`)."""
        root = check_repo(self.repo)
        require_origin(root)
        check_branch(root, self._branch)
        files = uncommitted(root)
        if files:
            raise CloneNotClean(f"the clone {root} has uncommitted changes ({', '.join(files)}); "
                                f"commit or drop them by hand first")
        self._fetch(root)
        ahead = commits_ahead(root, self._branch)
        if ahead:
            raise CloneNotClean(f"the clone {root} has {ahead} commit(s) that "
                                f"origin/{self._branch} lacks; push or drop them by hand first")
        remote = remote_commit(root, self._branch)
        if remote is None:
            return "no remote branch"
        if head_commit(root) == remote:
            return "up to date"
        git.output(root, "merge", "--ff-only", "--quiet", f"origin/{self._branch}")
        return "fast-forwarded"

    def publish(self, title: str, body: str) -> dict:
        """Publish `HEAD` to the forge after a commit, or one that an earlier run could not
        publish: {} without a commit and with nothing to publish, in either mode. Decides by
        origin as last fetched (by pull; without pull in this process it fetches once itself),
        by the content: there is nothing to publish when HEAD's tree is origin/`branch`'s (a
        squash-merged pull request leaves HEAD commits ahead with the same tree). "direct_write"
        pushes (_push), "pr_only" opens or updates the pull request (_pull_request). Every
        failure is a WikiRepoError; a refusal of the token (401, 403) names token_source."""
        root = check_repo(self.repo)
        if head_commit(root) is None:
            return {}
        if not self._fetched:
            self._fetch(root)
        if self._mode == "pr_only":
            return self._pull_request(root, title, body) if differs(root, self._branch) else {}
        return self._push(root, title, body)

    def _push(self, root: Path, title: str, body: str) -> dict:
        """Push to `branch`: {"pushed": branch}, {} with nothing to publish. A push git refuses
        because origin moved on since the fetch (remote.behind) is tried again, `push_attempts`
        pushes in all: fetch, merge origin/`branch` as pull does (a conflict is merge_remote's
        WikiRepoError; no page is computed again), then decide again whether there is something
        to publish. After a retry the result has "push_retries": n ({"push_retries": n} alone
        when the merge left nothing to publish); without one the key is missing. The last push
        behind too is a WikiRepoError "git push to <branch> failed: <report> (origin/<branch>
        kept moving: <push_attempts> attempts)". When the push fails on a branch the forge
        reports protected with no push right for the token, the pull request (_pull_request,
        with `title` and `body`) plus "fallback": True; any other failure raises WikiRepoError
        with git's report (a push refused for the token without asking the forge about the
        branch)."""
        head, retries = head_commit(root), 0
        while True:
            retried = {"push_retries": retries} if retries else {}
            if head == remote_commit(root, self._branch) or not differs(root, self._branch):
                return retried
            pushed = push(root, self._branch, self._token)
            if pushed.ok:
                return {"pushed": self._branch, **retried}
            failure = f"git push to {self._branch} failed: {pushed.stderr}"
            if not behind(pushed):
                break
            if retries + 1 == self._push_attempts:
                raise WikiRepoError(f"{failure} (origin/{self._branch} kept moving: "
                                    f"{self._push_attempts} attempts)")
            # Another push came first: bring it in and push again.
            self._fetch(root)
            merge_remote(root, self._branch, author=self._author)
            head = head_commit(root)
            retries += 1
        if auth_refused(failure):
            # The forge refused the token, not a push to a protected branch.
            raise WikiRepoError(self._hinted(failure))
        try:
            rights = self._forge.branch_rights(self._branch)
        except ForgeError as exc:
            # Keep git's report: it says what failed, the API's error only why we cannot tell.
            raise WikiRepoError(self._hinted(
                f"{failure}; reading the branch's protection failed: {exc}")) from None
        if rights == (True, False):
            return {**self._pull_request(root, title, body), "fallback": True, **retried}
        raise WikiRepoError(self._hinted(failure))

    def _pull_request(self, root: Path, title: str, body: str) -> dict:
        """The pull request of publish, once it has found something to publish: HEAD is pushed
        with force to `spine/<name>`, and the open pull request from there into `branch` is
        reused ({"pull_request": url, "updated": True}) or one is opened with `title` and `body`
        ({"pull_request": url}). Every failure is a WikiRepoError, one of the forge's API too
        (its message after git's report of a refused push)."""
        head = f"spine/{self._name}"
        pushed = push(root, head, self._token, force=True)
        if not pushed.ok:
            raise WikiRepoError(self._hinted(f"git push to {head} failed: {pushed.stderr}"))
        try:
            url = self._forge.find_pull(head, self._branch)
            if url is not None:
                return {"pull_request": url, "updated": True}
            return {"pull_request": self._forge.open_pull(head, self._branch, title, body)}
        except ForgeError as exc:
            raise WikiRepoError(self._hinted(
                f"pushed {head}, but the pull request into {self._branch} failed: "
                f"{exc}")) from None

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
