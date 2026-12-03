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

# A name with a quote and a backslash, as a TOML basic string holds it: config.bad_name shows
# the name as its repr.
ODD_TOML = "o'n\\\\x"
SINK_KEYS = ", ".join(sorted(config._SINK_KEYS))
ENRICH_KEYS = ", ".join(sorted(config._ENRICH_KEYS))
SOURCES = ", ".join(sorted({n.source for n in NORMALIZERS.values()}))
FORMATS = ", ".join(sorted(NORMALIZERS))
RADAR_KEYS = ", ".join(sorted(config.COMMON_SINK_KEYS | config.SINK_PROVIDER_KEYS["radar"]))
RADAR = 'provider = "radar"\nbase_url = "http://x"\nbank = "r"\n'
FORGE = 'web_url = "https://git.example/o/r"\nforge = "forgejo"\n'
ENRICH = '[enrich]\nbase_url = "http://x"\nmodel = "m"\ntags = "a.txt"\n'
RULE = "a lowercase letter, then up to 39 lowercase letters, digits or '_'"
# The top-level author a wiki or facts sink needs (config.author_missing).
AUTHOR = 'author = "Ada"\n'


def _sink(name: str, body: str) -> str:
    return f'[sinks.{name}]\n{body}'


def _hs(name: str, more: str = "") -> str:
    """The Hindsight sink `name` on the bank k, with a connection [hindsight.<name>] of its
    own, and `more` keys."""
    return (f'[hindsight.{name}]\nurl = "http://x"\n'
            + _sink(name, f'provider = "hindsight"\nhindsight = "{name}"\nbank = "k"\n{more}'))


def _wiki(name: str, repo: str, more: str = "", conn: str | None = None) -> str:
    """The wiki sink `name` on `repo` with `more` keys; with `conn`, on the connection
    [wikis.<name>] of those keys."""
    if conn is None:
        return _sink(name, f'provider = "wiki"\nrepo = "{repo}"\n{more}')
    return (f'[wikis.{name}]\n{conn}'
            + _sink(name, f'provider = "wiki"\nrepo = "{repo}"\nwiki = "{name}"\n{more}'))


# id -> (spine.toml, the code, the line after `config error: ` as the core prints it).
CASES = {
    "unknown_top_keys": ("bogus = 1\n", "config.unknown_top_keys",
                         "unknown top-level key(s): bogus; valid: app, archive, author, "
                         "author_email, db, enrich, hindsight, sinks, sources, wikis"),
    "unknown_keys sink": (_hs("h", "aproval = 1\n"), "config.unknown_keys",
                          f"[sinks.h]: unknown key(s): aproval; valid: {SINK_KEYS}"),
    "unknown_keys enrich": (ENRICH + "modell = 1\n", "config.unknown_keys",
                            f"[enrich]: unknown key(s): modell; valid: {ENRICH_KEYS}"),
    "unknown_keys archive": ('[archive]\npath = "a"\nlevle = 1\n', "config.unknown_keys",
                             "[archive]: unknown key(s): levle; valid: ignore, level, path"),
    "unknown_keys sources": ('[[sources]]\npath = "x"\nformat = "hermes-legacy"\nbogus = 1\n',
                             "config.unknown_keys",
                             "[[sources]] #1: unknown key(s): bogus; valid: api_key_env, "
                             "api_key_file, format, name, path, timeout, url"),
    "keys_not_taken": (_sink("news", RADAR + 'with_author = true\n'), "config.keys_not_taken",
                       f"[sinks.news]: not taken by provider 'radar': with_author; valid: "
                       f"{RADAR_KEYS}"),
    "no_home": ('[[sources]]\npath = "~nosuchuser-spine-test/x"\nformat = "hermes-legacy"\n',
                "config.no_home", "path '~nosuchuser-spine-test/x': the ~ cannot be expanded "
                                  "(no such user or no home folder)"),
    "base_url": (_sink("r", 'provider = "radar"\nbase_url = "ftp://x"\nbank = "k"\n'),
                 "config.base_url", "[sinks.r]: base_url needs http:// or https:// (an "
                                    "address http(s)://host[:port][/path])"),
    "base_url hindsight": ('[hindsight.h]\nurl = "ftp://x"\n', "config.base_url",
                           "[hindsight.h]: url needs http:// or https:// (an address "
                           "http(s)://host[:port][/path])"),
    "base_url source": ('[[sources]]\npath = "x"\nformat = "openwebui"\nurl = "ftp://x"\n'
                        'api_key_env = "K"\n', "config.base_url",
                        "[[sources]] #1: url needs http:// or https:// (an address "
                        "http(s)://host[:port][/path])"),
    "base_url enrich": ('[enrich]\nbase_url = "x"\nmodel = "m"\ntags = "a.txt"\n',
                        "config.base_url", "[enrich] base_url needs http:// or https:// (an "
                                           "address http(s)://host[:port][/path])"),
    "not_a_string": (_sink("h", 'provider = "hindsight"\nbank = ""\n'), "config.not_a_string",
                     "[sinks.h]: bank must be a non-empty string"),
    "not_a_string connection": ('[wikis.w]\nforge = "forgejo"\n', "config.not_a_string",
                                "[wikis.w]: web_url must be a non-empty string"),
    "not_a_string enrich": ('[enrich]\nbase_url = "http://x"\nmodel = "m"\n',
                            "config.not_a_string", "[enrich] tags must be a non-empty string"),
    "not_positive_integer": (_wiki("w", "w", "promote_chats = 0\n"),
                             "config.not_positive_integer",
                             "[sinks.w]: promote_chats must be a positive integer"),
    "not_non_negative_integer": (_wiki("w", "w", "promote_days = -1\n"),
                                 "config.not_non_negative_integer",
                                 "[sinks.w]: promote_days must be a non-negative integer"),
    "not_positive_number": (ENRICH + "chars_per_token = 0\n", "config.not_positive_number",
                            "[enrich] chars_per_token must be a positive number"),
    "not_positive_seconds": (_hs("h", "timeout = 0\n"), "config.not_positive_seconds",
                             "[sinks.h]: timeout must be a positive number (seconds)"),
    "not_a_boolean": (_hs("h", 'with_author = "yes"\n'), "config.not_a_boolean",
                      "[sinks.h]: with_author must be a boolean"),
    "not_a_choice": (_hs("h", 'approval = "later"\n'), "config.not_a_choice",
                     "[sinks.h]: approval must be \"auto\" or \"manual\""),
    "not_a_choice mode": (_wiki("w", "w", 'mode = "push"\n', FORGE), "config.not_a_choice",
                          "[sinks.w]: mode must be \"direct_write\" or \"pr_only\""),
    "not_event_sources": (_hs("h", 'async_sources = "x"\n'), "config.not_event_sources",
                          "[sinks.h]: async_sources must be a list of event sources (e.g. "
                          "claude-code)"),
    "not_tag_names": (_hs("h", 'tags = "ai"\n'), "config.not_tag_names",
                      "[sinks.h]: tags must be a list of tag names"),
    "two_secret_sources": (_sink("r", RADAR + 'api_key_env = "K"\napi_key_file = "k"\n'),
                           "config.two_secret_sources",
                           "[sinks.r]: api_key_env or api_key_file, not both"),
    "two_secret_sources connection": ('[hindsight.h]\nurl = "http://x"\ntoken_env = "K"\n'
                                      'token_file = "k"\n', "config.two_secret_sources",
                                      "[hindsight.h]: token_env or token_file, not both"),
    "merge_overlap": (_wiki("w", "w", "merge_overlap = 2\n"), "config.merge_overlap",
                      "[sinks.w]: merge_overlap must be a number above 0 and at most 1"),
    "unknown_forge": ('[wikis.w]\nforge = 5\nweb_url = "https://g/o/r"\n',
                      "config.unknown_forge", "[wikis.w]: unknown forge 5; valid: forgejo, "
                                              "github, gitlab"),
    "unknown_forge str": ('[wikis.w]\nforge = "it\'s"\nweb_url = "https://g/o/r"\n',
                          "config.unknown_forge", "[wikis.w]: unknown forge \"it's\"; valid: "
                                                  "forgejo, github, gitlab"),
    "forge_missing": ('[wikis.w]\nweb_url = "https://g/o/r"\n',
                      "config.forge_missing", "[wikis.w]: forge is missing; valid: forgejo, "
                                              "github, gitlab"),
    "web_url": ('[wikis.w]\nforge = "forgejo"\nweb_url = "x"\n',
                "config.web_url",
                "[wikis.w]: web_url must be the repository's address "
                "http(s)://host/owner/repo (no credentials, no '.git', no '/' at the end)"),
    "not_a_branch": ('[wikis.w]\n' + FORGE + 'branch = "a b"\n', "config.not_a_branch",
                     "[wikis.w]: branch 'a b' is not a branch name"),
    "not_a_branch number": ('[wikis.w]\n' + FORGE + "branch = 7\n", "config.not_a_branch",
                            "[wikis.w]: branch 7 is not a branch name"),
    "pr_only": (_wiki("w", "w", 'mode = "pr_only"\n', FORGE), "config.pr_only",
                "[sinks.w]: mode = \"pr_only\" needs a wiki connection with a token (token_env "
                "or token_file in its [wikis.<name>])"),
    "facts_needs_token": ('[wikis.f]\n' + FORGE + _sink("f", 'provider = "facts"\nwiki = "f"\n'
                                                            'repo = "f"\n'),
                          "config.facts_needs_token",
                          "[sinks.f]: provider 'facts' needs a wiki connection with a token "
                          "(token_env or token_file in its [wikis.<name>]): Spine pushes the "
                          "facts you confirm directly"),
    "facts_manual": ('[wikis.f]\n' + FORGE + 'token_env = "T"\n'
                     + _sink("f", 'provider = "facts"\nwiki = "f"\nrepo = "f"\n'
                                  'approval = "manual"\n'),
                     "config.facts_manual",
                     "[sinks.f]: provider 'facts' takes no approval = \"manual\" (you confirm or "
                     "reject each of its proposals)"),
    "facts_needs_enrich": (AUTHOR + '[wikis.f]\n' + FORGE + 'token_env = "T"\n'
                           + _sink("f", 'provider = "facts"\nwiki = "f"\nrepo = "f"\n'),
                           "config.facts_needs_enrich",
                           "[sinks.f]: provider 'facts' needs [enrich] (its facts come from the "
                           "chats' enrichment)"),
    "forge_keys_unused": (_wiki("w", "w", 'mode = "direct_write"\npush_attempts = 2\n'),
                          "config.forge_keys_unused",
                          "[sinks.w]: mode, push_attempts not used without a wiki connection "
                          "(wiki)"),
    "maintain_pages": (_wiki("w", "w", "maintain_pages = false\n"), "config.maintain_pages",
                       "[sinks.w]: maintain_pages is not taken any more: remove the line from "
                       "spine.toml (a `maintain_pages = false` the app wrote for the home wiki "
                       "needs nothing else); the wiki's _meta/wiki.toml says whether topic pages "
                       "are built and by whom (spine wiki settings --sink w --pages yes|no)"),
    "bad_name": (f'[sinks."{ODD_TOML}"]\nprovider = "wiki"\n', "config.bad_name",
                 f"sink name \"o'n\\\\x\": {RULE}"),
    "bad_name wiki": ('[wikis.Team]\n' + FORGE, "config.bad_name", f"wiki name 'Team': {RULE}"),
    "bad_name hindsight": ('[hindsight.mini-1]\nurl = "http://x"\n', "config.bad_name",
                           f"hindsight name 'mini-1': {RULE}"),
    "sinks_not_tables": ("sinks = 1\n", "config.sinks_not_tables",
                         "sinks must hold one table per name ([sinks.<name>])"),
    "sinks_not_tables wikis": ('[wikis]\nweb_url = "https://g/o/r"\n', "config.sinks_not_tables",
                               "wikis must hold one table per name ([wikis.<name>])"),
    "connection_keys": ('[hindsight.h]\nurl = "http://x"\nbank = "k"\n',
                        "config.connection_keys",
                        "[hindsight.h]: unknown key(s): bank; valid: token_env, token_file, url "
                        "(what a sink does with it belongs in its [sinks.<name>])"),
    "unknown_connection": (_sink("s", 'provider = "hindsight"\nhindsight = "it\'s"\nbank = "k"\n'),
                           "config.unknown_connection",
                           "[sinks.s]: hindsight \"it's\" is no connection in spine.toml"),
    "unknown_connection wiki": (_wiki("w", "w", 'wiki = "team"\n'), "config.unknown_connection",
                                "[sinks.w]: wiki 'team' is no connection in spine.toml"),
    "sink_without_provider": (_sink("s", 'bank = "k"\n'), "config.sink_without_provider",
                              "[sinks.s] needs a provider; valid: facts, hindsight, radar, "
                              "wiki"),
    "unknown_provider": (_sink("h", 'provider = "hind\'sight"\n'), "config.unknown_provider",
                         "[sinks.h]: unknown provider \"hind'sight\"; valid: facts, hindsight, "
                         "radar, wiki"),
    "unknown_provider number": (_sink("h", "provider = 1\n"), "config.unknown_provider",
                                "[sinks.h]: unknown provider 1; valid: facts, hindsight, "
                                "radar, wiki"),
    "wiki_without_repo": (_sink("w", 'provider = "wiki"\n'), "config.wiki_without_repo",
                          "[sinks.w]: provider 'wiki' needs repo"),
    "sink_without_keys": (_sink("k", 'provider = "hindsight"\nhindsight = "h"\n'),
                          "config.sink_without_keys",
                          "[sinks.k]: provider 'hindsight' needs bank"),
    "sink_without_keys both": (_sink("r", 'provider = "radar"\n'), "config.sink_without_keys",
                               "[sinks.r]: provider 'radar' needs base_url, bank"),
    "unknown_source": (_hs("h", 'async_sources = ["it\'s"]\n'), "config.unknown_source",
                       f"[sinks.h]: async_sources unknown source \"it's\"; valid: {SOURCES}"),
    "format_not_source": (_hs("h", 'async_sources = ["claude-chat-export"]\n'),
                          "config.format_not_source",
                          "[sinks.h]: async_sources unknown source 'claude-chat-export' (a "
                          f"format; its chats have the source 'claude-chat'); valid: {SOURCES}"),
    "untagged_without_tags": (_hs("h", "include_untagged = true\n"),
                              "config.untagged_without_tags",
                              "[sinks.h]: include_untagged needs a tags filter (tags)"),
    "enrich_not_table": ("enrich = 1\n", "config.enrich_not_table", "[enrich] must be a table"),
    "extra_body_not_table": (ENRICH + "extra_body = 1\n", "config.extra_body_not_table",
                             "[enrich] extra_body must be a table"),
    "enrich_strict_not_table": (ENRICH + "strict = 1\n", "config.enrich_strict_not_table",
                                "[enrich] strict must be a table"),
    "number_from_to": (ENRICH + "temperature = 3\n", "config.number_from_to",
                       "[enrich] temperature must be a number from 0 to 2"),
    "number_above_to": (ENRICH + "top_p = 0\n", "config.number_above_to",
                        "[enrich] top_p must be a number above 0 and at most 1"),
    "split_budget": (ENRICH + "max_input_tokens = 1\nchars_per_token = 0.5\n",
                     "config.split_budget", "[enrich] max_input_tokens * chars_per_token must "
                                            "be at least 1 character and finite"),
    "archive_not_table": ("archive = 1\n", "config.archive_not_table",
                          "[archive] must be a table"),
    "archive_level": ('[archive]\npath = "a"\nlevel = 10\n', "config.archive_level",
                      "[archive] level must be an integer from 0 to 9"),
    "archive_ignore": ('[archive]\npath = "a"\nignore = "x"\n', "config.archive_ignore",
                       "[archive] ignore must be a list of file or folder names (globs such "
                       "as \"*.tmp\")"),
    "archive_ignore_entry": ('[archive]\npath = "a"\nignore = ["a/b"]\n',
                             "config.archive_ignore_entry",
                             "[archive] ignore: 'a/b' is no file or folder name (empty, or "
                             "with / or \\)"),
    "same_repo": (_wiki("a", "w", "home = true\n") + _wiki("b", "w"), "config.same_repo",
                  "[sinks.b]: same repo as 'a'; every wiki needs a repo of its own"),
    "same_branch": (_wiki("a", "w1", "home = true\n", FORGE) + _wiki("b", "w2", "", FORGE),
                    "config.same_branch", "[sinks.b]: same forge branch as 'a' "
                                          "(https://git.example/o/r main); every wiki needs a "
                                          "branch of its own"),
    "no_home_wiki": (_wiki("a", "w1") + _wiki("b", "w2"), "config.no_home_wiki",
                     "wiki sinks 'a', 'b': set home = true on exactly one (the home wiki, the "
                     "home of the summaries)"),
    "two_homes": (_wiki("a", "w1", "home = true\n") + _wiki("b", "w2", "home = true\n"),
                  "config.two_homes", "[sinks.b]: home = true on more than one wiki sink "
                                      "(already 'a')"),
    "only_wiki_not_home": (_wiki("a", "w1", "home = false\n"), "config.only_wiki_not_home",
                           "[sinks.a]: the only wiki sink is the home wiki; drop home = false"),
    "summary_without_wiki": (_hs("s", 'content = "summary"\n'),
                             "config.summary_without_wiki",
                             "[sinks.s]: content = \"summary\" needs a wiki sink (its "
                             "summaries are the chat files of the home wiki)"),
    "wiki_without_tags": (_wiki("a", "w1", 'home = true\ntags = ["ai", "garden"]\n')
                          + _wiki("b", "w2"), "config.wiki_without_tags",
                          "[sinks.b]: the home wiki 'a' takes only the tags ai, garden; "
                          "give this wiki a tags filter within them"),
    "sink_without_tags": (_wiki("a", "w1", 'tags = ["ai"]\n') + _hs("s", 'content = "summary"\n'),
                          "config.sink_without_tags",
                          "[sinks.s]: the home wiki 'a' takes only the tags ai; give this "
                          "sink a tags filter within them"),
    "tags_not_home": (_wiki("a", "w1", 'home = true\ntags = ["ai"]\n')
                      + _wiki("b", "w2", 'tags = ["ai", "x", "y"]\n'), "config.tags_not_home",
                      "[sinks.b]: tags x, y not in the home wiki 'a' (tags ai)"),
    "untagged_not_home": (_wiki("a", "w1", 'home = true\ntags = ["ai"]\n')
                          + _wiki("b", "w2", 'tags = ["ai"]\ninclude_untagged = true\n'),
                          "config.untagged_not_home",
                          "[sinks.b]: include_untagged needs include_untagged on the home "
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
    "sources_not_array": ("sources = 1\n", "config.sources_not_array",
                          "sources must be an array of tables ([[sources]])"),
    "sources_incomplete": ('[[sources]]\npath = "x"\n', "config.sources_incomplete",
                           "[[sources]] #1 needs both `path` and `format`"),
    "sources_path": ('[[sources]]\npath = "x"\nformat = "hermes-legacy"\n'
                     '[[sources]]\npath = ""\nformat = "hermes-legacy"\n',
                     "config.sources_path",
                     "[[sources]] #2: `path` must be a non-empty string"),
    "sources_format": ('[[sources]]\npath = "x"\nformat = 1\n', "config.sources_format",
                       "[[sources]] #1: `format` must be a string"),
    "unknown_format": ('[[sources]]\npath = "x"\nformat = "it\'s"\n', "config.unknown_format",
                       f"[[sources]] #1 unknown format \"it's\"; valid: {FORMATS}"),
    "source_name": ('[[sources]]\npath = "x"\nformat = "openwebui"\nname = "Home"\n',
                    "config.source_name",
                    "[[sources]] #1: name 'Home': a lowercase letter, then up to 39 lowercase "
                    "letters, digits, _ or -"),
    "source_name_taken": ('[[sources]]\npath = "x"\nformat = "openwebui"\n'
                          '[[sources]]\npath = "y"\nformat = "openwebui"\n',
                          "config.source_name_taken",
                          "[[sources]] #2: name 'openwebui' is taken by [[sources]] #1; give "
                          "each source of one format its own `name`"),
    "source_no_fetch": ('[[sources]]\npath = "x"\nformat = "chatgpt"\ntimeout = 5\n',
                        "config.source_no_fetch",
                        "[[sources]] #1: format 'chatgpt' fetches nothing; `url`, api_key_env, "
                        "api_key_file and timeout are for openwebui"),
    "source_fetch_needs_url": ('[[sources]]\npath = "x"\nformat = "openwebui"\n'
                               'api_key_file = "k"\n', "config.source_fetch_needs_url",
                               "[[sources]] #1: api_key_file needs `url`"),
    "source_url_needs_key": ('[[sources]]\npath = "x"\nformat = "openwebui"\n'
                             'url = "https://x"\n', "config.source_url_needs_key",
                             "[[sources]] #1: `url` needs api_key_env or api_key_file"),
    "summary_bank_shared": (_wiki("w", "w") + _hs("s", 'content = "summary"\n') + _hs("c"),
                            "config.summary_bank_shared",
                            "[sinks.c]: same bank as 's'; a sink with content = "
                            "\"summary\" needs a bank of its own"),
    "manual_bank_shared": (_hs("m", 'approval = "manual"\n') + _hs("c"),
                           "config.manual_bank_shared",
                           "[sinks.c]: same bank as 'm'; a sink with approval = "
                           "\"manual\" needs a bank of its own"),
    "author_needed": (_hs("h", "with_author = true\n"), "config.author_needed",
                      "[sinks.h]: with_author = true needs a top-level author = \"...\" in "
                      "spine.toml"),
    "author_missing": (_hs("h") + _wiki("w", "w"), "config.author_missing",
                       "[sinks.w]: provider 'wiki' needs a top-level author = \"...\" in "
                       "spine.toml: chat files and commits carry the name"),
    "author_invalid": ('author = "a:b"\n' + _wiki("w", "w"), "config.author_invalid",
                       "`author` 'a:b' cannot name the chat files (author: \"spine:a:b\"): "
                       "the name has a colon"),
    "with_author_wiki": (_wiki("w", "w", "with_author = true\n"), "config.with_author_wiki",
                         "[sinks.w]: with_author is not taken by a wiki: its chat files always "
                         "carry spine.toml's author"),
    "app_not_table": ("app = 1\n", "config.app_not_table", "[app] must be a table"),
    "unknown_language": (AUTHOR + _wiki("w", "w", 'language = "German"\n'),
                         "config.unknown_language",
                         "[sinks.w]: language 'German' is no language pack; available: de, en"),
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
        "config.invalid_language", "config.integer_from_to"}  # the last: [app] (test_app_instance)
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
    exc = ConfigError("config.unknown_connection", sink="x", kind="wiki", connection="y")
    assert isinstance(exc, messages.CodedError)
    assert exc.message == Message("config.unknown_connection",
                                  {"sink": "x", "kind": "wiki", "connection": "y"})
    assert str(exc) == "[sinks.x]: wiki 'y' is no connection in spine.toml"
