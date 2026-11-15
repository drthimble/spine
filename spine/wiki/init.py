"""`spine wiki init` (spec §6.4): clone the forge repository of a wiki into its repo, on its
branch. The token reaches git only in its environment (remote.auth_env), never in the remote
URL, `.git/config` or a message. An existing repo that is a clone of the repository is left as
it is; anything else in its place is refused, untouched."""
from __future__ import annotations

import os
import secrets
import shutil
from pathlib import Path

from spine.wiki.remote import _local, _message, _repository_of, auth_env, check_origin
from spine.wiki.repo import WikiRepoError, _run, check_repo


def clone_url(web_url: str) -> str:
    """The URL git clones the repository of `web_url` from: web_url itself (a forge serves git
    at the repository's address). The tests put a local bare repo in its place."""
    return web_url


def init_wiki(repo: Path, web_url: str, branch: str, token: str | None) -> str:
    """Clone the repository `web_url` names (owner/repo) into `repo` and put it on `branch`:
    "cloned". `repo` already there (a folder, a file, a link) is "present" when it is the top of
    a git work tree whose origin check_origin takes for owner/repo, and nothing changes; else a
    WikiRepoError `wiki repo <repo> exists but is not a clone of <owner/repo>`.
    The clone goes into a temp folder `.<name>.init-<random>` beside `repo` (missing parent
    folders are made), with core.autocrlf false from the start (no checkout rewrites line
    endings), and git's authentication from auth_env(`token`). On `branch` then: the forge's
    branch checked out (tracking origin/<branch>); an empty project's unborn HEAD pointed at it;
    a project with commits but without the branch is a WikiRepoError `the forge has no branch
    '<branch>'`. Only then is the temp folder renamed to `repo`; on any failure it is removed.
    A failing git command is a WikiRepoError with git's message, which never holds the token;
    a failing file operation an OSError. A relative `repo` is taken against the current folder.
    """
    # Absolute: git clones from inside the parent folder, where a relative temp path would land
    # one level too deep (and be left behind).
    repo = Path(repo).absolute()
    full_name = _repository_of(web_url)
    if os.path.lexists(repo):
        try:
            check_repo(repo)
            check_origin(repo, full_name)
        except WikiRepoError:
            raise WikiRepoError(
                f"wiki repo {repo} exists but is not a clone of {full_name}") from None
        return "present"
    repo.parent.mkdir(parents=True, exist_ok=True)
    temp = repo.parent / f".{repo.name}.init-{secrets.token_hex(4)}"
    try:
        done = _run(repo.parent, "clone", "--quiet", "--config", "core.autocrlf=false",
                    clone_url(web_url), str(temp), extra_env=auth_env(token))
        if done.returncode != 0:
            raise WikiRepoError(f"git clone failed: {_message(done)}")
        _on_branch(temp, branch)
        os.rename(temp, repo)
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise
    return "cloned"


def _on_branch(clone: Path, branch: str) -> None:
    """Put the fresh `clone` on `branch` (see init_wiki)."""
    remote = f"refs/remotes/origin/{branch}"
    if _local(clone, "rev-parse", "-q", "--verify", f"{remote}^{{commit}}").returncode == 0:
        # -B: the clone may already have the branch (the forge's default one), at the same commit.
        _step(clone, "checkout", "-q", "-B", branch, "--track", f"origin/{branch}")
        return
    if _step(clone, "rev-list", "-n", "1", "--all").strip():
        raise WikiRepoError(f"the forge has no branch {branch!r}")
    _step(clone, "symbolic-ref", "HEAD", f"refs/heads/{branch}")


def _step(clone: Path, *args: str) -> str:
    """git `args` in `clone` (no token): its output, or a WikiRepoError `git <cmd> failed:
    <git's message>`."""
    done = _local(clone, *args)
    if done.returncode != 0:
        raise WikiRepoError(f"git {args[0]} failed: {_message(done)}")
    return done.stdout
