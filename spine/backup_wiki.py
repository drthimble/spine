# spine/backup_wiki.py
"""The part `wiki` of a backup (`spine backup`, `spine restore`): the home wiki's files as they
are on disk, without history. Backing up takes what git sees in its working copy (tracked and
new files, ignored ones left out); restoring puts exactly that back over the working copy, in a
commit of its own, after a commit of what was not committed yet. A chat deleted since the backup
stays deleted: its chat files in the zip are left out (Review Focus 1)."""
from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from spine.backup_config import is_forbidden, forbidden_paths
from spine.backup_zip import BackupError, BackupZip, first_unsafe_name
from spine.config import Config, home_wiki
from spine.messages import Message
from spine.wiki import git
from spine.wiki.chatfile import FrontMatterError, parse_front_matter
from spine.wiki.git import WikiRepoError
from spine.wiki.init import init_local_wiki
from spine.wiki.repo import (LinkedFileError, MissingWorkingCopy, check_repo, commit_everything,
                             refuse_linked, write_bytes_file)
from spine.wiki.versions import RESTORE_SUBJECT

# The commit of what was not committed yet a restore makes first in the home wiki (then
# RESTORE_SUBJECT).
BEFORE_RESTORE = "State before restore"
# A chat_id line of a chat file whose front matter cannot be read (_chat_id).
_CHAT_ID_LINE = re.compile(r"^chat_id:\s*[\"']?([^\"'\n]+?)[\"']?\s*$", re.MULTILINE)


def backup_home(cfg: Config | None) -> tuple[Path | None, Message | None]:
    """The working copy of the home wiki whose files the part `wiki` takes (check_repo's
    resolved path), and None; or None and why there is none, as a Message the app translates:
    `backup.no_home_wiki` (no config, or no home wiki in it), `backup.home_wiki_forge` (its
    forge keeps it), `backup.home_wiki_missing` (no working copy). A working copy that is there
    but no repo top raises check_repo's WikiRepoError."""
    home = home_wiki(cfg) if cfg is not None else None
    if home is None:
        return None, Message("backup.no_home_wiki", {})
    if home.forge is not None:
        return None, Message("backup.home_wiki_forge", {"name": home.name})
    try:
        return check_repo(home.repo), None
    except MissingWorkingCopy:
        return None, Message("backup.home_wiki_missing", {"name": home.name, "repo": home.repo})


def wiki_files(repo: Path, *, forbidden: frozenset[Path]) -> tuple[tuple[str, Path], ...]:
    """The files of the part `wiki` for the working copy `repo`, as (name relative to `repo`
    with `/`, path), sorted: what `git ls-files --cached --others --exclude-standard` lists and
    the disk still has (a tracked file deleted by hand is left out), with its content on disk.
    Raises, naming the file: LinkedFileError for a link or a file in a linked folder
    (refuse_linked; Entscheidung 5); BackupError `backup.secret_in_part` for one that resolves
    to a `forbidden` path (forbidden_paths: a key, the database, the archive);
    `backup.wiki_entry` for one that is no plain file (a nested repository), a name a restore
    would refuse (first_unsafe_name), or a name git could not give as UTF-8."""
    repo = Path(repo)
    names = []
    for name in _listed(repo):
        path = repo / name
        if not os.path.lexists(path):
            if "�" in name:                 # not UTF-8: git.run replaced its bytes
                raise BackupError("backup.wiki_entry", name=name)
            continue
        refuse_linked(repo, path, name=True)
        if is_forbidden(path, forbidden):
            raise BackupError("backup.secret_in_part", part="wiki", name=name)
        if not path.is_file():
            raise BackupError("backup.wiki_entry", name=name)
        names.append(name)
    bad = first_unsafe_name("wiki", names)
    if bad is not None:
        raise BackupError("backup.wiki_entry", name=bad)
    return tuple((name, repo / name) for name in names)


@dataclass(frozen=True)
class WikiPreview:
    """What restoring the part `wiki` does to the home wiki's working copy `repo`: whether it
    makes the working copy first (`created_repo`), how many files it adds, changes and removes,
    whether what is not committed yet gets the commit BEFORE_RESTORE (`uncommitted`), and the
    chat files of deleted chats it leaves out (`skipped_deleted`, sorted)."""
    repo: Path
    created_repo: bool
    added: int
    changed: int
    removed: int
    uncommitted: bool
    skipped_deleted: tuple[str, ...]


def wiki_restore_preview(z: BackupZip, cfg: Config, deleted_ids: frozenset[str]) -> WikiPreview:
    """What restoring the part `wiki` of `z` into the home wiki of `cfg` would do, checked whole
    and changing nothing; `deleted_ids` are the chats on the deletion list (their chat files are
    left out). Raises BackupError: `restore.wiki_target` (`why`) without a home wiki, for one
    with a forge, or a working copy that is there but no repo top; `restore.wiki_locked` while
    another git command holds its index; `restore.wiki_entry` naming a file it would write or
    remove that is a link, lies behind one, is no plain file, or is a key, the database or the
    archive (forbidden_paths), or a file of the zip whose path holds something git ignores (an
    ignored file or folder there, or an ignored file where a folder of it goes: _in_the_way;
    ignored files are never touched)."""
    return _plan(z, cfg, deleted_ids).preview


def restore_home_wiki(z: BackupZip, cfg: Config, deleted_ids: frozenset[str],
                      created: str, *,
                      on_start: Callable[[], None] | None = None) -> WikiPreview:
    """Restore the part `wiki` of `z` into the home wiki of `cfg`, after the checks of
    wiki_restore_preview (whose BackupError changes nothing), as the spec's steps 3.1-3.5: a missing
    working copy is made (init_local_wiki); what is not committed is committed as BEFORE_RESTORE;
    every file git sees that the zip lacks (or brings only for a deleted chat) is removed, with the
    folders that leaves empty; every other file of the zip is written; then all of it is committed
    as `Restore from backup <created>` (no commit when nothing changed); both commits name `cfg`'s
    author and author_email as their author (git.author_of; else git's identity). `.git` and ignored
    files stay as they are. A git failure (no committer identity in an existing repo too) raises
    WikiRepoError. Returns the preview it acted on.

    `on_start()` is called once the checks have passed, right before the first change (the
    CLI ignores SIGTERM from then on, so no git command is killed in the middle of a commit)."""
    plan = _plan(z, cfg, deleted_ids)
    repo = plan.preview.repo
    author = git.author_of(cfg.author, cfg.author_email)
    if on_start is not None:
        on_start()
    if plan.preview.created_repo:
        init_local_wiki(repo)
    else:
        # Always: commit_everything decides itself whether anything differs, so no config of
        # git status can leave a file out of every commit before it is removed or replaced.
        commit_everything(repo, BEFORE_RESTORE, author=author)
    kept = set(plan.kept)
    for name in plan.current:
        if name not in kept:
            (repo / name).unlink()
            _remove_empty_folders(repo, (repo / name).parent)
    for name in plan.kept:
        write_bytes_file(repo / name, z.read("wiki", name), repo=repo)
    commit_everything(repo, RESTORE_SUBJECT.format(created=created), author=author)
    return plan.preview


@dataclass(frozen=True)
class _Plan:
    """A checked restore of the part `wiki`: its preview, the files git sees in the working copy
    now (`current`) and the zip's files to write (`kept`), both sorted."""
    preview: WikiPreview
    current: tuple[str, ...]
    kept: tuple[str, ...]


def _plan(z: BackupZip, cfg: Config, deleted_ids: frozenset[str]) -> _Plan:
    home = home_wiki(cfg)
    if home is None:
        raise BackupError("restore.wiki_target", why=Message("backup.no_home_wiki", {}).text)
    if home.forge is not None:
        raise BackupError("restore.wiki_target",
                          why=Message("backup.home_wiki_forge", {"name": home.name}).text)
    created_repo = not os.path.lexists(home.repo)
    if created_repo:
        repo, current, uncommitted = Path(home.repo).resolve(), [], False
    else:
        try:
            repo = check_repo(home.repo)
        except WikiRepoError as exc:
            raise BackupError("restore.wiki_target", why=str(exc)) from exc
        lock = repo / git.output(repo, "rev-parse", "--git-path", "index.lock").strip()
        if os.path.lexists(lock):
            raise BackupError("restore.wiki_locked", repo=repo)
        current = [name for name in _listed(repo) if os.path.lexists(repo / name)]
        # Untracked files counted whatever status.showUntrackedFiles says, as _listed sees them.
        uncommitted = git.output(repo, "status", "--porcelain",
                                 "--untracked-files=all").strip() != ""
    skipped, kept = [], []
    for name in z.names("wiki"):
        deleted = _is_chat_file(name) and _chat_id(z.read("wiki", name)) in deleted_ids
        (skipped if deleted else kept).append(name)
    forbidden = forbidden_paths(cfg)
    for name in sorted({*current, *kept}):
        path = repo / name
        try:
            refuse_linked(repo, path)
        except LinkedFileError:
            raise BackupError("restore.wiki_entry", name=name) from None
        if is_forbidden(path, forbidden) or (name in current and not path.is_file()):
            raise BackupError("restore.wiki_entry", name=name)
    removed = set(current) - set(kept)
    for name in kept:
        if name not in current and _in_the_way(repo, name, removed):
            raise BackupError("restore.wiki_entry", name=name)
    now = set(current)
    preview = WikiPreview(
        repo=repo, created_repo=created_repo,
        added=sum(name not in now for name in kept),
        changed=sum(name in now and (repo / name).read_bytes() != z.read("wiki", name)
                    for name in kept),
        removed=len(now - set(kept)), uncommitted=uncommitted,
        skipped_deleted=tuple(sorted(skipped)))
    return _Plan(preview=preview, current=tuple(current), kept=tuple(kept))


def _in_the_way(repo: Path, name: str, removed: set[str]) -> bool:
    """Whether writing the zip's `name` (no file git sees now) would touch something git does
    not see: an ignored file or folder at its path, or a folder of its path that is a file (an
    ignored one, or one git sees that the restore keeps). A file the restore removes is not in
    the way."""
    if os.path.lexists(repo / name):
        return True
    parts = name.split("/")
    for depth in range(1, len(parts)):
        folder = "/".join(parts[:depth])
        if os.path.lexists(repo / folder) and not (repo / folder).is_dir():
            return folder not in removed
    return False


def _listed(repo: Path) -> list[str]:
    """What git sees in the working copy `repo`: tracked and untracked files, ignored ones left
    out (`-z`: names unquoted), each once, sorted."""
    out = git.output(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    return sorted({name for name in out.split("\0") if name})


def _is_chat_file(name: str) -> bool:
    """Whether the wiki file `name` is a chat file: a `.md` below chats/, but no README.md."""
    return (name.startswith("chats/") and name.endswith(".md")
            and name.rsplit("/", 1)[-1] != "README.md")


def _chat_id(data: bytes) -> str | None:
    """The chat_id of the chat file `data`, as a str (`chat_id: 123` too): from its front
    matter, else from its first line `chat_id: …` (a front matter that does not parse, or is
    not UTF-8); None for a file without one."""
    try:
        front = parse_front_matter(data.decode("utf-8"))
    except (FrontMatterError, UnicodeDecodeError):
        front = {}
    if "chat_id" in front:
        return str(front["chat_id"])
    match = _CHAT_ID_LINE.search(data.decode("utf-8", "replace"))
    return None if match is None else match.group(1)


def _remove_empty_folders(repo: Path, folder: Path) -> None:
    """Remove `folder` and the folders above it below `repo` (never `repo` itself) while they
    are empty."""
    while folder != repo and folder.is_relative_to(repo):
        try:
            folder.rmdir()
        except OSError:                  # not empty (an ignored file, a file still to come)
            return
        folder = folder.parent
