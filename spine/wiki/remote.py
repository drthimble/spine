"""The wiki repo and its remote `origin` (spec §5.5, step 6; §5.5.4): fetch, merge and push over
the git command line. The forge token reaches git only as entries of its environment (an
`http.extraHeader`), never in a URL, a command line or `.git/config`. Every git command here, the
local ones too, runs with auth_env: no prompt, no redirect, English messages. A failure is a
WikiRepoError with git's own message, which never holds the header."""
from __future__ import annotations

import base64
import os
from dataclasses import dataclass
from pathlib import Path

from spine.wiki.repo import WikiRepoError, _git, _run, commit_all


@dataclass(frozen=True)
class Pushed:
    """The outcome of a push: whether the remote took it, and git's report."""
    ok: bool
    stderr: str


def auth_env(token: str | None) -> dict[str, str]:
    """The environment entries for spine's git commands:
    - no prompt: none on the terminal, no askpass program (an empty GIT_ASKPASS also hides
      core.askPass and SSH_ASKPASS, which IDE terminals set), ssh in batch mode (unless the
      user set his own GIT_SSH_COMMAND);
    - English messages (the C locale), which spine matches on;
    - a trace (GIT_TRACE_CURL) shows no Authorization header, whatever GIT_TRACE_REDACT says;
    - as command-scope configuration, replacing any GIT_CONFIG_* entries of the environment:
      with `token`, the header `Authorization: Basic base64("spine:" + token)` and no credential
      helper (a helper's stale password, the keychain's, never stands in for a wrong token);
      always, no redirects (git would take the new host for the remote and send it the header
      with its next request)."""
    env = {"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", "GIT_TRACE_REDACT": "1",
           "LC_ALL": "C", "LANGUAGE": "C"}
    if "GIT_SSH_COMMAND" not in os.environ:
        env["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes"
    config = []
    if token is not None:
        basic = base64.b64encode(f"spine:{token}".encode("utf-8")).decode("ascii")
        config += [("http.extraHeader", f"Authorization: Basic {basic}"),
                   ("credential.helper", "")]
    config.append(("http.followRedirects", "false"))
    env["GIT_CONFIG_COUNT"] = str(len(config))
    for index, (key, value) in enumerate(config):
        env[f"GIT_CONFIG_KEY_{index}"] = key
        env[f"GIT_CONFIG_VALUE_{index}"] = value
    return env


def has_origin(repo: Path) -> bool:
    """Whether `repo` has a remote named origin. Raises WikiRepoError when git fails."""
    return "origin" in _git(repo, "remote", extra_env=auth_env(None)).stdout.splitlines()


def check_branch(repo: Path, branch: str) -> None:
    """Make sure `HEAD` of `repo` is on `branch`. An unborn HEAD of another name (a fresh
    `git init` or the clone of an empty repo, on init.defaultBranch) is pointed at `branch` while
    no such branch exists, which moves nothing; the first commit then lands on `branch`. Another
    branch (an orphan one beside an existing `branch` too) or a detached HEAD is a
    WikiRepoError."""
    # The full ref: the short name of refs/heads/main is "heads/main" while a tag main exists.
    done = _local(repo, "symbolic-ref", "-q", "HEAD")
    if done.returncode not in (0, 1):
        raise WikiRepoError(f"git symbolic-ref failed: {_message(done)}")
    if done.returncode == 1:
        raise WikiRepoError(f"wiki repo {repo} has a detached HEAD, not branch {branch!r}")
    ref, wanted = done.stdout.strip(), f"refs/heads/{branch}"
    if ref == wanted:
        return
    if head_commit(repo) is None and _commit_of(repo, wanted) is None:
        _git(repo, "symbolic-ref", "HEAD", wanted, extra_env=auth_env(None))
        return
    name = ref.removeprefix("refs/heads/")
    raise WikiRepoError(f"wiki repo {repo} is on branch {name!r}, not {branch!r}")


def fetch(repo: Path, token: str | None) -> None:
    """Fetch the branches of origin into `repo` (origin/*, dropping those the remote no longer
    has). Raises WikiRepoError with git's message when that fails."""
    done = _run(repo, "fetch", "--quiet", "--prune", "origin", extra_env=auth_env(token))
    if done.returncode != 0:
        raise WikiRepoError(f"git fetch failed: {_message(done)}")


def merge_remote(repo: Path, branch: str) -> str:
    """Merge origin/`branch` (as last fetched) into the current branch of `repo`: "no remote
    branch" when there is none, else "up to date" or "merged" (a fast-forward too). A conflict
    aborts the merge, leaving the tree as before, and raises WikiRepoError naming the files; so
    does a merge left unfinished in `repo`, which stays as it is. Any other failure raises
    WikiRepoError with git's message."""
    files = _unfinished_merge(repo)
    if files is not None:
        raise _conflict(repo, branch, files)
    if remote_commit(repo, branch) is None:
        return "no remote branch"
    before = head_commit(repo)
    # --ff: a fast-forward when possible, a merge commit otherwise, whatever merge.ff says.
    done = _local(repo, "merge", "--ff", "--no-edit", f"origin/{branch}")
    if done.returncode != 0:
        files = _unfinished_merge(repo)
        if files is None:
            # Refused before merging (unrelated histories, local changes in the way).
            raise WikiRepoError(f"git merge failed: {_message(done)}")
        abort = _local(repo, "merge", "--abort")
        if abort.returncode != 0:
            raise WikiRepoError(
                f"merging origin/{branch} failed (conflict in {_names(files)}) and git merge "
                f"--abort failed: {_message(abort)}; resolve it in {repo} by hand")
        if not files:
            # Stopped without a conflict (a hook refused the merge commit).
            raise WikiRepoError(f"git merge failed: {_message(done)}")
        raise _conflict(repo, branch, files)
    return "up to date" if head_commit(repo) == before else "merged"


def head_commit(repo: Path) -> str | None:
    """The commit `HEAD` of `repo` points at; None before the first commit."""
    return _commit_of(repo, "HEAD")


def remote_commit(repo: Path, branch: str) -> str | None:
    """The commit of origin/`branch` as last fetched; None when there is no such branch."""
    return _commit_of(repo, f"origin/{branch}")


def differs(repo: Path, branch: str) -> bool:
    """Whether the tree of `HEAD` differs from that of origin/`branch`: the content, not the
    commits (after a squash-merged pull request HEAD is commits ahead with the same tree). True
    without the remote branch, False without a commit."""
    if head_commit(repo) is None:
        return False
    if remote_commit(repo, branch) is None:
        return True
    done = _local(repo, "diff", "--quiet", f"origin/{branch}", "HEAD", "--")
    if done.returncode not in (0, 1):
        raise WikiRepoError(f"git diff failed: {_message(done)}")
    return done.returncode == 1


def commit_pending(repo: Path, message: str) -> bool:
    """Commit the WIKI_PATHS changed in `repo` (what an aborted run left) like commit_all; False
    when nothing changed. Raises WikiRepoError while a merge is unfinished, before staging
    anything: staging would mark the conflicts resolved, their markers in the files."""
    files = _unfinished_merge(repo)
    if files is not None:
        detail = f" (conflict in {_names(files)})" if files else ""
        raise WikiRepoError(f"wiki repo {repo} has an unfinished merge{detail}; "
                            f"resolve it by hand")
    return commit_all(repo, message, extra_env=auth_env(None))


def push(repo: Path, ref: str, token: str | None, *, force: bool = False) -> Pushed:
    """Push `HEAD` of `repo` to the branch `ref` of origin, with `force` over a history that
    does not contain the remote's. A refused or failed push is Pushed(ok=False) with git's
    report; the caller decides what follows."""
    done = _run(repo, "push", *(["--force"] if force else []), "origin",
                f"HEAD:refs/heads/{ref}", extra_env=auth_env(token))
    return Pushed(ok=done.returncode == 0, stderr=done.stderr.strip())


def _commit_of(repo: Path, rev: str) -> str | None:
    """The commit `rev` names in `repo`, or None when it names none. Raises WikiRepoError when
    git fails otherwise (no repo)."""
    done = _local(repo, "rev-parse", "-q", "--verify", f"{rev}^{{commit}}")
    if done.returncode == 0:
        return done.stdout.strip()
    if done.returncode == 1:
        return None
    raise WikiRepoError(f"git rev-parse failed: {_message(done)}")


def _unfinished_merge(repo: Path) -> list[str] | None:
    """None unless `repo` is in the middle of a merge or has unmerged files; then the files with
    a conflict, in git's order ([] when all were resolved but the merge is not committed)."""
    merging = _local(repo, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0
    names = _git(repo, "diff", "--name-only", "-z", "--diff-filter=U",
                 extra_env=auth_env(None)).stdout.split("\0")
    files = [name for name in names if name]
    return files if merging or files else None


def _names(files: list[str]) -> str:
    return ", ".join(files) or "an unfinished merge"


def _conflict(repo: Path, branch: str, files: list[str]) -> WikiRepoError:
    return WikiRepoError(f"merging origin/{branch} failed (conflict in {_names(files)}); "
                         f"resolve it in {repo} by hand")


def _local(repo: Path, *args: str):
    """git `args` in `repo` with auth_env(None): a command that needs no token."""
    return _run(repo, *args, extra_env=auth_env(None))


def _message(done) -> str:
    """git's message of a failed command: its stderr, else its stdout."""
    return done.stderr.strip() or done.stdout.strip()
