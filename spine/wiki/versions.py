"""A chat file's earlier versions from the home wiki's git history, for the chat page: one
`git log --follow` of the file, then each commit's text of it (`git show`), read anew each time
the page is rendered (no cache, no state). Reads the repo, never writes to it."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from spine.wiki import git
from spine.wiki.chatfile import FrontMatterError, chat_file_body

# What `git log` writes per commit: a record separator, then hash, committer date (strict ISO
# 8601) and subject, split by a unit separator; --name-status adds how the commit changed the
# file and its path(s) in that commit, with -z unquoted (a name with an umlaut), each field
# ending in a NUL.
LOG_FORMAT = "--format=%x1e%H%x1f%cI%x1f%s"


@dataclass(frozen=True)
class ChatVersion:
    """An earlier version of a chat file: the commit that brought its body, the commit's date
    (`%cI`), its kind (version_kind of the commit's subject) and the body (chat_file_body)."""
    commit: str
    when: str
    kind: str
    body: str


@dataclass(frozen=True)
class ChatVersions:
    """A chat file's earlier versions, newest first; `more` when older ones lie beyond the
    limit."""
    versions: tuple[ChatVersion, ...]
    more: bool


def version_kind(subject: str) -> str:
    """The kind of a version by the subject of its commit: `edit` (`spine: edit <path>`, a
    correction by hand), `keep` (`spine: keep <path> as it was before rewriting it`), `restore`
    (`Restore from backup <created>`), else `run`."""
    if subject.startswith("spine: edit "):
        return "edit"
    if subject.startswith("spine: keep ") and subject.endswith(" before rewriting it"):
        return "keep"
    if subject.startswith("Restore from backup "):
        return "restore"
    return "run"


def chat_versions(repo: Path, path: str, current_body: str, limit: int) -> ChatVersions:
    """The earlier versions of the chat file `path` (relative to `repo`, with `/`) in `repo`'s
    history, newest first, at most `limit`. A version's body has chat_file_body's shape (a text
    without front matter: trimmed, ending in one `\\n`), so equal texts compare equal; one equal
    to `current_body` (the file's body as it is now) is left out, and a run of commits with the
    same body (one that only changed the front matter) is one version, that of the oldest of
    them, the commit that brought the text. A commit whose file git cannot show (a deletion) is
    left out. Both are left out before neighbours are merged, so the same body on both sides of
    such a commit is one version, dated by the older commit. `more` when another, different body
    is older than the `limit` listed. Raises WikiRepoError when `git log` fails (no repo, no
    commit yet)."""
    kept: list[ChatVersion] = []
    for commit, when, subject, at in _commits(repo, path):
        shown = git.run(repo, "show", f"{commit}:{at}")
        if shown.returncode != 0:
            continue
        body = _body(shown.stdout)
        if body == current_body:
            continue
        version = ChatVersion(commit=commit, when=when, kind=version_kind(subject), body=body)
        if kept and kept[-1].body == body:
            kept[-1] = version
        elif len(kept) == limit:
            return ChatVersions(tuple(kept), more=True)
        else:
            kept.append(version)
    return ChatVersions(tuple(kept), more=False)


def _commits(repo: Path, path: str) -> list[tuple[str, str, str, str]]:
    """The commits that changed `path`, following renames, newest first: (hash, date, subject,
    the file's path in that commit; `path` if git names none). `path` is a literal pathspec,
    not a glob (a chat file name with `*` or `?`). They end with a commit that made the file as a
    copy (status C): --follow looks for copies in every file of the parent commit, so a new chat
    file much like another one would go on with that one's history."""
    log = git.output(repo, "log", "-z", "--follow", LOG_FORMAT, "--name-status", "--",
                     f":(literal){path}")
    commits = []
    for record in log.split("\x1e")[1:]:
        header, *fields = record.split("\0")
        commit, when, subject = header.split("\x1f", 2)
        status, *names = [field.removeprefix("\n") for field in fields
                          if field.removeprefix("\n")] or [""]
        commits.append((commit, when, subject, names[-1] if names else path))
        if status.startswith("C"):
            break
    return commits


def _body(text: str) -> str:
    """The body of a chat file's text (chat_file_body); without a front matter, the text with LF
    line ends, trimmed, ending in one `\\n`."""
    try:
        return chat_file_body(text)
    except FrontMatterError:
        return text.replace("\r\n", "\n").strip() + "\n"
