"""Where each topic page lies: `_meta/paths.toml`, the folder and name of a new topic page and
how a topic's page is found again by its front matter (spine/wiki/paths.py)."""
import os

import pytest

from spine.wiki.paths import (
    PATHS_FILE,
    Located,
    PathsFileError,
    creation_folder,
    load_paths,
    locate,
    new_path,
    render_paths,
    suffix,
)


def _write(repo, text: str) -> None:
    file = repo / PATHS_FILE
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")


def test_render_and_load_round_trip(tmp_path):
    paths = {"kitchen": "kitchen/kitchen-aaaaaa.md",
             "homelab/backup-mac": "homelab/backup-mac-bbbbbb.md",
             "garden/kueche": "Gärten/küche-cccccc.md"}
    text = render_paths(paths)
    assert text.startswith(
        "# written by spine: where each topic page lies; move a page in the wiki, not here\n"
        "[paths]\n")
    assert text.splitlines()[2] == '"garden/kueche" = "Gärten/küche-cccccc.md"'
    assert [line.split(" = ")[0] for line in text.splitlines()[2:]] == [
        '"garden/kueche"', '"homelab/backup-mac"', '"kitchen"']
    _write(tmp_path, text)
    assert load_paths(tmp_path) == paths


def test_render_escapes_what_toml_needs(tmp_path):
    paths = {"a/b": 'odd "name"\\x.md'}
    _write(tmp_path, render_paths(paths))
    assert load_paths(tmp_path) == paths
    # DEL is escaped; such a path is refused on reading (a control character).
    assert "\\u007F" in render_paths({"a/b": "a\x7f.md"})


@pytest.mark.parametrize("page", ["a/README.md", "kitchen/INDEX.md", "chatsx/a.md",
                                  "a/chats/b.md", "a/.gitx/b.md", "Gärten/küche.md"])
def test_valid_paths(tmp_path, page):
    _write(tmp_path, render_paths({"a/b": page}))
    assert load_paths(tmp_path) == {"a/b": page}


def test_render_empty(tmp_path):
    _write(tmp_path, render_paths({}))
    assert load_paths(tmp_path) == {}


def test_missing_file_is_empty(tmp_path):
    assert load_paths(tmp_path) == {}


@pytest.mark.parametrize("line", [
    '"a/b" = "chats/2026/x.md"',
    '"a/b" = "../outside.md"',
    '"a/b" = "a/../../outside.md"',
    '"a/b" = "a/b.txt"',
    '"a/b" = "a/b"',
    '"a/b" = "/abs/b.md"',
    '"a/b" = "a//b.md"',
    '"a/b" = "_meta/b.md"',
    '"a/b" = "a/_drafts/b.md"',
    '"a/b" = ""',
    '"a/b" = 3',
    '"A B" = "a/b.md"',
    '"a/" = "a/b.md"',
    # A case-variant of chats/, a .git folder, Spine's files at the top, control characters.
    '"a/b" = "Chats/2026/x.md"',
    '"a/b" = "CHATS/x.md"',
    '"a/b" = ".git/x.md"',
    '"a/b" = "a/.GIT/x.md"',
    '"a/b" = "README.md"',
    '"a/b" = "index.md"',
    '"a/b" = "SCHEMA.md"',
    '"a/b" = "a/b\\tc.md"',
    '"a/b" = "a/b\\u0001.md"',
    '"a/b" = "a/b\\u0085.md"',
    '"a/b" = "a/b\\u007F.md"',
])
def test_invalid_entry(tmp_path, line):
    _write(tmp_path, f"[paths]\n{line}\n")
    with pytest.raises(PathsFileError) as exc:
        load_paths(tmp_path)
    assert str(exc.value).startswith("_meta/paths.toml")


@pytest.mark.parametrize("text", [
    "[paths\n",
    "[other]\n",
    "paths = 3\n",
    "[paths]\n[paths.a]\nb = 1\n",
])
def test_invalid_file(tmp_path, text):
    _write(tmp_path, text)
    with pytest.raises(PathsFileError) as exc:
        load_paths(tmp_path)
    assert str(exc.value).startswith("_meta/paths.toml")


def test_not_utf8(tmp_path):
    (tmp_path / "_meta").mkdir()
    (tmp_path / PATHS_FILE).write_bytes(b'[paths]\n"a" = "\xff.md"\n')
    with pytest.raises(PathsFileError, match=r"^_meta/paths\.toml"):
        load_paths(tmp_path)


def test_linked_file_is_refused_unread(tmp_path):
    secret = tmp_path / "secret.toml"
    secret.write_text('[paths]\n"a" = "a/a.md"\n', encoding="utf-8")
    repo = tmp_path / "repo"
    (repo / "_meta").mkdir(parents=True)
    os.symlink(secret, repo / PATHS_FILE)
    with pytest.raises(PathsFileError, match=r"^_meta/paths\.toml: cannot be read") as exc:
        load_paths(repo)
    assert "a/a.md" not in str(exc.value)


def test_creation_folder_next_to_parent():
    assert creation_folder("homelab/backup-mac", "homelab/homelab-aaaaaa.md") == "homelab"
    assert creation_folder("homelab/backup-mac", "infra/old/homelab-aaaaaa.md") == "infra/old"
    assert creation_folder("homelab/backup-mac", "homelab-aaaaaa.md") == ""


def test_creation_folder_without_parent():
    assert creation_folder("garden/backup", None) == "garden"
    assert creation_folder("kitchen", None) == "kitchen"


def test_creation_folder_never_chats():
    """No topic page lies below chats/: a topic `chats` (a tag) gets its page at the root."""
    assert creation_folder("chats", None) == ""
    assert creation_folder("chats/old", None) == ""


def test_new_path_draws_a_new_suffix_while_taken():
    taken = {"garden/backup-aaaaaa.md"}.__contains__
    assert new_path("garden/backup", "garden", taken,
                    iter(["aaaaaa", "bbbbbb"]).__next__) == "garden/backup-bbbbbb.md"


def test_new_path_at_the_root():
    assert new_path("kitchen", "", lambda path: False, lambda: "cccccc") == "kitchen-cccccc.md"


def test_new_path_gives_up():
    with pytest.raises(RuntimeError):
        new_path("garden/backup", "garden", lambda path: True, lambda: "aaaaaa")


def test_suffix():
    assert len(suffix()) == 6
    assert all(char in "0123456789abcdef" for char in suffix())


def test_locate_here():
    assert locate("a.md", ["a.md"], False) == Located("here", "a.md", ())


def test_locate_here_with_copies():
    assert locate("a.md", ["a.md", "b.md"], False).copies == ("b.md",)
    assert locate("b.md", ["a.md", "b.md", "c.md"], False) == Located(
        "here", "b.md", ("a.md", "c.md"))


def test_locate_adopted():
    assert locate("a.md", ["b.md"], True) == Located("adopted", None, ("b.md",))
    assert locate("a.md", [], True) == Located("adopted", None, ())
    # An adopted page never hands its topic to a copy.
    assert locate("a.md", ["b.md", "c.md"], True) == Located("adopted", None, ("b.md", "c.md"))


def test_locate_moved():
    assert locate("a.md", ["x/a.md"], False) == Located("moved", "x/a.md", ())
    assert locate(None, ["x/a.md"], False) == Located("moved", "x/a.md", ())


def test_locate_paused():
    assert locate("a.md", ["b.md", "c.md"], False) == Located("paused", None, ("b.md", "c.md"))


def test_locate_recreate():
    assert locate("a.md", [], False) == Located("recreate", "a.md", ())


def test_locate_new():
    assert locate(None, [], False) == Located("new", None, ())
