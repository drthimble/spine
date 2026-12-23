"""A chat file's earlier versions from the home wiki's git history, for the chat page: one
`git log` of the file's own path, then each commit's text of it (`git show`), read anew each time
the page is rendered (no cache, no state). Reads the repo, never writes to it."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from spine.wiki import git
from spine.wiki.chatfile import chat_file_body
from spine.wiki.frontmatter import FrontMatterError

# What `git log` writes per commit: a record separator, then hash, committer date (strict ISO
# 8601) and subject, split by a unit separator.
LOG_FORMAT = "--format=%x1e%H%x1f%cI%x1f%s"
# The subjects of the commits whose versions are not a run's (version_kind), written by
# `spine wiki edit` (spine/cli.py), by the wiki sink before it rewrites a chat file that git does
# not hold as it is (spine/sink/wiki.py) and by a restore (spine/backup_wiki.py).
EDIT_SUBJECT = "spine: edit {name}"
KEEP_SUBJECT = "spine: keep {name} as it was before rewriting it"
RESTORE_SUBJECT = "Restore from backup {created}"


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
    """The kind of a version by the subject of its commit: `edit` (EDIT_SUBJECT, a correction by
    hand), `keep` (KEEP_SUBJECT), `restore` (RESTORE_SUBJECT), else `run`."""
    for kind, template in (("edit", EDIT_SUBJECT), ("keep", KEEP_SUBJECT),
                           ("restore", RESTORE_SUBJECT)):
        if _fits(subject, template):
            return kind
    return "run"


def _fits(subject: str, template: str) -> bool:
    """Whether `subject` is `template` with something in its one `{…}` field."""
    head, _, rest = template.partition("{")
    tail = rest.partition("}")[2]
    return (len(subject) > len(head) + len(tail) and subject.startswith(head)
            and subject.endswith(tail))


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
    for commit, when, subject in _commits(repo, path):
        shown = git.run(repo, "show", f"{commit}:{path}")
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


def _commits(repo: Path, path: str) -> list[tuple[str, str, str]]:
    """The commits that changed `path` (a literal pathspec, not a glob: a chat file name with
    `*` or `?`), newest first: (hash, date, subject). Renames are not followed: spine never
    renames a chat file, and git's rename and copy detection pairs chat files that share one
    template (a chat deleted by hand and a new one in the same commit)."""
    log = git.output(repo, "log", LOG_FORMAT, "--", f":(literal){path}")
    return [tuple(record.rstrip("\n").split("\x1f", 2)) for record in log.split("\x1e")[1:]]


def _body(text: str) -> str:
    """The body of a chat file's text (chat_file_body); without a front matter, the text with LF
    line ends, trimmed, ending in one `\\n`."""
    try:
        return chat_file_body(text)
    except FrontMatterError:
        return text.replace("\r\n", "\n").strip() + "\n"
