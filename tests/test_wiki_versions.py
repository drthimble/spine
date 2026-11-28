"""A chat file's earlier versions from the home wiki's git history (spine/wiki/versions.py)."""
from __future__ import annotations

import pytest

from spine.wiki.git import WikiRepoError
from spine.wiki.versions import (EDIT_SUBJECT, KEEP_SUBJECT, RESTORE_SUBJECT, ChatVersions,
                                 chat_versions, version_kind)
from tests.wiki_helpers import git, init_repo

PATH = "chats/2026/c-1.md"


def chat_text(body: str, topics: str = "a") -> str:
    """A chat file with the front matter `topics` and the body `body`."""
    return f"---\nchat_id: c:1\ntopics: [{topics}]\n---\n\n{body}\n"


def body(text: str) -> str:
    """A body as chat_file_body gives it: trimmed, one `\\n`."""
    return text.strip() + "\n"


def write(repo, text: str, path: str = PATH) -> None:
    file = repo / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")


def commit(repo, text: str, message: str = "spine: 1 new, 0 rewritten chats",
           path: str = PATH) -> str:
    """Write `text` to `path`, commit it with `message`; the commit's hash."""
    write(repo, text, path)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def bodies(versions: ChatVersions) -> list[str]:
    return [version.body for version in versions.versions]


def test_version_kind():
    assert version_kind(EDIT_SUBJECT.format(name=PATH)) == "edit"
    assert version_kind(KEEP_SUBJECT.format(name=PATH)) == "keep"
    assert version_kind(RESTORE_SUBJECT.format(created="2026-11-20T10:00:00+00:00")) == "restore"
    assert version_kind("spine: 1 new, 0 rewritten chats") == "run"
    assert version_kind(f"spine: keep {PATH}") == "run"


def test_versions_newest_first_without_the_current(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    first = commit(repo, chat_text("# T\n\nA."))
    second = commit(repo, chat_text("# T\n\nB."), f"spine: edit {PATH}")
    commit(repo, chat_text("# T\n\nC."))
    versions = chat_versions(repo, PATH, body("# T\n\nC."), limit=10)
    assert bodies(versions) == [body("# T\n\nB."), body("# T\n\nA.")]
    assert [(v.commit, v.kind) for v in versions.versions] == [(second, "edit"), (first, "run")]
    assert all(v.when.startswith("20") and "T" in v.when for v in versions.versions)
    assert versions.more is False


def test_equal_bodies_are_one_version_dated_by_the_oldest(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    brought = commit(repo, chat_text("# T\n\nA.", topics="a"))
    commit(repo, chat_text("# T\n\nA.", topics="a, b"), "spine: relabel")
    commit(repo, chat_text("# T\n\nB.", topics="a, b"))
    commit(repo, chat_text("# T\n\nB.", topics="b"), "spine: relabel")
    versions = chat_versions(repo, PATH, body("# T\n\nB."), limit=10)
    assert [(v.commit, v.body) for v in versions.versions] == [(brought, body("# T\n\nA."))]


def test_uncommitted_working_copy_lists_head(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    commit(repo, chat_text("A."))
    commit(repo, chat_text("B."))
    write(repo, chat_text("C."))
    versions = chat_versions(repo, PATH, body("C."), limit=10)
    assert bodies(versions) == [body("B."), body("A.")]


def test_limit_sets_more(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    for text in "ABCDE":
        commit(repo, chat_text(f"{text}."))
    current = body("E.")
    two = chat_versions(repo, PATH, current, limit=2)
    assert (bodies(two), two.more) == ([body("D."), body("C.")], True)
    for limit in (4, 5):
        four = chat_versions(repo, PATH, current, limit=limit)
        assert (bodies(four), four.more) == ([body(f"{t}.") for t in "DCBA"], False)


def test_more_needs_an_older_different_body(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    commit(repo, chat_text("A."))
    commit(repo, chat_text("B.", topics="a"))
    commit(repo, chat_text("B.", topics="b"), "spine: relabel")
    commit(repo, chat_text("C."))
    versions = chat_versions(repo, PATH, body("C."), limit=1)
    assert (bodies(versions), versions.more) == ([body("B.")], True)
    versions = chat_versions(repo, PATH, body("C."), limit=2)
    assert (bodies(versions), versions.more) == ([body("B."), body("A.")], False)


def test_version_body_has_the_chat_file_body_shape(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    commit(repo, "---\r\nchat_id: c:1\r\n---\r\n\r\n# T\r\n\r\nA.\r\n\r\n")
    commit(repo, "No front matter.\r\n\r\n")
    commit(repo, chat_text("C."))
    versions = chat_versions(repo, PATH, body("C."), limit=10)
    assert bodies(versions) == ["No front matter.\n", "# T\n\nA.\n"]


def test_a_renamed_file_lists_only_commits_since_the_rename(tmp_path):
    # spine never renames a chat file; renames are not followed (git's rename detection would
    # mix chats that share one template).
    repo = init_repo(tmp_path / "wiki")
    old = "chats/2026/c.md"
    commit(repo, chat_text("Old."), path=old)
    commit(repo, chat_text("A."), path=old)
    git(repo, "mv", old, PATH)
    git(repo, "commit", "-q", "-m", "spine: rename")
    renamed = git(repo, "rev-parse", "HEAD").stdout.strip()
    commit(repo, chat_text("B."))
    versions = chat_versions(repo, PATH, body("B."), limit=10)
    assert [(v.commit, v.body) for v in versions.versions] == [(renamed, body("A."))]


def test_a_chat_deleted_with_a_new_one_added_is_no_rename(tmp_path):
    # A chat file deleted by hand and a new short chat in the same run commit (git add -A):
    # git's rename detection pairs them, the new chat must not list the other one's texts.
    repo = init_repo(tmp_path / "wiki")
    path = "chats/2026/c-2.md"
    commit(repo, chat_text("Other."))
    (repo / PATH).unlink()
    brought = commit(repo, chat_text("A."), path=path)
    commit(repo, chat_text("B."), path=path)
    versions = chat_versions(repo, path, body("B."), limit=10)
    assert [(v.commit, v.body) for v in versions.versions] == [(brought, body("A."))]


def test_a_deletion_is_no_version(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    commit(repo, chat_text("A."))
    git(repo, "rm", "-q", PATH)
    git(repo, "commit", "-q", "-m", "spine: remove")
    commit(repo, chat_text("B."))
    assert bodies(chat_versions(repo, PATH, body("B."), limit=10)) == [body("A.")]


def test_a_file_never_committed_has_no_versions(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    commit(repo, chat_text("Other."), path="chats/2026/other.md")
    write(repo, chat_text("A."))
    assert chat_versions(repo, PATH, body("A."), limit=10) == ChatVersions((), False)


def test_no_repo_raises(tmp_path):
    (tmp_path / "plain").mkdir()
    with pytest.raises(WikiRepoError, match="git log failed"):
        chat_versions(tmp_path / "plain", PATH, body("A."), limit=10)


def test_repo_without_commits_raises(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    write(repo, chat_text("A."))
    with pytest.raises(WikiRepoError, match="git log failed"):
        chat_versions(repo, PATH, body("A."), limit=10)


def test_a_non_ascii_path_has_its_versions(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    path = "chats/2026/ä ö.md"
    brought = commit(repo, chat_text("A."), path=path)
    commit(repo, chat_text("B."), path=path)
    versions = chat_versions(repo, path, body("B."), limit=10)
    assert [(v.commit, v.body) for v in versions.versions] == [(brought, body("A."))]


def test_a_path_is_no_glob(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    path = "chats/2026/c-?.md"
    commit(repo, chat_text("Other."))
    commit(repo, chat_text("A."), path=path)
    commit(repo, chat_text("B."), path=path)
    commit(repo, chat_text("Other, later."))
    assert bodies(chat_versions(repo, path, body("B."), limit=10)) == [body("A.")]


def test_a_copy_is_not_followed(tmp_path):
    # --follow finds copies from any file of the parent commit: a new chat file much like
    # another one would list that one's texts.
    repo = init_repo(tmp_path / "wiki")
    path = "chats/2026/c-2.md"
    commit(repo, chat_text("Other."))
    brought = commit(repo, chat_text("A."), path=path)
    commit(repo, chat_text("B."), path=path)
    versions = chat_versions(repo, path, body("B."), limit=10)
    assert [(v.commit, v.body) for v in versions.versions] == [(brought, body("A."))]
