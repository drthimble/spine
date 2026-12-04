import pytest

from spine.wiki.authors import chat_author, kind_of, name_problem, owned_by_spine
from spine.wiki.repo import may_change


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


def test_name_problem_reserves_spine():
    # `author: spine` marks a topic page: a person, maintainer or --name of that name would
    # make human pages Spine's. Case counts, as for the author line ("Spine" is a person).
    assert name_problem("spine") == "the name 'spine' is reserved for Spine's topic pages"
    assert name_problem("Spine") is None
    assert name_problem("spine2") is None


@pytest.mark.parametrize("name", ["a\x7fb", "a\nb", "a\tb", "a\ud800b", " anna", "anna ", "\tanna"])
def test_name_problem_rejects_control_and_surrounding_space(name):
    assert name_problem(name) is not None


def test_name_problem_allows_inner_space_and_non_ascii():
    assert name_problem("Tom Mäx") is None


def test_may_change(tmp_path):
    assert may_change(tmp_path / "missing.md", repo=tmp_path) is True
    spine_file = tmp_path / "a.md"
    spine_file.write_text('---\nauthor: "spine"\n---\nx\n', encoding="utf-8")
    human_file = tmp_path / "b.md"
    human_file.write_text('---\nauthor: "tc"\n---\nx\n', encoding="utf-8")
    assert may_change(spine_file, repo=tmp_path) is True
    assert may_change(human_file, repo=tmp_path) is False
