# tests/test_config.py
import inspect
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from spine.config import (ArchiveConfig, Config, ConfigError, EnrichConfig, KnowledgeEntry,
                          SinkConfig, chosen_languages, config_from_text, home_wiki, load_config,
                          summary_language)
from spine.enrich import Enricher, OpenAIChatClient
from spine.wiki.language import DEFAULT_LLM_LANGUAGE, find_pack
from spine.wiki.synth import PageWriter, Splitter
from tests.wiki_helpers import copy_pack


def _write(tmp_path, text):
    p = tmp_path / "spine.toml"
    p.write_text(text, encoding="utf-8")
    return p


# A Hindsight sink as spine.toml must give it: with its base_url and bank.
_HINDSIGHT = ('[[sink]]\nname = "main"\nprovider = "hindsight"\nbase_url = "http://x"\n'
              'bank = "k"\n')
_TEAM = ('[[sink]]\nname = "team"\nprovider = "hindsight"\nbase_url = "http://x"\n'
         'bank = "team"\n')
_LATER = ('[[sink]]\nname = "later"\nprovider = "hindsight"\nbase_url = "http://x"\n'
          'bank = "later"\n')


def test_load_full_config(tmp_path):
    p = _write(tmp_path, """
db = "my.db"

[[knowledge]]
path = "/data/ppx"
format = "perplexity"

[[knowledge]]
path = "/data/gpt"
format = "chatgpt"

[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://host:8989"
bank = "knowledge"
api_key_env = "HS_KEY"
""")
    cfg = load_config(p)
    assert cfg.db == str(p.resolve().parent / "my.db")   # relative db anchored to config dir
    assert cfg.knowledge == [
        KnowledgeEntry(path="/data/ppx", format="perplexity", resolved="/data/ppx"),  # kept as-is
        KnowledgeEntry(path="/data/gpt", format="chatgpt", resolved="/data/gpt"),
    ]
    assert cfg.sinks == {"main": SinkConfig(name="main", provider="hindsight",
                                            base_url="http://host:8989", bank="knowledge",
                                            api_key_env="HS_KEY")}


def test_relative_db_anchored_to_config_dir(tmp_path):
    p = _write(tmp_path, 'db = "knowledge/spine.db"\n')
    assert load_config(p).db == str(p.resolve().parent / "knowledge" / "spine.db")


def test_absolute_and_tilde_db_not_reanchored(tmp_path):
    assert load_config(_write(tmp_path, 'db = "/abs/x.db"\n')).db == "/abs/x.db"
    from pathlib import Path
    expanded = load_config(_write(tmp_path, 'db = "~/x.db"\n')).db
    assert expanded == str(Path("~/x.db").expanduser())   # ~ expanded, not anchored


def test_a_knowledge_path_is_anchored_like_every_path_of_the_config(tmp_path):
    """`path` stays as written; `resolved` is what ingest and check read: a relative path below
    the config's folder, ~ expanded, an absolute one as it is."""
    p = _write(tmp_path, """
[[knowledge]]
path = "rel/dir"
format = "perplexity"

[[knowledge]]
path = "~/.claude/projects"
format = "claude-code"

[[knowledge]]
path = "/data/gpt"
format = "chatgpt"
""")
    assert load_config(p).knowledge == [
        KnowledgeEntry(path="rel/dir", format="perplexity",
                       resolved=str(p.resolve().parent / "rel" / "dir")),
        KnowledgeEntry(path="~/.claude/projects", format="claude-code",
                       resolved=str(Path("~/.claude/projects").expanduser())),
        KnowledgeEntry(path="/data/gpt", format="chatgpt", resolved="/data/gpt")]


# A ~ of a user that does not exist (or without a home folder) cannot be expanded: Path.expanduser
# raises RuntimeError, which load_config makes a config error naming the value.
NO_USER = "~nosuchuser-spine-test/x"


@pytest.mark.parametrize("text", [
    f'db = "{NO_USER}"\n',
    f'[[knowledge]]\npath = "{NO_USER}"\nformat = "claude-code"\n',
    f'[archive]\npath = "{NO_USER}"\n',
], ids=["db", "knowledge", "archive"])
def test_a_tilde_that_cannot_be_expanded_is_a_config_error(tmp_path, text):
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, text))
    assert str(exc.value) == (f"path {NO_USER!r}: the ~ cannot be expanded (no such user or no "
                              "home folder)")


def test_without_db_the_default_lies_below_the_config_folder(tmp_path):
    p = _write(tmp_path, "")
    assert load_config(p).db == str(p.resolve().parent / "knowledge" / "spine.db")


def test_missing_file_raises(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.toml")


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
    ("path", "5", "[[knowledge]] #2: `path` must be a non-empty string"),
    ("path", '""', "[[knowledge]] #2: `path` must be a non-empty string"),
    ("path", '" "', "[[knowledge]] #2: `path` must be a non-empty string"),
    ("format", '["chatgpt"]', "[[knowledge]] #2: `format` must be a string"),
    ("format", "1", "[[knowledge]] #2: `format` must be a string"),
])
def test_knowledge_path_and_format_types(tmp_path, key, value, message):
    entry = {"path": '"/data/x"', "format": '"chatgpt"', key: value}
    text = ('[[knowledge]]\npath = "/data/ok"\nformat = "chatgpt"\n\n'
            f'[[knowledge]]\npath = {entry["path"]}\nformat = {entry["format"]}\n')
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, text))
    assert str(exc.value) == message


def test_include_untagged_without_tags_is_a_config_error(tmp_path):
    text = _HINDSIGHT + "include_untagged = true\n"
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, text))
    assert str(exc.value) == ("[[sink]] 'main': include_untagged needs a tags filter "
                              "(tags in [[sink]])")
    cfg = load_config(_write(tmp_path, text + 'tags = ["ai"]\n'))
    assert cfg.sinks["main"].include_untagged


def test_db_optional_and_sink_optional(tmp_path):
    p = _write(tmp_path, """
[[knowledge]]
path = "/data/gpt"
format = "chatgpt"
""")
    cfg = load_config(p)
    assert cfg.db == str(p.resolve().parent / "knowledge" / "spine.db")     # the default
    assert cfg.sinks == {}
    assert len(cfg.knowledge) == 1


def test_knowledge_entry_requires_path_and_format(tmp_path):
    p = _write(tmp_path, """
[[knowledge]]
path = "/data/gpt"
""")
    with pytest.raises(ConfigError, match="path.*format|format"):
        load_config(p)


@pytest.mark.parametrize("text", ['knowledge = 3\n', 'knowledge = "x"\n',
                                  '[knowledge]\npath = "a"\nformat = "chatgpt"\n'])
def test_knowledge_of_another_type_is_an_error(tmp_path, text):
    # Hand-written: a value that is no array of tables is a ConfigError, not a crash.
    with pytest.raises(ConfigError, match=r"knowledge must be an array of tables"):
        load_config(_write(tmp_path, text))


def test_unknown_format_rejected_with_valid_list(tmp_path):
    p = _write(tmp_path, """
[[knowledge]]
path = "/x"
format = "bogus"
""")
    with pytest.raises(ConfigError, match="chatgpt|perplexity"):
        load_config(p)


def test_invalid_toml_raises(tmp_path):
    p = _write(tmp_path, "db = = =\n")
    with pytest.raises(ConfigError, match="invalid TOML"):
        load_config(p)


def test_sink_async_sources_and_timeout(tmp_path):
    p = _write(tmp_path, """
[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://h:8989"
bank = "k"
async_sources = ["claude-code"]
timeout = 300
""")
    cfg = load_config(p)
    assert cfg.sinks["main"].async_sources == ("claude-code",)
    assert cfg.sinks["main"].timeout == 300.0


def test_sink_async_sources_unknown_is_rejected(tmp_path):
    p = _write(tmp_path, """
[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://h:8989"
bank = "k"
async_sources = ["claude_code"]
""")
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert str(exc.value) == ("[[sink]] 'main': async_sources unknown source 'claude_code'; "
                              "valid: chatgpt, claude-chat, claude-code, hermes, perplexity")


def test_sink_async_sources_take_source_names_not_format_names(tmp_path):
    """The runner compares the source of a chat's events: a format whose events carry another
    source (claude-chat-export files are source claude-chat) could never match."""
    text = _HINDSIGHT + "async_sources = [{}]\n"
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, text.format('"claude-chat-export"')))
    assert str(exc.value) == (
        "[[sink]] 'main': async_sources unknown source 'claude-chat-export' (a format; its "
        "chats have the source 'claude-chat'); valid: chatgpt, claude-chat, claude-code, "
        "hermes, perplexity")
    cfg = load_config(_write(tmp_path, text.format('"claude-chat", "hermes"')))
    assert cfg.sinks["main"].async_sources == ("claude-chat", "hermes")


def test_sink_timeout_must_be_a_positive_number(tmp_path):
    for bad in ('"soon"', "0", "-5", "true", "inf", "nan"):
        p = _write(tmp_path, _HINDSIGHT + f"timeout = {bad}\n")
        assert _config_error(tmp_path, p.read_text(encoding="utf-8")) == (
            "[[sink]] 'main': timeout must be a positive number (seconds)")


def test_sink_async_sources_default_empty(tmp_path):
    p = _write(tmp_path, """
[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://h:8989"
bank = "k"
""")
    cfg = load_config(p)
    assert cfg.sinks["main"].async_sources == () and cfg.sinks["main"].timeout is None


def test_sink_routing_keys_parsed(tmp_path):
    p = _write(tmp_path, """
[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://h:8989"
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


def test_sink_tags_must_be_list_of_strings(tmp_path):
    p = _write(tmp_path, _HINDSIGHT + 'tags = "Medical"\n')
    with pytest.raises(ConfigError, match="tags"):
        load_config(p)


def test_sink_include_untagged_must_be_bool(tmp_path):
    p = _write(tmp_path, _HINDSIGHT + 'include_untagged = "yes"\n')
    with pytest.raises(ConfigError, match="include_untagged"):
        load_config(p)


def test_multiple_sinks_parsed_in_declaration_order(tmp_path):
    p = _write(tmp_path, """
[[sink]]
name = "med"
provider = "hindsight"
base_url = "http://h:8989"
bank = "med"
tags = ["Medical"]

[[sink]]
name = "all"
provider = "hindsight"
base_url = "http://h:8989"
bank = "all"
""")
    cfg = load_config(p)
    assert list(cfg.sinks) == ["med", "all"]          # declaration order preserved
    assert cfg.sinks["med"].tags == ("Medical",) and cfg.sinks["med"].bank == "med"
    assert cfg.sinks["all"].tags == () and cfg.sinks["all"].bank == "all"


def test_duplicate_sink_name_rejected(tmp_path):
    p = _write(tmp_path, """
[[sink]]
name = "dup"
provider = "hindsight"
base_url = "http://h:8989"
bank = "a"

[[sink]]
name = "dup"
provider = "hindsight"
base_url = "http://h:8989"
bank = "b"
""")
    with pytest.raises(ConfigError, match="duplicate name 'dup'"):
        load_config(p)


def test_sink_requires_non_empty_name(tmp_path):
    p = _write(tmp_path, '[[sink]]\nprovider = "hindsight"\n')        # no name
    with pytest.raises(ConfigError, match="name"):
        load_config(p)
    p2 = _write(tmp_path, '[[sink]]\nname = ""\nprovider = "hindsight"\n')   # blank name
    with pytest.raises(ConfigError, match="name"):
        load_config(p2)


def test_sink_must_be_an_array_of_tables(tmp_path):
    for text in ('[sink]\nprovider = "hindsight"\n', 'sink = 5\n'):
        with pytest.raises(ConfigError) as exc:
            load_config(_write(tmp_path, text))
        assert str(exc.value) == "[[sink]] must be a table (use `[[sink]]` with a `name`)"


def test_author_approval_and_with_author_parse(tmp_path):
    p = tmp_path / "spine.toml"
    p.write_text('author = "Ada Example"\n[[sink]]\nname = "team"\nprovider = "hindsight"\n'
                 'base_url = "http://x"\nbank = "team"\napproval = "manual"\n'
                 'with_author = true\n', encoding="utf-8")
    cfg = load_config(p)
    assert cfg.author == "Ada Example"
    assert (cfg.sinks["team"].approval, cfg.sinks["team"].with_author) == ("manual", True)


def test_approval_defaults_to_auto_and_author_to_none(tmp_path):
    p = _write(tmp_path, _HINDSIGHT)
    cfg = load_config(p)
    assert cfg.author is None
    assert (cfg.sinks["main"].approval, cfg.sinks["main"].with_author) == ("auto", False)


def test_approval_rejects_unknown_value(tmp_path):
    p = _write(tmp_path, _TEAM + 'approval = "ask"\n')
    with pytest.raises(ConfigError, match='approval must be "auto" or "manual"'):
        load_config(p)


def test_with_author_must_be_a_boolean(tmp_path):
    # A top-level author is present, so only the type check can fire.
    p = _write(tmp_path, 'author = "Ada Example"\n' + _TEAM + 'with_author = "yes"\n')
    with pytest.raises(ConfigError, match=r"\[\[sink\]\] 'team': with_author must be a boolean"):
        load_config(p)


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


def test_with_author_without_top_level_author_is_an_error(tmp_path):  # Review Focus 5
    p = tmp_path / "spine.toml"
    p.write_text(_TEAM + "with_author = true\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="needs a top-level author"):
        load_config(p)


# --- unknown keys are an error: a misspelled key must not silently change what a sink does ---

_SINK_VALID = ("api_key_env, api_key_file, approval, async_sources, bank, base_url, branch, "
               "chat_template, content, dormant_days, forge, home, include_untagged, language, "
               "maintain_pages, merge_min_shared, merge_overlap, mode, name, page_batch_tokens, "
               "page_prompt, page_template, promote_chats, promote_days, provider, push_attempts, "
               "recent_limit, related_limit, related_min_shared, repo, review_limit, "
               "split_excerpt_chars, split_prompt, split_tokens, tags, timeout, token_env, "
               "token_file, vocabulary_chats, web_url, with_author")


def test_misspelled_approval_in_a_sink_is_an_error(tmp_path):
    # `aproval` would otherwise load as approval = "auto": the team bank would get every chat.
    p = _write(tmp_path, '[[sink]]\nname = "team"\nbank = "team"\naproval = "manual"\n')
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert str(exc.value) == f"[[sink]] 'team': unknown key(s): aproval; valid: {_SINK_VALID}"


def test_unknown_sink_keys_are_listed_sorted(tmp_path):
    # `approvals` is an easy slip: the command is `spine approvals`.
    p = _write(tmp_path, '[[sink]]\nname = "team"\nbnak = "team"\napprovals = "manual"\n')
    with pytest.raises(ConfigError, match=r"\[\[sink\]\] 'team': unknown key\(s\): approvals, bnak; "
                                          r"valid: api_key_env, api_key_file, approval, "):
        load_config(p)


# --- every [[sink]] names its provider, and takes only the keys of that provider ---

@pytest.mark.parametrize("line, message", [
    ("", "[[sink]] 'main' needs a provider; valid: hindsight, radar, wiki"),
    ('provider = "bogus"\n',
     "[[sink]] 'main': unknown provider 'bogus'; valid: hindsight, radar, wiki"),
    ("provider = 5\n", "[[sink]] 'main': unknown provider 5; valid: hindsight, radar, wiki"),
    ('provider = ["wiki"]\n',
     "[[sink]] 'main': unknown provider ['wiki']; valid: hindsight, radar, wiki"),
])
def test_every_sink_names_a_known_provider(tmp_path, line, message):
    text = '[[sink]]\nname = "main"\n' + line + 'base_url = "http://x"\nbank = "k"\n'
    assert _config_error(tmp_path, text) == message


@pytest.mark.parametrize("provider, keys, refused", [
    ("hindsight", 'repo = "w"\n', "repo"),
    ("hindsight", 'forge = "forgejo"\nweb_url = "https://h/o/r"\nbranch = "trunk"\n',
     "branch, forge, web_url"),
    ("hindsight", "home = true\nmaintain_pages = true\npush_attempts = 2\n",
     "home, maintain_pages, push_attempts"),
    ("hindsight", 'page_template = "p.md"\npromote_chats = 2\n', "page_template, promote_chats"),
    ("radar", "with_author = false\n", "with_author"),
    ("radar", 'async_sources = ["claude-code"]\n', "async_sources"),
    ("radar", 'content = "chat"\n', "content"),
    ("wiki", 'base_url = "http://x"\nbank = "k"\ntimeout = 60\n', "bank, base_url, timeout"),
    ("wiki", 'api_key_env = "T"\nasync_sources = []\n', "api_key_env, async_sources"),
])
def test_a_key_the_provider_does_not_take_is_an_error(tmp_path, provider, keys, refused):
    """Whether a key stands there counts, not its value: with_author = false on a radar and an
    empty async_sources on a wiki are refused too. The radar has no async mode, so it takes no
    async_sources."""
    own = 'repo = "w"\n' if provider == "wiki" else 'base_url = "http://x"\nbank = "k"\n'
    message = _config_error(tmp_path, f'[[sink]]\nname = "s"\nprovider = "{provider}"\n'
                                      + own + keys)
    assert message.startswith(f"[[sink]] 's': not taken by provider {provider!r}: {refused}; "
                              f"valid: "), message
    if provider == "radar":
        assert message == (f"[[sink]] 's': not taken by provider 'radar': {refused}; valid: "
                           f"api_key_env, api_key_file, approval, bank, base_url, "
                           f"include_untagged, name, provider, tags, timeout")


@pytest.mark.parametrize("line, key", [
    ("base_url = 5\n", "base_url"), ('bank = ["k"]\n', "bank"), ('bank = " "\n', "bank"),
    ('api_key_env = ""\n', "api_key_env"), ("api_key_file = 3\n", "api_key_file"),
])
def test_base_url_bank_and_api_key_sources_are_non_empty_strings(tmp_path, line, key):
    given = {"base_url": 'base_url = "http://x"\n', "bank": 'bank = "k"\n', key: line}
    text = '[[sink]]\nname = "s"\nprovider = "hindsight"\n' + "".join(given.values())
    assert _config_error(tmp_path, text) == f"[[sink]] 's': {key} must be a non-empty string"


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
@pytest.mark.parametrize("provider", ["hindsight", "radar"])
def test_a_sink_base_url_is_an_http_url_without_credentials(tmp_path, provider, url, rule):
    text = f'[[sink]]\nname = "s"\nprovider = "{provider}"\nbase_url = "{url}"\nbank = "b"\n'
    message = _config_error(tmp_path, text)
    assert message == (f"[[sink]] 's': base_url {rule} (an address "
                       f"http(s)://host[:port][/path])")
    assert "s3cret" not in message and url not in message


@pytest.mark.parametrize("url, rule", _BAD_BASE_URLS)
def test_the_enrich_base_url_is_an_http_url_without_credentials(tmp_path, url, rule):
    message = _config_error(tmp_path, _enrich_block(base_url=f'"{url}"'))
    assert message == f"[enrich] base_url {rule} (an address http(s)://host[:port][/path])"
    assert "s3cret" not in message and url not in message


@pytest.mark.parametrize("url", ["http://h", "https://h.example:8888/v1/", "http://[::1]:4000",
                                 "http://127.0.0.1:1/x?y=1", "HTTP://H"])
def test_a_valid_base_url_loads(tmp_path, url):
    cfg = load_config(_write(tmp_path, f'[[sink]]\nname = "s"\nprovider = "hindsight"\n'
                                       f'base_url = "{url}"\nbank = "b"\n'
                             + _enrich_block(base_url=f'"{url}"')))
    assert cfg.sinks["s"].base_url == url and cfg.enrich.base_url == url


# --- a secret never stands in spine.toml: api_key_env or api_key_file names where it is ---

def test_inline_api_key_is_an_unknown_key(tmp_path):
    assert _config_error(tmp_path, _HINDSIGHT + 'api_key = "x"\n').startswith(
        "[[sink]] 'main': unknown key(s): api_key; valid: ")
    assert _config_error(tmp_path, _enrich_block(api_key='"x"')).startswith(
        "[enrich]: unknown key(s): api_key; valid: ")


def test_api_key_file_is_anchored_to_the_config_dir(tmp_path):
    cfg = load_config(_write(tmp_path, _HINDSIGHT + 'api_key_file = "secrets/hs.key"\n'
                             '[[sink]]\nname = "news"\nprovider = "radar"\nbase_url = "http://r"\n'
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
    assert (_config_error(tmp_path, _HINDSIGHT + both)
            == "[[sink]] 'main': api_key_env or api_key_file, not both")
    assert (_config_error(tmp_path, _enrich_block(api_key_env='"K"', api_key_file='"k.key"'))
            == "[enrich] api_key_env or api_key_file, not both")


def test_wiki_takes_no_api_key_file(tmp_path):
    message = _config_error(tmp_path, '[[sink]]\nname = "s"\nprovider = "wiki"\nrepo = "w"\n'
                                      'api_key_file = "k.key"\n')
    assert message.startswith("[[sink]] 's': not taken by provider 'wiki': api_key_file; valid: ")


def test_a_wiki_sink_needs_repo(tmp_path):
    assert _config_error(tmp_path, '[[sink]]\nname = "wiki"\nprovider = "wiki"\n') == (
        "[[sink]] 'wiki': provider 'wiki' needs repo")


def test_a_hindsight_or_radar_sink_needs_base_url_and_bank(tmp_path):
    # Nothing supplies them at run time: spine.toml names them.
    assert _config_error(tmp_path, '[[sink]]\nname = "k"\nprovider = "hindsight"\n'
                                   'base_url = "http://x"\n') == (
        "[[sink]] 'k': provider 'hindsight' needs bank")
    assert _config_error(tmp_path, '[[sink]]\nname = "r"\nprovider = "radar"\n') == (
        "[[sink]] 'r': provider 'radar' needs base_url, bank")


def test_provider_keys_match_the_registered_sinks():
    # spine.config cannot import spine.sink (spine.sink loads the wiki, which imports
    # spine.config): its own table must name the registered providers, and give with_author to
    # those whose builder hands the author on.
    from spine.config import SINK_PROVIDER_KEYS
    from spine.sink import SINK_BUILDERS
    assert set(SINK_PROVIDER_KEYS) == set(SINK_BUILDERS)
    assert {p for p, keys in SINK_PROVIDER_KEYS.items() if "with_author" in keys} == {
        "hindsight", "wiki"}


def test_unknown_top_level_key_is_an_error(tmp_path):
    p = _write(tmp_path, 'approval = "manual"\n[[sink]]\nname = "team"\n')
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert str(exc.value) == ("unknown top-level key(s): approval; "
                              "valid: app, archive, author, author_email, db, enrich, knowledge, "
                              "sink")


def test_unknown_knowledge_key_is_an_error(tmp_path):
    p = _write(tmp_path, '[[knowledge]]\npath = "/a"\nformat = "chatgpt"\n\n'
                         '[[knowledge]]\npath = "/b"\nformat = "chatgpt"\nrecursive = true\n')
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert str(exc.value) == "[[knowledge]] #2: unknown key(s): recursive; valid: format, path"


def _example():
    return Path(__file__).resolve().parent.parent / "spine.toml.example"


def test_example_config_loads(tmp_path):
    cfg = load_config(_example())
    assert list(cfg.sinks) == ["main"] and len(cfg.knowledge) == 5


def test_example_config_loads_with_every_commented_key_enabled(tmp_path):
    # Uncomment every documented `# key = value` line and `# [table]` header (not prose that
    # happens to contain an `=`): each key the example documents must be one the parser accepts.
    import re
    value = r'("[^"]*"|\[[^\]]*\]|\{.*\}|[\d._]+|true|false)'
    text = re.sub(rf"(?m)^# (?=\w+\s*=\s*{value}\s*(#.*)?$|\[)", "",
                  _example().read_text(encoding="utf-8"))
    cfg = load_config(_write(tmp_path, text))
    assert list(cfg.sinks) == ["main", "radar", "med", "team", "home", "wiki", "team-wiki"]
    assert cfg.sinks["team"].approval == "manual" and cfg.author == "Your Name"
    assert cfg.sinks["team"].content == "summary"       # it needs the wiki below: it loads
    # First the local home wiki: no forge, no pages, no approval, no tags (spec §5.1).
    from spine.config import home_wiki
    home = cfg.sinks["home"]
    assert (home.provider, home.repo, home.home, home.maintain_pages, home.forge, home.web_url,
            home.approval, home.tags, home.chat_template) == (
        "wiki", str(tmp_path / "wikis" / "home"), True, False, None, None, "auto", (),
        str(tmp_path / "chat-template.md"))
    assert home_wiki(cfg) is home
    # Then your wiki on a forge, with pages, a further wiki that copies from the home wiki.
    wiki = cfg.sinks["wiki"]
    assert (wiki.provider, wiki.repo, wiki.chat_template, wiki.home) == (
        "wiki", str(Path.home() / "wiki"), None, None)
    # The forge keys and the switches (token_file is the alternative to token_env, so the
    # example leaves it commented).
    assert (wiki.forge, wiki.web_url, wiki.token_env, wiki.token_file, wiki.branch, wiki.mode,
            wiki.approval, wiki.maintain_pages, wiki.push_attempts) == (
        "forgejo", "https://git.example/you/wiki", "SPINE_WIKI_TOKEN", None, "main",
        "direct_write", "manual", True, 3)
    assert wiki.language == "en"
    # The shared wiki beside it copies from the home wiki, too.
    shared = cfg.sinks["team-wiki"]
    assert (shared.provider, shared.repo, shared.home, shared.chat_template, shared.tags,
            shared.approval, shared.with_author, shared.maintain_pages, shared.token_file) == (
        "wiki", str(Path.home() / "team-wiki"), None, None, ("homelab", "ai"), "manual", True,
        True, str(tmp_path / ".team-wiki-token"))
    assert wiki.wiki_rules == {"promote_chats": 3, "promote_days": 14, "dormant_days": 182,
                               "vocabulary_chats": 2, "merge_overlap": 0.6,
                               "merge_min_shared": 5, "review_limit": 30,
                               "recent_limit": 10}
    from spine.wiki.topics import Rules
    assert Rules(**wiki.wiki_rules) == Rules()          # the example documents the defaults
    assert (wiki.page_template, wiki.page_prompt, wiki.split_prompt) == (
        str(tmp_path / "page-template.md"), str(tmp_path / "page-prompt.md"),
        str(tmp_path / "split-prompt.md"))
    from spine.wiki.plan import PageRules
    assert wiki.page_rules == {"batch_tokens": 20000, "split_tokens": 4000, "related_limit": 5,
                               "related_min_shared": 2, "split_excerpt_chars": 600}
    assert PageRules(**wiki.page_rules) == PageRules()  # the defaults, too
    e = cfg.enrich
    assert e is not None and e.areas == str(tmp_path / "areas.txt")
    assert (e.provider, e.language, e.max_input_tokens, e.max_output_tokens, e.timeout) == (
        "openai", "de", 100_000, 8192, 900.0)
    assert e.extra_body == {"chat_template_kwargs": {"enable_thinking": False}}
    assert e.thinking_off == str(tmp_path / "ways.json")
    # A secret never stands in spine.toml: the example names the file that holds it.
    assert (e.api_key_env, e.api_key_file, e.api_key) == (
        None, str(tmp_path / "secrets" / "llm.key"), None)
    assert {name: (s.api_key_env, s.api_key_file) for name, s in cfg.sinks.items()
            if s.api_key_env or s.api_key_file} == {
        "main": (None, str(tmp_path / "secrets" / "main.key")),
        "radar": (None, str(tmp_path / "secrets" / "radar.key"))}
    assert (e.prompt, e.merge_prompt, e.chars_per_token) == (
        str(tmp_path / "enrich-prompt.md"), str(tmp_path / "merge-prompt.md"), 3.0)


def test_approval_must_be_a_string_value(tmp_path):
    p = _write(tmp_path, _TEAM + "approval = 3\n")
    with pytest.raises(ConfigError, match=r"""\[\[sink\]\] 'team': approval must be "auto" or "manual\""""):
        load_config(p)


def test_author_is_stored_stripped(tmp_path):
    assert load_config(_write(tmp_path, 'author = " Ada "\n')).author == "Ada"


# --- a manual sink needs a bank of its own: the cursor and the retry list are keyed by
# (provider, bank), so a second sink on it would consume the manual sink's approvals ---

def _two(tmp_path, first, second):
    return _write(tmp_path, _HINDSIGHT.replace('"k"', '"team"') + f"{first}\n" + _TEAM
                  + f"{second}\n")


def test_manual_sink_sharing_provider_and_bank_is_an_error(tmp_path):
    for first, second in (("", 'approval = "manual"'), ('approval = "manual"', ""),
                          ('approval = "manual"', 'approval = "manual"')):
        with pytest.raises(ConfigError) as exc:
            load_config(_two(tmp_path, first, second))
        assert str(exc.value) == ("[[sink]] 'team': same provider and bank as 'main'; a sink with "
                                  'approval = "manual" needs a bank of its own')


def test_auto_sinks_sharing_a_bank_still_load(tmp_path):
    # Only a warning at sync time (see test_cli_sync_warns_on_two_sinks_sharing_a_bank).
    assert list(load_config(_two(tmp_path, "", "")).sinks) == ["main", "team"]


def test_manual_sink_with_its_own_provider_or_bank_loads(tmp_path):
    p = _write(tmp_path, '[[sink]]\nname = "main"\nprovider = "radar"\nbase_url = "http://x"\n'
                         'bank = "team"\n' + _TEAM + 'approval = "manual"\n'
                         + _HINDSIGHT.replace('"main"', '"other"'))
    assert list(load_config(p).sinks) == ["main", "team", "other"]


# --- the wiki sink: repo, chat template and thresholds ---

def test_wiki_sink_parses_repo_template_and_rules(tmp_path):
    p = _write(tmp_path, '[[sink]]\nname = "wiki"\nprovider = "wiki"\nrepo = "wiki-repo"\n'
                         'chat_template = "~/chat.md"\npromote_chats = 4\npromote_days = 0\n'
                         'dormant_days = 90\nvocabulary_chats = 1\nmerge_overlap = 1\n'
                         'merge_min_shared = 2\nreview_limit = 10\n')
    sink = load_config(p).sinks["wiki"]
    assert sink.repo == str(tmp_path / "wiki-repo")             # relative: next to the config
    assert sink.chat_template == str(Path.home() / "chat.md")   # ~ expanded, not anchored
    assert sink.wiki_rules == {"promote_chats": 4, "promote_days": 0, "dormant_days": 90,
                               "vocabulary_chats": 1, "merge_overlap": 1.0,
                               "merge_min_shared": 2, "review_limit": 10}
    assert type(sink.wiki_rules["merge_overlap"]) is float      # TOML int 1 -> 1.0

    # Only the thresholds given; an absolute path is kept.
    p = _write(tmp_path, '[[sink]]\nname = "wiki"\nprovider = "wiki"\nrepo = "/abs/wiki"\n'
                         'chat_template = "templates/chat.md"\nmerge_overlap = 0.5\n')
    sink = load_config(p).sinks["wiki"]
    assert (sink.repo, sink.chat_template, sink.wiki_rules) == (
        "/abs/wiki", str(tmp_path / "templates" / "chat.md"), {"merge_overlap": 0.5})

    # A sink without the keys: None and no thresholds.
    sink = load_config(_write(tmp_path, _HINDSIGHT)).sinks["main"]
    assert (sink.repo, sink.chat_template, sink.wiki_rules) == (None, None, {})


def test_wiki_rule_keys_are_the_rules_fields():
    # spine.config keeps its own list of the thresholds: a field added to or renamed in Rules
    # must not go unnoticed there.
    import dataclasses
    from spine.config import _WIKI_RULES
    from spine.wiki.topics import Rules
    assert set(_WIKI_RULES) == {f.name for f in dataclasses.fields(Rules)}


def test_wiki_rule_errors(tmp_path):
    def error(keys: str) -> str:
        return _config_error(tmp_path, _wiki(keys))

    assert (error("promote_chats = 0\n")
            == "[[sink]] 'wiki': promote_chats must be a positive integer")
    assert (error("merge_overlap = 1.5\n")
            == "[[sink]] 'wiki': merge_overlap must be a number above 0 and at most 1")
    assert (error("promote_days = -1\n")
            == "[[sink]] 'wiki': promote_days must be a non-negative integer")
    for key in ("promote_chats", "vocabulary_chats", "merge_min_shared", "review_limit",
                "recent_limit"):
        for bad in ("0", "-2", "1.5", "true", '"3"'):
            assert error(f"{key} = {bad}\n") == f"[[sink]] 'wiki': {key} must be a positive integer"
    for key in ("promote_days", "dormant_days"):
        for bad in ("-1", "0.5", "false", '"14"'):
            assert (error(f"{key} = {bad}\n")
                    == f"[[sink]] 'wiki': {key} must be a non-negative integer")
    # 0 would let a merge be suggested for two topics without a shared chat.
    for bad in ("0", "0.0", "-0.1", "1.01", "true", '"0.6"', "nan", "inf"):
        assert (error(f"merge_overlap = {bad}\n")
                == "[[sink]] 'wiki': merge_overlap must be a number above 0 and at most 1")
    for bad in ('""', '"  "', "3", "[]"):
        assert (_config_error(tmp_path, f'[[sink]]\nname = "wiki"\nprovider = "wiki"\n'
                                        f'repo = {bad}\n')
                == "[[sink]] 'wiki': repo must be a non-empty string")
        assert (error(f"chat_template = {bad}\n")
                == "[[sink]] 'wiki': chat_template must be a non-empty string")
    # The smallest and largest legal values load.
    text = _wiki("promote_chats = 1\npromote_days = 0\ndormant_days = 0\nmerge_overlap = 1e-9\n"
                 "merge_min_shared = 1\n")
    sink = load_config(_write(tmp_path, text)).sinks["wiki"]
    assert sink.wiki_rules == {"promote_chats": 1, "promote_days": 0, "dormant_days": 0,
                               "merge_overlap": 1e-9, "merge_min_shared": 1}


def test_wiki_page_keys_parse_and_anchor(tmp_path):
    p = _write(tmp_path, '[[sink]]\nname = "wiki"\nprovider = "wiki"\nrepo = "wiki-repo"\n'
                         'page_template = "page.md"\npage_prompt = "~/page-prompt.md"\n'
                         'split_prompt = "/abs/split.md"\npage_batch_tokens = 30000\n'
                         'split_tokens = 5000\nrelated_limit = 3\nrelated_min_shared = 1\n'
                         'split_excerpt_chars = 400\n')
    sink = load_config(p).sinks["wiki"]
    assert (sink.page_template, sink.page_prompt, sink.split_prompt) == (
        str(tmp_path / "page.md"), str(Path.home() / "page-prompt.md"), "/abs/split.md")
    # Under the names of PageRules (page_batch_tokens -> batch_tokens), in its order.
    assert list(sink.page_rules.items()) == [
        ("batch_tokens", 30000), ("split_tokens", 5000), ("related_limit", 3),
        ("related_min_shared", 1), ("split_excerpt_chars", 400)]
    from spine.wiki.plan import PageRules
    assert PageRules(**sink.page_rules) == PageRules(30000, 5000, 3, 1, 400)

    # Only the values given; without the keys: None and no page rules.
    p = _write(tmp_path, _wiki("split_tokens = 1\n"))
    sink = load_config(p).sinks["wiki"]
    assert (sink.page_template, sink.page_prompt, sink.split_prompt, sink.page_rules) == (
        None, None, None, {"split_tokens": 1})
    sink = load_config(_write(tmp_path, _HINDSIGHT)).sinks["main"]
    assert (sink.page_template, sink.page_prompt, sink.split_prompt, sink.page_rules) == (
        None, None, None, {})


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

    assert error("split_tokens = 0\n") == "[[sink]] 'wiki': split_tokens must be a positive integer"
    assert error('page_prompt = ""\n') == "[[sink]] 'wiki': page_prompt must be a non-empty string"
    for key in ("page_batch_tokens", "split_tokens", "related_limit", "related_min_shared",
                "split_excerpt_chars"):
        for bad in ("0", "-2", "1.5", "true", '"3"'):
            assert error(f"{key} = {bad}\n") == f"[[sink]] 'wiki': {key} must be a positive integer"
    for key in ("page_template", "page_prompt", "split_prompt"):
        for bad in ('""', '"  "', "3", "[]"):
            assert (error(f"{key} = {bad}\n")
                    == f"[[sink]] 'wiki': {key} must be a non-empty string")


def test_wiki_takes_a_language(tmp_path):
    cfg = load_config(_write(tmp_path, _wiki('language = "en"\n')))
    assert cfg.sinks["wiki"].language == "en"
    # Absent: None; the fallback to [enrich] language is chosen when the wiki is prepared.
    assert load_config(_write(tmp_path, _wiki(""))).sinks["wiki"].language is None


@pytest.mark.parametrize("value", ['""', '"  "', "3"])
def test_wiki_language_must_be_a_non_empty_string(tmp_path, value):
    with pytest.raises(ConfigError,
                       match=r"^\[\[sink\]\] 'wiki': language must be a non-empty string$"):
        load_config(_write(tmp_path, _wiki(f"language = {value}\n")))


def test_language_is_no_key_of_hindsight(tmp_path):
    with pytest.raises(ConfigError, match="not taken by provider 'hindsight': language"):
        load_config(_write(tmp_path, _HINDSIGHT + 'language = "English"\n'))


def test_manual_wiki_is_allowed(tmp_path):
    """approval is a switch of every wiki: "manual" puts the approval gate in front of it, as in
    front of any sink. A wiki has no bank, so it shares none with a manual sink."""
    text = ('[[sink]]\nname = "own"\nprovider = "wiki"\nrepo = "a"\napproval = "manual"\n'
            + _TEAM + 'approval = "manual"\n')
    sinks = load_config(_write(tmp_path, text)).sinks
    assert (sinks["own"].approval, sinks["own"].repo) == ("manual", str(tmp_path.resolve() / "a"))
    assert sinks["team"].approval == "manual"
    assert load_config(_write(tmp_path, text.replace("manual", "auto"))).sinks["own"].approval \
        == "auto"


# --- the wiki's forge: where it pulls from and publishes to ---

_FORGE_KEYS = ("forge", "web_url", "branch", "mode", "token_env", "token_file", "maintain_pages",
               "home", "push_attempts")
_FORGE = 'forge = "forgejo"\nweb_url = "https://git.example/Karl/wiki"\n'


def _wiki(keys: str, name: str = "wiki") -> str:
    return f'[[sink]]\nname = "{name}"\nprovider = "wiki"\nrepo = "w"\n' + keys


def test_wiki_forge_keys_parse(tmp_path):
    sink = load_config(_write(tmp_path, _wiki(
        _FORGE + 'branch = "trunk"\nmode = "pr_only"\ntoken_env = "SPINE_WIKI_TOKEN"\n'
                 'maintain_pages = false\n'))).sinks["wiki"]
    assert (sink.forge, sink.web_url, sink.branch, sink.mode, sink.token_env, sink.token_file,
            sink.maintain_pages) == ("forgejo", "https://git.example/Karl/wiki", "trunk",
                                     "pr_only", "SPINE_WIKI_TOKEN", None, False)
    # token_file is a path, anchored like repo: relative below the config's folder, ~ expanded.
    for given, anchored in ((".forgejo-token", str(tmp_path / ".forgejo-token")),
                            ("~/tok", str(Path.home() / "tok")), ("/run/tok", "/run/tok")):
        sink = load_config(_write(tmp_path, _wiki(
            _FORGE + f'token_file = "{given}"\nmode = "direct_write"\n'
                     f'maintain_pages = true\n'))).sinks["wiki"]
        assert (sink.token_file, sink.token_env, sink.mode, sink.maintain_pages) == (
            anchored, None, "direct_write", True)
    # With a forge, an absent branch, mode, push_attempts and maintain_pages are their effective
    # defaults (DEFAULT_BRANCH, DEFAULT_MODE, DEFAULT_PUSH_ATTEMPTS, DEFAULT_MAINTAIN_PAGES).
    sink = load_config(_write(tmp_path, _wiki(_FORGE))).sinks["wiki"]
    assert (sink.branch, sink.push_attempts, sink.mode, sink.maintain_pages) == (
        "main", 3, "direct_write", True)
    # Without a forge: None, but a wiki's maintain_pages is its default.
    sink = load_config(_write(tmp_path, _wiki(""))).sinks["wiki"]
    assert {key: getattr(sink, key) for key in _FORGE_KEYS} == {
        **dict.fromkeys(_FORGE_KEYS), "maintain_pages": True}
    sink = load_config(_write(tmp_path, _HINDSIGHT)).sinks["main"]
    assert [getattr(sink, key) for key in _FORGE_KEYS] == [None] * len(_FORGE_KEYS)
    # Names a branch allows; a forge without a token is legal (a public repo, direct_write).
    for name in ("team.wiki", "a_b-c", "W1"):
        assert load_config(_write(tmp_path, _wiki(_FORGE, name))).sinks[name].forge == "forgejo"


def test_config_web_url_without_forge(tmp_path):
    """Without a forge no forge class checks web_url: even one no forge would take (a sub-path)
    is the missing forge's error."""
    assert _config_error(tmp_path, _wiki('web_url = "https://g.example/g/s/p"\n')) == (
        "[[sink]] 'wiki': forge and web_url go together")


def test_config_gitlab_web_url(tmp_path):
    """forge = "gitlab" takes a project in subgroups; each forge's web_url error names its own
    address form and never repeats the URL (it might hold credentials)."""
    sink = load_config(_write(tmp_path, _wiki(
        'forge = "gitlab"\nweb_url = "https://gitlab.com/g/s/p"\n'))).sinks["wiki"]
    assert (sink.forge, sink.web_url) == ("gitlab", "https://gitlab.com/g/s/p")
    gitlab = ("[[sink]] 'wiki': web_url must be the project's address "
              "http(s)://host/group[/subgroup…]/project "
              "(no credentials, no '.git', no '/' at the end)")
    forgejo = ("[[sink]] 'wiki': web_url must be the repository's address "
               "http(s)://host/owner/repo (no credentials, no '.git', no '/' at the end)")
    for keys, message in (
            ('forge = "gitlab"\nweb_url = "https://gitlab.com/p"\n', gitlab),
            ('forge = "gitlab"\nweb_url = "https://u:pw@gitlab.com/g/p"\n', gitlab),
            ('forge = "gitlab"\nweb_url = "https://gitlab.com/g/-/p"\n', gitlab),
            ('forge = "gitlab"\nweb_url = 3\n', gitlab),
            ('forge = "forgejo"\nweb_url = "https://h/g/s/p"\n', forgejo),
            ('forge = "github"\nweb_url = "https://h/g/p"\n',
             "[[sink]] 'wiki': unknown forge 'github'; valid: forgejo, gitlab")):
        error = _config_error(tmp_path, _wiki(keys))
        assert error == message, keys
        assert "gitlab.com" not in error and "/g/" not in error and "pw" not in error, keys


def test_wiki_forge_key_errors(tmp_path):
    def error(keys: str, name: str = "wiki") -> str:
        return _config_error(tmp_path, _wiki(keys, name))

    web = ("web_url must be the repository's address http(s)://host/owner/repo "
           "(no credentials, no '.git', no '/' at the end)")
    pr_only = 'mode = "pr_only" needs forge, web_url and a token (token_env or token_file)'
    for keys, message in [
            ('forge = "github"\nweb_url = "https://g.example/o/r"\n',
             "unknown forge 'github'; valid: forgejo, gitlab"),
            ('forge = 3\nweb_url = "https://g.example/o/r"\n',
             "unknown forge 3; valid: forgejo, gitlab"),
            ('forge = "forgejo"\n', "forge and web_url go together"),
            ('web_url = "https://g.example/o/r"\n', "forge and web_url go together"),
            ('forge = "forgejo"\nweb_url = "https://g.example/o/r/"\n', web),
            ('forge = "forgejo"\nweb_url = "https://g.example/o/r.git"\n', web),
            ('forge = "forgejo"\nweb_url = "https://g.example/o"\n', web),
            ('forge = "forgejo"\nweb_url = "ssh://g.example/o/r"\n', web),
            ('forge = "forgejo"\nweb_url = 3\n', web),
            (_FORGE + 'mode = "push"\n', 'mode must be "direct_write" or "pr_only"'),
            (_FORGE + 'mode = true\n', 'mode must be "direct_write" or "pr_only"'),
            (_FORGE + 'mode = "pr_only"\n', pr_only),
            ('mode = "pr_only"\ntoken_env = "T"\n', pr_only),
            (_FORGE + 'token_env = "T"\ntoken_file = "t"\n', "token_env or token_file, not both"),
            (_FORGE + 'token_env = ""\n', "token_env must be a non-empty string"),
            (_FORGE + 'token_file = 3\n', "token_file must be a non-empty string"),
            (_FORGE + 'branch = "a b"\n', "branch 'a b' is not a branch name"),
            (_FORGE + 'branch = 3\n', "branch 3 is not a branch name"),
            (_FORGE + 'maintain_pages = "no"\n', "maintain_pages must be a boolean"),
            # A key that only a forge uses is an error without one (it would be ignored).
            ('branch = "main"\ntoken_env = "T"\n',
             "branch, token_env not used without forge and web_url"),
            ('token_file = "t"\n', "token_file not used without forge and web_url"),
            ('mode = "direct_write"\n', "mode not used without forge and web_url"),
            ('branch = "main"\nmode = "direct_write"\n',
             "branch, mode not used without forge and web_url")]:
        assert error(keys) == f"[[sink]] 'wiki': {message}", keys
    # What git refuses as a branch name (git check-ref-format --branch).
    for bad in ("", "-x", "a..b", "a/", "/a", "a//b", ".a", "a/.b", "a.lock", "a/b.lock", "a.",
                "a~b", "a^b", "a:b", "a?b", "a*b", "a[b", "a\\b", "a@{b", "@", "HEAD", "a\tb",
                "a\x7fb"):
        literal = json.dumps(bad).replace("\x7f", "\\u007f")     # a TOML basic string
        assert error(_FORGE + f"branch = {literal}\n") == (
            f"[[sink]] 'wiki': branch {bad!r} is not a branch name"), bad
    for good in ("main", "spine/team", "release-1.0", "feature/a_b", "Wiki"):
        assert load_config(_write(tmp_path, _wiki(_FORGE + f'branch = "{good}"\n'))).sinks[
            "wiki"].branch == good
    # The sink's name names the pull request's branch spine/<name>.
    named = ("[[sink]] {name!r}: a wiki with a forge needs a name of letters, digits, '.', '_' "
             "and '-' (it names the branch spine/<name>)")
    for name in ("my wiki", "wiki/team", "wiki:1", ".wiki", "wiki.lock", "a..b", "wiki."):
        assert error(_FORGE, name) == named.format(name=name), name
    # Without a forge the name is free, as for any sink.
    assert list(load_config(_write(tmp_path, _wiki("", "my wiki"))).sinks) == ["my wiki"]


def test_forge_keys_belong_to_a_wiki(tmp_path):
    """The forge keys are a wiki's: on another provider they are keys it does not take, named
    before their values or how they combine are checked (a bad branch, a forge without
    web_url, a sink name no branch takes)."""
    hindsight = _HINDSIGHT.replace('"main"', '"{name}"')
    for keys, name, refused in (('branch = "x"\n', "main", "branch"),
                                ('token_env = "T"\n', "main", "token_env"),
                                ('mode = "pr_only"\n', "main", "mode"),
                                ('forge = "forgejo"\n', "main", "forge"),
                                ('token_env = "T"\ntoken_file = "t"\n', "main",
                                 "token_env, token_file"),
                                (_FORGE, "my bank", "forge, web_url"),
                                ('branch = "a b"\n', "main", "branch"),
                                ('mode = "push"\n', "main", "mode")):
        assert _config_error(tmp_path, hindsight.format(name=name) + keys).startswith(
            f"[[sink]] {name!r}: not taken by provider 'hindsight': {refused}; valid: "), keys


# --- several wikis: the home wiki and any number of others ---

def _wiki_on(name: str, keys: str = "", repo: str | None = None) -> str:
    """A wiki [[sink]] named `name` on the repo `repo`, by default a folder named like it."""
    return f'[[sink]]\nname = "{name}"\nprovider = "wiki"\nrepo = "{repo or name}"\n' + keys


def test_several_wiki_sinks_with_one_home(tmp_path):
    """Any number of wikis, one of them the home wiki (home = true), wherever it is declared;
    the sinks of other providers between them do not count."""
    text = (_wiki_on("team")
            + _HINDSIGHT
            + _wiki_on("own", "home = true\n")
            + _LATER
            + _wiki_on("club", "home = false\n"))
    cfg = load_config(_write(tmp_path, text))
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
        "[[sink]] 'club': home = true on more than one wiki sink (already 'own')")


def test_the_only_wiki_sink_is_the_home(tmp_path):
    """A single wiki is the home wiki without being told; home = false contradicts that."""
    for keys, home in (("", None), ("home = true\n", True)):
        cfg = load_config(_write(tmp_path, _HINDSIGHT + _wiki_on("own", keys)))
        assert cfg.sinks["own"].home is home
        assert home_wiki(cfg) is cfg.sinks["own"]
    assert _config_error(tmp_path, _HINDSIGHT + _wiki_on("own", "home = false\n")) == (
        "[[sink]] 'own': the only wiki sink is the home wiki; drop home = false")


def test_two_wiki_sinks_on_one_repo_are_refused(tmp_path):
    """They would share the cursor and the retry list, which live in the SSOT, keyed by the
    repo's path. The paths compare resolved, like the cursor's: relative ones anchored, a symlink
    as its target. This is checked before the home wiki (neither wiki here has home = true)."""
    message = "[[sink]] 'team': same repo as 'own'; every wiki needs a repo of its own"
    (tmp_path / "repo").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "repo")
    for other in ("repo", "./repo", "sub/../repo", str(tmp_path / "repo"), "link"):
        text = _wiki_on("own", repo="repo") + _wiki_on("team", repo=other)
        assert _config_error(tmp_path, text) == message, other
    # Another provider has no repo to share.
    text = _HINDSIGHT + _LATER + _wiki_on("club", repo="repo")
    assert list(load_config(_write(tmp_path, text)).sinks) == ["main", "later", "club"]
    # A repo no path resolves (a NUL) is the CLI's to name ("does not exist"), not a traceback.
    text = _wiki_on("own", "home = true\n", repo="repo") + _wiki_on("team", repo="x\\u0000y")
    assert load_config(_write(tmp_path, text)).sinks["team"].repo == str(tmp_path / "x\x00y")


def test_two_wiki_sinks_on_one_forge_branch_are_refused(tmp_path):
    """Two clones of one branch would push competing commits and copy between themselves: the
    same web_url with the same branch ("main" when absent) is an error, checked after the repos
    and before the home wiki. The same forge repo on another branch is fine (a local home wiki and
    a branch `team`), and so is another web_url, a wiki without forge, or another provider beside
    them."""
    web = _FORGE.replace("Karl/wiki", "team/wiki")
    message = ("[[sink]] 'team': same forge branch as 'own' (https://git.example/team/wiki {}); "
               "every wiki needs a branch of its own")
    for own, team, branch in ((web, web, "main"), (web + 'branch = "main"\n', web, "main"),
                              (web, web + 'branch = "main"\n', "main"),
                              (web + 'branch = "team"\n', web + 'branch = "team"\n', "team")):
        text = _wiki_on("own", "home = true\n" + own) + _wiki_on("team", team)
        assert _config_error(tmp_path, text) == message.format(branch), (own, team)
    # Named at the first wiki that repeats one, whatever stands between them; before the home
    # wiki (no home = true here), after the repos.
    text = _wiki_on("own", web) + _wiki_on("club") + _wiki_on("team", web)
    assert _config_error(tmp_path, text) == message.format("main")
    text = _wiki_on("own", web) + _wiki_on("team", web, repo="own")
    assert _config_error(tmp_path, text) == (
        "[[sink]] 'team': same repo as 'own'; every wiki needs a repo of its own")
    for own, team in ((web, web + 'branch = "team"\n'), (web + 'branch = "team"\n', web),
                      (web, web.replace("team/wiki", "team/other")), ("", web)):
        text = _wiki_on("own", "home = true\n" + own) + _wiki_on("team", team) + _HINDSIGHT
        assert list(load_config(_write(tmp_path, text)).sinks) == ["own", "team", "main"]


def test_chat_template_only_on_the_home_wiki(tmp_path):
    """Another wiki copies the home wiki's chat files: a template of its own would go unused."""
    for text in (_wiki_on("own", 'chat_template = "chat.md"\n'),
                 _wiki_on("team") + _wiki_on("own", 'home = true\nchat_template = "chat.md"\n')):
        assert load_config(_write(tmp_path, text)).sinks["own"].chat_template == str(
            tmp_path / "chat.md")
    text = _wiki_on("own", "home = true\n") + _wiki_on("team", 'chat_template = "chat.md"\n')
    assert _config_error(tmp_path, text) == (
        "[[sink]] 'team': chat_template belongs to the home wiki 'own': this wiki copies its chat "
        "files")


_AI_GARDEN = 'tags = ["ai", "garden"]\n'


@pytest.mark.parametrize("home, team, ok", [
    # Without a filter the home wiki takes every area: every other wiki lies within it.
    ("", "", True),
    ("", 'tags = ["baking"]\ninclude_untagged = true\n', True),
    (_AI_GARDEN, 'tags = ["garden"]\n', True),
    (_AI_GARDEN, 'tags = ["garden", "ai"]\n', True),
    (_AI_GARDEN + "include_untagged = true\n", 'tags = ["ai"]\ninclude_untagged = true\n', True),
    (_AI_GARDEN + "include_untagged = true\n", 'tags = ["ai"]\n', True),
    (_AI_GARDEN, "",
     "the home wiki 'own' takes only the areas ai, garden; give this wiki a tags filter within "
     "them"),
    (_AI_GARDEN, "tags = []\n",
     "the home wiki 'own' takes only the areas ai, garden; give this wiki a tags filter within "
     "them"),
    (_AI_GARDEN, 'tags = ["ai", "baking"]\n',
     "areas baking not in the home wiki 'own' (tags ai, garden)"),
    (_AI_GARDEN, 'tags = ["cooking", "ai", "baking"]\n',
     "areas cooking, baking not in the home wiki 'own' (tags ai, garden)"),
    (_AI_GARDEN, 'tags = ["ai"]\ninclude_untagged = true\n',
     "include_untagged needs include_untagged on the home wiki 'own' too"),
])
def test_another_wikis_areas_lie_within_the_home(tmp_path, home, team, ok):
    """What the home wiki lacks, no other wiki can copy: with a filter on the home wiki, every
    other wiki needs one within its areas, and include_untagged only if the home wiki has it.
    Each other wiki is checked ('club' always lies within), whatever the order."""
    text = (_wiki_on("club", 'tags = ["ai"]\n') + _wiki_on("own", "home = true\n" + home)
            + _wiki_on("team", team))
    if ok is True:
        assert home_wiki(load_config(_write(tmp_path, text))).name == "own"
    else:
        assert _config_error(tmp_path, text) == f"[[sink]] 'team': {ok}"


def test_home_and_push_attempts_are_checked(tmp_path):
    """home is a boolean; push_attempts (how often in all a wiki pushes while the forge's branch
    moves on) an integer of at least 1 that only a forge uses. Both are a wiki's keys
    (test_a_key_the_provider_does_not_take_is_an_error)."""
    sink = load_config(_write(tmp_path, _wiki(_FORGE + "home = true\npush_attempts = 5\n"))).sinks[
        "wiki"]
    assert (sink.home, sink.push_attempts) == (True, 5)
    positive = "push_attempts must be a positive integer"
    for keys, message in [
            ('home = "yes"\n', "home must be a boolean"),
            ("home = 1\n", "home must be a boolean"),
            *[(_FORGE + f"push_attempts = {bad}\n", positive)
              for bad in ("0", "-1", "true", '"3"', "1.5")],
            ("push_attempts = 3\n", "push_attempts not used without forge and web_url"),
            ('branch = "main"\npush_attempts = 3\n',
             "branch, push_attempts not used without forge and web_url")]:
        assert _config_error(tmp_path, _wiki(keys)) == f"[[sink]] 'wiki': {message}", keys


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
    cfg = load_config(_write(tmp_path, WIKI_SINK + _TEAM + 'content = "summary"\n'))
    assert cfg.sinks["team"].content == "summary"
    assert load_config(_write(tmp_path, HINDSIGHT_SINK)).sinks["main"].content is None
    cfg = load_config(_write(tmp_path, HINDSIGHT_SINK + 'content = "chat"\n'))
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
    with pytest.raises(ConfigError, match=r"""^\[\[sink\]\] 'main': content must be "chat" or "summary"$"""):
        load_config(_write(tmp_path, HINDSIGHT_SINK + f"content = {value}\n"))


def test_content_is_no_key_of_a_wiki(tmp_path):
    with pytest.raises(ConfigError, match="not taken by provider 'wiki': content"):
        load_config(_write(tmp_path, WIKI_SINK + 'content = "summary"\n'))


def test_summary_needs_a_wiki_sink(tmp_path):
    with pytest.raises(ConfigError, match=r"""^\[\[sink\]\] 'team': content = "summary" needs a wiki sink """
                                          r"""\(its summaries are the chat files of the home wiki\)$"""):
        load_config(_write(tmp_path, _TEAM + 'content = "summary"\n'))
    # A chat sink needs none.
    assert list(load_config(_write(tmp_path, _TEAM + 'content = "chat"\n')).sinks) == [
        "team"]


def test_summary_sink_lies_within_the_home_wikis_areas(tmp_path):
    # home wiki tags ["ai", "homelab"]; summary sink tags ["garden"]
    text = _wiki(_AI_HOMELAB) + _TEAM + _SUMMARY + 'tags = ["garden"]\n'
    with pytest.raises(ConfigError, match=r"^\[\[sink\]\] 'team': areas garden not in the home wiki 'wiki' \(tags ai, homelab\)$"):
        load_config(_write(tmp_path, text))
    # Among several wikis it is the one with home = true, wherever the summary sink stands.
    team = _TEAM + _SUMMARY + 'tags = ["ai", "garden"]\n'
    wikis = _wiki_on("club", 'tags = ["ai"]\n') + _wiki_on("own", "home = true\n" + _AI_HOMELAB)
    for text in (team + wikis, wikis + team):
        assert _config_error(tmp_path, text) == (
            "[[sink]] 'team': areas garden not in the home wiki 'own' (tags ai, homelab)")
    # The other wikis and the summary sinks are checked in declaration order.
    late = _wiki_on("late", 'tags = ["garden"]\n')
    assert _config_error(tmp_path, wikis + late + team) == (
        "[[sink]] 'late': areas garden not in the home wiki 'own' (tags ai, homelab)")
    assert _config_error(tmp_path, wikis + team + late).startswith("[[sink]] 'team': ")
    # Within the home wiki's areas, or a home wiki without a filter (it takes every area).
    for home, tags in ((_AI_HOMELAB, 'tags = ["homelab"]\n'), (_AI_HOMELAB, _AI_HOMELAB),
                       ("", 'tags = ["garden"]\n'), ("", ""),
                       ("", 'tags = ["garden"]\ninclude_untagged = true\n')):
        cfg = load_config(_write(tmp_path, _wiki(home) + _TEAM + _SUMMARY + tags))
        assert cfg.sinks["team"].content == "summary", (home, tags)


def test_summary_sink_needs_a_filter_when_the_home_wiki_has_one(tmp_path):
    for tags in ("", "tags = []\n"):
        text = _wiki(_AI_HOMELAB) + _TEAM + _SUMMARY + tags
        with pytest.raises(ConfigError, match=r"^\[\[sink\]\] 'team': the home wiki 'wiki' takes only the areas ai, homelab; give this sink a tags filter within them$"):
            load_config(_write(tmp_path, text))


def test_summary_sink_include_untagged_needs_it_at_home(tmp_path):
    team = _TEAM + _SUMMARY + 'tags = ["ai"]\ninclude_untagged = true\n'
    assert _config_error(tmp_path, _wiki(_AI_HOMELAB) + team) == (
        "[[sink]] 'team': include_untagged needs include_untagged on the home wiki 'wiki' too")
    cfg = load_config(_write(tmp_path, _wiki(_AI_HOMELAB + "include_untagged = true\n") + team))
    assert cfg.sinks["team"].include_untagged is True


def test_chat_sink_is_free_of_the_home_wikis_areas(tmp_path):
    # content absent or "chat": a filter outside the home wiki's areas loads fine
    for content in ("", 'content = "chat"\n'):
        for tags in ('tags = ["garden"]\n', "", 'tags = ["garden"]\ninclude_untagged = true\n'):
            text = _wiki(_AI_HOMELAB) + _TEAM + content + tags
            sinks = load_config(_write(tmp_path, text)).sinks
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
        with pytest.raises(ConfigError, match=r"""^\[\[sink\]\] 'team': same provider and bank as 'main'; a sink with content = "summary" needs a bank of its own$"""):
            load_config(_write(tmp_path, text))
    # Its own bank, or another provider on the same bank, loads.
    radar = '[[sink]]\nname = "radar"\nprovider = "radar"\nbase_url = "http://x"\nbank = "team"\n'
    text = WIKI_SINK + HINDSIGHT_SINK + _TEAM + _SUMMARY + radar
    assert list(load_config(_write(tmp_path, text)).sinks) == ["wiki", "main", "team", "radar"]


def test_summary_sink_takes_no_async_sources(tmp_path):
    # The key counts, not its value: an empty list would be ignored as well.
    for sources in ('["claude-code"]', "[]"):
        text = WIKI_SINK + _TEAM + _SUMMARY + f"async_sources = {sources}\n"
        with pytest.raises(ConfigError, match=r"""^\[\[sink\]\] 'team': async_sources is not used with content = "summary" \(a summary is sent synchronously\)$"""):
            load_config(_write(tmp_path, text))
    text = WIKI_SINK + _TEAM + 'content = "chat"\nasync_sources = ["claude-code"]\n'
    assert load_config(_write(tmp_path, text)).sinks["team"].async_sources == ("claude-code",)


# --- [enrich]: the LLM enrichment block ---

def _enrich_block(**over):
    """An [enrich] table with the three required keys; `key=None` drops a key, any other value
    (a TOML literal) replaces or adds it."""
    keys = {"base_url": '"http://llm/v1"', "model": '"m"', "areas": '"areas.txt"'}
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
    ("[[sink]] 'wiki':", ENRICH + WIKI + 'language = "English"\n')])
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
        load(tmp_path, WIKI)
    assert str(exc.value) == ("[[sink]] 'wiki': language pack 'de' cannot be used: "
                              "year.md is missing")


def test_chosen_languages_names_each_pack_once_where_it_is_first_chosen(tmp_path):
    cfg = config_from_text(_wiki_on("a", 'home = true\n') + _wiki_on("b", 'language = "fr"\n')
                           + _wiki_on("c"), tmp_path / "spine.toml")
    assert chosen_languages(cfg) == {"de": "[[sink]] 'a':", "fr": "[[sink]] 'b':"}
    cfg = config_from_text(_wiki('language = "de"\n') + ENRICH + 'language = "en"\n',
                           tmp_path / "spine.toml")
    assert list(chosen_languages(cfg).items()) == [("en", "[enrich]:"), ("de", "[[sink]] 'wiki':")]
    assert chosen_languages(config_from_text(ENRICH, tmp_path / "spine.toml")) == {
        "de": "[enrich]:"}
    assert chosen_languages(config_from_text("", tmp_path / "spine.toml")) == {}


def test_config_from_text_reads_no_pack(tmp_path):
    cfg = config_from_text(ENRICH + 'language = "zz"\n', tmp_path / "spine.toml")
    assert cfg.enrich.language == "zz" and cfg.languages == str(tmp_path / "languages")
    assert Config().languages is None                 # without a file: the shipped packs only


def test_wiki_takes_recent_limit(tmp_path):
    assert load(tmp_path, ENRICH + WIKI + "recent_limit = 3\n").sinks["wiki"].wiki_rules == {
        "recent_limit": 3}


def test_the_config_imports_the_language_module_without_a_cycle():
    # spine.config imports spine.wiki.language, which imports the chat and page modules (and,
    # through them, spine.config) only when it reads a pack: each imports first in a fresh
    # interpreter.
    for first in ("spine.config", "spine.wiki.language", "spine.wiki.chatfile"):
        probe = (f"import sys, {first}, spine.config\n"
                 "assert 'spine.wiki.language' in sys.modules")
        out = subprocess.run([sys.executable, "-c", probe], cwd=Path(__file__).parent.parent,
                             capture_output=True, text=True)
        assert out.returncode == 0, (first, out.stderr)


def test_enrich_block_parses_with_defaults(tmp_path):
    p = tmp_path / "spine.toml"
    p.write_text('[enrich]\nbase_url = "http://llm/v1"\nmodel = "m"\nareas = "areas.txt"\n',
                 encoding="utf-8")
    e = load_config(p).enrich
    assert (e.provider, e.language, e.max_input_tokens, e.max_output_tokens, e.timeout,
            e.extra_body) == ("openai", "de", 100_000, 8192, 900.0, {})
    assert e.areas == str(tmp_path / "areas.txt")
    assert (e.base_url, e.model, e.api_key_env, e.api_key_file, e.api_key) == (
        "http://llm/v1", "m", None, None, None)
    assert (e.prompt, e.merge_prompt, e.chars_per_token, e.thinking_off) == (None, None, 3.0, None)


def test_enrich_prompt_paths_expand_the_home_directory(tmp_path):
    e = load_config(_write(tmp_path, _enrich_block(prompt='"~/p.md"',
                                                   merge_prompt='"~/m.md"'))).enrich
    assert (e.prompt, e.merge_prompt) == (str(Path.home() / "p.md"), str(Path.home() / "m.md"))


def test_enrich_block_reads_every_key(tmp_path):
    p = _write(tmp_path, _enrich_block(
        areas='"/abs/areas.txt"', provider='"other"', api_key_file='"secrets/llm.key"',
        language='"en"',
        max_input_tokens="241_664", max_output_tokens="4096", timeout="60",
        extra_body="{ temperature = 0.2 }", prompt='"prompts/enrich.md"',
        merge_prompt='"/abs/merge.md"', chars_per_token="4", thinking_off='"ways.json"'))
    assert load_config(p).enrich == EnrichConfig(
        base_url="http://llm/v1", model="m", areas="/abs/areas.txt",   # absolute: kept
        provider="other", api_key_file=str(tmp_path / "secrets" / "llm.key"),
        language="en", max_input_tokens=241_664,
        max_output_tokens=4096, timeout=60.0, extra_body={"temperature": 0.2},
        prompt=str(tmp_path / "prompts" / "enrich.md"),   # relative: next to the config
        merge_prompt="/abs/merge.md", chars_per_token=4.0,
        thinking_off=str(tmp_path / "ways.json"))
    assert type(load_config(p).enrich.timeout) is float           # TOML int 60 -> 60.0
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
    for key in ("base_url", "areas"):                      # the other two required keys
        assert (_config_error(tmp_path, _enrich_block(**{key: None}))
                == f"[enrich] {key} must be a non-empty string")
    for key in ("base_url", "model", "areas", "provider", "language", "prompt", "merge_prompt",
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


_ENRICH_VALID = ("api_key_env, api_key_file, areas, base_url, chars_per_token, extra_body, "
                 "language, max_input_tokens, max_output_tokens, merge_prompt, model, prompt, "
                 "provider, thinking_off, timeout")


def test_enrich_unknown_key_is_an_error(tmp_path):
    # A character budget is no key: [enrich] sizes its input in tokens.
    assert (_config_error(tmp_path, _enrich_block(max_chars="4000"))
            == f"[enrich]: unknown key(s): max_chars; valid: {_ENRICH_VALID}")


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


def test_app_must_be_a_table(tmp_path):
    with pytest.raises(ConfigError, match=r"^\[app\] must be a table$"):
        load_config(_write(tmp_path, "app = 3\n"))


def test_archive_absent_is_none(tmp_path):
    assert load_config(_write(tmp_path, 'db = "x.db"\n')).archive is None


def test_archive_path_is_anchored_and_level_defaults_to_6(tmp_path):
    cfg = load_config(_write(tmp_path, '[archive]\npath = "knowledge/archive"\n'))
    assert cfg.archive == ArchiveConfig(path=str(tmp_path / "knowledge/archive"), level=6)


def test_archive_level_is_read(tmp_path):
    cfg = load_config(_write(tmp_path, '[archive]\npath = "/a"\nlevel = 9\n'))
    assert cfg.archive.level == 9 and cfg.archive.path == "/a"


@pytest.mark.parametrize("body, message", [
    ('archive = "x"\n', "[archive] must be a table"),
    ('[archive]\nlevel = 6\n', "[archive] path must be a non-empty string"),
    ('[archive]\npath = " "\n', "[archive] path must be a non-empty string"),
    ('[archive]\npath = "a"\nlevel = 10\n', "[archive] level must be an integer from 0 to 9"),
    ('[archive]\npath = "a"\nlevel = true\n', "[archive] level must be an integer from 0 to 9"),
    ('[archive]\npath = "a"\nlevle = 6\n', "[archive]: unknown key(s)"),
])
def test_archive_errors(tmp_path, body, message):
    with pytest.raises(ConfigError, match=re.escape(message)):
        load_config(_write(tmp_path, body))
