# tests/test_backup_wiki.py
import os
from pathlib import Path

import pytest

from spine.backup_wiki import (WikiPreview, backup_home, restore_home_wiki, wiki_files,
                               wiki_restore_preview)
from spine.backup_zip import BackupError, open_backup, write_backup_zip
from spine.config import config_from_text
from spine.wiki import git
from spine.wiki.init import init_local_wiki
from spine.wiki.repo import LinkedFileError, commit_everything
from tests.helpers import needs_git
from tests.wiki_helpers import MACHINE, idents

pytestmark = needs_git

CREATED = "2026-11-19T10:00:00+00:00"
RESTORED = f"Restore from backup {CREATED}"
ENRICH = '[enrich]\nbase_url = "http://llm:4000/v1"\nmodel = "m"\nareas = "areas.txt"\n'
HOME = '[[sink]]\nname = "home"\nprovider = "wiki"\nrepo = "wikis/home"\n'
CHAT_A = "---\nchat_id: A\ntitle: a\n---\nbody of A\n"
NOTHING: frozenset[Path] = frozenset()


def _write(path: Path, data: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    return path


def _code(exc_info) -> str:
    return exc_info.value.message.code


def _cfg(tmp_path: Path, extra: str = ""):
    return config_from_text(ENRICH + HOME + extra, tmp_path / "spine.toml")


def _log(repo: Path) -> list[str]:
    done = git.run(repo, "log", "--format=%s")
    return done.stdout.splitlines() if done.returncode == 0 else []


def _head_files(repo: Path) -> list[str]:
    return sorted(git.output(repo, "ls-tree", "-r", "--name-only", "HEAD").splitlines())


def _disk(repo: Path) -> dict[str, bytes]:
    """Every file below `repo` but .git, with its bytes."""
    return {p.relative_to(repo).as_posix(): p.read_bytes() for p in repo.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(repo).parts}


def _backup(tmp_path: Path, files: dict[str, str | bytes]):
    """A backup with the part wiki only (name -> content), made and opened as Spine does."""
    src = tmp_path / "src"
    entries = [(name, _write(src / name, data)) for name, data in files.items()]
    out = tmp_path / "backup.zip"
    write_backup_zip(out, created=CREATED, db_file=None, wiki=entries, config=[])
    return open_backup(out)


@pytest.fixture
def repo(tmp_path) -> Path:
    """A local home wiki at wikis/home (the config of _cfg): chats/2026/a.md (chat A),
    SCHEMA.md and .gitignore committed, .cache/x ignored, notes/n.md untracked."""
    repo = tmp_path / "wikis" / "home"
    init_local_wiki(repo)
    _write(repo / "chats" / "2026" / "a.md", CHAT_A)
    _write(repo / "SCHEMA.md", "schema\n")
    _write(repo / ".gitignore", ".cache/\n")
    git.output(repo, "add", "-A")
    git.output(repo, "commit", "-q", "-m", "start")
    _write(repo / ".cache" / "x", "ignored\n")
    _write(repo / "notes" / "n.md", "note\n")
    return repo


# --- commit_everything -------------------------------------------------------------------------

def test_commit_everything_commits_all_and_says_when_nothing_changed(repo):
    assert commit_everything(repo, "all") is True
    assert _log(repo)[0] == "all"
    assert "notes/n.md" in _head_files(repo) and ".cache/x" not in _head_files(repo)
    assert commit_everything(repo, "again") is False
    assert _log(repo)[0] == "all"


# --- backing up --------------------------------------------------------------------------------

def test_wiki_files_takes_tracked_and_untracked_not_ignored(repo):
    assert [n for n, _ in wiki_files(repo, forbidden=NOTHING)] == [
        ".gitignore", "SCHEMA.md", "chats/2026/a.md", "notes/n.md"]
    assert all(src == repo / name for name, src in wiki_files(repo, forbidden=NOTHING))


def test_wiki_files_takes_the_disk_state_of_uncommitted_edits(repo):
    _write(repo / "SCHEMA.md", "edited\n")
    (repo / "chats" / "2026" / "a.md").unlink()        # deleted, still tracked
    files = dict(wiki_files(repo, forbidden=NOTHING))
    assert "chats/2026/a.md" not in files
    assert files["SCHEMA.md"].read_text() == "edited\n"


def test_wiki_files_aborts_on_a_symlink_naming_it(repo, tmp_path):
    _write(tmp_path / "secret", "s\n")
    os.symlink(tmp_path / "secret", repo / "notes" / "link.md")
    with pytest.raises(LinkedFileError) as exc:
        wiki_files(repo, forbidden=NOTHING)
    assert "notes/link.md" in str(exc.value)


def test_wiki_files_refuses_a_token_file_inside_the_wiki(repo, tmp_path):
    from spine.backup_config import forbidden_paths
    cfg = _cfg(tmp_path, 'home = true\n[[sink]]\nname = "w"\nprovider = "wiki"\nrepo = "w"\n'
                         'forge = "forgejo"\nweb_url = "https://git.example/Karl/wiki"\n'
                         'token_file = "wikis/home/tok"\n')
    _write(repo / "tok", "token\n")
    with pytest.raises(BackupError) as exc:
        wiki_files(repo, forbidden=forbidden_paths(cfg))
    assert _code(exc) == "backup.secret_in_part"
    assert exc.value.message.params == {"part": "wiki", "name": "tok"}


@pytest.mark.parametrize("name", ["a:b.md", "notes/x\\y.md"])
def test_wiki_files_refuses_a_name_a_restore_would_refuse(repo, name):
    _write(repo / name, "x\n")
    with pytest.raises(BackupError) as exc:
        wiki_files(repo, forbidden=NOTHING)
    assert _code(exc) == "backup.wiki_entry"
    assert exc.value.message.params == {"name": name}


@pytest.mark.parametrize("case,code", [("none", "backup.no_home_wiki"),
                                       ("forge", "backup.home_wiki_forge"),
                                       ("missing", "backup.home_wiki_missing")])
def test_backup_home_says_why_there_is_no_wiki_part(tmp_path, case, code):
    if case == "none":
        cfg = config_from_text(ENRICH, tmp_path / "spine.toml")
    elif case == "forge":
        cfg = _cfg(tmp_path, 'forge = "forgejo"\nweb_url = "https://git.example/Karl/wiki"\n')
    else:
        cfg = _cfg(tmp_path)
    repo, why = backup_home(cfg)
    assert repo is None and why.code == code
    assert backup_home(None)[1].code == "backup.no_home_wiki"


def test_backup_home_gives_the_working_copy(repo, tmp_path):
    assert backup_home(_cfg(tmp_path)) == (repo.resolve(), None)


# --- restoring ---------------------------------------------------------------------------------

def test_restore_into_a_missing_working_copy_makes_one_commit(tmp_path):
    files = {"SCHEMA.md": "schema\n", "chats/2026/a.md": CHAT_A, "notes/n.md": "note\n"}
    with _backup(tmp_path, files) as z:
        preview = restore_home_wiki(z, _cfg(tmp_path), frozenset(), CREATED)
    repo = tmp_path / "wikis" / "home"
    assert preview == WikiPreview(repo=repo, created_repo=True, added=3, changed=0, removed=0,
                                  uncommitted=False, skipped_deleted=())
    assert _log(repo) == [RESTORED]
    assert _disk(repo) == {name: data.encode() for name, data in files.items()}
    assert _head_files(repo) == sorted(files)


def test_restore_over_a_repo_commits_uncommitted_edits_first(repo, tmp_path):
    _write(repo / "SCHEMA.md", "edited\n")
    with _backup(tmp_path, {"SCHEMA.md": "schema 2\n", "chats/2026/a.md": CHAT_A,
                            ".gitignore": ".cache/\n"}) as z:
        preview = wiki_restore_preview(z, _cfg(tmp_path), frozenset())
        assert (preview.uncommitted, preview.created_repo) == (True, False)
        restore_home_wiki(z, _cfg(tmp_path), frozenset(), CREATED)
    assert _log(repo) == [RESTORED, "State before restore", "start"]
    shown = git.output(repo, "show", "HEAD~1:SCHEMA.md")
    assert shown == "edited\n"
    assert "notes/n.md" in git.output(repo, "ls-tree", "-r", "--name-only", "HEAD~1")


def test_restore_commits_untracked_files_first_whatever_status_shows(repo, tmp_path):
    git.output(repo, "config", "status.showUntrackedFiles", "no")
    with _backup(tmp_path, {"SCHEMA.md": "schema\n", ".gitignore": ".cache/\n"}) as z:
        preview = wiki_restore_preview(z, _cfg(tmp_path), frozenset())
        assert preview.uncommitted is True
        restore_home_wiki(z, _cfg(tmp_path), frozenset(), CREATED)
    assert _log(repo) == [RESTORED, "State before restore", "start"]
    assert git.output(repo, "show", "HEAD~1:notes/n.md") == "note\n"


def test_restore_commits_name_the_configured_author(repo, tmp_path):
    """Both commits of a restore (the state before it, the restore) carry spine.toml's author
    and author_email as their author; the committer stays the machine's git identity."""
    cfg = config_from_text('author = "Jörg Müller"\nauthor_email = "joerg@example.org"\n'
                           + ENRICH + HOME, tmp_path / "spine.toml")
    _write(repo / "SCHEMA.md", "edited\n")
    with _backup(tmp_path, {"SCHEMA.md": "schema 2\n", ".gitignore": ".cache/\n"}) as z:
        restore_home_wiki(z, cfg, frozenset(), CREATED)
    assert _log(repo) == [RESTORED, "State before restore", "start"]
    for rev in ("HEAD", "HEAD~1"):
        assert idents(repo, rev) == ("Jörg Müller", "joerg@example.org", *MACHINE)
    assert idents(repo, "HEAD~2") == (*MACHINE, *MACHINE)       # the test's own commit


def test_restore_without_an_author_commits_as_git_does(repo, tmp_path):
    with _backup(tmp_path, {"SCHEMA.md": "schema 2\n", ".gitignore": ".cache/\n"}) as z:
        restore_home_wiki(z, _cfg(tmp_path), frozenset(), CREATED)
    assert idents(repo) == (*MACHINE, *MACHINE)


@pytest.mark.parametrize("name", [".cache/x", ".cache", ".cache/x/y.md"])
def test_preview_refuses_a_zip_file_in_the_way_of_an_ignored_one(repo, tmp_path, name):
    with _backup(tmp_path, {"SCHEMA.md": "schema\n", ".gitignore": ".cache/\n",
                            name: "theirs\n"}) as z:
        with pytest.raises(BackupError) as exc:
            restore_home_wiki(z, _cfg(tmp_path), frozenset(), CREATED)
    assert _code(exc) == "restore.wiki_entry" and exc.value.message.params == {"name": name}
    assert (repo / ".cache" / "x").read_text() == "ignored\n"
    assert _log(repo) == ["start"]


def test_restore_writes_a_folder_where_a_removed_file_was(repo, tmp_path):
    with _backup(tmp_path, {"SCHEMA.md/inner.md": "inner\n", ".gitignore": ".cache/\n"}) as z:
        preview = restore_home_wiki(z, _cfg(tmp_path), frozenset(), CREATED)
    assert (preview.added, preview.removed) == (1, 3)
    assert (repo / "SCHEMA.md" / "inner.md").read_text() == "inner\n"


def test_restore_removes_files_not_in_the_zip_and_keeps_ignored(repo, tmp_path):
    _write(repo / "pages" / "deep" / "p.md", "page\n")
    commit_everything(repo, "pages")
    with _backup(tmp_path, {"SCHEMA.md": "schema\n", ".gitignore": ".cache/\n",
                            "new.md": "new\n"}) as z:
        preview = restore_home_wiki(z, _cfg(tmp_path), frozenset(), CREATED)
    assert (preview.added, preview.changed, preview.removed) == (1, 0, 3)
    assert _disk(repo) == {"SCHEMA.md": b"schema\n", ".gitignore": b".cache/\n",
                           "new.md": b"new\n", ".cache/x": b"ignored\n"}
    assert not (repo / "pages").exists() and not (repo / "chats").exists()
    assert (repo / ".git").is_dir()
    assert _head_files(repo) == [".gitignore", "SCHEMA.md", "new.md"]


def test_restore_skips_every_chat_file_of_a_deleted_chat(repo, tmp_path):
    (repo / "chats" / "2026" / "a.md").unlink()        # the chat was deleted since the backup
    commit_everything(repo, "delete A")
    files = {"chats/2026/a.md": CHAT_A, "chats/2026/a-2.md": CHAT_A.replace("body", "dup"),
             "chats/2026/b.md": "---\nchat_id: B\n---\nb\n", "chats/README.md": "list\n",
             "SCHEMA.md": "schema\n"}
    with _backup(tmp_path, files) as z:
        preview = restore_home_wiki(z, _cfg(tmp_path), frozenset({"A"}), CREATED)
    assert preview.skipped_deleted == ("chats/2026/a-2.md", "chats/2026/a.md")
    assert not (repo / "chats" / "2026" / "a.md").exists()
    assert not (repo / "chats" / "2026" / "a-2.md").exists()
    for rev in ("HEAD", "HEAD~1"):
        listed = git.output(repo, "ls-tree", "-r", "--name-only", rev).splitlines()
        assert not {"chats/2026/a.md", "chats/2026/a-2.md"} & set(listed)
    assert {"chats/2026/b.md", "chats/README.md"} <= set(_head_files(repo))


def test_restore_skips_a_deleted_chat_with_broken_front_matter(repo, tmp_path):
    broken = "---\ntitle: never closed\nchat_id: 'A'\nbody\n"
    with _backup(tmp_path, {"chats/2026/x.md": broken, "SCHEMA.md": "schema\n"}) as z:
        preview = restore_home_wiki(z, _cfg(tmp_path), frozenset({"A"}), CREATED)
    assert preview.skipped_deleted == ("chats/2026/x.md",)
    assert not (repo / "chats" / "2026" / "x.md").exists()


def test_restore_skips_a_numeric_chat_id(repo, tmp_path):
    with _backup(tmp_path, {"chats/2026/n.md": "---\nchat_id: 123\n---\nn\n"}) as z:
        preview = restore_home_wiki(z, _cfg(tmp_path), frozenset({"123"}), CREATED)
    assert preview.skipped_deleted == ("chats/2026/n.md",)
    assert not (repo / "chats" / "2026" / "n.md").exists()


def test_restore_writes_a_chat_file_without_a_chat_id(repo, tmp_path):
    with _backup(tmp_path, {"chats/2026/n.md": "---\ntitle: x\n---\nn\n"}) as z:
        preview = restore_home_wiki(z, _cfg(tmp_path), frozenset({"A"}), CREATED)
    assert preview.skipped_deleted == ()
    assert (repo / "chats" / "2026" / "n.md").exists()


def test_preview_refuses_a_locked_index(repo, tmp_path):
    _write(repo / ".git" / "index.lock", "")
    with _backup(tmp_path, {"SCHEMA.md": "schema\n"}) as z:
        with pytest.raises(BackupError) as exc:
            wiki_restore_preview(z, _cfg(tmp_path), frozenset())
    assert _code(exc) == "restore.wiki_locked"


def test_preview_refuses_a_link_it_would_write_through(repo, tmp_path):
    _write(tmp_path / "elsewhere" / "x.md", "keep\n")
    os.symlink(tmp_path / "elsewhere", repo / "linked")
    _write(repo / ".git" / "info" / "exclude", "linked\n")    # ignored: not a file git sees
    with _backup(tmp_path, {"linked/x.md": "evil\n"}) as z:
        with pytest.raises(BackupError) as exc:
            restore_home_wiki(z, _cfg(tmp_path), frozenset(), CREATED)
    assert _code(exc) == "restore.wiki_entry"
    assert (tmp_path / "elsewhere" / "x.md").read_text() == "keep\n"
    assert _log(repo) == ["start"]


def test_preview_refuses_to_overwrite_a_key_in_the_wiki(tmp_path):
    cfg = config_from_text(ENRICH + 'api_key_file = "wikis/home/key"\n' + HOME,
                           tmp_path / "spine.toml")
    with _backup(tmp_path, {"key": "theirs\n"}) as z:
        with pytest.raises(BackupError) as exc:
            wiki_restore_preview(z, cfg, frozenset())
    assert _code(exc) == "restore.wiki_entry"
    assert not (tmp_path / "wikis").exists()


def test_restore_without_changes_makes_no_commit(repo, tmp_path):
    commit_everything(repo, "settled")
    files = {name: src.read_bytes() for name, src in wiki_files(repo, forbidden=NOTHING)}
    with _backup(tmp_path, files) as z:
        preview = restore_home_wiki(z, _cfg(tmp_path), frozenset(), CREATED)
    assert (preview.added, preview.changed, preview.removed, preview.uncommitted) == (0, 0, 0,
                                                                                      False)
    assert _log(repo) == ["settled", "start"]


def test_restore_counts_changed_files(repo, tmp_path):
    with _backup(tmp_path, {"SCHEMA.md": "schema 2\n", "chats/2026/a.md": CHAT_A,
                            ".gitignore": ".cache/\n", "notes/n.md": "note\n"}) as z:
        preview = wiki_restore_preview(z, _cfg(tmp_path), frozenset())
    assert (preview.added, preview.changed, preview.removed) == (0, 1, 0)


def test_restore_after_ensure_home_wiki_made_an_empty_repo(tmp_path):
    repo = tmp_path / "wikis" / "home"
    init_local_wiki(repo)                    # what the app's ensure_home_wiki does meanwhile
    files = {"SCHEMA.md": "schema\n", "chats/2026/a.md": CHAT_A,
             "chats/2026/b.md": "---\nchat_id: B\n---\nb\n"}
    with _backup(tmp_path, files) as z:
        preview = restore_home_wiki(z, _cfg(tmp_path), frozenset({"A"}), CREATED)
    assert preview.created_repo is False and preview.uncommitted is False
    assert _log(repo) == [RESTORED]
    assert _head_files(repo) == ["SCHEMA.md", "chats/2026/b.md"]
    every = git.output(repo, "log", "--all", "--name-only", "--format=")
    assert "chats/2026/a.md" not in every


@pytest.mark.parametrize("case", ["forge", "none", "inside"])
def test_restore_refuses_a_home_wiki_with_forge(tmp_path, case):
    if case == "forge":
        cfg = _cfg(tmp_path, 'forge = "forgejo"\nweb_url = "https://git.example/Karl/wiki"\n')
    elif case == "none":
        cfg = config_from_text(ENRICH, tmp_path / "spine.toml")
    else:                                    # a folder inside another repo, not its top
        init_local_wiki(tmp_path / "wikis")
        (tmp_path / "wikis" / "home").mkdir()
        cfg = _cfg(tmp_path)
    with _backup(tmp_path, {"SCHEMA.md": "schema\n"}) as z:
        with pytest.raises(BackupError) as exc:
            restore_home_wiki(z, cfg, frozenset(), CREATED)
    assert _code(exc) == "restore.wiki_target"


@pytest.mark.parametrize("make_repo", [False, True])
def test_restore_calls_on_start_after_the_checks_before_changing_anything(tmp_path, make_repo):
    """on_start (the CLI ignores SIGTERM from then on) comes once every check has passed and
    before the working copy is made or its first commit runs."""
    seen = []
    if make_repo:
        repo = tmp_path / "wikis" / "home"
        init_local_wiki(repo)
        _write(repo / "SCHEMA.md", "edited\n")
    else:
        repo = tmp_path / "wikis" / "home"

    def on_start():
        seen.append((repo.exists(), _log(repo) if repo.exists() else None))

    with _backup(tmp_path, {"SCHEMA.md": "schema\n"}) as z:
        restore_home_wiki(z, _cfg(tmp_path), frozenset(), CREATED, on_start=on_start)
        assert seen == [(make_repo, [] if make_repo else None)]
        _write(repo / ".git" / "index.lock", "")
        with pytest.raises(BackupError):
            restore_home_wiki(z, _cfg(tmp_path), frozenset(), CREATED, on_start=on_start)
    assert len(seen) == 1                                   # not called for a refused restore
