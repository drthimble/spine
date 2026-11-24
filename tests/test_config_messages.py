# tests/test_config_messages.py
"""The errors of spine.toml as coded messages (spine.config.ConfigError, codes `config.*`): each
one printed by the CLI as before (`config error: <the text>`, compared with literal copies of the
texts as the core printed them before they had codes), and with SPINE_MESSAGES=json after the
JSON line of its code (one end-to-end test per code)."""
from __future__ import annotations

import os
import sys
import tomllib

import pytest

from spine import config, messages
from spine.cli import main
from spine.config import ConfigError
from spine.messages import MESSAGES_ENV, Message
from spine.normalizer import NORMALIZERS
from tests.cli_helpers import assert_said

# A sink name with a quote and a backslash: the old texts showed it as its repr.
ODD = "o'n\\x"
ODD_TOML = "o'n\\\\x"                      # the same, as a TOML basic string holds it
SINK_KEYS = ", ".join(sorted(config._SINK_KEYS))
ENRICH_KEYS = ", ".join(sorted(config._ENRICH_KEYS))
SOURCES = ", ".join(sorted({n.source for n in NORMALIZERS.values()}))
FORMATS = ", ".join(sorted(NORMALIZERS))
RADAR_KEYS = ", ".join(sorted(config.COMMON_SINK_KEYS | config.SINK_PROVIDER_KEYS["radar"]))
HS = 'provider = "hindsight"\nbase_url = "http://x"\nbank = "k"\n'
FORGE = 'forge = "forgejo"\nweb_url = "https://git.example/o/r"\n'
ENRICH = '[enrich]\nbase_url = "http://x"\nmodel = "m"\nareas = "a.txt"\n'


def _sink(name: str, body: str) -> str:
    return f'[[sink]]\nname = "{name}"\n{body}'


def _wiki(name: str, repo: str, more: str = "") -> str:
    return _sink(name, f'provider = "wiki"\nrepo = "{repo}"\n{more}')


# id -> (spine.toml, the code, the line after `config error: ` as the core printed it before).
CASES = {
    "unknown_top_keys": ("bogus = 1\n", "config.unknown_top_keys",
                         "unknown top-level key(s): bogus; valid: app, archive, author, "
                         "author_email, db, enrich, knowledge, sink"),
    "unknown_keys sink": (_sink(ODD_TOML, HS + "aproval = 1\n"), "config.unknown_keys",
                          f"[[sink]] \"o'n\\\\x\": unknown key(s): aproval; valid: {SINK_KEYS}"),
    "unknown_keys enrich": (ENRICH + "modell = 1\n", "config.unknown_keys",
                            f"[enrich]: unknown key(s): modell; valid: {ENRICH_KEYS}"),
    "unknown_keys archive": ('[archive]\npath = "a"\nlevle = 1\n', "config.unknown_keys",
                             "[archive]: unknown key(s): levle; valid: level, path"),
    "unknown_keys knowledge": ('[[knowledge]]\npath = "x"\nformat = "hermes-legacy"\nbogus = 1\n',
                               "config.unknown_keys",
                               "[[knowledge]] #1: unknown key(s): bogus; valid: format, path"),
    "keys_not_taken": (_sink("news", 'provider = "radar"\nbase_url = "http://x"\nbank = "r"\n'
                                     'with_author = true\n'), "config.keys_not_taken",
                       f"[[sink]] 'news': not taken by provider 'radar': with_author; valid: "
                       f"{RADAR_KEYS}"),
    "no_home": ('[[knowledge]]\npath = "~nosuchuser-spine-test/x"\nformat = "hermes-legacy"\n',
                "config.no_home", "path '~nosuchuser-spine-test/x': the ~ cannot be expanded "
                                  "(no such user or no home folder)"),
    "base_url": (_sink("h", 'provider = "hindsight"\nbase_url = "ftp://x"\nbank = "k"\n'),
                 "config.base_url", "[[sink]] 'h': base_url needs http:// or https:// (an "
                                    "address http(s)://host[:port][/path])"),
    "base_url enrich": ('[enrich]\nbase_url = "x"\nmodel = "m"\nareas = "a.txt"\n',
                        "config.base_url", "[enrich] base_url needs http:// or https:// (an "
                                           "address http(s)://host[:port][/path])"),
    "not_a_string": (_sink("h", 'provider = "hindsight"\nbank = ""\n'), "config.not_a_string",
                     "[[sink]] 'h': bank must be a non-empty string"),
    "not_a_string enrich": ('[enrich]\nbase_url = "http://x"\nmodel = "m"\n',
                            "config.not_a_string", "[enrich] areas must be a non-empty string"),
    "not_positive_integer": (_wiki("w", "w", "promote_chats = 0\n"),
                             "config.not_positive_integer",
                             "[[sink]] 'w': promote_chats must be a positive integer"),
    "not_non_negative_integer": (_wiki("w", "w", "promote_days = -1\n"),
                                 "config.not_non_negative_integer",
                                 "[[sink]] 'w': promote_days must be a non-negative integer"),
    "not_positive_number": (ENRICH + "chars_per_token = 0\n", "config.not_positive_number",
                            "[enrich] chars_per_token must be a positive number"),
    "not_positive_seconds": (_sink("h", HS + "timeout = 0\n"), "config.not_positive_seconds",
                             "[[sink]] 'h': timeout must be a positive number (seconds)"),
    "not_a_boolean": (_sink("h", HS + 'with_author = "yes"\n'), "config.not_a_boolean",
                      "[[sink]] 'h': with_author must be a boolean"),
    "not_a_choice": (_sink("h", HS + 'approval = "later"\n'), "config.not_a_choice",
                     "[[sink]] 'h': approval must be \"auto\" or \"manual\""),
    "not_a_choice mode": (_wiki("w", "w", FORGE + 'mode = "push"\n'), "config.not_a_choice",
                          "[[sink]] 'w': mode must be \"direct_write\" or \"pr_only\""),
    "not_source_names": (_sink("h", HS + 'async_sources = "x"\n'), "config.not_source_names",
                         "[[sink]] 'h': async_sources must be a list of source names"),
    "not_tag_names": (_sink("h", HS + 'tags = "ai"\n'), "config.not_tag_names",
                      "[[sink]] 'h': tags must be a list of tag names"),
    "two_secret_sources": (_sink("h", HS + 'api_key_env = "K"\napi_key_file = "k"\n'),
                           "config.two_secret_sources",
                           "[[sink]] 'h': api_key_env or api_key_file, not both"),
    "merge_overlap": (_wiki("w", "w", "merge_overlap = 2\n"), "config.merge_overlap",
                      "[[sink]] 'w': merge_overlap must be a number above 0 and at most 1"),
    "unknown_forge": (_wiki("w", "w", 'forge = 5\nweb_url = "https://g/o/r"\n'),
                      "config.unknown_forge", "[[sink]] 'w': unknown forge 5; valid: forgejo, "
                                              "gitlab"),
    "unknown_forge str": (_wiki("w", "w", 'forge = "it\'s"\nweb_url = "https://g/o/r"\n'),
                          "config.unknown_forge", "[[sink]] 'w': unknown forge \"it's\"; valid: "
                                                  "forgejo, gitlab"),
    "web_url": (_wiki("w", "w", 'forge = "forgejo"\nweb_url = "x"\n'), "config.web_url",
                "[[sink]] 'w': web_url must be the repository's address "
                "http(s)://host/owner/repo (no credentials, no '.git', no '/' at the end)"),
    "not_a_branch": (_wiki("w", "w", FORGE + 'branch = "a b"\n'), "config.not_a_branch",
                     "[[sink]] 'w': branch 'a b' is not a branch name"),
    "not_a_branch number": (_wiki("w", "w", FORGE + "branch = 7\n"), "config.not_a_branch",
                            "[[sink]] 'w': branch 7 is not a branch name"),
    "forge_without_web_url": (_wiki("w", "w", 'forge = "forgejo"\n'),
                              "config.forge_without_web_url",
                              "[[sink]] 'w': forge and web_url go together"),
    "pr_only": (_wiki("w", "w", FORGE + 'mode = "pr_only"\n'), "config.pr_only",
                "[[sink]] 'w': mode = \"pr_only\" needs forge, web_url and a token (token_env "
                "or token_file)"),
    "forge_keys_unused": (_wiki("w", "w", 'branch = "main"\npush_attempts = 2\n'),
                          "config.forge_keys_unused",
                          "[[sink]] 'w': branch, push_attempts not used without forge and "
                          "web_url"),
    "forge_name": (_wiki("w x", "w", FORGE), "config.forge_name",
                   "[[sink]] 'w x': a wiki with a forge needs a name of letters, digits, '.', "
                   "'_' and '-' (it names the branch spine/<name>)"),
    "sink_without_name": ('[[sink]]\nprovider = "wiki"\n', "config.sink_without_name",
                          "[[sink]] #1 needs a non-empty string `name`"),
    "sink_without_provider": (_sink(ODD_TOML, 'bank = "k"\n'), "config.sink_without_provider",
                              "[[sink]] \"o'n\\\\x\" needs a provider; valid: hindsight, radar, "
                              "wiki"),
    "unknown_provider": (_sink("h", 'provider = "hind\'sight"\n'), "config.unknown_provider",
                         "[[sink]] 'h': unknown provider \"hind'sight\"; valid: hindsight, radar, "
                         "wiki"),
    "unknown_provider number": (_sink("h", "provider = 1\n"), "config.unknown_provider",
                                "[[sink]] 'h': unknown provider 1; valid: hindsight, radar, wiki"),
    "wiki_without_repo": (_sink("w", 'provider = "wiki"\n'), "config.wiki_without_repo",
                          "[[sink]] 'w': provider 'wiki' needs repo"),
    "sink_without_keys": (_sink("k", 'provider = "hindsight"\nbase_url = "http://x"\n'),
                          "config.sink_without_keys",
                          "[[sink]] 'k': provider 'hindsight' needs bank"),
    "sink_without_keys both": (_sink("r", 'provider = "radar"\n'), "config.sink_without_keys",
                               "[[sink]] 'r': provider 'radar' needs base_url, bank"),
    "unknown_source": (_sink("h", HS + 'async_sources = ["it\'s"]\n'), "config.unknown_source",
                       f"[[sink]] 'h': async_sources unknown source \"it's\"; valid: {SOURCES}"),
    "format_not_source": (_sink("h", HS + 'async_sources = ["claude-chat-export"]\n'),
                          "config.format_not_source",
                          "[[sink]] 'h': async_sources unknown source 'claude-chat-export' (a "
                          f"format; its chats have the source 'claude-chat'); valid: {SOURCES}"),
    "untagged_without_tags": (_sink("h", HS + "include_untagged = true\n"),
                              "config.untagged_without_tags",
                              "[[sink]] 'h': include_untagged needs a tags filter (tags in "
                              "[[sink]])"),
    "summary_async": (_wiki("w", "w") + _sink("s", HS + 'content = "summary"\n'
                                                     'async_sources = []\n'),
                      "config.summary_async", "[[sink]] 's': async_sources is not used with "
                                              "content = \"summary\" (a summary is sent "
                                              "synchronously)"),
    "enrich_not_table": ("enrich = 1\n", "config.enrich_not_table", "[enrich] must be a table"),
    "extra_body_not_table": (ENRICH + "extra_body = 1\n", "config.extra_body_not_table",
                             "[enrich] extra_body must be a table"),
    "split_budget": (ENRICH + "max_input_tokens = 1\nchars_per_token = 0.5\n",
                     "config.split_budget", "[enrich] max_input_tokens * chars_per_token must "
                                            "be at least 1 character and finite"),
    "archive_not_table": ("archive = 1\n", "config.archive_not_table",
                          "[archive] must be a table"),
    "archive_level": ('[archive]\npath = "a"\nlevel = 10\n', "config.archive_level",
                      "[archive] level must be an integer from 0 to 9"),
    "same_repo": (_wiki("a", "w", "home = true\n") + _wiki(ODD_TOML, "w"), "config.same_repo",
                  "[[sink]] \"o'n\\\\x\": same repo as 'a'; every wiki needs a repo of its own"),
    "same_branch": (_wiki("a", "w1", FORGE + "home = true\n") + _wiki("b", "w2", FORGE),
                    "config.same_branch", "[[sink]] 'b': same forge branch as 'a' "
                                          "(https://git.example/o/r main); every wiki needs a "
                                          "branch of its own"),
    "no_home_wiki": (_wiki("a", "w1") + _wiki(ODD_TOML, "w2"), "config.no_home_wiki",
                     "wiki sinks 'a', \"o'n\\\\x\": set home = true on exactly one (the home "
                     "wiki, the home of the summaries)"),
    "two_homes": (_wiki("a", "w1", "home = true\n") + _wiki("b", "w2", "home = true\n"),
                  "config.two_homes", "[[sink]] 'b': home = true on more than one wiki sink "
                                      "(already 'a')"),
    "only_wiki_not_home": (_wiki("a", "w1", "home = false\n"), "config.only_wiki_not_home",
                           "[[sink]] 'a': the only wiki sink is the home wiki; drop home = false"),
    "summary_without_wiki": (_sink("s", HS + 'content = "summary"\n'),
                             "config.summary_without_wiki",
                             "[[sink]] 's': content = \"summary\" needs a wiki sink (its "
                             "summaries are the chat files of the home wiki)"),
    "chat_template_not_home": (_wiki("a", "w1", "home = true\n")
                               + _wiki("b", "w2", 'chat_template = "t.md"\n'),
                               "config.chat_template_not_home",
                               "[[sink]] 'b': chat_template belongs to the home wiki 'a': this "
                               "wiki copies its chat files"),
    "wiki_without_tags": (_wiki("a", "w1", 'home = true\ntags = ["ai", "garden"]\n')
                          + _wiki("b", "w2"), "config.wiki_without_tags",
                          "[[sink]] 'b': the home wiki 'a' takes only the areas ai, garden; "
                          "give this wiki a tags filter within them"),
    "sink_without_tags": (_wiki("a", "w1", 'tags = ["ai"]\n')
                          + _sink("s", HS + 'content = "summary"\n'), "config.sink_without_tags",
                          "[[sink]] 's': the home wiki 'a' takes only the areas ai; give this "
                          "sink a tags filter within them"),
    "areas_not_home": (_wiki("a", "w1", 'home = true\ntags = ["ai"]\n')
                       + _wiki("b", "w2", 'tags = ["ai", "x", "y"]\n'), "config.areas_not_home",
                       "[[sink]] 'b': areas x, y not in the home wiki 'a' (tags ai)"),
    "untagged_not_home": (_wiki("a", "w1", 'home = true\ntags = ["ai"]\n')
                          + _wiki("b", "w2", 'tags = ["ai"]\ninclude_untagged = true\n'),
                          "config.untagged_not_home",
                          "[[sink]] 'b': include_untagged needs include_untagged on the home "
                          "wiki 'a' too"),
    "db_not_string": ("db = 1\n", "config.db_not_string", "`db` must be a non-empty string"),
    "author_not_string": ('author = " "\n', "config.author_not_string",
                          "`author` must be a non-empty string"),
    "author_ident": ('author = "Ann <ann@example.org>"\n', "config.author_ident",
                     "`author` must hold no control characters (line breaks) or angle "
                     "brackets: git would drop them from a commit's author; an email goes "
                     "into author_email"),
    "author_email_invalid": ('author_email = "a\\nb"\n', "config.author_email_invalid",
                             "`author_email` must be a non-empty string without control "
                             "characters (line breaks) or angle brackets"),
    "knowledge_not_array": ("knowledge = 1\n", "config.knowledge_not_array",
                            "knowledge must be an array of tables ([[knowledge]])"),
    "knowledge_incomplete": ('[[knowledge]]\npath = "x"\n', "config.knowledge_incomplete",
                             "[[knowledge]] #1 needs both `path` and `format`"),
    "knowledge_path": ('[[knowledge]]\npath = "x"\nformat = "hermes-legacy"\n'
                       '[[knowledge]]\npath = ""\nformat = "hermes-legacy"\n',
                       "config.knowledge_path",
                       "[[knowledge]] #2: `path` must be a non-empty string"),
    "knowledge_format": ('[[knowledge]]\npath = "x"\nformat = 1\n', "config.knowledge_format",
                         "[[knowledge]] #1: `format` must be a string"),
    "unknown_format": ('[[knowledge]]\npath = "x"\nformat = "it\'s"\n', "config.unknown_format",
                       f"[[knowledge]] #1 unknown format \"it's\"; valid: {FORMATS}"),
    "sink_not_table": ("sink = 1\n", "config.sink_not_table",
                       "[[sink]] must be a table (use `[[sink]]` with a `name`)"),
    "duplicate_sink": (_sink(ODD_TOML, HS) + _sink(ODD_TOML, HS.replace('"k"', '"j"')),
                       "config.duplicate_sink", "[[sink]] duplicate name \"o'n\\\\x\""),
    "summary_bank_shared": (_wiki("w", "w") + _sink("s", HS + 'content = "summary"\n')
                            + _sink("c", HS), "config.summary_bank_shared",
                            "[[sink]] 'c': same provider and bank as 's'; a sink with content = "
                            "\"summary\" needs a bank of its own"),
    "manual_bank_shared": (_sink("m", HS + 'approval = "manual"\n') + _sink("c", HS),
                           "config.manual_bank_shared",
                           "[[sink]] 'c': same provider and bank as 'm'; a sink with approval = "
                           "\"manual\" needs a bank of its own"),
    "author_needed": (_sink("h", HS + "with_author = true\n"), "config.author_needed",
                      "[[sink]] 'h': with_author = true needs a top-level author = \"...\" in "
                      "spine.toml"),
    "app_not_table": ("app = 1\n", "config.app_not_table", "[app] must be a table"),
    "unknown_language": (_wiki("w", "w", 'language = "German"\n'), "config.unknown_language",
                         "[[sink]] 'w': language 'German' is no language pack; available: de, en"),
}


def _config_line(tmp_path, monkeypatch, capsys, path) -> str:
    """The CLI's output for `spine stats --config <path>` (rc 2), with SPINE_MESSAGES=json."""
    monkeypatch.setenv(MESSAGES_ENV, "json")
    capsys.readouterr()
    assert main(["stats", "--config", str(path)]) == 2
    return capsys.readouterr().out


@pytest.mark.parametrize("toml_text, code, line", CASES.values(), ids=CASES.keys())
def test_config_messages_unchanged(tmp_path, monkeypatch, capsys, toml_text,
                                                       code, line):
    path = tmp_path / "spine.toml"
    path.write_text(toml_text, encoding="utf-8")
    out = _config_line(tmp_path, monkeypatch, capsys, path)
    assert_said(out, code, f"config error: {line}")
    # Without SPINE_MESSAGES the line alone, as before.
    monkeypatch.delenv(MESSAGES_ENV)
    assert main(["stats", "--config", str(path)]) == 2
    assert capsys.readouterr().out == f"config error: {line}\n"


def test_every_config_code_is_printed_by_a_case():
    printed = {code for _, code, _ in CASES.values()} | {
        "config.not_found", "config.not_utf8", "config.unreadable", "config.invalid_toml",
        "config.invalid_language"}
    assert printed == {code for code in messages.CODES if code.startswith("config.")}


def test_a_broken_language_pack(tmp_path, monkeypatch, capsys):
    from tests.wiki_helpers import copy_pack
    copy_pack(tmp_path / "languages" / "xx", **{"year.md": None})
    path = tmp_path / "spine.toml"
    path.write_text(ENRICH + 'language = "xx"\n', encoding="utf-8")
    assert_said(_config_line(tmp_path, monkeypatch, capsys, path), "config.invalid_language",
                "config error: [enrich]: language pack 'xx' cannot be used: year.md is missing")


def test_a_config_file_that_is_missing_or_unreadable(tmp_path, monkeypatch, capsys):
    missing = tmp_path / "none.toml"
    assert_said(_config_line(tmp_path, monkeypatch, capsys, missing), "config.not_found",
                f"config error: config file not found: {missing}")
    latin = tmp_path / "latin.toml"
    latin.write_bytes('author = "Jürgen"\n'.encode("latin-1"))
    assert_said(_config_line(tmp_path, monkeypatch, capsys, latin), "config.not_utf8",
                f"config error: {latin} is not UTF-8 text")
    broken = tmp_path / "broken.toml"
    broken.write_text("x = \n", encoding="utf-8")
    try:
        tomllib.loads("x = \n")
    except tomllib.TOMLDecodeError as exc:
        why = str(exc)
    assert_said(_config_line(tmp_path, monkeypatch, capsys, broken), "config.invalid_toml",
                f"config error: invalid TOML in {broken}: {why}")


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0,
                    reason="a file mode the owner cannot read")
def test_a_config_file_that_cannot_be_read(tmp_path, monkeypatch, capsys):
    locked = tmp_path / "locked.toml"
    locked.write_text("", encoding="utf-8")
    locked.chmod(0)
    try:
        out = _config_line(tmp_path, monkeypatch, capsys, locked)
    finally:
        locked.chmod(0o600)
    assert_said(out, "config.unreadable",
                f"config error: cannot read {locked}: Permission denied")


def test_a_config_error_is_a_coded_error():
    exc = ConfigError("config.duplicate_sink", name="x")
    assert isinstance(exc, messages.CodedError)
    assert exc.message == Message("config.duplicate_sink", {"name": "x"})
    assert str(exc) == "[[sink]] duplicate name 'x'"
