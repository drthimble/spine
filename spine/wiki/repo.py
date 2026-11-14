"""The wiki's git repo (spec §5.5, §5.5.3): check that a path is the top of a git work tree,
write files atomically, and commit the paths spine writes, once per run. Local only: fetch,
merge and push are spine/wiki/remote.py. git runs as the command line through subprocess,
without the variables that would point it at another repo or change how it reads pathspecs, so
`-C <repo>` really means that repo and WIKI_PATHS mean what they say."""
from __future__ import annotations

import functools
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path

# What spine writes and commits, as git pathspecs: the chat files and year lists (only `*.md`
# below chats/, not a stray .DS_Store or swap file there), the pages and their page data (only
# `*.md` below pages/, `*.json` below _meta/pages/; write_file's temp files end in `.tmp`) and the
# generated files; never topics.toml or notes/, even when the user staged them.
WIKI_PATHS = (":(glob)chats/**/*.md", "README.md", "_meta/mapping.toml", "_meta/review.md",
              ":(glob)pages/**/*.md", ":(glob)_meta/pages/**/*.json", "SCHEMA.md",
              "wiki-schema.toml")

# Variables removed from git's environment: those that would point it at another repo, work tree
# or index than `-C <repo>`, and those that change how it reads pathspecs (literal would take
# `:(glob)chats/**/*.md` as a file name and never commit a chat file).
_IGNORED_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_LITERAL_PATHSPECS",
                "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS")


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
    # samefile: on a case-insensitive file system (macOS) git names the top in the case it is
    # stored in, which need not be the case of `path`.
    if Path(top).resolve() != resolved and not Path(top).samefile(resolved):
        raise WikiRepoError(
            f"wiki repo {path} is not the top of a git work tree (it lies inside {top})")
    return resolved


def write_file(path: Path, text: str) -> bool:
    """Write `text` (UTF-8) to `path`, making missing folders: into a temp file in the same
    folder, then `os.replace`, so a reader or an aborted run never sees a half-written file.
    False, without writing, when the file already holds exactly this text. A file that is
    replaced keeps its mode; a new one gets the mode the umask gives. When writing fails, the old
    file stays as it was, no temp file is left, and the error propagates."""
    path = Path(path)
    data = text.encode("utf-8")
    try:
        if path.read_bytes() == data:
            return False
        mode = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        mode = 0o666 & ~_umask()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Not `*.md`: a temp file left by a killed process is no chat file and never committed.
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
        os.chmod(temp, mode)               # mkstemp makes the file private (0600)
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise
    return True


def commit_all(repo: Path, message: str, *, extra_env: dict[str, str] | None = None) -> bool:
    """Stage and commit the WIKI_PATHS present in `repo` (new, changed and deleted files) as one
    commit with `message`; False, without a commit, when nothing changed. Every git command names
    these pathspecs, so whatever else the user staged (topics.toml) stays staged and out of the
    commit. A pathspec is present when the index tracks a file it matches (so files deleted by
    hand are committed too) or the working tree has an untracked, not ignored one, as one
    `git ls-files` over all of them finds; one without (an empty folder, chats/ with only ignored
    files) is left out, since `git commit -- <it>` would fail. `extra_env` goes to every git
    command (see _run). Raises WikiRepoError when git fails."""
    paths = _present(repo, extra_env)
    if not paths:
        # `git add -A --` without a path would stage the whole work tree.
        return False
    _git(repo, "add", "-A", "--", *paths, extra_env=extra_env)
    done = _run(repo, "diff", "--cached", "--quiet", "--", *paths, extra_env=extra_env)
    if done.returncode == 0:
        return False
    if done.returncode != 1:
        raise WikiRepoError(f"git diff failed: {done.stderr.strip()}")
    _git(repo, "commit", "-q", "-m", message, "--", *paths, extra_env=extra_env)
    return True


def _present(repo, extra_env: dict[str, str] | None = None) -> list[str]:
    """The WIKI_PATHS, in their order, that match a file the index of `repo` tracks or an
    untracked one that git does not ignore: one `git ls-files` over all of them (`-z`: names
    unquoted, umlauts included), each listed file matched to the paths by _matches."""
    listed = _git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--",
                  *WIKI_PATHS, extra_env=extra_env).stdout.split("\0")
    files = [file for file in listed if file]
    return [spec for spec in WIKI_PATHS if any(_matches(spec, file) for file in files)]


def _matches(pathspec: str, path: str) -> bool:
    """Whether `path` (relative to the repo, as `git ls-files` names it) belongs to `pathspec`
    as git decides it: a literal pathspec matches itself and everything below it; a `:(glob)`
    one the whole path, `**/` standing for zero or more folders and `*` for any characters but
    `/`, everything else literal. Raises ValueError on what it would not decide as git does
    (WIKI_PATHS has none of it): any other magic, `?`, `[` or `\\` in a `:(glob)` pathspec, and
    any of `*?[\\` in a literal one (git reads them as wildcards there)."""
    return _pathspec_regex(pathspec).fullmatch(path) is not None


@functools.cache
def _pathspec_regex(pathspec: str) -> re.Pattern[str]:
    """The regex of _matches for `pathspec`, made once per pathspec."""
    if pathspec.startswith(":(glob)"):
        glob = pathspec.removeprefix(":(glob)")
        if any(char in glob for char in "?[\\"):
            raise ValueError(f"glob pathspec with ?, [ or \\ is not supported: {pathspec}")
        # re.split keeps the wildcards as parts of their own; `**/` before `*`, so it wins.
        parts = re.split(r"(\*\*/|\*)", glob)
        wildcards = {"**/": "(?:[^/]+/)*", "*": "[^/]*"}
        return re.compile("".join(wildcards.get(part, re.escape(part)) for part in parts),
                          re.DOTALL)
    if pathspec.startswith(":"):
        raise ValueError(f"pathspec magic other than :(glob) is not supported: {pathspec}")
    if any(char in pathspec for char in "*?[\\"):
        raise ValueError(f"wildcards in a pathspec without :(glob) are not supported: {pathspec}")
    return re.compile(re.escape(pathspec) + "(?:/.*)?", re.DOTALL)


def _umask() -> int:
    """The process's umask (reading it means setting it; spine runs no threads)."""
    mask = os.umask(0o022)
    os.umask(mask)
    return mask


def _git(repo, *args: str,
         extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """git `args` in `repo` (with `extra_env`, see _run); raises WikiRepoError when it fails."""
    done = _run(repo, *args, extra_env=extra_env)
    if done.returncode != 0:
        raise WikiRepoError(f"git {args[0]} failed: {done.stderr.strip()}")
    return done


def _run(repo, *args: str,
         extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """git `args` in `repo`, without the variables of _IGNORED_ENV and with those of
    `extra_env` (remote.auth_env: the token's header, no prompts); raises WikiRepoError when
    there is no git on PATH."""
    env = {key: value for key, value in os.environ.items() if key not in _IGNORED_ENV}
    env.update(extra_env or {})
    try:
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                              env=env)
    except FileNotFoundError:
        raise WikiRepoError(
            "git not found on PATH (the wiki needs the git command line)") from None
