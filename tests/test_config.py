# tests/test_config.py
import inspect
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from spine.config import (STRICT_SAMPLING, ArchiveConfig, Config, ConfigError, EnrichConfig,
                          SourceEntry,
                          SinkConfig, chosen_languages, config_from_text, home_wiki, load_config,
                          summary_language)
from spine.enrich import Enricher, OpenAIChatClient
from spine.wiki.forge import clone_url
from spine.wiki.language import DEFAULT_LLM_LANGUAGE, find_pack
from spine.wiki.synth import PageWriter, Splitter
from tests.helpers import AUTHOR_LINE
from tests.wiki_helpers import copy_pack


def _write(tmp_path, text):
    p = tmp_path / "spine.toml"
    p.write_text(text, encoding="utf-8")
    return p


# A Hindsight sink as spine.toml must give it: with its connection and bank, the sink's table
# last (a test appends keys to it).
_HINDSIGHT = ('[hindsight.main]\nurl = "http://x"\n'
              '[sinks.main]\nprovider = "hindsight"\nhindsight = "main"\nbank = "k"\n')
_TEAM = ('[hindsight.team]\nurl = "http://x"\n'
         '[sinks.team]\nprovider = "hindsight"\nhindsight = "team"\nbank = "team"\n')
_LATER = ('[hindsight.later]\nurl = "http://x"\n'
          '[sinks.later]\nprovider = "hindsight"\nhindsight = "later"\nbank = "later"\n')


def test_load_full_config(tmp_path):
    p = _write(tmp_path, """
db = "my.db"

[[sources]]
path = "/data/ppx"
format = "perplexity"

[[sources]]
path = "/data/gpt"
format = "chatgpt"

[hindsight.main]
url = "http://host:8989"
token_env = "HS_KEY"
[sinks.main]
provider = "hindsight"
hindsight = "main"
bank = "knowledge"
""")
    cfg = load_config(p)
    assert cfg.db == str(p.resolve().parent / "my.db")   # relative db anchored to config dir
    assert cfg.sources == [
        SourceEntry(path="/data/ppx", format="perplexity", resolved="/data/ppx",
                    name="perplexity"),  # kept as-is
        SourceEntry(path="/data/gpt", format="chatgpt", resolved="/data/gpt", name="chatgpt"),
    ]
    assert cfg.sinks == {"main": SinkConfig(name="main", provider="hindsight",
                                            base_url="http://host:8989", bank="knowledge",
                                            connection="main", api_key_env="HS_KEY")}


def test_relative_db_anchored_to_config_dir(tmp_path):
    p = _write(tmp_path, 'db = "knowledge/spine.db"\n')
    assert load_config(p).db == str(p.resolve().parent / "knowledge" / "spine.db")


def test_absolute_and_tilde_db_not_reanchored(tmp_path):
    assert load_config(_write(tmp_path, 'db = "/abs/x.db"\n')).db == "/abs/x.db"
    from pathlib import Path
    expanded = load_config(_write(tmp_path, 'db = "~/x.db"\n')).db
    assert expanded == str(Path("~/x.db").expanduser())   # ~ expanded, not anchored


def test_a_source_path_is_anchored_like_every_path_of_the_config(tmp_path):
    """`path` stays as written; `resolved` is what ingest and check read: a relative path below
    the config's folder, ~ expanded, an absolute one as it is."""
    p = _write(tmp_path, """
[[sources]]
path = "rel/dir"
format = "perplexity"

[[sources]]
path = "~/.claude/projects"
format = "claude-code"

[[sources]]
path = "/data/gpt"
format = "chatgpt"
""")
    assert load_config(p).sources == [
        SourceEntry(path="rel/dir", format="perplexity",
                    resolved=str(p.resolve().parent / "rel" / "dir"), name="perplexity"),
        SourceEntry(path="~/.claude/projects", format="claude-code",
                    resolved=str(Path("~/.claude/projects").expanduser()),
                    name="claude-code"),
        SourceEntry(path="/data/gpt", format="chatgpt", resolved="/data/gpt", name="chatgpt")]


# A ~ of a user that does not exist (or without a home folder) cannot be expanded: Path.expanduser
# raises RuntimeError, which load_config makes a config error naming the value.
NO_USER = "~nosuchuser-spine-test/x"


@pytest.mark.parametrize("text", [
    f'db = "{NO_USER}"\n',
    f'[[sources]]\npath = "{NO_USER}"\nformat = "claude-code"\n',
    f'[archive]\npath = "{NO_USER}"\n',
], ids=["db", "sources", "archive"])
def test_a_tilde_that_cannot_be_expanded_is_a_config_error(tmp_path, text):
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, text))
    assert str(exc.value) == (f"path {NO_USER!r}: the ~ cannot be expanded (no such user or no "
                              "home folder)")


def test_without_db_the_default_lies_below_the_config_folder(tmp_path):
    p = _write(tmp_path, "")
    assert load_config(p).db == str(p.resolve().parent / "knowledge" / "spine.db")


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="needs a file its owner cannot read (POSIX, not root)")
def test_an_unreadable_file_is_a_config_error(tmp_path):
    p = _write(tmp_path, "")
    p.chmod(0)
    try:
        with pytest.raises(ConfigError) as exc:
            load_config(p)
    finally:
        p.chmod(0o600)
    assert str(exc.value) == f"cannot read {p}: Permission denied"


def test_a_file_that_is_no_utf8_text_is_a_config_error(tmp_path):
    p = tmp_path / "spine.toml"
    p.write_bytes('author = "Jürgen"\n'.encode("latin-1"))
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert str(exc.value) == f"{p} is not UTF-8 text"


@pytest.mark.parametrize("value", ['""', '"  "', "5", "[]"])
def test_db_must_be_a_non_empty_string(tmp_path, value):
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, f"db = {value}\n"))
    assert str(exc.value) == "`db` must be a non-empty string"


@pytest.mark.parametrize("key, value, message", [
    ("path", "5", "[[sources]] #2: `path` must be a non-empty string"),
    ("path", '""', "[[sources]] #2: `path` must be a non-empty string"),
    ("path", '" "', "[[sources]] #2: `path` must be a non-empty string"),
    ("format", '["chatgpt"]', "[[sources]] #2: `format` must be a string"),
    ("format", "1", "[[sources]] #2: `format` must be a string"),
])
def test_source_path_and_format_types(tmp_path, key, value, message):
    entry = {"path": '"/data/x"', "format": '"chatgpt"', key: value}
    text = ('[[sources]]\npath = "/data/ok"\nformat = "chatgpt"\n\n'
            f'[[sources]]\npath = {entry["path"]}\nformat = {entry["format"]}\n')
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, text))
    assert str(exc.value) == message


def test_include_untagged_without_tags_is_a_config_error(tmp_path):
    text = _HINDSIGHT + "include_untagged = true\n"
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, text))
    assert str(exc.value) == "[sinks.main]: include_untagged needs a tags filter (tags)"
    cfg = load_config(_write(tmp_path, text + 'tags = ["ai"]\n'))
    assert cfg.sinks["main"].include_untagged


def test_db_optional_and_sink_optional(tmp_path):
    p = _write(tmp_path, """
[[sources]]
path = "/data/gpt"
format = "chatgpt"
""")
    cfg = load_config(p)
    assert cfg.db == str(p.resolve().parent / "knowledge" / "spine.db")     # the default
    assert cfg.sinks == {}
    assert len(cfg.sources) == 1


@pytest.mark.parametrize("text", ['sources = 3\n', 'sources = "x"\n',
                                  '[sources]\npath = "a"\nformat = "chatgpt"\n'])
def test_sources_of_another_type_is_an_error(tmp_path, text):
    # Hand-written: a value that is no array of tables is a ConfigError, not a crash.
    with pytest.raises(ConfigError, match=r"sources must be an array of tables"):
        load_config(_write(tmp_path, text))


def _source(fmt: str, path: str, name: str | None = None) -> str:
    """A [[sources]] entry of `fmt` at `path`, with `name = <name>` (TOML text) when given."""
    return (f'[[sources]]\npath = "{path}"\nformat = "{fmt}"\n'
            + (f"name = {name}\n" if name is not None else ""))


def test_source_name_defaults_to_format(tmp_path):
    cfg = load_config(_write(tmp_path, _source("openwebui", "/data/ow")))
    assert cfg.sources[0].name == "openwebui"


def test_source_name_given(tmp_path):
    cfg = load_config(_write(tmp_path, _source("openwebui", "/data/home", '"home"')
                             + _source("openwebui", "/data/work", '"work"')))
    assert [(s.name, s.format) for s in cfg.sources] == [("home", "openwebui"),
                                                       ("work", "openwebui")]


@pytest.mark.parametrize("name", ['"Home"', '"1x"', f'"{"a" * 41}"', '"a b"', '""', "5"])
def test_source_name_rule(tmp_path, name):
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, _source("chatgpt", "/data/ok")
                           + _source("openwebui", "/data/ow", name)))
    assert exc.value.message.code == "config.source_name"
    assert exc.value.message.params["number"] == "2"


@pytest.mark.parametrize("name", ["claude-chat-export", "home_2", "a" * 40, "x"])
def test_source_name_rule_accepts(tmp_path, name):
    cfg = load_config(_write(tmp_path, _source("openwebui", "/data/ow", f'"{name}"')))
    assert cfg.sources[0].name == name


def test_source_name_taken(tmp_path):
    """Two sources of one format without a name (the common hand-edit) get both the format as
    their name: one clear error naming both entries, not a silent merge."""
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, _source("chatgpt", "/data/gpt")
                           + _source("openwebui", "/data/home")
                           + _source("openwebui", "/data/work")))
    assert exc.value.message.code == "config.source_name_taken"
    assert str(exc.value) == ("[[sources]] #3: name 'openwebui' is taken by [[sources]] #2; "
                              "give each source of one format its own `name`")
    # The same name given twice, across formats.
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, _source("chatgpt", "/data/gpt", '"home"')
                           + _source("openwebui", "/data/home", '"home"')))
    assert exc.value.message.code == "config.source_name_taken"
    assert exc.value.message.params == {"number": "2", "name": "home", "other": "1"}
    # A name given for one equal to the other's format (its default name).
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, _source("openwebui", "/data/home")
                           + _source("chatgpt", "/data/gpt", '"openwebui"')))
    assert exc.value.message.code == "config.source_name_taken"


def test_every_format_is_a_source_name():
    """A source without `name` is named after its format: every format must be a valid name."""
    from spine.config import SOURCE_NAME
    from spine.normalizer import NORMALIZERS
    assert [fmt for fmt in NORMALIZERS if not SOURCE_NAME.fullmatch(fmt)] == []


def test_source_fetch_keys_parsed(tmp_path):
    cfg = load_config(_write(tmp_path, _source("openwebui", "/data/home")
                             + 'url = "https://ai.example"\n'
                             'api_key_file = "secrets/home-key"\ntimeout = 60\n'
                             + _source("openwebui", "/data/work", '"work"')
                             + 'url = "http://ai.local:8080/owui"\napi_key_env = "OWUI_KEY"\n'
                             + _source("openwebui", "/data/up", '"up"')))
    home, work, up = cfg.sources
    assert (home.url, home.api_key_env, home.api_key_file, home.timeout) == (
        "https://ai.example", None, str(tmp_path / "secrets" / "home-key"), 60.0)
    assert (work.url, work.api_key_env, work.api_key_file, work.timeout) == (
        "http://ai.local:8080/owui", "OWUI_KEY", None, None)
    assert (up.url, up.api_key_env, up.api_key_file, up.timeout) == (None, None, None, None)


@pytest.mark.parametrize("key", ['url = "https://x"', 'api_key_env = "K"',
                                 'api_key_file = "k"', "timeout = 5"])
def test_source_fetch_keys_need_a_format_that_fetches(tmp_path, key):
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, _source("openwebui", "/data/ow")
                           + _source("chatgpt", "/data/gpt") + key + "\n"))
    assert exc.value.message.code == "config.source_no_fetch"
    assert str(exc.value) == ("[[sources]] #2: format 'chatgpt' fetches nothing; `url`, "
                              "api_key_env, api_key_file and timeout are for openwebui")


@pytest.mark.parametrize("keys, named", [('api_key_env = "K"', "api_key_env"),
                                         ('api_key_file = "k"', "api_key_file"),
                                         ("timeout = 5", "timeout")])
def test_source_fetch_key_needs_url(tmp_path, keys, named):
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, _source("openwebui", "/data/ow") + keys + "\n"))
    assert exc.value.message.code == "config.source_fetch_needs_url"
    assert str(exc.value) == f"[[sources]] #1: {named} needs `url`"


def test_source_url_needs_key(tmp_path):
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, _source("openwebui", "/data/ow")
                           + 'url = "https://x"\ntimeout = 5\n'))
    assert exc.value.message.code == "config.source_url_needs_key"
    assert str(exc.value) == "[[sources]] #1: `url` needs api_key_env or api_key_file"


@pytest.mark.parametrize("value, problem", [('"ftp://x"', "needs http:// or https://"),
                                            ('"https://me:pw@x"',
                                             "must not hold a user or password")])
def test_source_url_checked_like_base_url(tmp_path, value, problem):
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, _source("openwebui", "/data/ow")
                           + f'url = {value}\napi_key_env = "K"\n'))
    assert exc.value.message.code == "config.base_url"
    assert str(exc.value) == (f"[[sources]] #1: url {problem} (an address "
                              f"http(s)://host[:port][/path])")
    assert "pw" not in str(exc.value)


@pytest.mark.parametrize("keys, code", [
    ('url = ""\napi_key_env = "K"', "config.not_a_string"),
    ('url = "https://x"\napi_key_env = ""', "config.not_a_string"),
    ('url = "https://x"\napi_key_env = "K"\napi_key_file = "k"', "config.two_secret_sources"),
    ('url = "https://x"\napi_key_env = "K"\ntimeout = 0', "config.not_positive_seconds"),
    ('url = "https://x"\napi_key_env = "K"\ntimeout = true', "config.not_positive_seconds"),
])
def test_source_fetch_values_checked(tmp_path, keys, code):
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, _source("openwebui", "/data/ow") + keys + "\n"))
    assert exc.value.message.code == code
    assert str(exc.value).startswith("[[sources]] #1: ")


def test_invalid_toml_raises(tmp_path):
    p = _write(tmp_path, "db = = =\n")
    with pytest.raises(ConfigError, match="invalid TOML"):
        load_config(p)


def test_sink_async_sources_and_timeout(tmp_path):
    p = _write(tmp_path, """
[hindsight.main]
url = "http://h:8989"
[sinks.main]
provider = "hindsight"
hindsight = "main"
bank = "k"
async_sources = ["claude-code"]
timeout = 300
""")
    cfg = load_config(p)
    assert cfg.sinks["main"].async_sources == ("claude-code",)
    assert cfg.sinks["main"].timeout == 300.0


def test_sink_async_sources_unknown_is_rejected(tmp_path):
    p = _write(tmp_path, """
[hindsight.main]
url = "http://h:8989"
[sinks.main]
provider = "hindsight"
hindsight = "main"
bank = "k"
async_sources = ["claude_code"]
""")
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert str(exc.value) == ("[sinks.main]: async_sources unknown source 'claude_code'; "
                              "valid: chatgpt, claude-chat, claude-code, hermes, openwebui, "
                              "perplexity")


def test_sink_async_sources_take_source_names_not_format_names(tmp_path):
    """The runner compares the source of a chat's events: a format whose events carry another
    source (claude-chat-export files are source claude-chat) could never match."""
    text = _HINDSIGHT + "async_sources = [{}]\n"
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, text.format('"claude-chat-export"')))
    assert str(exc.value) == (
        "[sinks.main]: async_sources unknown source 'claude-chat-export' (a format; its "
        "chats have the source 'claude-chat'); valid: chatgpt, claude-chat, claude-code, "
        "hermes, openwebui, perplexity")
    cfg = load_config(_write(tmp_path, text.format('"claude-chat", "hermes"')))
    assert cfg.sinks["main"].async_sources == ("claude-chat", "hermes")


def test_sink_timeout_must_be_a_positive_number(tmp_path):
    for bad in ('"soon"', "0", "-5", "true", "inf", "nan"):
        p = _write(tmp_path, _HINDSIGHT + f"timeout = {bad}\n")
        assert _config_error(tmp_path, p.read_text(encoding="utf-8")) == (
            "[sinks.main]: timeout must be a positive number (seconds)")


def test_sink_async_sources_default_empty(tmp_path):
    p = _write(tmp_path, """
[hindsight.main]
url = "http://h:8989"
[sinks.main]
provider = "hindsight"
hindsight = "main"
bank = "k"
""")
    cfg = load_config(p)
    assert cfg.sinks["main"].async_sources == () and cfg.sinks["main"].timeout is None


def test_sink_routing_keys_parsed(tmp_path):
    p = _write(tmp_path, """
[hindsight.main]
url = "http://h:8989"
[sinks.main]
provider = "hindsight"
hindsight = "main"
bank = "k"
tags = ["Medical", "Legal"]
include_untagged = true
""")
    cfg = load_config(p)
    assert cfg.sinks["main"].tags == ("Medical", "Legal")
    assert cfg.sinks["main"].include_untagged is True


def test_sink_routing_defaults(tmp_path):
    p = _write(tmp_path, _HINDSIGHT)
    cfg = load_config(p)
    assert cfg.sinks["main"].tags == () and cfg.sinks["main"].include_untagged is False


def test_sink_include_untagged_must_be_bool(tmp_path):
    p = _write(tmp_path, _HINDSIGHT + 'include_untagged = "yes"\n')
    with pytest.raises(ConfigError, match="include_untagged"):
        load_config(p)


def test_create_bank_defaults_to_true_and_parses_false(tmp_path):
    """A Hindsight sink creates its bank on the first delivery unless create_bank = false."""
    assert load_config(_write(tmp_path, _HINDSIGHT)).sinks["main"].create_bank is True
    cfg = load_config(_write(tmp_path, _HINDSIGHT + "create_bank = false\n"))
    assert cfg.sinks["main"].create_bank is False


def test_create_bank_must_be_bool(tmp_path):
    with pytest.raises(ConfigError, match="create_bank"):
        load_config(_write(tmp_path, _HINDSIGHT + 'create_bank = "no"\n'))


def test_multiple_sinks_parsed_in_declaration_order(tmp_path):
    p = _write(tmp_path, """
[hindsight.h]
url = "http://h:8989"

[sinks.med]
provider = "hindsight"
hindsight = "h"
bank = "med"
tags = ["Medical"]

[sinks.all]
provider = "hindsight"
hindsight = "h"
bank = "all"
""")
    cfg = load_config(p)
    assert list(cfg.sinks) == ["med", "all"]          # declaration order preserved
    assert cfg.sinks["med"].tags == ("Medical",) and cfg.sinks["med"].bank == "med"
    assert cfg.sinks["all"].tags == () and cfg.sinks["all"].bank == "all"


def test_a_sink_name_twice_is_invalid_toml(tmp_path):
    # TOML itself refuses a table defined twice: no check of its own.
    with pytest.raises(ConfigError, match="invalid TOML"):
        load_config(_write(tmp_path, _HINDSIGHT + '[sinks.main]\nprovider = "wiki"\n'))


def test_author_approval_and_with_author_parse(tmp_path):
    p = tmp_path / "spine.toml"
    p.write_text('author = "Ada Example"\n' + _TEAM + 'approval = "manual"\n'
                 'with_author = true\n', encoding="utf-8")
    cfg = load_config(p)
    assert cfg.author == "Ada Example"
    assert (cfg.sinks["team"].approval, cfg.sinks["team"].with_author) == ("manual", True)


def test_approval_defaults_to_auto_and_author_to_none(tmp_path):
    p = _write(tmp_path, _HINDSIGHT)
    cfg = load_config(p)
    assert cfg.author is None
    assert (cfg.sinks["main"].approval, cfg.sinks["main"].with_author) == ("auto", False)


def test_a_wiki_or_facts_sink_needs_an_author_that_names_its_chat_files(tmp_path):
    """The chat files of a wiki carry `author: "spine:<author>"` and a facts sink's commits name
    the author: either needs spine.toml's `author`, a name without a colon. Other sinks do
    not."""
    wiki = '[sinks.wiki]\nprovider = "wiki"\nrepo = "w"\n'
    for sinks in (wiki, _facts(), _HINDSIGHT + wiki):
        with pytest.raises(ConfigError) as exc:
            load_config(_write(tmp_path, sinks))
        assert exc.value.message.code == "config.author_missing"
        assert load_config(_write(tmp_path, 'author = "Ada"\n' + sinks)).author == "Ada"
    assert load_config(_write(tmp_path, _HINDSIGHT)).author is None
    for name in ("a:b", "spine:ada", ":"):
        with pytest.raises(ConfigError) as exc:
            load_config(_write(tmp_path, f'author = "{name}"\n' + wiki))
        assert exc.value.message.code == "config.author_invalid"
    # Without a wiki or facts sink the colon is no problem: no chat file carries the name.
    assert load_config(_write(tmp_path, 'author = "a:b"\n' + _HINDSIGHT)).author == "a:b"


def test_with_author_is_refused_on_a_wiki_and_kept_on_hindsight(tmp_path):
    """A wiki's chat files always name the author: `with_author` there is an error (any
    value), on a Hindsight sink it stays."""
    for value in ("true", "false"):
        with pytest.raises(ConfigError) as exc:
            load_config(_write(tmp_path, 'author = "Ada"\n[sinks.wiki]\nprovider = "wiki"\n'
                                         f'repo = "w"\nwith_author = {value}\n'))
        assert exc.value.message.code == "config.with_author_wiki"
    cfg = load_config(_write(tmp_path, 'author = "Ada"\n' + _HINDSIGHT + "with_author = true\n"))
    assert cfg.sinks["main"].with_author is True


def test_author_must_be_a_non_empty_string(tmp_path):
    p = _write(tmp_path, 'author = "  "\n')                 # whitespace only
    with pytest.raises(ConfigError, match="`author` must be a non-empty string"):
        load_config(p)
    p2 = _write(tmp_path, 'author = 3\n')                    # not a string
    with pytest.raises(ConfigError, match="`author` must be a non-empty string"):
        load_config(p2)


def test_author_email_parses_beside_author_and_alone(tmp_path):
    cfg = load_config(_write(tmp_path, 'author = "Ann Lee"\nauthor_email = " ann@example.org "\n'))
    assert (cfg.author, cfg.author_email) == ("Ann Lee", "ann@example.org")
    cfg = load_config(_write(tmp_path, 'author_email = "ann@example.org"\n'))
    assert (cfg.author, cfg.author_email) == (None, "ann@example.org")
    cfg = load_config(_write(tmp_path, ""))
    assert cfg.author_email is None


@pytest.mark.parametrize("value", ['" "', "3", '"a\\nb"', '"a\\u0000b"', '"<a@b>"', '"a>b"'])
def test_author_email_must_be_a_string_git_takes_as_it_is(tmp_path, value):
    """Empty, no string, a control character (a NUL cannot even reach git's environment), `<`
    or `>`: git would drop or refuse them, so the commits would not carry the email given."""
    with pytest.raises(ConfigError, match="`author_email` must be a non-empty string without"):
        load_config(_write(tmp_path, f"author_email = {value}\n"))


@pytest.mark.parametrize("value", ['"Ann <ann@example.org>"', '"a\\nb"', '"a\\tb"', '"a>"'])
def test_author_must_be_a_name_git_takes_as_it_is(tmp_path, value):
    """The commits name the author: git would drop a line break, `<` or `>` silently."""
    with pytest.raises(ConfigError, match="`author` must hold no control characters"):
        load_config(_write(tmp_path, f"author = {value}\n"))


# --- unknown keys are an error: a misspelled key must not silently change what a sink does ---

_SINK_VALID = ("api_key_env, api_key_file, approval, async_sources, bank, base_url, "
               "content, create_bank, dormant_days, hindsight, home, include_untagged, "
               "language, max_chat_age_days, merge_min_shared, "
               "merge_overlap, mode, page_batch_tokens, page_prompt, promote_chats, promote_days, "
               "provider, push_attempts, recent_limit, related_limit, related_min_shared, repo, "
               "review_limit, split_excerpt_chars, split_prompt, split_tokens, tags, timeout, "
               "vocabulary_chats, wiki, with_author")


def test_misspelled_approval_in_a_sink_is_an_error(tmp_path):
    # `aproval` would otherwise load as approval = "auto": the team bank would get every chat.
    p = _write(tmp_path, '[sinks.team]\nbank = "team"\naproval = "manual"\n')
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert str(exc.value) == f"[sinks.team]: unknown key(s): aproval; valid: {_SINK_VALID}"


def test_unknown_sink_keys_are_listed_sorted(tmp_path):
    # `approvals` is an easy slip: the command is `spine approvals`.
    p = _write(tmp_path, '[sinks.team]\nbnak = "team"\napprovals = "manual"\n')
    with pytest.raises(ConfigError, match=r"\[sinks\.team\]: unknown key\(s\): approvals, bnak; "
                                          r"valid: api_key_env, api_key_file, approval, "):
        load_config(p)


# --- every [sinks.<name>] names its provider, and takes only the keys of that provider ---

@pytest.mark.parametrize("line, message", [
    ("", "[sinks.main] needs a provider; valid: facts, hindsight, radar, wiki"),
    ('provider = "bogus"\n',
     "[sinks.main]: unknown provider 'bogus'; valid: facts, hindsight, radar, wiki"),
    ("provider = 5\n", "[sinks.main]: unknown provider 5; valid: facts, hindsight, radar, wiki"),
    ('provider = ["wiki"]\n',
     "[sinks.main]: unknown provider ['wiki']; valid: facts, hindsight, radar, wiki"),
])
def test_every_sink_names_a_known_provider(tmp_path, line, message):
    text = '[sinks.main]\n' + line + 'base_url = "http://x"\nbank = "k"\n'
    assert _config_error(tmp_path, text) == message


@pytest.mark.parametrize("provider, keys, refused", [
    ("hindsight", 'repo = "w"\n', "repo"),
    ("hindsight", 'wiki = "w"\nbase_url = "http://x"\n', "base_url, wiki"),
    ("hindsight", "home = true\npush_attempts = 2\n", "home, push_attempts"),
    ("hindsight", 'page_prompt = "p.md"\npromote_chats = 2\n', "page_prompt, promote_chats"),
    ("hindsight", 'api_key_env = "T"\n', "api_key_env"),
    ("radar", "with_author = false\n", "with_author"),
    ("radar", 'async_sources = ["claude-code"]\n', "async_sources"),
    ("radar", 'content = "chat"\n', "content"),
    ("radar", "create_bank = false\n", "create_bank"),
    ("wiki", "create_bank = true\n", "create_bank"),
    ("radar", 'hindsight = "h"\nwiki = "w"\n', "hindsight, wiki"),
    ("wiki", 'base_url = "http://x"\nbank = "k"\ntimeout = 60\n', "bank, base_url, timeout"),
    ("wiki", 'api_key_env = "T"\nasync_sources = []\n', "api_key_env, async_sources"),
    ("wiki", 'hindsight = "h"\n', "hindsight"),
])
def test_a_key_the_provider_does_not_take_is_an_error(tmp_path, provider, keys, refused):
    """Whether a key stands there counts, not its value: with_author = false on a radar and an
    empty async_sources on a wiki are refused too. The radar has no async mode, so it takes no
    async_sources."""
    own = {"wiki": 'repo = "w"\n', "hindsight": 'hindsight = "h"\nbank = "k"\n',
           "radar": 'base_url = "http://x"\nbank = "k"\n'}[provider]
    message = _config_error(tmp_path, '[hindsight.h]\nurl = "http://x"\n'
                                      f'[sinks.s]\nprovider = "{provider}"\n' + own + keys)
    assert message.startswith(f"[sinks.s]: not taken by provider {provider!r}: {refused}; "
                              f"valid: "), message
    if provider == "radar":
        assert message == (f"[sinks.s]: not taken by provider 'radar': {refused}; valid: "
                           f"api_key_env, api_key_file, approval, bank, base_url, "
                           f"include_untagged, provider, tags, timeout")


@pytest.mark.parametrize("provider, line, key", [
    ("radar", "base_url = 5\n", "base_url"), ("radar", 'bank = ["k"]\n', "bank"),
    ("radar", 'bank = " "\n', "bank"), ("radar", 'api_key_env = ""\n', "api_key_env"),
    ("radar", "api_key_file = 3\n", "api_key_file"), ("hindsight", 'hindsight = ""\n', "hindsight"),
    ("hindsight", "hindsight = 3\n", "hindsight"), ("hindsight", 'bank = " "\n', "bank"),
])
def test_base_url_bank_connection_and_api_key_sources_are_non_empty_strings(tmp_path, provider,
                                                                             line, key):
    own = {"radar": {"base_url": 'base_url = "http://x"\n'},
           "hindsight": {"hindsight": 'hindsight = "h"\n'}}[provider]
    given = own | {"bank": 'bank = "k"\n', key: line}
    text = (f'[hindsight.h]\nurl = "http://x"\n[sinks.s]\nprovider = "{provider}"\n'
            + "".join(given.values()))
    assert _config_error(tmp_path, text) == f"[sinks.s]: {key} must be a non-empty string"


_BAD_BASE_URLS = [
    ("localhost:8888", "needs http:// or https://"),
    ("ftp://h/v1", "needs http:// or https://"),
    ("http:///v1", "needs a host"),
    ("http://a..b:8888", "has a host that is no valid name"),
    (f"http://{'a' * 70}.lan", "has a host that is no valid name"),
    ("http://user:s3cret@h:8888", "must not hold a user or password"),
    ("http://s3cret@h", "must not hold a user or password"),
    ("http://h:s3cret", "has a port that is no number from 0 to 65535"),
    ("http://h:70000", "has a port that is no number from 0 to 65535"),
    ("http://[::1", "is no URL"),
]


@pytest.mark.parametrize("url, rule", _BAD_BASE_URLS)
def test_a_radar_base_url_is_an_http_url_without_credentials(tmp_path, url, rule):
    text = f'[sinks.s]\nprovider = "radar"\nbase_url = "{url}"\nbank = "b"\n'
    message = _config_error(tmp_path, text)
    assert message == (f"[sinks.s]: base_url {rule} (an address "
                       f"http(s)://host[:port][/path])")
    assert "s3cret" not in message and url not in message


@pytest.mark.parametrize("url, rule", _BAD_BASE_URLS)
def test_a_hindsight_url_is_an_http_url_without_credentials(tmp_path, url, rule):
    message = _config_error(tmp_path, f'[hindsight.h]\nurl = "{url}"\n')
    assert message == f"[hindsight.h]: url {rule} (an address http(s)://host[:port][/path])"
    assert "s3cret" not in message and url not in message


@pytest.mark.parametrize("url, rule", _BAD_BASE_URLS)
def test_the_enrich_base_url_is_an_http_url_without_credentials(tmp_path, url, rule):
    message = _config_error(tmp_path, _enrich_block(base_url=f'"{url}"'))
    assert message == f"[enrich] base_url {rule} (an address http(s)://host[:port][/path])"
    assert "s3cret" not in message and url not in message


@pytest.mark.parametrize("url", ["http://h", "https://h.example:8888/v1/", "http://[::1]:4000",
                                 "http://127.0.0.1:1/x?y=1", "HTTP://H"])
def test_a_valid_base_url_loads(tmp_path, url):
    cfg = load_config(_write(tmp_path, f'[hindsight.h]\nurl = "{url}"\n'
                                       f'[sinks.s]\nprovider = "hindsight"\nhindsight = "h"\n'
                                       f'bank = "b"\n'
                                       f'[sinks.r]\nprovider = "radar"\nbase_url = "{url}"\n'
                                       f'bank = "b"\n'
                             + _enrich_block(base_url=f'"{url}"')))
    assert cfg.sinks["s"].base_url == cfg.sinks["r"].base_url == cfg.enrich.base_url == url


# --- a secret never stands in spine.toml: api_key_env or api_key_file names where it is ---

def test_inline_api_key_is_an_unknown_key(tmp_path):
    assert _config_error(tmp_path, _HINDSIGHT + 'api_key = "x"\n').startswith(
        "[sinks.main]: unknown key(s): api_key; valid: ")
    assert _config_error(tmp_path, _enrich_block(api_key='"x"')).startswith(
        "[enrich]: unknown key(s): api_key; valid: ")


def test_api_key_file_is_anchored_to_the_config_dir(tmp_path):
    cfg = load_config(_write(tmp_path, _HINDSIGHT.replace(
                                 '"http://x"\n', '"http://x"\ntoken_file = "secrets/hs.key"\n')
                             + '[sinks.news]\nprovider = "radar"\nbase_url = "http://r"\n'
                             'bank = "radar"\napi_key_env = "RADAR_KEY"\n'
                             + _enrich_block(api_key_file='"secrets/llm.key"')))
    hs, news = cfg.sinks["main"], cfg.sinks["news"]
    assert hs.api_key_file == str(tmp_path / "secrets" / "hs.key")
    assert (hs.api_key_env, hs.api_key) == (None, None)           # read by spine.wiring only
    assert (news.api_key_env, news.api_key_file, news.api_key) == ("RADAR_KEY", None, None)
    assert (cfg.enrich.api_key_env, cfg.enrich.api_key_file, cfg.enrich.api_key) == (
        None, str(tmp_path / "secrets" / "llm.key"), None)


def test_api_key_env_and_file_together_are_refused(tmp_path):
    both = 'api_key_env = "K"\napi_key_file = "k.key"\n'
    assert (_config_error(tmp_path, '[sinks.r]\nprovider = "radar"\nbase_url = "http://x"\n'
                                    'bank = "b"\n' + both)
            == "[sinks.r]: api_key_env or api_key_file, not both")
    assert (_config_error(tmp_path, _enrich_block(api_key_env='"K"', api_key_file='"k.key"'))
            == "[enrich] api_key_env or api_key_file, not both")


def test_wiki_takes_no_api_key_file(tmp_path):
    message = _config_error(tmp_path, '[sinks.s]\nprovider = "wiki"\nrepo = "w"\n'
                                      'api_key_file = "k.key"\n')
    assert message.startswith("[sinks.s]: not taken by provider 'wiki': api_key_file; valid: ")


def test_a_wiki_sink_needs_repo(tmp_path):
    assert _config_error(tmp_path, '[sinks.wiki]\nprovider = "wiki"\n') == (
        "[sinks.wiki]: provider 'wiki' needs repo")


def test_a_hindsight_or_radar_sink_needs_its_server_and_bank(tmp_path):
    # Nothing supplies them at run time: spine.toml names them.
    assert _config_error(tmp_path, '[hindsight.h]\nurl = "http://x"\n'
                                   '[sinks.k]\nprovider = "hindsight"\nhindsight = "h"\n') == (
        "[sinks.k]: provider 'hindsight' needs bank")
    assert _config_error(tmp_path, '[sinks.r]\nprovider = "radar"\n') == (
        "[sinks.r]: provider 'radar' needs base_url, bank")


def test_provider_keys_match_the_registered_sinks():
    # spine.config cannot import spine.sink (spine.sink loads the wiki, which imports
    # spine.config): its own table must name the registered providers, and give with_author to
    # those whose builder hands the author on when asked (a wiki always does).
    from spine.config import SINK_PROVIDER_KEYS
    from spine.sink import SINK_BUILDERS
    assert set(SINK_PROVIDER_KEYS) == set(SINK_BUILDERS)
    assert {p for p, keys in SINK_PROVIDER_KEYS.items() if "with_author" in keys} == {
        "hindsight"}


# --- the facts sink: its facts wiki's connection with a token, its clone, [enrich] ---

_FACTS_CONN = ('[wikis.facts]\nweb_url = "https://git.example/you/facts"\nforge = "forgejo"\n')
_FACTS_TOKEN = 'token_file = ".facts-token"\n'
_FACTS_SINK = '[sinks.facts]\nprovider = "facts"\n'


def _facts(sink_keys: str = 'wiki = "facts"\nrepo = "wikis/facts"\n', *,
           token: str = _FACTS_TOKEN, enrich: bool = True) -> str:
    """A facts sink with `sink_keys` on the connection [wikis.facts] (with `token`), with an
    [enrich] unless `enrich` is false."""
    enrich_table = '[enrich]\nbase_url = "http://x"\nmodel = "m"\ntags = "t.txt"\n'
    return _FACTS_CONN + token + _FACTS_SINK + sink_keys + (enrich_table if enrich else "")


def test_facts_sink_keys_and_errors(tmp_path):
    sink = load_config(_write(tmp_path, AUTHOR_LINE + _facts())).sinks["facts"]
    assert (sink.provider, sink.connection, sink.repo, sink.max_chat_age_days) == (
        "facts", "facts", str(tmp_path / "wikis" / "facts"), 30)
    assert (sink.forge, sink.web_url, sink.clone_url, sink.branch, sink.token_file,
            sink.token_env) == (
        "forgejo", "https://git.example/you/facts", "https://git.example/you/facts.git", "main",
        str(tmp_path / ".facts-token"), None)
    assert (sink.mode, sink.push_attempts, sink.approval) == (None, None, "auto")
    from spine.config import cursor_namespace
    assert cursor_namespace(sink) == str((tmp_path / "wikis" / "facts").resolve())
    keys = 'wiki = "facts"\nrepo = "f"\nmax_chat_age_days = 7\ntags = ["homelab"]\n'
    sink = load_config(_write(tmp_path, AUTHOR_LINE + _facts(keys))).sinks["facts"]
    assert (sink.max_chat_age_days, sink.tags) == (7, ("homelab",))

    def error(text: str) -> str:
        return _config_error(tmp_path, AUTHOR_LINE + text)

    assert error(_facts('repo = "f"\n')) == "[sinks.facts]: provider 'facts' needs wiki"
    assert error(_facts('wiki = "facts"\n')) == "[sinks.facts]: provider 'facts' needs repo"
    assert error(_facts("")) == "[sinks.facts]: provider 'facts' needs wiki, repo"
    assert error(_facts('wiki = "facts"\nrepo = "f"\n', token="")) == (
        "[sinks.facts]: provider 'facts' needs a wiki connection with a token (token_env or "
        "token_file in its [wikis.<name>]): Spine pushes the facts you confirm directly")
    for key in ('mode = "direct_write"\n', "push_attempts = 2\n",
                "with_author = true\n", 'bank = "b"\n'):
        assert error(_facts('wiki = "facts"\nrepo = "f"\n' + key)).startswith(
            f"[sinks.facts]: not taken by provider 'facts': {key.split(' =')[0]}; valid: ")
    assert error(_facts('wiki = "facts"\nrepo = "f"\napproval = "manual"\n')) == (
        "[sinks.facts]: provider 'facts' takes no approval = \"manual\" (you confirm or reject "
        "each of its proposals)")
    for value in ("0", "-1", "1.5", "true", '"30"'):
        assert error(_facts(f'wiki = "facts"\nrepo = "f"\nmax_chat_age_days = {value}\n')) == (
            "[sinks.facts]: max_chat_age_days must be a positive integer")
    assert error(_facts(enrich=False)) == (
        "[sinks.facts]: provider 'facts' needs [enrich] (its facts come from the chats' "
        "enrichment)")
    assert error(_facts('wiki = "nope"\nrepo = "f"\n')) == (
        "[sinks.facts]: wiki 'nope' is no connection in spine.toml")


def test_unknown_top_level_key_is_an_error(tmp_path):
    p = _write(tmp_path, 'approval = "manual"\n[sinks.team]\n')
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert str(exc.value) == ("unknown top-level key(s): approval; "
                              "valid: app, archive, author, author_email, db, enrich, hindsight, "
                              "sinks, sources, wikis")


def test_unknown_source_key_is_an_error(tmp_path):
    p = _write(tmp_path, '[[sources]]\npath = "/a"\nformat = "chatgpt"\n\n'
                         '[[sources]]\npath = "/b"\nformat = "chatgpt"\nrecursive = true\n')
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert str(exc.value) == ("[[sources]] #2: unknown key(s): recursive; valid: api_key_env, "
                              "api_key_file, format, name, path, timeout, url")


def _example():
    return Path(__file__).resolve().parent.parent / "spine.toml.example"


def test_example_config_loads(tmp_path):
    cfg = load_config(_example())
    assert list(cfg.sinks) == ["main"] and len(cfg.sources) == 5
    main = cfg.sinks["main"]
    assert (main.base_url, main.bank, main.api_key_file) == (
        "http://hindsight.example:8989", "knowledge",
        str(_example().parent / "secrets" / "hindsight.key"))
    assert list(cfg.hindsight) == ["server"] and cfg.wikis == {}


def test_example_config_loads_with_every_commented_key_enabled(tmp_path):
    # Uncomment every documented `# key = value` line and `# [table]` header (not prose that
    # happens to contain an `=`), and the indented items and closing `# ]` of an array written
    # over several lines: each key the example documents must be one the parser accepts.
    import re
    value = r'("[^"]*"|\[[^\]]*\]|\{.*\}|[\d._]+|true|false)'
    text = re.sub(rf'(?m)^# (?=\w+\s*=\s*{value}\s*(#.*)?$|\[|\s+"|\]$)', "",
                  _example().read_text(encoding="utf-8"))
    cfg = load_config(_write(tmp_path, text))
    assert list(cfg.sinks) == ["main", "radar", "med", "team", "home", "wiki", "team_wiki",
                               "facts"]
    assert (list(cfg.hindsight), list(cfg.wikis)) == (["server"], ["wiki", "team_wiki", "facts"])
    # The facts sink on its facts wiki, with its clone and the default age limit.
    facts = cfg.sinks["facts"]
    assert (facts.provider, facts.connection, facts.repo, facts.web_url, facts.token_file,
            facts.max_chat_age_days) == (
        "facts", "facts", str(tmp_path / "wikis" / "facts"), "https://git.example/you/facts",
        str(tmp_path / ".facts-token"), 30)
    # Three sinks on one server, each with its own bank.
    assert {cfg.sinks[name].base_url for name in ("main", "med", "team")} == {
        "http://hindsight.example:8989"}
    assert cfg.sinks["team"].approval == "manual" and cfg.author == "Your Name"
    assert cfg.sinks["team"].content == "summary"       # it needs the wiki below: it loads
    # First the local home wiki: no forge, no pages, no approval, no tags (spec §5.1).
    from spine.config import home_wiki
    home = cfg.sinks["home"]
    assert (home.provider, home.repo, home.home, home.forge, home.web_url,
            home.approval, home.tags) == (
        "wiki", str(tmp_path / "wikis" / "home"), True, None, None, "auto", ())
    assert home_wiki(cfg) is home
    # Then your wiki on a forge, with pages, a further wiki that copies from the home wiki.
    wiki = cfg.sinks["wiki"]
    assert (wiki.provider, wiki.repo, wiki.home) == ("wiki", str(Path.home() / "wiki"), None)
    # Its connection's keys and the switches (token_file is the alternative to token_env, so
    # the example leaves it commented).
    assert (wiki.forge, wiki.web_url, wiki.clone_url, wiki.token_env, wiki.token_file,
            wiki.branch, wiki.mode, wiki.approval, wiki.push_attempts) == (
        "forgejo", "https://git.example/you/wiki", "https://git.example/you/wiki.git",
        "SPINE_WIKI_TOKEN", None, "main", "direct_write", "manual", 3)
    assert cfg.wikis["wiki"]["description"] == "My notes, written from my chats"
    assert wiki.language == "en"
    # The shared wiki beside it copies from the home wiki, too.
    shared = cfg.sinks["team_wiki"]
    assert (shared.provider, shared.repo, shared.home, shared.tags,
            shared.approval, shared.with_author, shared.token_file) == (
        "wiki", str(Path.home() / "team-wiki"), None, ("homelab", "ai"), "manual", False,
        str(tmp_path / ".team-wiki-token"))
    assert wiki.wiki_rules == {"promote_chats": 3, "promote_days": 14, "dormant_days": 182,
                               "vocabulary_chats": 2, "merge_overlap": 0.6,
                               "merge_min_shared": 5, "review_limit": 30,
                               "recent_limit": 10}
    from spine.wiki.topics import Rules
    assert Rules(**wiki.wiki_rules) == Rules()          # the example documents the defaults
    assert (wiki.page_prompt, wiki.split_prompt) == (
        str(tmp_path / "page-prompt.md"), str(tmp_path / "split-prompt.md"))
    from spine.wiki.plan import PageRules
    assert wiki.page_rules == {"batch_tokens": 20000, "split_tokens": 4000, "related_limit": 5,
                               "related_min_shared": 2, "split_excerpt_chars": 600}
    assert PageRules(**wiki.page_rules) == PageRules()  # the defaults, too
    e = cfg.enrich
    assert e is not None and e.tags == str(tmp_path / "tags.txt")
    assert (e.language, e.max_input_tokens, e.max_output_tokens, e.timeout) == (
        "de", 100_000, 8192, 900.0)
    assert e.extra_body == {"chat_template_kwargs": {"enable_thinking": False}}
    assert e.thinking_off == str(tmp_path / "ways.json")
    # A secret never stands in spine.toml: the example names the file that holds it.
    assert (e.api_key_env, e.api_key_file, e.api_key) == (
        None, str(tmp_path / "secrets" / "llm.key"), None)
    hindsight_key = (None, str(tmp_path / "secrets" / "hindsight.key"))   # the server's
    assert {name: (s.api_key_env, s.api_key_file) for name, s in cfg.sinks.items()
            if s.api_key_env or s.api_key_file} == {
        "main": hindsight_key, "med": hindsight_key, "team": hindsight_key,
        "radar": (None, str(tmp_path / "secrets" / "radar.key"))}
    assert (e.prompt, e.merge_prompt, e.chars_per_token) == (
        str(tmp_path / "enrich-prompt.md"), str(tmp_path / "merge-prompt.md"), 3.0)
    # The OpenWebUI source: a name of its own, and its fetch with the file of its key.
    assert [s.name for s in cfg.sources] == [
        "perplexity", "chatgpt", "claude-code", "claude-chat", "hermes", "home"]
    owui = cfg.sources[-1]
    assert (owui.format, owui.url, owui.api_key_env, owui.api_key_file, owui.timeout) == (
        "openwebui", "https://openwebui.example.org", None,
        str(tmp_path / "secrets" / "source-home-api-key"), 300.0)


def test_approval_must_be_a_string_value(tmp_path):
    p = _write(tmp_path, _TEAM + "approval = 3\n")
    with pytest.raises(ConfigError, match=r"""\[sinks\.team\]: approval must be "auto" or "manual\""""):
        load_config(p)


def test_author_is_stored_stripped(tmp_path):
    assert load_config(_write(tmp_path, 'author = " Ada "\n')).author == "Ada"


# --- a manual sink needs a bank of its own: a second sink on it would deliver every chat into
# it, and on its connection consume the manual sink's approvals (they share the retry list) ---

def _two(tmp_path, first, second):
    return _write(tmp_path, _HINDSIGHT.replace('"k"', '"team"') + f"{first}\n" + _TEAM
                  + f"{second}\n")


def test_manual_sink_sharing_provider_and_bank_is_an_error(tmp_path):
    for first, second in (("", 'approval = "manual"'), ('approval = "manual"', ""),
                          ('approval = "manual"', 'approval = "manual"')):
        with pytest.raises(ConfigError) as exc:
            load_config(_two(tmp_path, first, second))
        assert str(exc.value) == ("[sinks.team]: same bank as 'main'; a sink with "
                                  'approval = "manual" needs a bank of its own')


def test_auto_sinks_sharing_a_bank_still_load(tmp_path):
    # Only a warning at sync time (see test_cli_sync_warns_on_two_sinks_sharing_a_bank).
    assert list(load_config(_two(tmp_path, "", "")).sinks) == ["main", "team"]


def test_manual_sink_with_its_own_provider_or_bank_loads(tmp_path):
    p = _write(tmp_path, '[sinks.main]\nprovider = "radar"\nbase_url = "http://x"\n'
                         'bank = "team"\n' + _TEAM + 'approval = "manual"\n'
                         '[sinks.other]\nprovider = "hindsight"\nhindsight = "team"\n'
                         'bank = "k"\n')
    assert list(load_config(p).sinks) == ["main", "team", "other"]


# --- the wiki sink: repo and thresholds ---

def test_wiki_sink_parses_repo_and_rules(tmp_path):
    p = _write(tmp_path, AUTHOR_LINE + '[sinks.wiki]\nprovider = "wiki"\nrepo = "wiki-repo"\n'
                         'promote_chats = 4\npromote_days = 0\n'
                         'dormant_days = 90\nvocabulary_chats = 1\nmerge_overlap = 1\n'
                         'merge_min_shared = 2\nreview_limit = 10\n')
    sink = load_config(p).sinks["wiki"]
    assert sink.repo == str(tmp_path / "wiki-repo")             # relative: next to the config
    assert sink.wiki_rules == {"promote_chats": 4, "promote_days": 0, "dormant_days": 90,
                               "vocabulary_chats": 1, "merge_overlap": 1.0,
                               "merge_min_shared": 2, "review_limit": 10}
    assert type(sink.wiki_rules["merge_overlap"]) is float      # TOML int 1 -> 1.0

    # Only the thresholds given; an absolute path is kept.
    p = _write(tmp_path, AUTHOR_LINE + '[sinks.wiki]\nprovider = "wiki"\nrepo = "/abs/wiki"\n'
                         'merge_overlap = 0.5\n')
    sink = load_config(p).sinks["wiki"]
    assert (sink.repo, sink.wiki_rules) == ("/abs/wiki", {"merge_overlap": 0.5})

    # A sink without the keys: None and no thresholds.
    sink = load_config(_write(tmp_path, AUTHOR_LINE + _HINDSIGHT)).sinks["main"]
    assert (sink.repo, sink.wiki_rules) == (None, {})


def test_wiki_rule_keys_are_the_rules_fields():
    # spine.config keeps its own list of the thresholds: a field added to or renamed in Rules
    # must not go unnoticed there.
    import dataclasses
    from spine.config import _WIKI_RULES
    from spine.wiki.topics import Rules
    assert set(_WIKI_RULES) == {f.name for f in dataclasses.fields(Rules)}


def test_wiki_rule_errors(tmp_path):
    def error(keys: str) -> str:
        return _config_error(tmp_path, AUTHOR_LINE + _wiki(keys))

    assert (error("promote_chats = 0\n")
            == "[sinks.wiki]: promote_chats must be a positive integer")
    assert (error("merge_overlap = 1.5\n")
            == "[sinks.wiki]: merge_overlap must be a number above 0 and at most 1")
    assert (error("promote_days = -1\n")
            == "[sinks.wiki]: promote_days must be a non-negative integer")
    for key in ("promote_chats", "vocabulary_chats", "merge_min_shared", "review_limit",
                "recent_limit"):
        for bad in ("0", "-2", "1.5", "true", '"3"'):
            assert error(f"{key} = {bad}\n") == f"[sinks.wiki]: {key} must be a positive integer"
    for key in ("promote_days", "dormant_days"):
        for bad in ("-1", "0.5", "false", '"14"'):
            assert (error(f"{key} = {bad}\n")
                    == f"[sinks.wiki]: {key} must be a non-negative integer")
    # 0 would let a merge be suggested for two topics without a shared chat.
    for bad in ("0", "0.0", "-0.1", "1.01", "true", '"0.6"', "nan", "inf"):
        assert (error(f"merge_overlap = {bad}\n")
                == "[sinks.wiki]: merge_overlap must be a number above 0 and at most 1")
    for bad in ('""', '"  "', "3", "[]"):
        assert (_config_error(tmp_path, AUTHOR_LINE + f'[sinks.wiki]\nprovider = "wiki"\n'
                                        f'repo = {bad}\n')
                == "[sinks.wiki]: repo must be a non-empty string")
    # The smallest and largest legal values load.
    text = _wiki("promote_chats = 1\npromote_days = 0\ndormant_days = 0\nmerge_overlap = 1e-9\n"
                 "merge_min_shared = 1\n")
    sink = load_config(_write(tmp_path, AUTHOR_LINE + text)).sinks["wiki"]
    assert sink.wiki_rules == {"promote_chats": 1, "promote_days": 0, "dormant_days": 0,
                               "merge_overlap": 1e-9, "merge_min_shared": 1}


def test_wiki_page_keys_parse_and_anchor(tmp_path):
    p = _write(tmp_path, AUTHOR_LINE + '[sinks.wiki]\nprovider = "wiki"\nrepo = "wiki-repo"\n'
                         'page_prompt = "~/page-prompt.md"\n'
                         'split_prompt = "split.md"\npage_batch_tokens = 30000\n'
                         'split_tokens = 5000\nrelated_limit = 3\nrelated_min_shared = 1\n'
                         'split_excerpt_chars = 400\n')
    sink = load_config(p).sinks["wiki"]
    assert (sink.page_prompt, sink.split_prompt) == (
        str(Path.home() / "page-prompt.md"), str(tmp_path / "split.md"))
    # Under the names of PageRules (page_batch_tokens -> batch_tokens), in its order.
    assert list(sink.page_rules.items()) == [
        ("batch_tokens", 30000), ("split_tokens", 5000), ("related_limit", 3),
        ("related_min_shared", 1), ("split_excerpt_chars", 400)]
    from spine.wiki.plan import PageRules
    assert PageRules(**sink.page_rules) == PageRules(30000, 5000, 3, 1, 400)

    # Only the values given; without the keys: None and no page rules.
    p = _write(tmp_path, AUTHOR_LINE + _wiki("split_tokens = 1\n"))
    sink = load_config(p).sinks["wiki"]
    assert (sink.page_prompt, sink.split_prompt, sink.page_rules) == (
        None, None, {"split_tokens": 1})
    sink = load_config(_write(tmp_path, AUTHOR_LINE + _HINDSIGHT)).sinks["main"]
    assert (sink.page_prompt, sink.split_prompt, sink.page_rules) == (None, None, {})


def test_page_rule_keys_are_the_page_rules_fields():
    # spine.config keeps its own list of the page thresholds: a field added to or renamed in
    # PageRules must not go unnoticed there.
    import dataclasses
    from spine.config import PAGE_RULE_KEYS
    from spine.wiki.plan import PageRules
    assert list(PAGE_RULE_KEYS.values()) == [f.name for f in dataclasses.fields(PageRules)]


def test_wiki_page_rule_errors(tmp_path):
    def error(keys: str) -> str:
        return _config_error(tmp_path, _wiki(keys))

    assert error("split_tokens = 0\n") == "[sinks.wiki]: split_tokens must be a positive integer"
    assert error('page_prompt = ""\n') == "[sinks.wiki]: page_prompt must be a non-empty string"
    for key in ("page_batch_tokens", "split_tokens", "related_limit", "related_min_shared",
                "split_excerpt_chars"):
        for bad in ("0", "-2", "1.5", "true", '"3"'):
            assert error(f"{key} = {bad}\n") == f"[sinks.wiki]: {key} must be a positive integer"
    for key in ("page_prompt", "split_prompt"):
        for bad in ('""', '"  "', "3", "[]"):
            assert (error(f"{key} = {bad}\n")
                    == f"[sinks.wiki]: {key} must be a non-empty string")


def test_wiki_takes_a_language(tmp_path):
    cfg = load_config(_write(tmp_path, AUTHOR_LINE + _wiki('language = "en"\n')))
    assert cfg.sinks["wiki"].language == "en"
    # Absent: None; the fallback to [enrich] language is chosen when the wiki is prepared.
    assert load_config(_write(tmp_path, AUTHOR_LINE + _wiki(""))).sinks["wiki"].language is None


@pytest.mark.parametrize("value", ['""', '"  "', "3"])
def test_wiki_language_must_be_a_non_empty_string(tmp_path, value):
    with pytest.raises(ConfigError,
                       match=r"^\[sinks\.wiki\]: language must be a non-empty string$"):
        load_config(_write(tmp_path, _wiki(f"language = {value}\n")))


def test_language_is_no_key_of_hindsight(tmp_path):
    with pytest.raises(ConfigError, match="not taken by provider 'hindsight': language"):
        load_config(_write(tmp_path, _HINDSIGHT + 'language = "English"\n'))


def test_manual_wiki_is_allowed(tmp_path):
    """approval is a switch of every wiki: "manual" puts the approval gate in front of it, as in
    front of any sink. A wiki has no bank, so it shares none with a manual sink."""
    text = ('[sinks.own]\nprovider = "wiki"\nrepo = "a"\napproval = "manual"\n'
            + _TEAM + 'approval = "manual"\n')
    sinks = load_config(_write(tmp_path, AUTHOR_LINE + text)).sinks
    assert (sinks["own"].approval, sinks["own"].repo) == ("manual", str(tmp_path.resolve() / "a"))
    assert sinks["team"].approval == "manual"
    assert load_config(_write(tmp_path, AUTHOR_LINE
                              + text.replace("manual", "auto"))).sinks["own"].approval \
        == "auto"


# --- the wiki's forge: its connection [wikis.<name>] says where it pulls from and publishes to ---

# The wiki's remote fields of SinkConfig, and its switches.
_FORGE_KEYS = ("forge", "web_url", "clone_url", "branch", "mode", "token_env", "token_file",
               "home", "push_attempts")
# The keys of a wiki connection on Forgejo.
_FORGE = 'web_url = "https://git.example/Karl/wiki"\nforge = "forgejo"\n'


def _wiki(keys: str, name: str = "wiki", conn: str | None = None) -> str:
    """The wiki sink `name` on the repo w with `keys`; with `conn`, the keys of its connection
    [wikis.<name>] (written before it), a wiki on a forge."""
    if conn is None:
        return f'[sinks.{name}]\nprovider = "wiki"\nrepo = "w"\n' + keys
    return (f'[wikis.{name}]\n{conn}[sinks.{name}]\nprovider = "wiki"\nrepo = "w"\n'
            f'wiki = "{name}"\n' + keys)


def test_maintain_pages_is_refused_with_a_pointer_at_the_wiki_settings(tmp_path):
    # Whether this instance writes a wiki's pages is the wiki's own _meta/wiki.toml: the old
    # key is an error (config.maintain_pages), true or false, before any other check of the
    # table; another provider does not know it at all.
    for value in ("false", "true", '"no"'):
        with pytest.raises(ConfigError) as exc:
            load_config(_write(tmp_path, AUTHOR_LINE + _wiki(f"maintain_pages = {value}\n"
                                                             "bogus = 1\n")))
        assert exc.value.message.code == "config.maintain_pages", value
        assert str(exc.value) == (
            "[sinks.wiki]: maintain_pages is not taken any more: remove the line from "
            "spine.toml (a `maintain_pages = false` the app wrote for the home wiki needs "
            "nothing else); the wiki's _meta/wiki.toml says whether topic pages are built and "
            "by whom (spine wiki settings --sink wiki --pages yes|no)")
    assert _config_error(tmp_path, _HINDSIGHT + "maintain_pages = false\n").startswith(
        "[sinks.main]: unknown key(s): maintain_pages; valid: ")


def test_a_wiki_takes_its_page_keys_whoever_builds_its_pages(tmp_path):
    # Whether this instance builds the pages is known only from the wiki's repo: spine.toml
    # takes the page keys of any wiki.
    for key, value in (("page_prompt", '"p.md"'), ("split_prompt", '"s.md"'),
                       ("page_batch_tokens", "9"), ("related_limit", "1"),
                       ("related_min_shared", "1"), ("split_excerpt_chars", "9"),
                       ("recent_limit", "1")):
        load_config(_write(tmp_path, AUTHOR_LINE + _wiki(f"{key} = {value}\n")))


def test_a_wiki_takes_max_chat_age_days(tmp_path):
    # How old a chat may be for its facts to stay in the user's facts file of the wiki
    # (_facts/<name>.json); 30 where the table names none, local wiki or on a forge.
    def load(text: str):
        return load_config(_write(tmp_path, AUTHOR_LINE + text)).sinks["wiki"]

    assert load(_wiki("")).max_chat_age_days == 30
    assert load(_wiki("", conn=_FORGE)).max_chat_age_days == 30
    assert load(_wiki("max_chat_age_days = 7\n")).max_chat_age_days == 7
    assert load(_wiki("max_chat_age_days = 7\n", conn=_FORGE)).max_chat_age_days == 7
    for value in ("0", "-1", "1.5", "true", '"30"'):
        assert _config_error(tmp_path, AUTHOR_LINE + _wiki(f"max_chat_age_days = {value}\n")) == (
            "[sinks.wiki]: max_chat_age_days must be a positive integer")


def test_wiki_forge_keys_parse(tmp_path):
    sink = load_config(_write(tmp_path, AUTHOR_LINE + _wiki(
        'mode = "pr_only"\n',
        conn=_FORGE + 'branch = "trunk"\ntoken_env = "SPINE_WIKI_TOKEN"\n'))).sinks["wiki"]
    assert (sink.forge, sink.web_url, sink.clone_url, sink.branch, sink.mode, sink.token_env,
            sink.token_file) == (
        "forgejo", "https://git.example/Karl/wiki", "https://git.example/Karl/wiki.git",
        "trunk", "pr_only", "SPINE_WIKI_TOKEN", None)
    # token_file is a path, anchored like repo: relative below the config's folder, ~ expanded.
    for given, anchored in ((".forgejo-token", str(tmp_path / ".forgejo-token")),
                            ("~/tok", str(Path.home() / "tok")), ("/run/tok", "/run/tok")):
        sink = load_config(_write(tmp_path, AUTHOR_LINE + _wiki(
            'mode = "direct_write"\n',
            conn=_FORGE + f'token_file = "{given}"\n'))).sinks["wiki"]
        assert (sink.token_file, sink.token_env, sink.mode) == (anchored, None, "direct_write")
    # With a connection, an absent branch, mode and push_attempts are their effective defaults
    # (DEFAULT_BRANCH, DEFAULT_MODE, DEFAULT_PUSH_ATTEMPTS).
    sink = load_config(_write(tmp_path, AUTHOR_LINE + _wiki("", conn=_FORGE))).sinks["wiki"]
    assert (sink.branch, sink.push_attempts, sink.mode) == ("main", 3, "direct_write")
    # Without a connection: None.
    sink = load_config(_write(tmp_path, AUTHOR_LINE + _wiki(""))).sinks["wiki"]
    assert {key: getattr(sink, key) for key in _FORGE_KEYS} == dict.fromkeys(_FORGE_KEYS)
    sink = load_config(_write(tmp_path, AUTHOR_LINE + _HINDSIGHT)).sinks["main"]
    assert [getattr(sink, key) for key in _FORGE_KEYS] == [None] * len(_FORGE_KEYS)
    # A forge without a token is legal (a public repo, direct_write).
    for name in ("team_wiki", "a_b", "w1"):
        assert load_config(_write(tmp_path, AUTHOR_LINE
                                  + _wiki("", name, _FORGE))).sinks[name].forge == (
            "forgejo")


def test_a_wiki_connection_is_shared_by_name_not_copied(tmp_path):
    """A sink's connection is the one its `wiki` names, whatever the sink's own name."""
    text = ('[wikis.team]\n' + _FORGE + '[sinks.mine]\nprovider = "wiki"\nrepo = "w"\n'
            'wiki = "team"\n')
    sink = load_config(_write(tmp_path, AUTHOR_LINE + text)).sinks["mine"]
    assert (sink.name, sink.web_url) == ("mine", "https://git.example/Karl/wiki")


def test_config_github_web_url(tmp_path):
    sink = load_config(_write(tmp_path, AUTHOR_LINE + _wiki("", conn=(
        'forge = "github"\nweb_url = "https://github.com/o/wiki"\n')))).sinks["wiki"]
    assert (sink.forge, sink.clone_url) == ("github", "https://github.com/o/wiki.git")
    error = _config_error(tmp_path, AUTHOR_LINE + _wiki("", conn=(
        'forge = "github"\nweb_url = "https://github.com/g/s/p"\n')))
    assert ("[wikis.wiki]: web_url must be the repository's address http(s)://host/owner/repo "
            "(no credentials, no '.git', no '/' at the end)") in error


def test_config_gitlab_web_url(tmp_path):
    """forge = "gitlab" takes a project in subgroups; each forge's web_url error names its own
    address form and never repeats the URL (it might hold credentials)."""
    sink = load_config(_write(tmp_path, AUTHOR_LINE + _wiki("", conn=(
        'forge = "gitlab"\nweb_url = "https://gitlab.com/g/s/p"\n')))).sinks["wiki"]
    assert (sink.forge, sink.web_url, sink.clone_url) == (
        "gitlab", "https://gitlab.com/g/s/p", "https://gitlab.com/g/s/p.git")
    gitlab = ("[wikis.wiki]: web_url must be the project's address "
              "http(s)://host/group[/subgroup…]/project "
              "(no credentials, no '.git', no '/' at the end)")
    forgejo = ("[wikis.wiki]: web_url must be the repository's address "
               "http(s)://host/owner/repo (no credentials, no '.git', no '/' at the end)")
    for keys, message in (
            ('forge = "gitlab"\nweb_url = "https://gitlab.com/p"\n', gitlab),
            ('forge = "gitlab"\nweb_url = "https://u:pw@gitlab.com/g/p"\n', gitlab),
            ('forge = "gitlab"\nweb_url = "https://gitlab.com/g/-/p"\n', gitlab),
            ('forge = "forgejo"\nweb_url = "https://h/g/s/p"\n', forgejo),
            ('forge = "bitbucket"\nweb_url = "https://h/g/p"\n',
             "[wikis.wiki]: unknown forge 'bitbucket'; valid: forgejo, github, gitlab")):
        error = _config_error(tmp_path, AUTHOR_LINE + _wiki("", conn=keys))
        assert error == message, keys
        assert "gitlab.com" not in error and "/g/" not in error and "pw" not in error, keys


def test_wiki_forge_key_errors(tmp_path):
    def error(keys: str = "", conn: str | None = _FORGE) -> str:
        return _config_error(tmp_path, AUTHOR_LINE + _wiki(keys, conn=conn))

    web = ("web_url must be the repository's address http(s)://host/owner/repo "
           "(no credentials, no '.git', no '/' at the end)")
    # The connection's own keys: checked where they stand, in [wikis.wiki].
    for conn, message in [
            ('forge = "bitbucket"\nweb_url = "https://g.example/o/r"\n',
             "unknown forge 'bitbucket'; valid: forgejo, github, gitlab"),
            ('forge = 3\nweb_url = "https://g.example/o/r"\n',
             "unknown forge 3; valid: forgejo, github, gitlab"),
            ('forge = "forgejo"\n', "web_url must be a non-empty string"),
            ('forge = "forgejo"\nweb_url = 3\n', "web_url must be a non-empty string"),
            ('forge = "forgejo"\nweb_url = "https://g.example/o/r/"\n', web),
            ('forge = "forgejo"\nweb_url = "https://g.example/o/r.git"\n', web),
            ('forge = "forgejo"\nweb_url = "https://g.example/o"\n', web),
            ('forge = "forgejo"\nweb_url = "ssh://g.example/o/r"\n', web),
            (_FORGE + 'token_env = "T"\ntoken_file = "t"\n', "token_env or token_file, not both"),
            (_FORGE + 'token_env = ""\n', "token_env must be a non-empty string"),
            (_FORGE + 'token_file = 3\n', "token_file must be a non-empty string"),
            (_FORGE + 'branch = "a b"\n', "branch 'a b' is not a branch name"),
            (_FORGE + 'branch = 3\n', "branch 3 is not a branch name"),
            (_FORGE + 'description = ""\n', "description must be a non-empty string")]:
        assert error(conn=conn) == f"[wikis.wiki]: {message}", conn
    # The sink's switches: checked in [sinks.wiki].
    pr_only = ('mode = "pr_only" needs a wiki connection with a token (token_env or token_file '
               'in its [wikis.<name>])')
    for keys, conn, message in [
            ('mode = "push"\n', _FORGE, 'mode must be "direct_write" or "pr_only"'),
            ('mode = true\n', _FORGE, 'mode must be "direct_write" or "pr_only"'),
            ('mode = "pr_only"\n', _FORGE, pr_only),
            ('mode = "pr_only"\n', None, pr_only),
            ('home = "no"\n', _FORGE, "home must be a boolean"),
            # A key that only a wiki on a forge uses is an error without one (it would be
            # ignored).
            ('mode = "direct_write"\n', None, "mode not used without a wiki connection (wiki)"),
            ('mode = "direct_write"\npush_attempts = 2\n', None,
             "mode, push_attempts not used without a wiki connection (wiki)"),
            ('wiki = ""\n', None, "wiki must be a non-empty string")]:
        assert error(keys, conn) == f"[sinks.wiki]: {message}", keys
    # What git refuses as a branch name (git check-ref-format --branch).
    for bad in ("", "-x", "a..b", "a/", "/a", "a//b", ".a", "a/.b", "a.lock", "a/b.lock", "a.",
                "a~b", "a^b", "a:b", "a?b", "a*b", "a[b", "a\\b", "a@{b", "@", "HEAD", "a\tb",
                "a\x7fb"):
        literal = json.dumps(bad).replace("\x7f", "\\u007f")     # a TOML basic string
        assert error(conn=_FORGE + f"branch = {literal}\n") == (
            f"[wikis.wiki]: branch {bad!r} is not a branch name"), bad
    for good in ("main", "spine/team", "release-1.0", "feature/a_b", "Wiki"):
        assert load_config(_write(tmp_path, AUTHOR_LINE
                                  + _wiki("", conn=_FORGE + f'branch = "{good}"\n'))
                           ).sinks["wiki"].branch == good


def test_repo_url_is_an_unknown_key(tmp_path):
    """A wiki connection has one address, web_url: git clones web_url + ".git" (clone_url), so
    repo_url is a key like any other the connection does not know."""
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, _wiki("", conn=_FORGE + 'repo_url = "https://g/o/r.git"\n')))
    assert exc.value.message.code == "config.connection_keys"
    assert str(exc.value).startswith("[wikis.wiki]: unknown key(s): repo_url; valid: ")


def test_the_clone_url_is_web_url_with_git():
    assert clone_url("https://git.example.org/me/wiki") == "https://git.example.org/me/wiki.git"
    assert clone_url("https://gitlab.com/team/sub/docs") == "https://gitlab.com/team/sub/docs.git"


def test_forge_keys_belong_to_a_wiki(tmp_path):
    """A wiki's connection and switches are a wiki's: on another provider they are keys it does
    not take, named before their values or how they combine are checked."""
    for keys, refused in (('wiki = "x"\n', "wiki"), ('mode = "pr_only"\n', "mode"),
                          ('mode = "push"\n', "mode"),
                          ("push_attempts = 0\nhome = 1\n", "home, push_attempts")):
        assert _config_error(tmp_path, _HINDSIGHT + keys).startswith(
            f"[sinks.main]: not taken by provider 'hindsight': {refused}; valid: "), keys


# --- several wikis: the home wiki and any number of others ---

def _wiki_on(name: str, keys: str = "", repo: str | None = None) -> str:
    """A wiki sink named `name` on the repo `repo`, by default a folder named like it."""
    return f'[sinks.{name}]\nprovider = "wiki"\nrepo = "{repo or name}"\n' + keys


def test_several_wiki_sinks_with_one_home(tmp_path):
    """Any number of wikis, one of them the home wiki (home = true), wherever it is declared;
    the sinks of other providers between them do not count."""
    text = (_wiki_on("team")
            + _HINDSIGHT
            + _wiki_on("own", "home = true\n")
            + _LATER
            + _wiki_on("club", "home = false\n"))
    cfg = load_config(_write(tmp_path, AUTHOR_LINE + text))
    assert [(s.name, s.home) for s in cfg.sinks.values()] == [
        ("team", None), ("main", None), ("own", True), ("later", None), ("club", False)]
    assert home_wiki(cfg) is cfg.sinks["own"]


def test_several_wiki_sinks_need_exactly_one_home(tmp_path):
    none = ("wiki sinks {}: set home = true on exactly one (the home wiki, the home of the "
            "summaries)")
    assert _config_error(tmp_path, _wiki_on("own") + _wiki_on("team")) == (
        none.format("'own', 'team'"))
    # home = false marks no home either.
    text = _wiki_on("own", "home = false\n") + _wiki_on("team") + _wiki_on("club", "home = false\n")
    assert _config_error(tmp_path, text) == none.format("'own', 'team', 'club'")
    text = (_wiki_on("own", "home = true\n") + _wiki_on("team")
            + _wiki_on("club", "home = true\n") + _wiki_on("more", "home = true\n"))
    assert _config_error(tmp_path, text) == (
        "[sinks.club]: home = true on more than one wiki sink (already 'own')")


def test_the_only_wiki_sink_is_the_home(tmp_path):
    """A single wiki is the home wiki without being told; home = false contradicts that."""
    for keys, home in (("", None), ("home = true\n", True)):
        cfg = load_config(_write(tmp_path, AUTHOR_LINE + _HINDSIGHT + _wiki_on("own", keys)))
        assert cfg.sinks["own"].home is home
        assert home_wiki(cfg) is cfg.sinks["own"]
    assert _config_error(tmp_path, AUTHOR_LINE
                         + _HINDSIGHT + _wiki_on("own", "home = false\n")) == (
        "[sinks.own]: the only wiki sink is the home wiki; drop home = false")


def test_two_wiki_sinks_on_one_repo_are_refused(tmp_path):
    """They would share the cursor and the retry list, which live in the SSOT, keyed by the
    repo's path. The paths compare resolved, like the cursor's: relative ones anchored, a symlink
    as its target. This is checked before the home wiki (neither wiki here has home = true)."""
    message = "[sinks.team]: same repo as 'own'; every wiki needs a repo of its own"
    (tmp_path / "repo").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "repo")
    for other in ("repo", "./repo", "sub/../repo", str(tmp_path / "repo"), "link"):
        text = _wiki_on("own", repo="repo") + _wiki_on("team", repo=other)
        assert _config_error(tmp_path, AUTHOR_LINE + text) == message, other
    # Another provider has no repo to share.
    text = _HINDSIGHT + _LATER + _wiki_on("club", repo="repo")
    assert list(load_config(_write(tmp_path, AUTHOR_LINE
                                   + text)).sinks) == ["main", "later", "club"]
    # A repo no path resolves (a NUL) is the CLI's to name ("does not exist"), not a traceback.
    text = _wiki_on("own", "home = true\n", repo="repo") + _wiki_on("team", repo="x\\u0000y")
    assert load_config(_write(tmp_path, AUTHOR_LINE
                              + text)).sinks["team"].repo == str(tmp_path / "x\x00y")


def test_two_wiki_sinks_on_one_forge_branch_are_refused(tmp_path):
    """Two clones of one branch would push competing commits and copy between themselves: the
    same web_url with the same branch ("main" when absent) is an error, checked after the repos
    and before the home wiki; also where both name one connection. The same forge repo on
    another branch is fine (a local home wiki and a branch `team`), and so is another web_url, a
    wiki without forge, or another provider beside them."""
    web = _FORGE.replace("Karl/wiki", "team/wiki")

    def on(name: str, conn: str | None, keys: str = "", repo: str | None = None) -> str:
        """The wiki `name` with the connection [wikis.<name>] of the keys `conn` (None: a local
        wiki)."""
        head = f"[wikis.{name}]\n{conn}" if conn is not None else ""
        ref = f'wiki = "{name}"\n' if conn is not None else ""
        return head + _wiki_on(name, ref + keys, repo)

    message = ("[sinks.team]: same forge branch as 'own' (https://git.example/team/wiki {}); "
               "every wiki needs a branch of its own")
    for own, team, branch in ((web, web, "main"), (web + 'branch = "main"\n', web, "main"),
                              (web, web + 'branch = "main"\n', "main"),
                              (web + 'branch = "team"\n', web + 'branch = "team"\n', "team")):
        text = on("own", own, "home = true\n") + on("team", team)
        assert _config_error(tmp_path, AUTHOR_LINE + text) == message.format(branch), (own, team)
    text = (on("own", web, "home = true\n")
            + _wiki_on("team", 'wiki = "own"\n'))                # one connection, two sinks
    assert _config_error(tmp_path, AUTHOR_LINE + text) == message.format("main")
    # Named at the first wiki that repeats one, whatever stands between them; before the home
    # wiki (no home = true here), after the repos.
    text = on("own", web) + _wiki_on("club") + on("team", web)
    assert _config_error(tmp_path, AUTHOR_LINE + text) == message.format("main")
    text = on("own", web) + on("team", web, repo="own")
    assert _config_error(tmp_path, AUTHOR_LINE + text) == (
        "[sinks.team]: same repo as 'own'; every wiki needs a repo of its own")
    for own, team in ((web, web + 'branch = "team"\n'), (web + 'branch = "team"\n', web),
                      (web, web.replace("team/wiki", "team/other")), (None, web)):
        text = on("own", own, "home = true\n") + on("team", team) + _HINDSIGHT
        assert list(load_config(_write(tmp_path, AUTHOR_LINE
                                       + text)).sinks) == ["own", "team", "main"]


@pytest.mark.parametrize("key", ["chat_template", "page_template"])
def test_a_wiki_takes_no_template_of_its_own(tmp_path, key):
    """The templates come from the language pack (an own pack changes them): a template key is
    an unknown key, not one silently ignored."""
    assert _config_error(tmp_path, _wiki_on("own", f'{key} = "t.md"\n')) == (
        f"[sinks.own]: unknown key(s): {key}; valid: {_SINK_VALID}")


_AI_GARDEN = 'tags = ["ai", "garden"]\n'


@pytest.mark.parametrize("home, team, ok", [
    # Without a filter the home wiki takes every tag: every other wiki lies within it.
    ("", "", True),
    ("", 'tags = ["baking"]\ninclude_untagged = true\n', True),
    (_AI_GARDEN, 'tags = ["garden"]\n', True),
    (_AI_GARDEN, 'tags = ["garden", "ai"]\n', True),
    (_AI_GARDEN + "include_untagged = true\n", 'tags = ["ai"]\ninclude_untagged = true\n', True),
    (_AI_GARDEN + "include_untagged = true\n", 'tags = ["ai"]\n', True),
    (_AI_GARDEN, "",
     "the home wiki 'own' takes only the tags ai, garden; give this wiki a tags filter within "
     "them"),
    (_AI_GARDEN, "tags = []\n",
     "the home wiki 'own' takes only the tags ai, garden; give this wiki a tags filter within "
     "them"),
    (_AI_GARDEN, 'tags = ["ai", "baking"]\n',
     "tags baking not in the home wiki 'own' (tags ai, garden)"),
    (_AI_GARDEN, 'tags = ["cooking", "ai", "baking"]\n',
     "tags cooking, baking not in the home wiki 'own' (tags ai, garden)"),
    (_AI_GARDEN, 'tags = ["ai"]\ninclude_untagged = true\n',
     "include_untagged needs include_untagged on the home wiki 'own' too"),
])
def test_another_wikis_tags_lie_within_the_home(tmp_path, home, team, ok):
    """What the home wiki lacks, no other wiki can copy: with a filter on the home wiki, every
    other wiki needs one within its tags, and include_untagged only if the home wiki has it.
    Each other wiki is checked ('club' always lies within), whatever the order."""
    text = (_wiki_on("club", 'tags = ["ai"]\n') + _wiki_on("own", "home = true\n" + home)
            + _wiki_on("team", team))
    if ok is True:
        assert home_wiki(load_config(_write(tmp_path, AUTHOR_LINE + text))).name == "own"
    else:
        assert _config_error(tmp_path, AUTHOR_LINE + text) == f"[sinks.team]: {ok}"


def test_home_and_push_attempts_are_checked(tmp_path):
    """home is a boolean; push_attempts (how often in all a wiki pushes while the forge's branch
    moves on) an integer of at least 1 that only a wiki on a forge uses. Both are a wiki's keys
    (test_a_key_the_provider_does_not_take_is_an_error)."""
    sink = load_config(_write(tmp_path, AUTHOR_LINE + _wiki("home = true\npush_attempts = 5\n",
                                              conn=_FORGE))).sinks["wiki"]
    assert (sink.home, sink.push_attempts) == (True, 5)
    positive = "push_attempts must be a positive integer"
    for keys, conn, message in [
            ('home = "yes"\n', None, "home must be a boolean"),
            ("home = 1\n", None, "home must be a boolean"),
            *[(f"push_attempts = {bad}\n", _FORGE, positive)
              for bad in ("0", "-1", "true", '"3"', "1.5")],
            ("push_attempts = 3\n", None,
             "push_attempts not used without a wiki connection (wiki)")]:
        assert _config_error(tmp_path, AUTHOR_LINE
                             + _wiki(keys, conn=conn)) == f"[sinks.wiki]: {message}", keys


def test_home_wiki_without_wikis_is_none(tmp_path):
    """No wiki sink in the file, no home wiki: another provider is none."""
    assert home_wiki(Config()) is None
    text = _HINDSIGHT + _LATER
    assert home_wiki(load_config(_write(tmp_path, text))) is None
    # Never a guess among several wikis without home = true (load_config refuses those).
    wikis = {name: SinkConfig(name=name, provider="wiki") for name in ("a", "b")}
    assert home_wiki(Config(sinks=wikis)) is None


# --- content: what a Hindsight bank gets, the chat or its summary from the home wiki ---

WIKI_SINK = _wiki("")                    # the only wiki sink, so the home wiki 'wiki'
HINDSIGHT_SINK = _HINDSIGHT.replace('"k"', '"knowledge"')
_SUMMARY = 'content = "summary"\n'
_AI_HOMELAB = 'tags = ["ai", "homelab"]\n'


def test_hindsight_takes_content(tmp_path):
    cfg = load_config(_write(tmp_path, AUTHOR_LINE + WIKI_SINK + _TEAM + 'content = "summary"\n'))
    assert cfg.sinks["team"].content == "summary"
    assert load_config(_write(tmp_path, AUTHOR_LINE + HINDSIGHT_SINK)).sinks["main"].content is None
    cfg = load_config(_write(tmp_path, AUTHOR_LINE + HINDSIGHT_SINK + 'content = "chat"\n'))
    assert cfg.sinks["main"].content == "chat"     # kept as given; absent stays None


def test_is_summary_sink_is_a_hindsight_sink_with_content_summary():
    from spine.config import is_summary_sink
    assert is_summary_sink(SinkConfig(name="t", provider="hindsight", content="summary"))
    for sink in (SinkConfig(name="t", provider="hindsight"),
                 SinkConfig(name="t", provider="hindsight", content="chat"),
                 SinkConfig(name="t", provider="radar", content="summary")):
        assert not is_summary_sink(sink), sink


@pytest.mark.parametrize("value", ['"sumary"', '""', "true"])
def test_content_must_be_chat_or_summary(tmp_path, value):
    with pytest.raises(ConfigError, match=r"""^\[sinks\.main\]: content must be "chat" or "summary"$"""):
        load_config(_write(tmp_path, HINDSIGHT_SINK + f"content = {value}\n"))


def test_content_is_no_key_of_a_wiki(tmp_path):
    with pytest.raises(ConfigError, match="not taken by provider 'wiki': content"):
        load_config(_write(tmp_path, WIKI_SINK + 'content = "summary"\n'))


def test_summary_needs_a_wiki_sink(tmp_path):
    with pytest.raises(ConfigError, match=r"""^\[sinks\.team\]: content = "summary" needs a wiki sink """
                                          r"""\(its summaries are the chat files of the home wiki\)$"""):
        load_config(_write(tmp_path, _TEAM + 'content = "summary"\n'))
    # A chat sink needs none.
    assert list(load_config(_write(tmp_path, _TEAM + 'content = "chat"\n')).sinks) == [
        "team"]


def test_summary_sink_lies_within_the_home_wikis_tags(tmp_path):
    # home wiki tags ["ai", "homelab"]; summary sink tags ["garden"]
    text = _wiki(_AI_HOMELAB) + _TEAM + _SUMMARY + 'tags = ["garden"]\n'
    with pytest.raises(ConfigError, match=r"^\[sinks\.team\]: tags garden not in the home wiki 'wiki' \(tags ai, homelab\)$"):
        load_config(_write(tmp_path, AUTHOR_LINE + text))
    # Among several wikis it is the one with home = true, wherever the summary sink stands.
    team = _TEAM + _SUMMARY + 'tags = ["ai", "garden"]\n'
    wikis = _wiki_on("club", 'tags = ["ai"]\n') + _wiki_on("own", "home = true\n" + _AI_HOMELAB)
    for text in (team + wikis, wikis + team):
        assert _config_error(tmp_path, AUTHOR_LINE + text) == (
            "[sinks.team]: tags garden not in the home wiki 'own' (tags ai, homelab)")
    # The other wikis and the summary sinks are checked in declaration order.
    late = _wiki_on("late", 'tags = ["garden"]\n')
    assert _config_error(tmp_path, AUTHOR_LINE + wikis + late + team) == (
        "[sinks.late]: tags garden not in the home wiki 'own' (tags ai, homelab)")
    assert _config_error(tmp_path, AUTHOR_LINE + wikis + team + late).startswith("[sinks.team]: ")
    # Within the home wiki's tags, or a home wiki without a filter (it takes every tag).
    for home, tags in ((_AI_HOMELAB, 'tags = ["homelab"]\n'), (_AI_HOMELAB, _AI_HOMELAB),
                       ("", 'tags = ["garden"]\n'), ("", ""),
                       ("", 'tags = ["garden"]\ninclude_untagged = true\n')):
        cfg = load_config(_write(tmp_path, AUTHOR_LINE + _wiki(home) + _TEAM + _SUMMARY + tags))
        assert cfg.sinks["team"].content == "summary", (home, tags)


def test_summary_sink_needs_a_filter_when_the_home_wiki_has_one(tmp_path):
    for tags in ("", "tags = []\n"):
        text = _wiki(_AI_HOMELAB) + _TEAM + _SUMMARY + tags
        with pytest.raises(ConfigError, match=r"^\[sinks\.team\]: the home wiki 'wiki' takes only the tags ai, homelab; give this sink a tags filter within them$"):
            load_config(_write(tmp_path, text))


def test_summary_sink_include_untagged_needs_it_at_home(tmp_path):
    team = _TEAM + _SUMMARY + 'tags = ["ai"]\ninclude_untagged = true\n'
    assert _config_error(tmp_path, AUTHOR_LINE + _wiki(_AI_HOMELAB) + team) == (
        "[sinks.team]: include_untagged needs include_untagged on the home wiki 'wiki' too")
    cfg = load_config(_write(tmp_path, AUTHOR_LINE
                             + _wiki(_AI_HOMELAB + "include_untagged = true\n") + team))
    assert cfg.sinks["team"].include_untagged is True


def test_chat_sink_is_free_of_the_home_wikis_tags(tmp_path):
    # content absent or "chat": a filter outside the home wiki's tags loads fine
    for content in ("", 'content = "chat"\n'):
        for tags in ('tags = ["garden"]\n', "", 'tags = ["garden"]\ninclude_untagged = true\n'):
            text = _wiki(_AI_HOMELAB) + _TEAM + content + tags
            sinks = load_config(_write(tmp_path, AUTHOR_LINE + text)).sinks
            assert list(sinks) == ["wiki", "team"], (content, tags)


def test_summary_sink_needs_a_bank_of_its_own(tmp_path):
    # an auto chat sink "main" and a summary sink "team" on the same bank, either order
    main = _HINDSIGHT.replace('"k"', '"team"')
    manual = 'approval = "manual"\n'
    # Where approval = "manual" applies as well, the summary message comes first.
    for first, second in (("", _SUMMARY), (_SUMMARY, ""), ('content = "chat"\n', _SUMMARY),
                          (_SUMMARY, _SUMMARY), (manual, _SUMMARY), (_SUMMARY, manual),
                          (manual + _SUMMARY, manual)):
        text = WIKI_SINK + main + first + _TEAM + second
        with pytest.raises(ConfigError, match=r"""^\[sinks\.team\]: same bank as 'main'; a sink with content = "summary" needs a bank of its own$"""):
            load_config(_write(tmp_path, AUTHOR_LINE + text))
    # Its own bank, or another provider on the same bank, loads.
    radar = '[sinks.radar]\nprovider = "radar"\nbase_url = "http://x"\nbank = "team"\n'
    text = WIKI_SINK + HINDSIGHT_SINK + _TEAM + _SUMMARY + radar
    assert list(load_config(_write(tmp_path, AUTHOR_LINE
                                   + text)).sinks) == ["wiki", "main", "team", "radar"]


def test_summary_sink_takes_async_sources(tmp_path):
    # The correction pass skips a summary Hindsight is still extracting (extracting), so a
    # summary sink may send async like a chat sink.
    for content in ("summary", "chat"):
        text = WIKI_SINK + _TEAM + f'content = "{content}"\nasync_sources = ["claude-code"]\n'
        assert load_config(_write(tmp_path, AUTHOR_LINE
                                  + text)).sinks["team"].async_sources == ("claude-code",)


# --- [enrich]: the LLM enrichment block ---

def _enrich_block(**over):
    """An [enrich] table with the three required keys; `key=None` drops a key, any other value
    (a TOML literal) replaces or adds it."""
    keys = {"base_url": '"http://llm/v1"', "model": '"m"', "tags": '"tags.txt"'}
    keys.update(over)
    return "[enrich]\n" + "".join(f"{k} = {v}\n" for k, v in keys.items() if v is not None)


def _config_error(tmp_path, text) -> str:
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, text))
    return str(exc.value)


# --- language: the id of a language pack, checked when the config loads ---

ENRICH = _enrich_block()
WIKI = WIKI_SINK


def load(tmp_path, text: str) -> Config:
    return load_config(_write(tmp_path, text))


def test_enrich_language_defaults_to_de(tmp_path):
    assert load(tmp_path, ENRICH).enrich.language == "de"


def test_the_summaries_are_in_enrich_language_else_de():
    assert summary_language(EnrichConfig("http://x", "m", "a.txt", language="en")) == "en"
    assert summary_language(None) == "de"


@pytest.mark.parametrize("where, toml", [
    ("[enrich]:", ENRICH + 'language = "German"\n'),
    ("[sinks.wiki]:", AUTHOR_LINE + ENRICH + WIKI + 'language = "English"\n')])
def test_a_free_text_language_names_the_packs(tmp_path, where, toml):
    with pytest.raises(ConfigError) as exc:
        load(tmp_path, toml)
    assert exc.value.message.code == "config.unknown_language"
    assert str(exc.value).startswith(where) and "available: de, en" in str(exc.value)


def test_an_own_pack_can_be_chosen(tmp_path):
    copy_pack(tmp_path / "languages" / "fr")          # SHIPPED_LANGUAGES / "en", copied
    assert load(tmp_path, ENRICH + 'language = "fr"\n').enrich.language == "fr"


def test_a_broken_pack_fails_only_when_chosen(tmp_path):
    copy_pack(tmp_path / "languages" / "xx"); (tmp_path / "languages" / "xx" / "year.md").unlink()
    load(tmp_path, ENRICH + 'language = "en"\n')                          # not chosen: fine
    with pytest.raises(ConfigError, match="year.md is missing") as exc:
        load(tmp_path, ENRICH + 'language = "xx"\n')
    assert exc.value.message.code == "config.invalid_language"


def test_an_implicit_choice_is_checked_too(tmp_path):
    # Without [enrich] a wiki without `language` writes in DEFAULT_LANGUAGE: a broken own pack of
    # that id fails, it never falls back to the shipped one.
    copy_pack(tmp_path / "languages" / "de", **{"year.md": None})
    with pytest.raises(ConfigError) as exc:
        load(tmp_path, AUTHOR_LINE + WIKI)
    assert str(exc.value) == ("[sinks.wiki]: language pack 'de' cannot be used: "
                              "year.md is missing")


def test_chosen_languages_names_each_pack_once_where_it_is_first_chosen(tmp_path):
    cfg = config_from_text(AUTHOR_LINE + _wiki_on("a", 'home = true\n')
                           + _wiki_on("b", 'language = "fr"\n') + _wiki_on("c"),
                           tmp_path / "spine.toml")
    assert chosen_languages(cfg) == {"de": "[sinks.a]:", "fr": "[sinks.b]:"}
    cfg = config_from_text(AUTHOR_LINE + _wiki('language = "de"\n') + ENRICH
                           + 'language = "en"\n', tmp_path / "spine.toml")
    assert list(chosen_languages(cfg).items()) == [("en", "[enrich]:"), ("de", "[sinks.wiki]:")]
    assert chosen_languages(config_from_text(ENRICH, tmp_path / "spine.toml")) == {
        "de": "[enrich]:"}
    assert chosen_languages(config_from_text("", tmp_path / "spine.toml")) == {}


def test_config_from_text_reads_no_pack(tmp_path):
    cfg = config_from_text(ENRICH + 'language = "zz"\n', tmp_path / "spine.toml")
    assert cfg.enrich.language == "zz" and cfg.languages == str(tmp_path / "languages")
    assert Config().languages is None                 # without a file: the shipped packs only


def test_wiki_takes_recent_limit(tmp_path):
    assert load(tmp_path, AUTHOR_LINE + ENRICH + WIKI + "recent_limit = 3\n").sinks[
        "wiki"].wiki_rules == {
        "recent_limit": 3}


def test_the_config_imports_the_language_module_without_a_cycle():
    # spine.config imports spine.wiki.language, which imports the chat and page modules (and,
    # through them, spine.config) only when it reads a pack: each imports first in a fresh
    # interpreter.
    for first in ("spine.config", "spine.wiki.language", "spine.wiki.chatfile"):
        probe = (f"import sys, {first}, spine.config\n"
                 "assert 'spine.wiki.language' in sys.modules")
        out = subprocess.run([sys.executable, "-c", probe], cwd=Path(__file__).parent.parent,
                             capture_output=True, check=False, text=True)
        assert out.returncode == 0, (first, out.stderr)


def test_enrich_block_parses_with_defaults(tmp_path):
    p = tmp_path / "spine.toml"
    p.write_text('[enrich]\nbase_url = "http://llm/v1"\nmodel = "m"\ntags = "tags.txt"\n',
                 encoding="utf-8")
    e = load_config(p).enrich
    assert (e.language, e.max_input_tokens, e.max_output_tokens, e.timeout,
            e.extra_body) == ("de", 100_000, 8192, 900.0, {})
    assert e.tags == str(tmp_path / "tags.txt")
    assert (e.base_url, e.model, e.api_key_env, e.api_key_file, e.api_key) == (
        "http://llm/v1", "m", None, None, None)
    assert (e.prompt, e.merge_prompt, e.chars_per_token, e.thinking_off) == (None, None, 3.0, None)
    # No sampling parameter set: none is sent, the server's defaults hold.
    assert (e.temperature, e.top_p, e.top_k, e.min_p, e.presence_penalty,
            e.repetition_penalty, e.sampling) == (None, None, None, None, None, None, {})


def test_enrich_prompt_paths_expand_the_home_directory(tmp_path):
    e = load_config(_write(tmp_path, _enrich_block(prompt='"~/p.md"',
                                                   merge_prompt='"~/m.md"'))).enrich
    assert (e.prompt, e.merge_prompt) == (str(Path.home() / "p.md"), str(Path.home() / "m.md"))


def test_enrich_block_reads_every_key(tmp_path):
    p = _write(tmp_path, _enrich_block(
        tags='"/abs/tags.txt"', api_key_file='"secrets/llm.key"',
        language='"en"',
        max_input_tokens="241_664", max_output_tokens="4096", timeout="60",
        extra_body="{ temperature = 0.2 }", prompt='"prompts/enrich.md"',
        merge_prompt='"/abs/merge.md"', chars_per_token="4", thinking_off='"ways.json"',
        temperature="0.7", top_p="0.8", top_k="20", min_p="0", presence_penalty="1.5",
        repetition_penalty="1"))
    assert load_config(p).enrich == EnrichConfig(
        base_url="http://llm/v1", model="m", tags="/abs/tags.txt",     # absolute: kept
        api_key_file=str(tmp_path / "secrets" / "llm.key"),
        language="en", max_input_tokens=241_664,
        max_output_tokens=4096, timeout=60.0, extra_body={"temperature": 0.2},
        prompt=str(tmp_path / "prompts" / "enrich.md"),   # relative: next to the config
        merge_prompt="/abs/merge.md", chars_per_token=4.0,
        thinking_off=str(tmp_path / "ways.json"),
        temperature=0.7, top_p=0.8, top_k=20, min_p=0.0, presence_penalty=1.5,
        repetition_penalty=1.0)
    assert type(load_config(p).enrich.timeout) is float           # TOML int 60 -> 60.0
    assert type(load_config(p).enrich.repetition_penalty) is float   # TOML int 1 -> 1.0
    assert load_config(p).enrich.sampling == {
        "temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0, "presence_penalty": 1.5,
        "repetition_penalty": 1.0}
    assert type(load_config(p).enrich.chars_per_token) is float   # TOML int 4 -> 4.0


def test_enrich_thinking_off_is_anchored_like_prompt(tmp_path):
    for value, path in (('"ways.json"', str(tmp_path / "ways.json")),
                        ('"~/ways.json"', str(Path.home() / "ways.json")),
                        ('"/abs/ways.json"', "/abs/ways.json")):
        e = load_config(_write(tmp_path, _enrich_block(thinking_off=value))).enrich
        assert e.thinking_off == path
    for bad in ("3", "true", '["ways.json"]', "{ path = \"ways.json\" }", '""'):
        assert (_config_error(tmp_path, _enrich_block(thinking_off=bad))
                == "[enrich] thinking_off must be a non-empty string")


def test_enrich_extra_body_is_passed_through(tmp_path):
    p = _write(tmp_path, _enrich_block(
        extra_body="{ chat_template_kwargs = { enable_thinking = false } }"))
    assert load_config(p).enrich.extra_body == {"chat_template_kwargs": {"enable_thinking": False}}


def test_enrich_missing_model_is_an_error(tmp_path):
    assert (_config_error(tmp_path, _enrich_block(model=None))
            == "[enrich] model must be a non-empty string")


def test_enrich_string_keys_must_be_non_empty_strings(tmp_path):
    for key in ("base_url", "tags"):                       # the other two required keys
        assert (_config_error(tmp_path, _enrich_block(**{key: None}))
                == f"[enrich] {key} must be a non-empty string")
    for key in ("base_url", "model", "tags", "language", "prompt", "merge_prompt",
                "api_key_env", "api_key_file", "thinking_off"):
        for bad in ('""', '"  "', "3"):
            assert (_config_error(tmp_path, _enrich_block(**{key: bad}))
                    == f"[enrich] {key} must be a non-empty string")


def test_enrich_rejects_bad_numbers(tmp_path):
    for key, bad in (("max_input_tokens", "0"), ("max_input_tokens", "1.5"),
                     ("max_output_tokens", "true"), ("max_output_tokens", "-1"),
                     ("max_output_tokens", '"8192"')):
        assert (_config_error(tmp_path, _enrich_block(**{key: bad}))
                == f"[enrich] {key} must be a positive integer")
    for bad in ("-1", "0", "true", '"soon"', "inf", "nan"):
        assert (_config_error(tmp_path, _enrich_block(timeout=bad))
                == "[enrich] timeout must be a positive number (seconds)")
    assert load_config(_write(tmp_path, _enrich_block(timeout="2.5"))).enrich.timeout == 2.5
    for bad in ("0", "-1", "0.0", "true", '"x"', "inf", "nan"):
        assert (_config_error(tmp_path, _enrich_block(chars_per_token=bad))
                == "[enrich] chars_per_token must be a positive number")
    assert load_config(
        _write(tmp_path, _enrich_block(chars_per_token="3.7"))).enrich.chars_per_token == 3.7


def test_enrich_sampling_parameters_take_their_ranges(tmp_path):
    for key, good in (("temperature", ("0", "2", "1.0")), ("top_p", ("1", "0.01")),
                      ("min_p", ("0", "1")), ("presence_penalty", ("-2", "2", "0")),
                      ("repetition_penalty", ("0.5", "2")), ("top_k", ("0", "1", "40"))):
        for value in good:
            e = load_config(_write(tmp_path, _enrich_block(**{key: value}))).enrich
            assert e.sampling == {key: float(value) if key != "top_k" else int(value)}
    from_to = {"temperature": (0, 2), "min_p": (0, 1), "presence_penalty": (-2, 2)}
    for key, (low, high) in from_to.items():
        for bad in (str(low - 1), str(high + 0.5), "true", '"0.7"', "inf", "nan"):
            assert (_config_error(tmp_path, _enrich_block(**{key: bad}))
                    == f"[enrich] {key} must be a number from {low} to {high}")
    for key, high in (("top_p", 1), ("repetition_penalty", 2)):
        for bad in ("0", "-0.1", str(high + 0.5), "false", '"1"'):
            assert (_config_error(tmp_path, _enrich_block(**{key: bad}))
                    == f"[enrich] {key} must be a number above 0 and at most {high}")
    for bad in ("-1", "1.5", "true", '"20"'):
        assert (_config_error(tmp_path, _enrich_block(top_k=bad))
                == "[enrich] top_k must be a non-negative integer")


def test_enrich_strict_sampling_is_a_row_of_its_own(tmp_path):
    """[enrich.strict]: the sampling of the strict mode (the facts sink), a row of its own that
    inherits nothing of [enrich]'s; an empty one or none: STRICT_SAMPLING."""
    standard = _enrich_block(temperature="0.7", presence_penalty="1.5")
    e = load_config(_write(tmp_path, standard)).enrich
    assert e.strict == {} and e.in_mode("standard") is e
    strict = e.in_mode("strict")
    assert strict.sampling == STRICT_SAMPLING == {"temperature": 0.2}
    assert (strict.model, strict.base_url, strict.extra_body) == (e.model, e.base_url,
                                                                  e.extra_body)
    e = load_config(_write(tmp_path, standard + "[enrich.strict]\ntemperature = 0\n"
                           "top_p = 0.9\n")).enrich
    assert e.strict == {"temperature": 0.0, "top_p": 0.9}
    assert e.in_mode("strict").sampling == {"temperature": 0.0, "top_p": 0.9}
    assert e.sampling == {"temperature": 0.7, "presence_penalty": 1.5}
    assert load_config(_write(tmp_path, standard + "[enrich.strict]\ntop_k = 20\n")).enrich \
        .in_mode("strict").sampling == {"temperature": 0.2, "top_k": 20}
    assert (_config_error(tmp_path, standard + "[enrich.strict]\ntemperature = 3\n")
            == "[enrich.strict] temperature must be a number from 0 to 2")
    assert _config_error(tmp_path, standard + "[enrich.strict]\nmodel = \"x\"\n").startswith(
        "[enrich.strict]: unknown key(s): model")
    assert (_config_error(tmp_path, _enrich_block(strict="3"))
            == "[enrich] strict must be a table")
    with pytest.raises(ValueError):
        e.in_mode("thinking")


_BUDGET = "[enrich] max_input_tokens * chars_per_token must be at least 1 character and finite"


def test_enrich_split_budget_below_one_character_is_an_error(tmp_path):
    # A budget of 0 characters would crash splitting the first chat.
    assert (_config_error(tmp_path, _enrich_block(max_input_tokens="1", chars_per_token="0.5"))
            == _BUDGET)
    # The default max_input_tokens (100_000) counts too: 100_000 * 1e-6 = 0.1.
    assert _config_error(tmp_path, _enrich_block(chars_per_token="1e-6")) == _BUDGET
    e = load_config(_write(tmp_path, _enrich_block(max_input_tokens="2",
                                                   chars_per_token="0.5"))).enrich
    assert (e.max_input_tokens, e.chars_per_token) == (2, 0.5)          # exactly 1: fine


def test_enrich_infinite_split_budget_is_an_error(tmp_path):
    # 100_000 * 1e308 overflows to inf, which int() cannot take.
    assert _config_error(tmp_path, _enrich_block(chars_per_token="1e308")) == _BUDGET
    assert load_config(_write(tmp_path, _enrich_block(chars_per_token="1e300"))).enrich


def test_enrich_rejects_bad_types(tmp_path):
    assert _config_error(tmp_path, "enrich = 3\n") == "[enrich] must be a table"
    assert (_config_error(tmp_path, _enrich_block(extra_body='"thinking off"'))
            == "[enrich] extra_body must be a table")


_ENRICH_VALID = ("api_key_env, api_key_file, base_url, chars_per_token, extra_body, "
                 "language, max_input_tokens, max_output_tokens, merge_prompt, min_p, model, "
                 "presence_penalty, prompt, repetition_penalty, strict, tags, temperature, "
                 "thinking_off, timeout, top_k, top_p")


@pytest.mark.parametrize("key, value", [
    ("max_chars", "4000"),        # a character budget is no key: [enrich] sizes its input in tokens
    ("provider", '"openai"'),     # there is one LLM client; base_url picks the endpoint
])
def test_enrich_unknown_key_is_an_error(tmp_path, key, value):
    assert (_config_error(tmp_path, _enrich_block(**{key: value}))
            == f"[enrich]: unknown key(s): {key}; valid: {_ENRICH_VALID}")


def test_enrich_provider_is_an_unknown_key(tmp_path):
    """`[enrich] provider` is gone: even its one former value is refused, not ignored."""
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, _enrich_block(provider='"openai"')))
    assert exc.value.message.code == "config.unknown_keys"
    assert exc.value.message.params["keys"] == "provider"


def test_sink_key_that_lands_in_enrich_is_an_error(tmp_path):
    # Written below a following [enrich] header, TOML puts `approval` into [enrich].
    text = (_TEAM + "\n" + _enrich_block()
            + 'approval = "manual"\n')
    assert (_config_error(tmp_path, text)
            == f"[enrich]: unknown key(s): approval; valid: {_ENRICH_VALID}")


def test_no_enrich_block_means_none(tmp_path):
    assert load_config(_write(tmp_path, 'db = "x.db"\n')).enrich is None


@pytest.mark.parametrize("cls, names", [
    (Enricher, ("max_input_tokens", "chars_per_token")),
    (OpenAIChatClient, ("timeout", "max_output_tokens")),
    (PageWriter, ("chars_per_token",))])
def test_the_enrich_defaults_live_in_enrich_config(cls, names):
    params = inspect.signature(cls).parameters
    for name in names:
        assert params[name].default == getattr(EnrichConfig, name), name


@pytest.mark.parametrize("cls", [Enricher, PageWriter, Splitter])
def test_the_llm_classes_write_in_the_default_packs_language(cls):
    # They take the language as the LLM reads it: that of the pack [enrich] gets by default.
    default = inspect.signature(cls).parameters["language"].default
    assert default == DEFAULT_LLM_LANGUAGE == find_pack(EnrichConfig.language, None).llm_language


# --- [app]: the local app's settings (spine_app); the core takes the table without reading it ---

def test_app_table_is_accepted_unchecked(tmp_path):
    cfg = load_config(_write(tmp_path, '[app]\nport = 1\nanything = "x"\n'))
    assert cfg.sinks == {}


def test_archive_absent_is_none(tmp_path):
    assert load_config(_write(tmp_path, 'db = "x.db"\n')).archive is None


def test_archive_path_is_anchored_and_level_defaults_to_6(tmp_path):
    cfg = load_config(_write(tmp_path, '[archive]\npath = "knowledge/archive"\n'))
    assert cfg.archive == ArchiveConfig(path=str(tmp_path / "knowledge/archive"), level=6)


def test_archive_level_is_read(tmp_path):
    cfg = load_config(_write(tmp_path, '[archive]\npath = "/a"\nlevel = 9\n'))
    assert cfg.archive.level == 9 and cfg.archive.path == "/a"


def test_archive_ignore_defaults_to_nothing(tmp_path):
    cfg = load_config(_write(tmp_path, '[archive]\npath = "/a"\n'))
    assert cfg.archive.ignore == ()


def test_archive_ignore_is_read(tmp_path):
    cfg = load_config(_write(tmp_path, '[archive]\npath = "/a"\n'
                                       'ignore = [".DS_Store", "*~", "$RECYCLE.BIN"]\n'))
    assert cfg.archive.ignore == (".DS_Store", "*~", "$RECYCLE.BIN")


@pytest.mark.parametrize("body, message", [
    ('archive = "x"\n', "[archive] must be a table"),
    ('[archive]\npath = "a"\nignore = "*.tmp"\n',
     "[archive] ignore must be a list of file or folder names"),
    ('[archive]\npath = "a"\nignore = [1]\n',
     "[archive] ignore must be a list of file or folder names"),
    ('[archive]\npath = "a"\nignore = [" "]\n',
     "[archive] ignore: ' ' is no file or folder name (empty, or with / or \\)"),
    ('[archive]\npath = "a"\nignore = ["x/*.tmp"]\n',
     "[archive] ignore: 'x/*.tmp' is no file or folder name (empty, or with / or \\)"),
    ("[archive]\npath = \"a\"\nignore = ['x\\y']\n",
     "[archive] ignore: 'x\\\\y' is no file or folder name (empty, or with / or \\)"),
    ('[archive]\nlevel = 6\n', "[archive] path must be a non-empty string"),
    ('[archive]\npath = " "\n', "[archive] path must be a non-empty string"),
    ('[archive]\npath = "a"\nlevel = 10\n', "[archive] level must be an integer from 0 to 9"),
    ('[archive]\npath = "a"\nlevel = true\n', "[archive] level must be an integer from 0 to 9"),
    ('[archive]\npath = "a"\nlevle = 6\n', "[archive]: unknown key(s)"),
])
def test_archive_errors(tmp_path, body, message):
    with pytest.raises(ConfigError, match=re.escape(message)):
        load_config(_write(tmp_path, body))


# --- [sinks.<name>] reference the connections [wikis.<name>] and [hindsight.<name>] ---

def test_wiki_sink_takes_its_connection(tmp_path):
    cfg = load_config(_write(tmp_path, AUTHOR_LINE + '''
[wikis.team]
web_url = "https://git.example/t/wiki"
forge = "forgejo"
token_file = "secrets/t"
[sinks.team]
provider = "wiki"
wiki = "team"
repo = "wikis/team"
'''))
    s = cfg.sinks["team"]
    assert (s.web_url, s.forge, s.branch) == ("https://git.example/t/wiki", "forgejo", "main")
    assert s.clone_url == "https://git.example/t/wiki.git"
    assert s.token_file == str(tmp_path / "secrets/t")
    assert (s.mode, s.push_attempts, s.repo) == ("direct_write", 3, str(tmp_path / "wikis/team"))


@pytest.mark.parametrize("missing, message", [
    ("web_url", "[wikis.team]: web_url must be a non-empty string"),
    ("forge", "[wikis.team]: forge is missing; valid: forgejo, github, gitlab"),
])
def test_wiki_connection_needs_web_url_and_forge(tmp_path, missing, message):
    keys = {"web_url": 'web_url = "https://git.example/t/wiki"\n',
            "forge": 'forge = "forgejo"\n'}
    del keys[missing]
    assert _config_error(tmp_path, "[wikis.team]\n" + "".join(keys.values())) == message


def test_two_hindsight_sinks_share_one_server(tmp_path):
    cfg = load_config(_write(tmp_path, '''
[hindsight.mini]
url = "http://h:8888"
token_file = "secrets/hs"
[sinks.a]
provider = "hindsight"
hindsight = "mini"
bank = "a"
[sinks.b]
provider = "hindsight"
hindsight = "mini"
bank = "b"
approval = "manual"
'''))
    assert cfg.sinks["a"].base_url == cfg.sinks["b"].base_url == "http://h:8888"
    assert cfg.sinks["a"].api_key_file == cfg.sinks["b"].api_key_file == str(
        tmp_path / "secrets/hs")
    assert (cfg.sinks["a"].bank, cfg.sinks["b"].bank) == ("a", "b")


def test_two_hindsight_sinks_on_one_server_and_bank_still_count_as_sharing(tmp_path):
    """The bank checks go by the server and the bank, whichever connection names the server."""
    text = ('[hindsight.mini]\nurl = "http://h:8888"\n'
            '[sinks.a]\nprovider = "hindsight"\nhindsight = "mini"\nbank = "k"\n'
            '[sinks.b]\nprovider = "hindsight"\nhindsight = "mini"\nbank = "k"\n'
            'approval = "manual"\n')
    assert _config_error(tmp_path, text) == (
        '[sinks.b]: same bank as \'a\'; a sink with approval = "manual" needs a '
        'bank of its own')


_TWO_SERVERS = ('[hindsight.home]\nurl = "http://a:1"\n[hindsight.work]\nurl = "{work}"\n'
                '[sinks.mine]\nprovider = "hindsight"\nhindsight = "home"\nbank = "memory"\n'
                '[sinks.team]\nprovider = "hindsight"\nhindsight = "work"\nbank = "memory"\n')


def test_the_same_bank_name_on_another_server_is_a_bank_of_its_own(tmp_path):
    for second in ('approval = "manual"\n', 'content = "summary"\n'):
        text = WIKI_SINK + _TWO_SERVERS.format(work="http://b:2") + second
        sinks = load_config(_write(tmp_path, AUTHOR_LINE + text)).sinks
        assert list(sinks) == ["wiki", "mine", "team"], second
        assert (sinks["mine"].connection, sinks["team"].connection) == ("home", "work")


def test_two_connections_to_one_server_share_its_banks(tmp_path):
    # The server is compared by its address, without a trailing slash.
    for work in ("http://a:1", "http://a:1/"):
        text = _TWO_SERVERS.format(work=work) + 'approval = "manual"\n'
        assert _config_error(tmp_path, text) == (
            '[sinks.team]: same bank as \'mine\'; a sink with approval = "manual" needs a bank '
            'of its own')


@pytest.mark.parametrize("one, other, same", [
    ("http://a:1", "http://a:1/", True),
    ("HTTP://Mini.Local:8888", "http://mini.local:8888", True),
    ("http://a", "http://a:80/", True),
    ("https://a/", "https://a:443", True),
    ("https://a/hs", "https://a:443/hs/", True),
    ("http://a", "http://a:443", False),            # a default port only of its own scheme
    ("http://a", "https://a", False),
    ("http://a/hs", "http://a/HS", False),          # the path keeps its case
    ("http://mini", "http://192.168.1.5", False),   # a name is not resolved
])
def test_bank_of_compares_spellings_of_one_server_address(one, other, same):
    from spine.config import bank_of

    def sink(url):
        return SinkConfig(name="s", provider="hindsight", base_url=url, bank="b", connection="c")

    assert (bank_of(sink(one)) == bank_of(sink(other))) is same


def test_the_cursor_namespace_names_a_hindsight_sinks_connection(tmp_path):
    from spine.config import cursor_namespace
    text = (WIKI_SINK + _TWO_SERVERS.format(work="http://b:2")
            + '[sinks.radar]\nprovider = "radar"\nbase_url = "http://r"\nbank = "news"\n')
    sinks = load_config(_write(tmp_path, AUTHOR_LINE + text)).sinks
    assert {name: cursor_namespace(sink) for name, sink in sinks.items()} == {
        "wiki": str((tmp_path / "w").resolve()), "mine": "home/memory",
        "team": "work/memory", "radar": "news"}


@pytest.mark.parametrize("name", ["Team", "team-wiki", "t.w", "_t", "1t", "a" * 41])
def test_names_follow_one_rule(tmp_path, name):
    rule = "a lowercase letter, then up to 39 lowercase letters, digits or '_'"
    tables = {
        "sink": f'[sinks."{name}"]\nprovider = "wiki"\nrepo = "w"\n',
        "wiki": (f'[wikis."{name}"]\nweb_url = "https://h/o/r"\n'
                 'forge = "forgejo"\n'),
        "hindsight": f'[hindsight."{name}"]\nurl = "http://h"\n',
    }
    for kind, text in tables.items():
        with pytest.raises(ConfigError) as exc:
            load_config(_write(tmp_path, text))
        assert exc.value.message.code == "config.bad_name"
        assert exc.value.message.params == {"kind": kind, "name": name}
        assert str(exc.value) == f"{kind} name {name!r}: {rule}"


@pytest.mark.parametrize("name", ["t", "team_wiki", "a1", "a" * 40])
def test_names_within_the_rule_load(tmp_path, name):
    cfg = load_config(_write(tmp_path, f'[hindsight.{name}]\nurl = "http://h"\n'
                                       f'[sinks.{name}]\nprovider = "hindsight"\n'
                                       f'hindsight = "{name}"\nbank = "b"\n'))
    assert list(cfg.sinks) == [name] and cfg.sinks[name].name == name


@pytest.mark.parametrize("kind, provider, own", [("wiki", "wiki", 'repo = "w"\n'),
                                                 ("hindsight", "hindsight", 'bank = "b"\n')])
def test_unknown_connection_names_sink_and_connection(tmp_path, kind, provider, own):
    text = f'[sinks.s]\nprovider = "{provider}"\n{kind} = "nope"\n{own}'
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, text))
    assert exc.value.message.code == "config.unknown_connection"
    assert exc.value.message.params == {"sink": "s", "kind": kind, "connection": "nope"}
    assert str(exc.value) == f"[sinks.s]: {kind} 'nope' is no connection in spine.toml"


def test_hindsight_sink_needs_a_connection(tmp_path):
    assert _config_error(tmp_path, '[sinks.x]\nprovider = "hindsight"\nbank = "b"\n') == (
        "[sinks.x]: provider 'hindsight' needs hindsight")
    message = _config_error(tmp_path, '[sinks.x]\nprovider = "hindsight"\n'
                                      'base_url = "http://h"\nbank = "b"\n')
    assert message.startswith("[sinks.x]: not taken by provider 'hindsight': base_url; valid: ")


@pytest.mark.parametrize("keys", ['forge = "forgejo"\n', 'web_url = "https://h/o/r"\n',
                                  'branch = "main"\n', 'token_env = "T"\n',
                                  'token_file = "t"\n'])
def test_a_wiki_sink_takes_its_remote_only_from_its_connection(tmp_path, keys):
    message = _config_error(tmp_path, '[sinks.w]\nprovider = "wiki"\nrepo = "w"\n' + keys)
    assert message.startswith(f"[sinks.w]: unknown key(s): {keys.split()[0]}; valid: ")


@pytest.mark.parametrize("table, keys, valid", [
    ('[wikis.w]\nweb_url = "https://h/o/r"\nforge = "forgejo"\n',
     'mode = "pr_only"\n', "branch, description, forge, token_env, token_file, web_url"),
    ('[hindsight.h]\nurl = "http://h"\n', 'bank = "b"\n', "token_env, token_file, url"),
])
def test_an_unknown_key_in_a_connection_names_the_table(tmp_path, table, keys, valid):
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, table + keys))
    assert exc.value.message.code == "config.connection_keys"
    where = table.split("\n")[0]
    assert str(exc.value) == (f"{where}: unknown key(s): {keys.split()[0]}; valid: {valid} "
                              f"(what a sink does with it belongs in its [sinks.<name>])")


def test_unused_connection_is_fine(tmp_path):
    cfg = load_config(_write(tmp_path, '''
[wikis.facts]
web_url = "https://git.example/t/facts"
forge = "gitlab"
branch = "trunk"
description = "Facts, curated by hand"
token_env = "FACTS_TOKEN"
[hindsight.mini]
url = "http://h:8888"
token_file = "secrets/hs"
'''))
    assert cfg.sinks == {}
    assert cfg.wikis == {"facts": {"web_url": "https://git.example/t/facts",
                                   "forge": "gitlab", "branch": "trunk",
                                   "token_env": "FACTS_TOKEN",
                                   "description": "Facts, curated by hand"}}
    assert cfg.hindsight == {"mini": {"url": "http://h:8888",
                                      "token_file": str(tmp_path / "secrets/hs")}}


@pytest.mark.parametrize("text, message", [
    ('[wikis.w]\nweb_url = "https://h/o/r"\nforge = "forgejo"\n'
     'description = 3\n', "[wikis.w]: description must be a non-empty string"),
    ('[wikis.w]\nweb_url = "https://h/o"\nforge = "forgejo"\n',
     "[wikis.w]: web_url must be the repository's address http(s)://host/owner/repo"),
    ('[wikis.w]\nweb_url = "https://h/o/r"\nforge = "forgejo"\n'
     'branch = "a..b"\n', "[wikis.w]: branch 'a..b' is not a branch name"),
    ('[wikis.w]\nweb_url = "https://h/o/r"\nforge = "forgejo"\n'
     'token_env = "T"\ntoken_file = "t"\n', "[wikis.w]: token_env or token_file, not both"),
    ('[hindsight.h]\n', "[hindsight.h]: url must be a non-empty string"),
    ('[hindsight.h]\nurl = "http://u:s3cret@h"\n',
     "[hindsight.h]: url must not hold a user or password (an address "
     "http(s)://host[:port][/path])"),
])
def test_a_connection_is_checked_where_it_stands(tmp_path, text, message):
    got = _config_error(tmp_path, text)
    assert got.startswith(message), got


@pytest.mark.parametrize("key", ["sinks", "wikis", "hindsight"])
@pytest.mark.parametrize("text", ['{key} = 3\n', '{key} = ["x"]\n', '[{key}]\nx = 3\n'])
def test_named_tables_hold_one_table_per_name(tmp_path, key, text):
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, text.format(key=key)))
    assert exc.value.message.code == "config.sinks_not_tables"
    assert str(exc.value) == f"{key} must hold one table per name ([{key}.<name>])"


def test_old_sink_array_is_an_unknown_top_level_key(tmp_path):
    # An array of tables `sink`, written inline.
    message = _config_error(tmp_path, 'sink = [{name = "main", provider = "wiki", repo = "w"}]\n')
    assert message == ("unknown top-level key(s): sink; valid: app, archive, author, "
                       "author_email, db, enrich, hindsight, sinks, sources, wikis")


def test_radar_keeps_its_inline_connection(tmp_path):
    cfg = load_config(_write(tmp_path, '[sinks.news]\nprovider = "radar"\nbase_url = "http://r"\n'
                                       'bank = "radar"\napi_key_file = "secrets/r"\n'))
    news = cfg.sinks["news"]
    assert (news.base_url, news.bank, news.api_key_file) == (
        "http://r", "radar", str(tmp_path / "secrets/r"))
    assert _config_error(tmp_path, '[sinks.news]\nprovider = "radar"\nhindsight = "x"\n'
                                   'bank = "radar"\n').startswith(
        "[sinks.news]: not taken by provider 'radar': hindsight; ")


def test_sinks_keep_the_order_of_the_file(tmp_path):
    text = "".join(f'[sinks.{name}]\nprovider = "radar"\nbase_url = "http://r"\nbank = "{name}"\n'
                   for name in ("zeta", "alpha", "mid"))
    assert list(load_config(_write(tmp_path, text)).sinks) == ["zeta", "alpha", "mid"]


def test_example_config_archive_ignores_the_usual_junk(tmp_path):
    # The [archive] block of the example, uncommented line by line, ignores the same names the
    # app writes into a new [archive] (spine_app's ARCHIVE_IGNORE).
    lines = _example().read_text(encoding="utf-8").splitlines()
    start = lines.index("# [archive]")
    block = []
    for line in lines[start:]:
        if not line.startswith("# "):
            break
        block.append(line[2:])
    cfg = load_config(_write(tmp_path, "\n".join(block) + "\n"))
    assert cfg.archive.ignore == (
        ".DS_Store", "._*", ".AppleDouble", ".Spotlight-V100", ".Trashes", ".fseventsd",
        ".TemporaryItems", ".DocumentRevisions-V100", "__MACOSX",
        "Thumbs.db", "ehthumbs.db", "desktop.ini", "$RECYCLE.BIN",
        ".directory", ".Trash-*", "*~", ".nfs*")
