"""The wiki's git repo: the work-tree check, the commit of the wiki paths only, and atomic
writes."""
import os
import re
import shutil
import subprocess
import stat

import pytest

from spine.sink.wiki import WikiSink
from spine.wiki import git as spine_git
from spine.wiki import repo as repo_module
from spine.wiki.git import WikiRepoError
from spine.wiki.repo import (WIKI_PATHS, LinkedFileError, check_repo, commit_all, commit_everything,
                             commit_file, commit_paths, write_bytes_file, write_file)
from tests.helpers import needs_git
from tests.wiki_helpers import MACHINE, commits, committed_files, git, idents, init_repo

pytestmark = needs_git


def _write(repo, path, text="x\n"):
    file = repo / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")


def test_check_repo_accepts_the_top_of_a_work_tree(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    assert check_repo(repo) == repo.resolve()
    assert check_repo(str(repo)) == repo.resolve()


def test_check_repo_accepts_the_path_in_another_letter_case(tmp_path):
    # macOS: a case-insensitive file system takes `~/wiki` for `~/Wiki`; git names the top as
    # stored, which is still the same folder.
    repo = init_repo(tmp_path / "Wiki")
    other = tmp_path / "wiki"
    if not other.exists():
        pytest.skip("the file system is case-sensitive")
    assert check_repo(other) == other.resolve()


def test_check_repo_refuses_a_missing_or_plain_folder(tmp_path, monkeypatch):
    # Git must not find a repo above tmp_path, whatever lies there.
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    missing = tmp_path / "missing"
    with pytest.raises(WikiRepoError) as exc:
        check_repo(missing)
    assert str(exc.value) == f"wiki repo {missing} does not exist (run spine wiki init)"
    # A dangling link is not missing: spine wiki init refuses it.
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "gone")
    with pytest.raises(WikiRepoError) as exc:
        check_repo(link)
    assert str(exc.value) == f"wiki repo {link} does not exist (git init or clone it first)"
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(WikiRepoError) as exc:
        check_repo(plain)
    assert str(exc.value) == (f"wiki repo {plain} is not a git work tree "
                              f"(git init or clone it first)")


def test_check_repo_refuses_a_folder_inside_another_repo(tmp_path):
    """Review Focus 1: the wiki repo lies inside another repo (a checkout, dotfiles in $HOME)."""
    outer = init_repo(tmp_path / "outer")
    inner = outer / "wiki"
    inner.mkdir()
    with pytest.raises(WikiRepoError) as exc:
        check_repo(inner)
    assert str(exc.value) == (f"wiki repo {inner} is not the top of a git work tree "
                              f"(it lies inside {outer.resolve()})")
    # The sink checks before it writes or commits anything: nothing lands in the other repo.
    sink = WikiSink(inner, enrichment_of=lambda document_id: None, pages=None)
    with pytest.raises(WikiRepoError):
        sink.finish()
    assert commits(outer) == []
    assert list(inner.iterdir()) == []


def test_check_repo_without_git_on_path(tmp_path, monkeypatch):
    repo = init_repo(tmp_path / "wiki")
    monkeypatch.setenv("PATH", str(tmp_path / "no-bin"))
    with pytest.raises(WikiRepoError) as exc:
        check_repo(repo)
    assert str(exc.value) == "git not found on PATH (the wiki needs the git command line)"


def test_commit_all_commits_only_wiki_paths_and_not_topics_toml(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    for path in ("chats/2026/claude-chat-aaaaaaaa.md", "README.md", "INDEX.md",
                 "_meta/mapping.toml", "_meta/review.md", "_meta/topics.toml", "notes/mine.md"):
        _write(repo, path)
    git(repo, "add", "_meta/topics.toml")                  # staged by hand, not by spine
    assert commit_all(repo, "spine: test") is True
    assert commits(repo) == ["spine: test"]
    assert committed_files(repo) == ["INDEX.md", "README.md", "_meta/mapping.toml",
                                     "_meta/review.md", "chats/2026/claude-chat-aaaaaaaa.md"]
    # topics.toml stays staged as the user left it; notes/ stays untracked.
    assert git(repo, "diff", "--cached", "--name-only").stdout.split() == ["_meta/topics.toml"]
    assert git(repo, "status", "--porcelain").stdout.splitlines() == ["A  _meta/topics.toml",
                                                                      "?? notes/"]
    assert set(WIKI_PATHS) == {":(glob)chats/**/*.md", "README.md", "INDEX.md",
                               "_meta/mapping.toml", "_meta/review.md", ":(glob)pages/**/*.md",
                               ":(glob)_meta/pages/**/*.json", "SCHEMA.md", "wiki-schema.toml"}


def test_commit_all_includes_pages_page_data_and_schema_files(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    git(repo, "config", "core.excludesFile", str(tmp_path / "no-global-ignores"))
    wiki = ["SCHEMA.md", "_meta/pages/ai/x.json", "_meta/pages/ai/x/sub.json", "pages/ai/x.md",
            "pages/ai/x/sub.md", "wiki-schema.toml"]
    # Temp files of write_file, stray files, topics.toml and notes/ are not spine's to commit.
    stray = ["pages/ai/.x.md.abc123.tmp", "pages/ai/.DS_Store", "_meta/pages/ai/.x.json.abc.tmp",
             "_meta/pages/ai/x.md", "_meta/topics.toml", "notes/mine.md", "schema.md.bak"]
    for path in wiki + stray:
        _write(repo, path)
    assert commit_all(repo, "spine: pages") is True
    assert committed_files(repo) == wiki
    # The page of a topic that lost it, and its page data, are deleted: committed too.
    (repo / "pages/ai/x/sub.md").unlink()
    (repo / "_meta/pages/ai/x/sub.json").unlink()
    assert commit_all(repo, "spine: orphan") is True
    assert committed_files(repo) == ["_meta/pages/ai/x/sub.json", "pages/ai/x/sub.md"]


def test_commit_all_commits_a_changed_and_a_deleted_chat_file(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    _write(repo, "chats/2026/a.md")
    _write(repo, "chats/2026/b.md")
    _write(repo, "README.md")
    commit_all(repo, "first")
    _write(repo, "chats/2026/a.md", "changed\n")
    (repo / "chats/2026/b.md").unlink()
    assert commit_all(repo, "second") is True
    assert committed_files(repo) == ["chats/2026/a.md", "chats/2026/b.md"]
    assert git(repo, "status", "--porcelain").stdout == ""


def test_git_env_variables_do_not_redirect_the_repo(tmp_path, monkeypatch):
    other = init_repo(tmp_path / "other")
    repo = init_repo(tmp_path / "wiki")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    monkeypatch.setenv("GIT_INDEX_FILE", str(other / ".git" / "index"))
    assert check_repo(repo) == repo.resolve()
    _write(repo, "README.md")
    assert commit_all(repo, "spine: here") is True
    assert commits(repo) == ["spine: here"]                # the helpers drop the variables too
    assert commits(other) == []


def test_pathspec_magic_variables_are_ignored(tmp_path, monkeypatch):
    # GIT_LITERAL_PATHSPECS=1 (set by some tools for their git calls) would read
    # `:(glob)chats/**/*.md` as a file name: no chat file would ever be committed.
    repo = init_repo(tmp_path / "wiki")
    monkeypatch.setenv("GIT_LITERAL_PATHSPECS", "1")
    _write(repo, "README.md")
    _write(repo, "chats/2026/x.md")
    assert commit_all(repo, "spine: literal") is True
    assert committed_files(repo) == ["README.md", "chats/2026/x.md"]
    assert git(repo, "status", "--porcelain").stdout == ""


def test_commit_all_without_changes_makes_no_commit(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    _write(repo, "notes/mine.md")
    # No wiki path exists yet: nothing is added (not even notes/) and nothing committed.
    assert commit_all(repo, "spine: nothing") is False
    assert commits(repo) == []
    assert git(repo, "status", "--porcelain").stdout.splitlines() == ["?? notes/"]
    _write(repo, "README.md")
    assert commit_all(repo, "spine: first") is True
    assert commit_all(repo, "spine: again") is False
    assert commits(repo) == ["spine: first"]


def test_commit_all_commits_hand_deleted_chat_files(tmp_path):
    # The only chat file is deleted by hand: chats/ has no file left, but git still tracks it.
    repo = init_repo(tmp_path / "wiki")
    _write(repo, "chats/2026/a.md")
    _write(repo, "README.md")
    commit_all(repo, "first")
    (repo / "chats/2026/a.md").unlink()
    assert commit_all(repo, "second") is True
    assert committed_files(repo) == ["chats/2026/a.md"]
    assert git(repo, "ls-tree", "-r", "--name-only", "HEAD").stdout.split() == ["README.md"]
    assert git(repo, "status", "--porcelain").stdout == ""


def test_commit_all_skips_an_empty_chats_folder(tmp_path):
    # An empty folder is nothing git knows: naming it would make `git commit -- chats` fail.
    repo = init_repo(tmp_path / "wiki")
    (repo / "chats" / "2026").mkdir(parents=True)
    _write(repo, "README.md")
    assert commit_all(repo, "spine: no chats yet") is True
    assert committed_files(repo) == ["README.md"]


def test_commit_all_skips_a_chats_folder_with_only_ignored_files(tmp_path):
    # A Finder `.DS_Store` (ignored) is the only file below chats/: nothing git would commit
    # there, so chats/ is left out instead of failing `git commit -- <it>`.
    repo = init_repo(tmp_path / "wiki")
    (repo / ".git" / "info" / "exclude").write_text(".DS_Store\n", encoding="utf-8")
    _write(repo, "chats/.DS_Store")
    _write(repo, "chats/2026/.DS_Store")
    _write(repo, "README.md")
    assert commit_all(repo, "spine: no chats yet") is True
    assert committed_files(repo) == ["README.md"]
    # A chat file deleted by hand next to an ignored file is still committed: the index holds it.
    _write(repo, "chats/2026/a.md")
    assert commit_all(repo, "spine: one chat") is True
    (repo / "chats/2026/a.md").unlink()
    assert commit_all(repo, "spine: deleted") is True
    assert committed_files(repo) == ["chats/2026/a.md"]
    assert git(repo, "ls-tree", "-r", "--name-only", "HEAD").stdout.split() == ["README.md"]


def test_commit_all_commits_only_chat_files_below_chats(tmp_path):
    # Stray files below chats/ that git does not ignore (a .DS_Store without a global ignore, an
    # editor's swap file) are not the wiki's: only chats/**/*.md is committed.
    repo = init_repo(tmp_path / "wiki")
    git(repo, "config", "core.excludesFile", str(tmp_path / "no-global-ignores"))
    for path in ("chats/2026/a.md", "chats/b.md", "chats/2026/.DS_Store",
                 "chats/2026/.a.md.swp", "chats/notes.txt"):
        _write(repo, path)
    assert commit_all(repo, "spine: chats") is True
    assert committed_files(repo) == ["chats/2026/a.md", "chats/b.md"]
    assert git(repo, "status", "--porcelain", "-uall").stdout.splitlines() == [
        "?? chats/2026/.DS_Store", "?? chats/2026/.a.md.swp", "?? chats/notes.txt"]


def test_present_agrees_with_git_for_every_wiki_path(tmp_path):
    """Review Focus 2: _matches assigns a file to a wiki path exactly when a `git ls-files` of
    that path alone lists it, so one `git ls-files` over all WIKI_PATHS, matched in Python,
    finds the paths a `git ls-files` per path would."""
    repo = init_repo(tmp_path / "w")
    git(repo, "config", "core.excludesFile", str(tmp_path / "no-global-ignores"))
    for path in ("chats/a.md", "chats/2026/b.md", "chats/x/y/c.md", "chats/2026/.DS_Store",
                 "chats/2026/.b.md.123.tmp", "chats/2026/b.md.tmp", "chats/2026/ä.md",
                 "chats/2026/ign.md", "pages/ai/p.md", "pages/top.md", "_meta/pages/ai/p.json",
                 "_meta/pages/p.json.tmp", "_meta/topics.toml", "_meta/mapping.toml",
                 "_meta/review.md", "notes/n.md", "README.md", "README.md.d/x.md", "INDEX.md",
                 "SCHEMA.md", "wiki-schema.toml", "x.md", "chats.md"):
        _write(repo, path)
    _write(repo, ".gitignore", "chats/2026/ign.md\n")
    git(repo, "add", "chats/2026/b.md", "README.md")
    git(repo, "commit", "-q", "-m", "first")
    (repo / "chats/2026/b.md").unlink()                    # tracked, deleted by hand

    def ls_files(*specs):
        out = git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--",
                  *specs).stdout
        return {path for path in out.split("\0") if path}

    # Every file git knows here, not only those of the wiki paths: the decoys (README.md.d/x.md,
    # chats.md, the temp files) reach _matches too.
    files = ls_files()
    by_git = {spec: ls_files(spec) for spec in WIKI_PATHS}
    for spec in WIKI_PATHS:
        assert {path for path in files if repo_module._matches(spec, path)} == by_git[spec], spec
    assert repo_module._present(repo) == [spec for spec in WIKI_PATHS if by_git[spec]]
    # No page and no page data left: the two page globs match nothing and are not present.
    shutil.rmtree(repo / "pages")
    shutil.rmtree(repo / "_meta" / "pages")
    page_globs = (":(glob)pages/**/*.md", ":(glob)_meta/pages/**/*.json")
    assert repo_module._present(repo) == [spec for spec in WIKI_PATHS if spec not in page_globs]


@pytest.mark.parametrize("pathspec", [
    ":(icase)readme.md", ":(glob)chats/**/?.md", ":(glob)chats/[0-9]*.md", ":(glob)chats/\\*.md",
    "chats/*.md", "README.m?", "[R]EADME.md", "README\\.md",
    # `**` that is no whole folder (git: `x**/` crosses folders, `**.md` is `*.md`), a trailing
    # `/**` (git: everything below), a glob without a wildcard and a trailing `/` (git: the
    # path and everything below it, like a literal pathspec).
    ":(glob)chats/x**/*.md", ":(glob)chats/**.md", ":(glob)chats/***/*.md", ":(glob)chats/**",
    ":(glob)**", ":(glob)chats", ":(glob)chats/", ":(glob)chats/*/", "chats/"])
def test_matches_refuses_what_it_would_not_decide_like_git(pathspec):
    # Magic other than :(glob), and a wildcard or escape git reads but _matches would take
    # literally: the path would silently match other files than git's, or none and never be
    # committed.
    with pytest.raises(ValueError, match=re.escape(pathspec)):
        repo_module._matches(pathspec, "README.md")


@pytest.mark.parametrize("wrong, written, expected", [
    ("Chats", "chats/2026/a.md", "chats"), ("Pages", "pages/ai/p.md", "pages"),
    ("_Meta", "_meta/mapping.toml", "_meta"), ("_meta/Pages", "_meta/pages/ai/p.json",
                                                 "_meta/pages"),
    ("readme.md", "README.md", "README.md"), ("_meta/Review.md", "_meta/review.md",
                                              "_meta/review.md")])
def test_commit_all_refuses_a_wiki_path_in_another_letter_case(tmp_path, wrong, written,
                                                               expected):
    """On a case-insensitive file system (macOS) a `Chats/` takes the files spine writes below
    chats/, which `git ls-files` over the wiki paths (case-sensitive) never lists: they would
    stay uncommitted without a word. commit_all names the folder or file to rename instead."""
    repo = init_repo(tmp_path / "wiki")
    _write(repo, "README.md")                                   # the folder is not empty
    if wrong == "readme.md":
        (repo / "README.md").rename(repo / "readme.md")
    else:
        (repo / wrong).parent.mkdir(parents=True, exist_ok=True)
        if wrong.endswith(".md"):
            (repo / wrong).write_text("x\n", encoding="utf-8")
        else:
            (repo / wrong).mkdir()
    if not (repo / expected).exists():
        pytest.skip("the file system is case-sensitive")
    _write(repo, written)                                       # lands in `wrong`
    with pytest.raises(WikiRepoError) as exc:
        commit_all(repo, "spine: chats")
    assert str(exc.value) == f"{wrong!r} differs from {expected!r} only in case; rename it"
    assert commits(repo) == []


def test_commit_all_takes_a_tracked_name_that_is_not_utf8(tmp_path):
    """A file name that is not UTF-8 (from a clone of a repo made on Linux; macOS will not make
    such a file, so here only the index has it) comes from `git ls-files` as its bytes: decoded
    with replacement it still matches its wiki path, and its deletion is committed."""
    repo = init_repo(tmp_path / "wiki")
    (tmp_path / "blob").write_text("x\n", encoding="utf-8")
    blob = git(repo, "hash-object", "-w", str(tmp_path / "blob")).stdout.strip()
    # "\udcff" is the byte 0xff as subprocess passes it on (os.fsencode).
    git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},chats/\udcff.md")
    git(repo, "commit", "-q", "-m", "first")
    assert commit_all(repo, "spine: deleted") is True
    assert git(repo, "ls-tree", "-r", "--name-only", "HEAD").stdout == ""


def test_commit_all_lists_the_wiki_paths_once(tmp_path, monkeypatch):
    repo = init_repo(tmp_path / "wiki")
    seen = []
    real = spine_git.run

    def run(repo, *args, **kw):
        seen.append(args[0])                               # the git subcommand
        return real(repo, *args, **kw)

    monkeypatch.setattr(spine_git, "run", run)
    _write(repo, "chats/2026/x.md")
    assert commit_all(repo, "m") is True
    assert seen.count("ls-files") == 1


def test_commit_all_runs_git_without_prompts_in_the_c_locale(tmp_path, monkeypatch):
    """A wiki's commit runs in the environment of every other git command of spine
    (spine/wiki/git.py): no prompt, git's English messages."""
    repo = init_repo(tmp_path / "wiki")
    _write(repo, "chats/2026/x.md")
    envs = []
    real_run = subprocess.run

    def recording_run(args, **kwargs):
        envs.append((args[3], kwargs["env"]))
        return real_run(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", recording_run)
    assert commit_all(repo, "spine: one") is True
    monkeypatch.undo()
    assert "commit" in [command for command, _ in envs]
    for command, env in envs:
        assert (env["GIT_TERMINAL_PROMPT"], env["GIT_ASKPASS"], env["LC_ALL"]) == (
            "0", "", "C"), command


def test_commit_all_reports_a_failing_git(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    _write(repo, "README.md")
    (repo / ".git" / "index.lock").write_text("")          # another git process holds the index
    with pytest.raises(WikiRepoError) as exc:
        commit_all(repo, "spine: locked")
    assert str(exc.value).startswith("git add failed: ")
    assert "index.lock" in str(exc.value)


def _failing_hook(repo, says: str = "no commit today") -> None:
    """A pre-commit hook in `repo` that refuses every commit, saying `says`."""
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text(f"#!/bin/sh\necho '{says}' >&2\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)


def test_commit_file_commits_that_file_alone(tmp_path):
    """Whatever else is staged (topics.toml), changed (another chat file) or untracked stays as
    it is and out of the commit."""
    repo = init_repo(tmp_path / "wiki")
    for path in ("chats/2026/a.md", "chats/2026/b.md", "README.md"):
        _write(repo, path)
    commit_all(repo, "first")
    _write(repo, "chats/2026/a.md", "edited\n")
    _write(repo, "chats/2026/b.md", "changed too\n")
    _write(repo, "_meta/topics.toml")
    git(repo, "add", "_meta/topics.toml")
    _write(repo, "notes/mine.md")
    assert commit_file(repo, "chats/2026/a.md", "spine: edit chats/2026/a.md") is True
    assert commits(repo) == ["spine: edit chats/2026/a.md", "first"]
    assert committed_files(repo) == ["chats/2026/a.md"]
    assert git(repo, "show", "HEAD:chats/2026/a.md").stdout == "edited\n"
    assert git(repo, "status", "--porcelain").stdout.splitlines() == [
        "A  _meta/topics.toml", " M chats/2026/b.md", "?? notes/"]


def test_commit_file_takes_a_staged_and_an_untracked_file(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    _write(repo, "README.md")
    commit_all(repo, "first")
    _write(repo, "chats/2026/new.md")                      # untracked
    assert commit_file(repo, "chats/2026/new.md", "new") is True
    assert committed_files(repo) == ["chats/2026/new.md"]
    _write(repo, "chats/2026/new.md", "staged\n")
    git(repo, "add", "chats/2026/new.md")
    _write(repo, "chats/2026/new.md", "staged, then edited\n")
    assert commit_file(repo, "chats/2026/new.md", "staged") is True
    assert git(repo, "show", "HEAD:chats/2026/new.md").stdout == "staged, then edited\n"
    assert git(repo, "status", "--porcelain").stdout == ""


def test_commit_file_without_changes_makes_no_commit(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    _write(repo, "chats/2026/a.md")
    commit_all(repo, "first")
    _write(repo, "_meta/topics.toml")
    git(repo, "add", "_meta/topics.toml")
    assert commit_file(repo, "chats/2026/a.md", "nothing") is False
    assert commits(repo) == ["first"]
    assert git(repo, "diff", "--cached", "--name-only").stdout.split() == ["_meta/topics.toml"]


@pytest.mark.skipif(os.name == "nt", reason="no * in a Windows file name")
def test_commit_file_names_its_file_literally(tmp_path):
    """A `*` in the name is no wildcard: the file of that name alone is committed."""
    repo = init_repo(tmp_path / "wiki")
    _write(repo, "chats/2026/a*.md")
    _write(repo, "chats/2026/ab.md")
    assert commit_file(repo, "chats/2026/a*.md", "star") is True
    assert committed_files(repo) == ["chats/2026/a*.md"]
    assert git(repo, "status", "--porcelain").stdout.splitlines() == ["?? chats/2026/ab.md"]


def test_commit_file_refuses_a_chats_folder_in_another_letter_case(tmp_path):
    """On a case-insensitive file system a `Chats/` holds the file `chats/...` names, but git
    (core.ignorecase or not) would stage nothing under that literal name and commit nothing
    without a word: commit_file names the folder to rename instead, coded `wiki.case`."""
    from spine.messages import messages_of
    repo = init_repo(tmp_path / "wiki")
    _write(repo, "Chats/2026/a.md")
    if not (repo / "chats").exists():
        pytest.skip("the file system is case-sensitive")
    with pytest.raises(WikiRepoError) as exc:
        commit_file(repo, "chats/2026/a.md", "spine: edit chats/2026/a.md")
    assert str(exc.value) == "'Chats' differs from 'chats' only in case; rename it"
    assert [message.code for message in messages_of(exc.value)] == ["wiki.case"]
    assert commits(repo) == []


def test_commit_paths_needs_a_pathspec(tmp_path):
    """`git add -A --` without a path would stage the whole work tree."""
    repo = init_repo(tmp_path / "wiki")
    _write(repo, "notes/mine.md")
    with pytest.raises(ValueError):
        commit_paths(repo, [], "everything")
    assert commits(repo) == []
    assert git(repo, "status", "--porcelain").stdout.splitlines() == ["?? notes/"]


def test_commit_file_reports_a_failing_commit(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    _write(repo, "chats/2026/a.md")
    _failing_hook(repo)
    with pytest.raises(WikiRepoError) as exc:
        commit_file(repo, "chats/2026/a.md", "refused")
    assert str(exc.value) == "git commit failed: no commit today"
    assert commits(repo) == []


def test_write_file_skips_identical_text(tmp_path):
    path = tmp_path / "chats" / "2026" / "x.md"
    assert write_file(path, "one\n", repo=tmp_path) is True    # missing folders are made
    assert path.read_text(encoding="utf-8") == "one\n"
    before = path.stat()
    assert write_file(path, "one\n", repo=tmp_path) is False
    after = path.stat()
    assert (after.st_mtime_ns, after.st_ino) == (before.st_mtime_ns, before.st_ino)
    assert write_file(path, "two\n", repo=tmp_path) is True
    assert path.read_text(encoding="utf-8") == "two\n"
    assert [file.name for file in path.parent.iterdir()] == ["x.md"]   # no temp file left


def test_write_file_keeps_the_old_file_when_replace_fails(tmp_path, monkeypatch):
    path = tmp_path / "x.md"
    path.write_text("old\n", encoding="utf-8")

    def replace(src, dst):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(OSError, match="No space left"):
        write_file(path, "new\n", repo=tmp_path)
    assert path.read_text(encoding="utf-8") == "old\n"
    assert [file.name for file in tmp_path.iterdir()] == ["x.md"]


def test_write_file_keeps_the_mode_of_the_file(tmp_path):
    # The temp file is made private (0600); the written file must not be, or a reader running
    # as another user (a container on the wiki repo) loses it.
    path = tmp_path / "x.md"
    path.write_text("old\n", encoding="utf-8")
    path.chmod(0o640)
    assert write_file(path, "new\n", repo=tmp_path) is True
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    plain = tmp_path / "plain.md"
    plain.write_text("x\n", encoding="utf-8")                 # the mode under this umask
    assert write_file(tmp_path / "new.md", "x\n", repo=tmp_path) is True
    assert stat.S_IMODE((tmp_path / "new.md").stat().st_mode) \
        == stat.S_IMODE(plain.stat().st_mode)


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_write_file_replaces_a_link_that_appears_after_the_check(tmp_path, monkeypatch):
    # refuse_linked refuses a link up front; one planted between that check and the write (or a
    # check that missed it) is replaced, never written through to a file outside the repo.
    outside = tmp_path / "outside"; outside.mkdir()
    victim = outside / "victim.md"
    victim.write_text("theirs\n", encoding="utf-8")
    repo = tmp_path / "wiki"; repo.mkdir()
    path = repo / "x.md"
    path.symlink_to(victim)
    monkeypatch.setattr(repo_module, "refuse_linked", lambda *args, **kwargs: None)
    assert write_file(path, "ours\n", repo=repo) is True
    assert not path.is_symlink()
    assert path.read_text(encoding="utf-8") == "ours\n"
    assert victim.read_text(encoding="utf-8") == "theirs\n"


def test_write_bytes_file_writes_the_bytes_as_they_are(tmp_path):
    path = tmp_path / "_meta" / "page.md"
    data = b"line\r\n\xff\x00"                              # CRLF and no UTF-8: kept
    assert write_bytes_file(path, data, repo=tmp_path) is True
    assert path.read_bytes() == data
    assert write_bytes_file(path, data, repo=tmp_path) is False


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_write_bytes_file_refuses_a_linked_folder(tmp_path):
    outside = tmp_path / "outside"; outside.mkdir()
    repo = tmp_path / "wiki"; repo.mkdir()
    (repo / "_meta").symlink_to(outside)
    with pytest.raises(LinkedFileError, match="_meta/page.md"):
        write_bytes_file(repo / "_meta" / "page.md", b"x", repo=repo)
    assert list(outside.iterdir()) == []


# --- the configured author (spine.toml's `author`, `author_email`) --------------------------------

AUTHOR = spine_git.Author("Jörg Müller-Lüdenscheidt", "joerg@example.org")


@pytest.mark.parametrize("helper", ["commit_all", "commit_file", "commit_paths",
                                    "commit_everything"])
def test_each_commit_helper_names_the_given_author(tmp_path, helper):
    """The author (with spaces and umlauts) is the commit's author; the committer stays the
    machine's git identity."""
    repo = init_repo(tmp_path / "wiki")
    name = "chats/2026/claude-chat-aaaaaaaa.md"
    _write(repo, name)
    call = {"commit_all": lambda: commit_all(repo, "spine: m", author=AUTHOR),
            "commit_file": lambda: commit_file(repo, name, "spine: m", author=AUTHOR),
            "commit_paths": lambda: commit_paths(repo, [name], "spine: m", author=AUTHOR),
            "commit_everything": lambda: commit_everything(repo, "spine: m", author=AUTHOR)}
    assert call[helper]() is True
    assert idents(repo) == ("Jörg Müller-Lüdenscheidt", "joerg@example.org", *MACHINE)


def test_an_author_without_email_keeps_gits_email_and_one_without_name_its_name(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    _write(repo, "README.md", "a\n")
    commit_all(repo, "spine: a", author=spine_git.Author("Ann Lee", None))
    assert idents(repo) == ("Ann Lee", MACHINE[1], *MACHINE)
    _write(repo, "README.md", "b\n")
    commit_all(repo, "spine: b", author=spine_git.Author(None, "ann@example.org"))
    assert idents(repo) == (MACHINE[0], "ann@example.org", *MACHINE)


def test_without_an_author_the_commit_is_the_machines_as_before(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    _write(repo, "README.md")
    commit_all(repo, "spine: a")
    assert idents(repo) == (*MACHINE, *MACHINE)


def test_the_author_is_no_git_option(tmp_path):
    """The author reaches git as the value of an environment variable, never as an argument:
    a name that looks like an option is the author's name, nothing more."""
    repo = init_repo(tmp_path / "wiki")
    _write(repo, "README.md")
    commit_all(repo, "spine: a", author=spine_git.Author("--amend --allow-empty", None))
    assert idents(repo)[0] == "--amend --allow-empty"
    assert commits(repo) == ["spine: a"]


def test_author_of_is_none_without_name_and_email():
    assert spine_git.author_of(None, None) is None
    assert spine_git.author_of("Ann", None) == spine_git.Author("Ann", None)
    assert spine_git.author_of(None, "a@b") == spine_git.Author(None, "a@b")
