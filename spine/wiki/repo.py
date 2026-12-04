"""The wiki's git repo (v2-wiki-team-app-design §5.5, §5.5.3): check that a path is the top of a git
work tree, write files atomically, and commit the paths spine writes, once per run (one chat file
alone: commit_file, for `spine wiki edit` and a hand edit a run is to rewrite). Local only:
fetch, merge and push are spine/wiki/remote.py. git runs as spine/wiki/git.py runs it, without the
variables that would point it at another repo or change how it reads pathspecs, so `-C <repo>`
really means that repo and WIKI_PATHS mean what they say."""
from __future__ import annotations

import itertools
import os
import re
from collections.abc import Collection, Sequence
from pathlib import Path

from spine.fsio import replace_atomically
from spine.messages import CodedError
from spine.wiki import git
from spine.wiki.git import WikiRepoError

# What spine writes and commits, as git pathspecs: the chat files and year lists (only `*.md`
# below chats/, not a stray .DS_Store or swap file there; commit_all leaves out a chat file that
# is not spine's), the page data (only `*.json` below _meta/pages/; write_file's temp files end in
# `.tmp`), where the topic pages lie (_meta/paths.toml) and the generated files; never
# topics.toml or a page of the user's, even when the user staged them. The topic pages lie in
# free folders: commit_all takes them from its caller.
WIKI_PATHS = (":(glob)chats/**/*.md", "README.md", "INDEX.md", "_meta/mapping.toml",
              "_meta/review.md", "_meta/candidates.md", ":(glob)_meta/pages/**/*.json",
              "_meta/paths.toml", "SCHEMA.md", "wiki-schema.toml")
# The chat files of WIKI_PATHS, and a year list among them (spine's, without an `author`).
_CHATS = ":(glob)chats/**/*.md"
_YEAR_LIST = re.compile(r"chats/[0-9]{4}/README\.md")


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


def owned(path: Path, *, repo: Path) -> bool:
    """Whether Spine may write `path` in the working copy `repo`: the file is missing or Spine's
    own (see authors.owned_by_spine)."""
    # Imported here: chatfile imports this module.
    from spine.wiki.authors import owned_by_spine
    if not os.path.lexists(path):
        return True
    return owned_by_spine(read_wiki_file(repo, path))


def may_change(path: Path, *, repo: Path) -> bool:
    """Whether Spine may write or delete `path` in the working copy `repo`: `owned`, where a
    file that cannot be read (a link, no UTF-8, an OSError) is not Spine's either, so the caller
    leaves it and names it instead of failing."""
    try:
        return owned(path, repo=repo)
    except (OSError, UnicodeDecodeError):
        return False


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


def commit_all(repo: Path, message: str, *, author: git.Author | None = None,
               pages: Collection[str] = (), own: Collection[str] = ()) -> bool:
    """Stage and commit the WIKI_PATHS present in `repo` (new, changed and deleted files), the
    topic pages `pages` (paths relative to `repo`, taken literally: those of _meta/paths.toml,
    and those deleted or moved away in this run) and spine's own files `own` that are no
    Markdown (paths relative to `repo`, taken literally: the instance's facts file
    `_facts/<instance>.json`, which only this instance writes) as one commit with `message`;
    False, without a commit, when nothing changed. Only spine's files: a chat file below chats/
    (but a year list) or a page of `pages` goes in when it is gone or spine's (may_change), so a
    file a person adopted (its `author` names them) is never committed, also not while the
    person's change is uncommitted or staged; a file of `own` has no `author` and always goes
    in. Every git command names these pathspecs, so whatever else the user
    staged (topics.toml) stays staged and out of the commit. A pathspec is present when the
    index tracks a file it matches (so files deleted by hand are committed too) or the working
    tree has an untracked, not ignored one, as `git ls-files` finds (one call per wiki path, one
    for all of `pages` and `own`); one without (an empty folder, chats/ with only ignored files or only
    chat files not spine's) is left out, since `git add -- <it>` would fail. Raises
    WikiRepoError when git fails or a wiki folder or file is in another letter case
    (check_case), before anything is staged. `author` (git.Author: spine.toml's `author`,
    `author_email`) is the commit's author, as for every commit helper here; None leaves git's
    identity."""
    check_case(repo)
    theirs = _theirs(repo)
    paths = _present(repo, theirs, checked=True)
    paths += _known(repo, [*(page for page in sorted(set(pages)) if _spines(repo, page)),
                           *sorted(set(own) - set(pages))])
    if not paths:
        return False
    return commit_paths(repo, [*paths, *theirs], message, author=author)


def _spines(repo: Path, name: str) -> bool:
    """Whether spine may commit the file `name` (relative to `repo`): it is gone, or spine's."""
    return may_change(Path(repo) / name, repo=Path(repo))


def _known(repo: Path, names: Sequence[str]) -> list[str]:
    """The `names` (relative to `repo`) as literal pathspecs, those git knows: tracked (deleted
    by hand too) or untracked and not ignored; one `git ls-files` for all of them."""
    if not names:
        return []
    specs = [f":(literal){name}" for name in names]
    listed = set(git.output(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard",
                            "--", *specs).split("\0"))
    return [spec for name, spec in zip(names, specs, strict=True) if name in listed]


def _theirs(repo: Path) -> list[str]:
    """The pathspecs that keep the changed chat files that are not spine's (but a year list) out
    of a commit: `:(exclude,literal)<path>` for each one `git status` names (changed, staged or
    untracked) whose file is there and not spine's (may_change)."""
    entries = git.output(repo, "status", "--porcelain", "-z", "--untracked-files=all",
                         "--no-renames", "--", _CHATS).split("\0")
    names = sorted({entry[3:] for entry in entries if len(entry) > 3})
    return [f":(exclude,literal){name}" for name in names
            if not _YEAR_LIST.fullmatch(name) and os.path.lexists(Path(repo) / name)
            and not _spines(repo, name)]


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
    commit_all it takes what spine never commits too (topics.toml, the user's pages): the
    restore of a backup records the whole state. Raises WikiRepoError when git fails (no
    committer identity included)."""
    git.output(repo, "add", "-A")
    done = git.run(repo, "diff", "--cached", "--quiet")
    if done.returncode == 0:
        return False
    if done.returncode != 1:
        raise git.error(done)
    git.output(repo, "commit", "-q", "-m", message, author=author)
    return True


def _present(repo, exclude: Sequence[str] = (), *, checked: bool = False) -> list[str]:
    """The WIKI_PATHS, in their order, that match a file the index of `repo` tracks or an
    untracked one that git does not ignore, but those the pathspecs `exclude` (`:(exclude…)`)
    leave out: a `git ls-files` per path, so git itself decides what a pathspec matches. First
    check_case (unless the caller did: `checked`): a wiki folder or file in another letter case
    raises WikiRepoError."""
    if not checked:
        check_case(repo)
    return [spec for spec in WIKI_PATHS
            if git.output(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard",
                          "--", spec, *exclude)]


def check_case(repo) -> None:
    """Raise WrongCase `'<found>' differs from '<expected>' only in case; rename it` when a
    folder or file of the literal start of a wiki path (chats, _meta, _meta/pages and the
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
