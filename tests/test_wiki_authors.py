import pytest

from spine.wiki.authors import chat_author, kind_of, name_problem, owned_by_spine
from spine.wiki.repo import owned


@pytest.mark.parametrize("author, kind", [
    (None, "human"),
    ("", "human"),
    ("spine", "topic"),
    (" spine ", "topic"),
    ("Spine", "human"),
    ("spine:tcgoellnitz", "chat"),
    ("spine:tcgoellnitz ", "chat"),
    ("agent:claude", "agent"),
    ("tcgoellnitz", "human"),
    (42, "human"),
])
def test_kind_of(author, kind):
    assert kind_of(author) == kind


def test_chat_author():
    assert chat_author("tcgoellnitz") == "spine:tcgoellnitz"


@pytest.mark.parametrize("text, expected", [
    ('---\nauthor: "spine"\n---\nbody\n', True),
    ('---\nauthor: spine:tc\n---\nbody\n', True),
    ('---\nauthor: "tcgoellnitz"\n---\nbody\n', False),
    ('---\ntitle: x\n---\nbody\n', False),
    ("just text\n", False),
    ("---\nbroken line\n---\nbody\n", False),
])
def test_owned_by_spine(text, expected):
    assert owned_by_spine(text) is expected


def test_name_problem():
    assert name_problem("tc:x") is not None
    assert name_problem("") is not None
    assert name_problem("t.c") is None


def test_owned(tmp_path):
    assert owned(tmp_path / "missing.md", repo=tmp_path) is True
    spine_file = tmp_path / "a.md"
    spine_file.write_text('---\nauthor: "spine"\n---\nx\n', encoding="utf-8")
    human_file = tmp_path / "b.md"
    human_file.write_text('---\nauthor: "tc"\n---\nx\n', encoding="utf-8")
    assert owned(spine_file, repo=tmp_path) is True
    assert owned(human_file, repo=tmp_path) is False
