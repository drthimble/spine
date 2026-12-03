"""`spine wiki init` (v2-lokale-app-architektur-design §6, item 4): clone the forge repository of a
wiki into its repo, on its branch; a wiki without a forge gets a fresh git repository
(init_local_wiki). The token reaches git only in its environment (spine/wiki/git.py), never in the
remote URL, `.git/config` or a message. An existing repo that is a clone of the repository (without
a forge: any git repository) is left as it is; anything else in its place is refused, untouched.
A working copy with files of the format before the page model (old_format_file) gets no settings:
such a wiki is deleted and set up anew."""
from __future__ import annotations

import os
import re
import secrets
import shutil
from pathlib import Path

from spine.wiki import git
from spine.wiki.chatfile import READ_ERRORS, parse_front_matter
from spine.wiki.forge import Forge, token_hint
from spine.wiki.git import WikiRepoError
from spine.wiki.remote import auth_refused, check_origin
from spine.wiki.repo import check_repo, read_wiki_file

# The identity a new wiki without a forge gets when git finds none (init_local_wiki).
LOCAL_NAME, LOCAL_EMAIL = "spine", "spine@localhost"
# How many of the repository's branches missing_branch_message names before "…".
_BRANCHES_SHOWN = 10
# git's words when the forge shows no repository at the URL (HTTP 404): its own
# "repository '<url>' not found", or a forge's "Repository not found" (a `remote:` line).
_NOT_FOUND = re.compile(r"repository '.*' not found|Repository not found")


def init_wiki(repo: Path, clone_url: str, forge: Forge, branch: str, token: str | None, *,
              token_source: str = "") -> str:
    """Clone `clone_url` (the wiki connection's, the repository of `forge`; <full_name> its whole
    path: owner/repo, or group/subgroup/project on GitLab) into `repo` and put it on `branch`:
    "cloned". `repo` already there (a folder, a file, a link) is "present" when it is the top of
    a git work tree whose origin is exactly `clone_url` (check_origin), and nothing changes;
    else a WikiRepoError `wiki repo <repo> exists but is not a clone of <full_name> (its origin
    must be <clone_url>)`.
    The clone goes into a temp folder `.<name>.init-<random>` beside `repo` (missing parent
    folders are made), with core.autocrlf false from the start (no checkout rewrites line
    endings), and `token` in git's environment (spine/wiki/git.py). A clone the forge refuses is a
    WikiRepoError that says why (_clone_failure; `token_source`, "token_env NAME" or
    "token_file PATH", names the token there, "" says none is configured). On `branch` then:
    the forge's branch checked out (tracking origin/<branch>); an empty project's unborn HEAD
    pointed at it; a project with commits but without the branch is a WikiRepoError with
    missing_branch_message (the clone's branches, origin/HEAD left out). Only then is the temp
    folder renamed to `repo`; on any failure it is removed. Any other failing git command is a WikiRepoError
    with git's message; no message ever holds the token. A failing file operation is an
    OSError. A relative `repo` is taken against the current folder.
    """
    # Absolute: git clones from inside the parent folder, where a relative temp path would land
    # one level too deep (and be left behind).
    repo = Path(repo).absolute()
    full_name = forge.full_name
    if os.path.lexists(repo):
        try:
            check_repo(repo)
            check_origin(repo, clone_url)
        except WikiRepoError:
            raise WikiRepoError(f"wiki repo {repo} exists but is not a clone of {full_name} (its "
                                f"origin must be {clone_url})") from None
        return "present"
    repo.parent.mkdir(parents=True, exist_ok=True)
    temp = repo.parent / f".{repo.name}.init-{secrets.token_hex(4)}"
    try:
        done = git.run(repo.parent, "clone", "--quiet", "--config", "core.autocrlf=false",
                       clone_url, str(temp), token=token)
        if done.returncode != 0:
            raise WikiRepoError(_clone_failure(git.message(done), full_name, token_source))
        _on_branch(temp, branch)
        os.rename(temp, repo)
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise
    return "cloned"


def init_local_wiki(repo: Path) -> str:
    """Make `repo`, the repo of a wiki without a forge, a git repository: "created" (missing
    parent folders are made; core.autocrlf false, as in a clone; when git cannot resolve a
    committer identity there, the repo's own user.name LOCAL_NAME and user.email LOCAL_EMAIL, so
    the wiki's commits work). `repo` already there (a folder, a file, a link) is "present" when
    it is the top of a git work tree (check_repo), and nothing changes; else a WikiRepoError
    `wiki repo <repo> exists but is not a git repository`. A failing git command is a
    WikiRepoError with git's message (`repo` is then removed again), a failing file operation an
    OSError."""
    repo = Path(repo)
    if os.path.lexists(repo):
        try:
            check_repo(repo)
        except WikiRepoError:
            raise WikiRepoError(f"wiki repo {repo} exists but is not a git repository") from None
        return "present"
    repo.mkdir(parents=True)
    try:
        git.output(repo, "init", "--quiet")
        git.output(repo, "config", "core.autocrlf", "false")
        # Where git finds no identity (no user.email, a host without a domain), every commit
        # of the wiki would fail: the repo gets one of its own (never the global config). Run
        # in the environment the wiki's commits run in (spine/wiki/git.py).
        if git.run(repo, "var", "GIT_COMMITTER_IDENT").returncode != 0:
            git.output(repo, "config", "user.name", LOCAL_NAME)
            git.output(repo, "config", "user.email", LOCAL_EMAIL)
    except BaseException:
        # Not left half set up, which the next call would refuse (parent folders stay).
        shutil.rmtree(repo, ignore_errors=True)
        raise
    return "created"


def old_format_file(repo: Path) -> str | None:
    """The first file of the format before the page model in the working copy `repo`, by path
    (relative, with `/`): a `chats/**.md` or `pages/**.md` whose front matter has a `type` line
    and no `author`. None without one. A file that cannot be read or has no front matter is no
    such file. Spine would never touch such a file again (no `author`: a person's), so `spine
    wiki init` writes no settings into a working copy that holds one."""
    repo = Path(repo)
    for folder in ("chats", "pages"):
        for file in sorted((repo / folder).glob("**/*.md")):
            try:
                front = parse_front_matter(read_wiki_file(repo, file))
            except READ_ERRORS:
                continue
            if "type" in front and "author" not in front:
                return file.relative_to(repo).as_posix()
    return None


def _on_branch(clone: Path, branch: str) -> None:
    """Put the fresh `clone` on `branch` (see init_wiki)."""
    remote = f"refs/remotes/origin/{branch}"
    if git.run(clone, "rev-parse", "-q", "--verify", f"{remote}^{{commit}}").returncode == 0:
        # -B: the clone may already have the branch (the forge's default one), at the same commit.
        git.output(clone, "checkout", "-q", "-B", branch, "--track", f"origin/{branch}")
        return
    if git.output(clone, "rev-list", "-n", "1", "--all").strip():
        prefix = "refs/remotes/origin/"
        refs = git.output(clone, "for-each-ref", "--format=%(refname)", prefix).splitlines()
        # origin/HEAD is no branch: it names the forge's default one.
        branches = [ref.removeprefix(prefix) for ref in refs if ref != f"{prefix}HEAD"]
        raise WikiRepoError(missing_branch_message(branch, branches))
    git.output(clone, "symbolic-ref", "HEAD", f"refs/heads/{branch}")


def missing_branch_message(branch: str, branches: list[str]) -> str:
    """The message for a repository with commits but without `branch`: `the repository has
    commits but no branch '<branch>' (its branches: <branches>); set branch to one of them,
    create '<branch>' in the forge, or use an empty repository`, the branch names sorted, the
    first _BRANCHES_SHOWN of them and then "…". Without `branches` (the commits only under tags)
    neither the list nor the advice to pick one of them."""
    names = sorted(branches)
    if not names:
        return (f"the repository has commits but no branch {branch!r}; create {branch!r} in the "
                f"forge, or use an empty repository")
    shown = ", ".join(names[:_BRANCHES_SHOWN]) + (", …" if len(names) > _BRANCHES_SHOWN else "")
    return (f"the repository has commits but no branch {branch!r} (its branches: {shown}); set "
            f"branch to one of them, create {branch!r} in the forge, or use an empty repository")


def _clone_failure(message: str, full_name: str, token_source: str) -> str:
    """The WikiRepoError's message for a clone that failed with git's `message`. The forge
    refusing the token (remote.auth_refused) is `the forge refused access to <full_name>: the
    token is invalid or lacks read and write access to this repository`, without a token (no
    `token_source`) `the forge refused anonymous access to <full_name>`; the forge showing none
    (_NOT_FOUND) `the forge shows no repository <full_name>: it does not exist, or the token
    cannot see it`; each with the hint at the token (forge.token_hint) in parentheses and git's
    last line behind (`; git: <line>`). Any other failure is `git clone failed: <message>`."""
    if auth_refused(message) and token_source:
        reason = (f"the forge refused access to {full_name}: the token is invalid or lacks read "
                  f"and write access to this repository")
    elif auth_refused(message):
        reason = f"the forge refused anonymous access to {full_name}"
    elif _NOT_FOUND.search(message):
        reason = (f"the forge shows no repository {full_name}: it does not exist, or the token "
                  f"cannot see it")
    else:
        return f"git clone failed: {message}"
    return f"{reason} ({token_hint(token_source)}); git: {message.splitlines()[-1]}"

