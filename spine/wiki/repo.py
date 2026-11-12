"""The wiki's git repo (spec §5.5, §5.5.3): check that a path is the top of a git work tree, and
commit the paths spine writes, once per run. Local only in M2: no push, no forge. git runs as the
command line through subprocess, with GIT_DIR, GIT_WORK_TREE and GIT_INDEX_FILE removed from its
environment, so `-C <repo>` really means that repo."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

# What spine writes and commits; never topics.toml or notes/, even when the user staged them.
WIKI_PATHS = ("chats", "README.md", "_meta/mapping.toml", "_meta/review.md")

# Variables that would point git at another repo, work tree or index than `-C <repo>`.
_REDIRECTS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")


class WikiRepoError(Exception):
    """Raised on a wiki repo path that is not the top of a git work tree, a missing git, or a
    git command that failed; the message says which."""


def check_repo(path: str | Path) -> Path:
    """The resolved path of the wiki repo `path`, which must be the top of a git work tree (not
    a folder inside one: a commit there would land in the other repo). Raises WikiRepoError
    otherwise, or when git is missing."""
    if not Path(path).exists():
        raise WikiRepoError(f"wiki repo {path} does not exist (git init or clone it first)")
    done = _run(path, "rev-parse", "--show-toplevel")
    if done.returncode != 0:
        raise WikiRepoError(f"wiki repo {path} is not a git work tree (git init or clone it first)")
    top = done.stdout.strip()
    resolved = Path(path).resolve()
    if Path(top).resolve() != resolved:
        raise WikiRepoError(
            f"wiki repo {path} is not the top of a git work tree (it lies inside {top})")
    return resolved


def commit_all(repo: Path, message: str) -> bool:
    """Stage and commit the WIKI_PATHS present in `repo` (new, changed and deleted files below
    them) as one commit with `message`; False, without a commit, when nothing changed. Every git
    command names these paths, so whatever else the user staged (topics.toml) stays staged and
    out of the commit. A path is present when it has a file in the working tree or tracked files
    in the index (so files deleted by hand are committed too); an empty untracked folder is not,
    since `git commit -- <it>` would fail. Raises WikiRepoError when git fails."""
    paths = [path for path in WIKI_PATHS
             if _has_files(Path(repo) / path) or _tracked(repo, path)]
    if not paths:
        # `git add -A --` without a path would stage the whole work tree.
        return False
    _git(repo, "add", "-A", "--", *paths)
    done = _run(repo, "diff", "--cached", "--quiet", "--", *paths)
    if done.returncode == 0:
        return False
    if done.returncode != 1:
        raise WikiRepoError(f"git diff failed: {done.stderr.strip()}")
    _git(repo, "commit", "-q", "-m", message, "--", *paths)
    return True


def _has_files(path: Path) -> bool:
    """Whether `path` is a file, or a folder with a file somewhere below it."""
    if path.is_dir():
        return any(child.is_file() for child in path.rglob("*"))
    return path.is_file()


def _tracked(repo, path: str) -> bool:
    """Whether the index of `repo` holds files at or below `path`."""
    return bool(_git(repo, "ls-files", "--", path).stdout.strip())


def _git(repo, *args: str) -> subprocess.CompletedProcess:
    """git `args` in `repo`; raises WikiRepoError when it fails."""
    done = _run(repo, *args)
    if done.returncode != 0:
        raise WikiRepoError(f"git {args[0]} failed: {done.stderr.strip()}")
    return done


def _run(repo, *args: str) -> subprocess.CompletedProcess:
    """git `args` in `repo`, without the variables that would redirect it; raises WikiRepoError
    when there is no git on PATH."""
    env = {key: value for key, value in os.environ.items() if key not in _REDIRECTS}
    try:
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                              env=env)
    except FileNotFoundError:
        raise WikiRepoError(
            "git not found on PATH (the wiki needs the git command line)") from None
