import pytest

from spine.wiki.repo import LinkedFileError
from spine.wiki.settings import (
    SETTINGS_FILE,
    WikiSettings,
    WikiSettingsError,
    builds_pages,
    decides_facts,
    decides_facts_in,
    dump_settings,
    read_settings,
    write_settings,
)


def _write(repo, text):
    path = repo / SETTINGS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_missing_file_is_none(tmp_path):
    assert read_settings(tmp_path) is None


def test_a_linked_settings_file_is_refused_unread(tmp_path):
    """_meta/wiki.toml can be committed as a symbolic link: it is never followed."""
    outside = tmp_path / "outside.toml"
    outside.write_text('maintainer = "anna"\n', encoding="utf-8")
    repo = tmp_path / "repo"
    (repo / SETTINGS_FILE).parent.mkdir(parents=True)
    (repo / SETTINGS_FILE).symlink_to(outside)
    with pytest.raises(LinkedFileError):
        read_settings(repo)


def test_defaults():
    s = WikiSettings(maintainer="anna")
    assert (s.accepts, s.pages, s.agents) == (("chats",), True, False)


@pytest.mark.parametrize("settings", [
    WikiSettings(maintainer="anna"),
    WikiSettings(maintainer="Tom Mäx", accepts=("chats", "facts"), pages=False, agents=True),
    WikiSettings(maintainer="x", accepts=()),
    WikiSettings(maintainer='say "hi"'),
    WikiSettings(maintainer="back\\slash"),
    WikiSettings(maintainer="Jürgen Łukasz 日本"),
])
def test_round_trip(tmp_path, settings):
    assert write_settings(tmp_path, settings) is True
    assert write_settings(tmp_path, settings) is False
    assert read_settings(tmp_path) == settings


def test_dump_order_and_comment():
    lines = dump_settings(WikiSettings(maintainer="anna")).splitlines()
    assert lines[0].startswith("#")
    assert "spine wiki settings" in lines[0]
    keys = [line.split(" =")[0] for line in lines if line and not line.startswith("#")]
    assert keys == ["maintainer", "accepts", "pages", "agents"]


@pytest.mark.parametrize("text, message", [
    ("maintainer = [", "invalid TOML"),
    ('maintainer = "anna"\nfoo = 1\n',
     "unknown key foo; valid: accepts, agents, maintainer, pages"),
    ("pages = true\n", "maintainer"),
    ('maintainer = ""\n', "empty"),
    ('maintainer = "a:b"\n', "colon"),
    ('maintainer = " anna"\n', "whitespace"),
    ('maintainer = "anna "\n', "whitespace"),
    ('maintainer = "a"\naccepts = ["chats", "mail"]\n', "mail"),
    ("maintainer = 3\n", "maintainer"),
    ('maintainer = "a"\naccepts = "chats"\n', "accepts"),
    ('maintainer = "a"\naccepts = [1]\n', "accepts"),
    ('maintainer = "a"\npages = "yes"\n', "pages"),
    ('maintainer = "a"\nagents = 1\n', "agents"),
])
def test_invalid(tmp_path, text, message):
    _write(tmp_path, text)
    with pytest.raises(WikiSettingsError) as err:
        read_settings(tmp_path)
    assert str(err.value).startswith(SETTINGS_FILE)
    assert message in str(err.value)


def test_builds_pages():
    on = WikiSettings(maintainer="anna")
    assert builds_pages(on, "anna") is True
    assert builds_pages(on, "bob") is False
    assert builds_pages(on, None) is False
    assert builds_pages(WikiSettings(maintainer="anna", pages=False), "anna") is False
    assert builds_pages(None, "anna") is False


@pytest.mark.parametrize("accepts, maintainer, author, decides", [
    (("chats", "facts"), "anna", "anna", True),
    (("facts",), "anna", "anna", True),
    (("chats",), "anna", "anna", False),
    ((), "anna", "anna", False),
    (("chats", "facts"), "anna", "bob", False),
    (("chats", "facts"), "anna", None, False),
])
def test_decides_facts(accepts, maintainer, author, decides):
    """The maintainer of a wiki that accepts facts decides them, pages or not."""
    for pages in (True, False):
        settings = WikiSettings(maintainer=maintainer, accepts=accepts, pages=pages)
        assert decides_facts(settings, author) is decides
    assert decides_facts(None, "anna") is False


def test_decides_facts_in(tmp_path):
    assert decides_facts_in(tmp_path, "anna") is False              # no settings file
    assert decides_facts_in(tmp_path / "missing", "anna") is False  # no working copy
    write_settings(tmp_path, WikiSettings(maintainer="anna", accepts=("facts",), pages=False))
    assert decides_facts_in(tmp_path, "anna") is True
    assert decides_facts_in(tmp_path, "bob") is False
    _write(tmp_path, "maintainer = 1\n")                             # unusable settings
    assert decides_facts_in(tmp_path, "anna") is False


@pytest.mark.parametrize("name", ["a\x7fb", "a\ud800b", "a\nb", " a", ""])
def test_unusable_maintainer_is_refused_before_writing(tmp_path, name):
    with pytest.raises(WikiSettingsError) as err:
        write_settings(tmp_path, WikiSettings(maintainer=name))
    assert str(err.value).startswith(SETTINGS_FILE)
    assert not (tmp_path / SETTINGS_FILE).exists()
    with pytest.raises(WikiSettingsError):
        dump_settings(WikiSettings(maintainer=name))


def test_other_unusable_values_are_refused():
    for kwargs in ({"accepts": ("mail",)}, {"accepts": ["chats"]}, {"pages": 1}, {"agents": "no"}):
        with pytest.raises(WikiSettingsError):
            WikiSettings(maintainer="anna", **kwargs)
