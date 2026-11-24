"""The wiki's git repo (v2-wiki-team-app-design §5.5, §5.5.3): check that a path is the top of a git
work tree, write files atomically, and commit the paths spine writes, once per run (one chat file
alone: commit_file, for `spine wiki edit` and a hand edit a run is to rewrite). Local only:
fetch, merge and push are spine/wiki/remote.py. git runs as spine/wiki/git.py runs it, without the
variables that would point it at another repo or change how it reads pathspecs, so `-C <repo>`
really means that repo and WIKI_PATHS mean what they say."""
from __future__ import annotations

import functools
import itertools
import os
import re
from collections.abc import Sequence
from pathlib import Path

from spine.fsio import replace_atomically
from spine.messages import CodedError
from spine.wiki import git
from spine.wiki.git import WikiRepoError

# What spine writes and commits, as git pathspecs: the chat files and year lists (only `*.md`
# below chats/, not a stray .DS_Store or swap file there), the pages and their page data (only
# `*.md` below pages/, `*.json` below _meta/pages/; write_file's temp files end in `.tmp`) and the
# generated files; never topics.toml or notes/, even when the user staged them.
WIKI_PATHS = (":(glob)chats/**/*.md", "README.md", "INDEX.md", "_meta/mapping.toml",
              "_meta/review.md", ":(glob)pages/**/*.md", ":(glob)_meta/pages/**/*.json",
              "SCHEMA.md", "wiki-schema.toml")


class MissingWorkingCopy(CodedError, WikiRepoError):
    """check_repo's refusal of a wiki repo that does not exist: the coded message
    `wiki.no_working_copy` (`wiki repo <path> does not exist (run spine wiki init)`), as `spine
    wiki init` clones a wiki's forge repo into it or makes it a git repository. Coded, so the
    app's run panel can point at its button for that wherever the message ends up."""

    def __init__(self, path: str | Path) -> None:
        super().__init__("wiki.no_working_copy", path=path)


# Why refuse_linked refused a file: the whole message, never with the file's content or target.
LINKED_FILE = "it is a symbolic link or lies outside the working copy"


class WrongCase(CodedError, WikiRepoError):
    """check_case's refusal of a wiki folder or file in another letter case: the coded message
    `wiki.case` (`'<found>' differs from '<expected>' only in case; rename it`)."""

    def __init__(self, found: str, expected: str) -> None:
        super().__init__("wiki.case", found=found, expected=expected)


class LinkedFileError(OSError):
    """A file of a wiki working copy refused by refuse_linked, unread and unwritten. An OSError,
    so every caller reports it as a file that cannot be read or written; its strerror is
    LINKED_FILE alone, never content or a link target; str() puts the file's path relative to
    the working copy in front when one is given (`name`)."""

    def __init__(self, name: str | None = None) -> None:
        super().__init__(None, LINKED_FILE, name)

    def __str__(self) -> str:
        return LINKED_FILE if self.filename is None else f"{self.filename}: {LINKED_FILE}"


def refuse_linked(repo: Path, path: Path, *, name: bool = False) -> None:
    """Raise LinkedFileError when the file `path` (below the working copy `repo`, as `repo /
    relative`) must not be read: it, or a folder between it and `repo`, is a symbolic link
    (dangling too), or it resolves outside `repo`. Wikis are shared: a colleague with push rights
    could commit `_meta/topics.toml -> ../../secrets/wiki-token`; git checks the link out, and
    its target's content would reach the LLM prompt, a message or a pushed file. Every read of a
    file a person may edit in a working copy calls this first, so such a file is never opened;
    so does every write and removal (write_file), so none lands in a link's target. A missing
    file passes (a read then raises FileNotFoundError as before). With `name`, the error's str()
    names the file (relative to `repo`): for a write, whose callers name no file."""
    repo, path = Path(repo), Path(path)
    if first_link(repo, path) is not None or (
            path.exists() and not path.resolve().is_relative_to(repo.resolve())):
        raise LinkedFileError(path.relative_to(repo).as_posix() if name else None)


def first_link(repo: Path, path: Path) -> str | None:
    """The first symbolic link on the way from the working copy `repo` to `path` (below it), the
    folders from the top down and then `path` itself, relative to `repo` with `/`; None without
    one. Names what refuse_linked refused without a name from the link's target: a linked folder
    stands for every file found in it."""
    repo, relative = Path(repo), Path(path).relative_to(repo)
    for part in (*reversed(relative.parents[:-1]), relative):
        if (repo / part).is_symlink():
            return part.as_posix()
    return None


def read_wiki_file(repo: Path, path: Path) -> str:
    """The text of the file `path` in the working copy `repo`, its bytes decoded as UTF-8 (so
    CRLF stays), after refuse_linked: a symbolic link or a file outside `repo` raises
    LinkedFileError, unread. Raises what reading and decoding raise."""
    refuse_linked(repo, path)
    return Path(path).read_bytes().decode("utf-8")


def check_repo(path: str | Path) -> Path:
    """The resolved path of the wiki repo `path`, which must be the top of a git work tree (not
    a folder inside one: a commit there would land in the other repo). Raises WikiRepoError
    otherwise, or when git is missing: a missing repo is MissingWorkingCopy (`wiki repo <path>
    does not exist (run spine wiki init)`); a dangling link is not missing (`spine wiki init`
    refuses it), it is `… does not exist (git init or clone it first)`."""
    if not os.path.lexists(path):
        raise MissingWorkingCopy(path)
    if not Path(path).exists():
        raise WikiRepoError(f"wiki repo {path} does not exist (git init or clone it first)")
    done = git.run(path, "rev-parse", "--show-toplevel")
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


def write_file(path: Path, text: str, *, repo: Path) -> bool:
    """Write `text` (UTF-8) to `path` in the working copy `repo`, as write_bytes_file does."""
    return write_bytes_file(path, text.encode("utf-8"), repo=repo)


def write_bytes_file(path: Path, data: bytes, *, repo: Path) -> bool:
    """Write `data` to `path` in the working copy `repo`, making missing folders: into a temp
    file in the same folder, then `os.replace`, so a reader or an aborted run never sees a
    half-written file. A `path` that is a symbolic link, lies in a linked folder or outside `repo`
    raises LinkedFileError naming it (refuse_linked), before anything is read or written.
    False, without writing, when the file already holds exactly these bytes. A file that is
    replaced keeps its mode; a new one gets the mode the umask gives. When writing fails, the old
    file stays as it was, no temp file is left, and the error propagates."""
    path = Path(path)
    refuse_linked(repo, path, name=True)
    try:
        if path.read_bytes() == data:
            return False
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    # Its temp file is not `*.md`: one left by a killed process is no chat file, never committed.
    # Not following: a link planted after refuse_linked is replaced, never written through.
    replace_atomically(path, lambda temp: temp.write_bytes(data), follow_symlinks=False)
    return True


def commit_all(repo: Path, message: str, *, author: git.Author | None = None) -> bool:
    """Stage and commit the WIKI_PATHS present in `repo` (new, changed and deleted files) as one
    commit with `message`; False, without a commit, when nothing changed. Every git command names
    these pathspecs, so whatever else the user staged (topics.toml) stays staged and out of the
    commit. A pathspec is present when the index tracks a file it matches (so files deleted by
    hand are committed too) or the working tree has an untracked, not ignored one, as one
    `git ls-files` over all of them finds; one without (an empty folder, chats/ with only ignored
    files) is left out, since `git commit -- <it>` would fail. Raises WikiRepoError when git
    fails or a wiki folder or file is in another letter case (check_case), before anything is
    staged. `author` (git.Author: spine.toml's `author`, `author_email`) is the commit's author,
    as for every commit helper here; None leaves git's identity."""
    paths = _present(repo)
    if not paths:
        return False
    return commit_paths(repo, paths, message, author=author)


def commit_file(repo: Path, name: str, message: str, *,
                author: git.Author | None = None) -> bool:
    """Commit the one file `name` (relative to `repo`) as it is in the working tree (new,
    changed, staged or deleted) with `message`, as commit_paths does: nothing else staged or
    changed goes into the commit. Its name is taken literally (`:(literal)`), so a `*` or `[` in
    it is no wildcard. False, without a commit, when the file does not differ from HEAD. First
    check_case: in a `Chats/` the file would be committed under no name and nothing said, so a
    wiki folder or file in another letter case raises WrongCase, before anything is staged."""
    check_case(repo)
    return commit_paths(repo, [f":(literal){Path(name).as_posix()}"], message, author=author)


def commit_paths(repo: Path, pathspecs: Sequence[str], message: str, *,
                 author: git.Author | None = None) -> bool:
    """Stage the git `pathspecs` in `repo` (`git add -A`: new, changed and deleted files) and
    commit exactly them as one commit with `message`; False, without a commit, when they hold
    nothing that differs from HEAD. Every git command names the pathspecs, so whatever else the
    user staged or changed stays as it is and out of the commit. Each pathspec must match a file
    the index tracks or an untracked one (`git add` fails on one that matches none). Raises
    ValueError without a pathspec (`git add -A --` without one would stage the whole work tree)
    and WikiRepoError when git fails (no committer identity, a hook that refuses the commit)."""
    if not pathspecs:
        raise ValueError("commit_paths needs at least one pathspec")
    git.output(repo, "add", "-A", "--", *pathspecs)
    done = git.run(repo, "diff", "--cached", "--quiet", "--", *pathspecs)
    if done.returncode == 0:
        return False
    if done.returncode != 1:
        raise git.error(done)
    git.output(repo, "commit", "-q", "-m", message, "--", *pathspecs, author=author)
    return True


def commit_everything(repo: Path, message: str, *, author: git.Author | None = None) -> bool:
    """Stage everything in the working copy `repo` (`git add -A`: new, changed and deleted
    files, ignored ones left out) and commit it as one commit with `message`; False, without a
    commit, when nothing differs from HEAD (or, without commits yet, nothing is there). Unlike
    commit_all it takes what spine never commits too (topics.toml, notes/): the restore of a
    backup records the whole state. Raises WikiRepoError when git fails (no committer identity
    included)."""
    git.output(repo, "add", "-A")
    done = git.run(repo, "diff", "--cached", "--quiet")
    if done.returncode == 0:
        return False
    if done.returncode != 1:
        raise git.error(done)
    git.output(repo, "commit", "-q", "-m", message, author=author)
    return True


def _present(repo) -> list[str]:
    """The WIKI_PATHS, in their order, that match a file the index of `repo` tracks or an
    untracked one that git does not ignore: one `git ls-files` over all of them (`-z`: names
    unquoted, umlauts included), each listed file matched to the paths by _matches. First
    check_case: a wiki folder or file in another letter case raises WikiRepoError."""
    check_case(repo)
    listed = git.output(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard",
                        "--", *WIKI_PATHS).split("\0")
    files = [file for file in listed if file]
    return [spec for spec in WIKI_PATHS if any(_matches(spec, file) for file in files)]


def check_case(repo) -> None:
    """Raise WrongCase `'<found>' differs from '<expected>' only in case; rename it` when a
    folder or file of the literal start of a wiki path (chats, pages, _meta, _meta/pages and the
    generated files) is found in `repo` under another letter case. On a case-insensitive file
    system (macOS) a `Chats/` takes the files spine writes below chats/, but `git ls-files`
    reads the wiki paths case-sensitively and would list none of them: they would stay
    uncommitted without a word. On a case-sensitive one `chats` does not exist then."""
    for spec in WIKI_PATHS:
        parts = spec.removeprefix(":(glob)").split("/")
        literal = list(itertools.takewhile(lambda part: "*" not in part, parts))
        folder = Path(repo)
        for depth, name in enumerate(literal):
            path = folder / name
            if not os.path.lexists(path):
                break
            names = os.listdir(folder)
            if name not in names:
                found = next((entry for entry in names if entry.casefold() == name.casefold()),
                             name)
                expected = "/".join(literal[:depth + 1])
                raise WrongCase("/".join([*literal[:depth], found]), expected)
            if not path.is_dir():
                break
            folder = path


def _matches(pathspec: str, path: str) -> bool:
    """Whether `path` (relative to the repo, as `git ls-files` names it) belongs to `pathspec`
    as git decides it: a literal pathspec matches itself and everything below it; a `:(glob)`
    one the whole path, `**/` standing for zero or more folders and `*` for any characters but
    `/`, everything else literal. Raises ValueError on the forms it would decide otherwise than
    git (WIKI_PATHS has none of them): any other magic; `?`, `[` or `\\` in a `:(glob)`
    pathspec, a `**` there that is not `**/` at the start or after a `/` (a trailing `/**`
    too), and one without `*` (git takes it like a literal one); any of `*?[\\` in a literal
    pathspec (git reads them as wildcards there); and a pathspec ending in `/`."""
    return _pathspec_regex(pathspec).fullmatch(path) is not None


@functools.cache
def _pathspec_regex(pathspec: str) -> re.Pattern[str]:
    """The regex of _matches for `pathspec`, made once per pathspec."""
    if pathspec.endswith("/"):
        raise ValueError(f"a pathspec ending in / is not supported: {pathspec}")
    if pathspec.startswith(":(glob)"):
        glob = pathspec.removeprefix(":(glob)")
        if any(char in glob for char in "?[\\"):
            raise ValueError(f"glob pathspec with ?, [ or \\ is not supported: {pathspec}")
        if "*" not in glob:
            raise ValueError(f"glob pathspec without * is not supported: {pathspec}")
        if "**" in re.sub(r"(?:^|(?<=/))\*\*/", "", glob):
            raise ValueError(f"glob pathspec with ** other than a whole folder is not supported:"
                             f" {pathspec}")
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

