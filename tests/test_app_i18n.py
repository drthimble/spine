"""spine_app.i18n and spine_app.web.language: the catalogs (en.toml the reference, de.toml with
the same keys and placeholders, every key used and none unused), the choice of the language (the
browser's cookie, else its Accept-Language, else English), t() in Python and Jinja, the switcher
in the sidebar (POST /language), and the dates, times and names of the filters by language."""
import ast
import re
import string
import time
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")

from markupsafe import Markup                                   # noqa: E402

import spine_app                                                # noqa: E402
from spine import messages                                      # noqa: E402
from spine_app.i18n import (DEFAULT_LANGUAGE, LANGUAGE_NAMES, LANGUAGES, Catalog,  # noqa: E402
                            MissingKey, catalog, pick_language)
from spine_app.instance import open_instance                    # noqa: E402
from spine_app.queries.settings import FORMAT_NAMES             # noqa: E402
from spine_app.web import language                              # noqa: E402
from spine_app.web.filters import (format_name, local_time, long_date,  # noqa: E402
                                   pr_term)
from spine_app.web.language import STRICT, language_cookie     # noqa: E402
from tests.app_helpers import (BASE, OWN, app, client, in_request,  # noqa: E402,F401
                               runner, secret)
from tests.app_html import parse                                # noqa: E402

APP_DIR = Path(spine_app.__file__).parent
# A t("…") or t('…') call with a literal key, a text_key("…") (a key a table names, whose
# text t() makes where it is shown) or a KeyedText("…") (the app's own message made outside a
# request); t(f"…") (a dynamic key) is no match.
T_CALL = re.compile(r"""\b(?:t|text_key|KeyedText)\(\s*(["'])([^"'{}]+)\1""")
# A .list("…") call with a literal key: a list of the catalog (Catalog.list).
LIST_CALL = re.compile(r"""\.list\(\s*(["'])([^"'{}]+)\1""")
PLURAL = (".one", ".other")


@pytest.fixture
def inst(tmp_path):
    return open_instance(None, home=tmp_path / "inst")


# --- the catalogs -----------------------------------------------------------------------------

def _placeholders(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name is not None}


def _used_keys(call: re.Pattern = T_CALL) -> set[str]:
    """The keys of every t("…") (or other `call`) in the app's Python and templates."""
    files = [*APP_DIR.rglob("*.py"), *(APP_DIR / "web" / "templates").glob("*.html")]
    return {match.group(2) for path in files
            for match in call.finditer(path.read_text(encoding="utf-8"))}


def _base_key(key: str) -> str:
    """A plural form's key without its .one/.other: the key t(…, count=n) is called with."""
    for form in PLURAL:
        if key.endswith(form):
            return key[:-len(form)]
    return key


def test_catalogs_have_the_same_keys():
    assert LANGUAGES == ("en", "de") and DEFAULT_LANGUAGE == "en"
    assert set(LANGUAGE_NAMES) == set(LANGUAGES)
    assert catalog("en").texts, "en.toml has no text"
    assert set(catalog("de").texts) == set(catalog("en").texts)
    assert set(catalog("de").lists) == set(catalog("en").lists)
    for key, items in catalog("en").lists.items():
        assert len(catalog("de").lists[key]) == len(items), key
    assert len(catalog("en").list("format.weekdays")) == 7
    assert len(catalog("en").list("format.months")) == 12


# What a plain text must not hold: a tag's "<", or a character reference ("&amp;", "&#8211;"),
# which Jinja would escape to show as written. A bare "&" ("Data & instance") shows as it is.
MARKUP = re.compile(r"<|&(?:#[0-9]+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]*);")


def test_only_html_keys_carry_markup():
    # A text is plain text: Jinja escapes it, so a tag would show as such, or an entity written
    # for a character would show escaped. Only a key ending in _html may carry markup.
    for lang in LANGUAGES:
        for key, text in catalog(lang).texts.items():
            if not _base_key(key).endswith("_html"):
                assert not MARKUP.search(text), (lang, key)
        for key, items in catalog(lang).lists.items():
            assert not any(MARKUP.search(item) for item in items), (lang, key)


def test_catalogs_have_the_same_placeholders():
    english, german = catalog("en").texts, catalog("de").texts
    for key, text in english.items():
        names = _placeholders(text)
        assert all(name.isidentifier() for name in names), (key, names)    # named ones only
        assert _placeholders(german[key]) == names, key
    for key, items in catalog("en").lists.items():
        assert ([_placeholders(item) for item in catalog("de").lists[key]]
                == [_placeholders(item) for item in items]), key


def test_every_used_key_exists():
    keys = set(catalog("en").texts)
    used = _used_keys()
    assert used, "no t() call found"
    for key in used:
        assert key in keys or all(key + form in keys for form in PLURAL), key
    listed = _used_keys(LIST_CALL)
    assert listed, "no .list() call found"
    assert listed <= set(catalog("en").lists)


def test_no_unused_key():
    # Two prefixes hold keys built at run time, never a literal key of t(), each checked here on
    # its own: core.<code> is the text of a coded message of the core (spine.messages.CODES),
    # format.names.<format> the name of a source format (spine_app.web.filters.format_name).
    used = _used_keys() | _used_keys(LIST_CALL)
    for key in [*catalog("en").texts, *catalog("en").lists]:
        if key.startswith("core."):
            assert key.removeprefix("core.") in messages.CODES, key
        elif key.startswith("format."):
            # Read literally (the filters' t() and .list()), or a format's name (format_name).
            assert key in used or key in _format_name_keys(), key
        else:
            assert key in used or _base_key(key) in used, key


def _format_name_keys() -> set[str]:
    return {f"format.names.{fmt}" for fmt, name in FORMAT_NAMES.items() if name is None}


def test_every_format_has_a_name():
    # A format without a proper name (FORMAT_NAMES: None) has a text in each catalog; a proper
    # name is the same in every language and has none.
    assert _format_name_keys(), "every format has a proper name"
    for lang in LANGUAGES:
        names = {key for key in catalog(lang).texts if key.startswith("format.names.")}
        assert names == _format_name_keys(), lang


def test_every_core_code_has_a_text():
    for lang in LANGUAGES:
        for code in messages.CODES:
            assert f"core.{code}" in catalog(lang).texts, (lang, code)


def test_a_core_text_needs_no_parameter_its_code_lacks():
    # core_text fills a code's text with the message's parameters: a placeholder the code's
    # English text lacks would fail the page. A text may leave one out (the page shows the
    # place the CLI names first).
    for lang in LANGUAGES:
        for code, text in messages.CODES.items():
            assert _placeholders(catalog(lang).texts[f"core.{code}"]) <= _placeholders(text), (
                lang, code)


def test_a_catalog_is_read_once():
    assert catalog("de") is catalog("de")


# --- the language -----------------------------------------------------------------------------

@pytest.mark.parametrize("cookie, accept, expected", [
    (None, None, "en"),
    ("de", "en", "de"),
    ("fr", "de", "de"),
    (None, "de-AT,de;q=0.9,en;q=0.8", "de"),
    (None, "fr", "en"),
    (None, "", "en"),
    (None, "*", "en"),
    (None, "en;q=0.5,de;q=0.9", "de"),
])
def test_pick_language(cookie, accept, expected):
    assert pick_language(cookie, accept) == expected


# --- t ----------------------------------------------------------------------------------------

TEST_EN = Catalog("en", {"test": {"items": {"one": "{count} item", "other": "{count} items"},
                                  "only_en": "English only",
                                  "hello": "Hello {name}",
                                  "note_html": "<b>{name}</b> said"}})
TEST_DE = Catalog("de", {"test": {"items": {"one": "{count} Eintrag",
                                            "other": "{count} Einträge"},
                                  "hello": "Hallo {name}",
                                  "note_html": "<b>{name}</b> sagte"}})


def test_plural():
    assert TEST_EN.t("test.items", count=1) == "1 item"
    assert TEST_EN.t("test.items", count=2) == "2 items"
    assert TEST_DE.t("test.items", count=0) == "0 Einträge"


def test_braces_in_a_value_stay_as_they_are():
    assert TEST_EN.t("test.hello", name="{count} {0}") == "Hello {count} {0}"


def test_list_values():
    texts = Catalog("en", {"test": {"days": ["Mon", "Tue"], "hello": "Hello"}})
    assert texts.list("test.days") == ["Mon", "Tue"]
    texts.list("test.days").append("Wed")                   # a copy: the catalog keeps its own
    assert texts.list("test.days") == ["Mon", "Tue"]
    with pytest.raises(MissingKey):
        texts.list("test.hello")                            # a text, no list
    with pytest.raises(MissingKey):
        texts.t("test.days")                                # a list, no text
    with pytest.raises(MissingKey):
        texts.list("test.nothing")


@pytest.mark.parametrize("value", [3, True, ["a", 1], ["a", ["b"]], [{"a": "b"}]])
def test_a_catalog_value_is_text_a_table_or_a_list_of_texts(value):
    with pytest.raises(TypeError):
        Catalog("en", {"test": {"bad": value}})


@pytest.fixture
def test_catalogs(monkeypatch):
    monkeypatch.setattr(language, "catalog", {"en": TEST_EN, "de": TEST_DE}.__getitem__)


def test_param_is_escaped_in_html_key(app, test_catalogs):
    with in_request(app, "en"):
        html = language.t("test.note_html", name="<script>")
        assert html == "<b>&lt;script&gt;</b> said"
        assert isinstance(html, Markup)
        # A text without _html is plain text: Jinja escapes all of it.
        text = language.t("test.hello", name="<script>")
        assert text == "Hello <script>" and not isinstance(text, Markup)
        page = flask.render_template_string("{{ t('test.hello', name=v) }}|"
                                            "{{ t('test.note_html', name=v) }}", v="<i>")
        assert page == "Hello &lt;i&gt;|<b>&lt;i&gt;</b> said"


def test_missing_key_raises_in_testing(app, test_catalogs):
    app.testing = True
    with in_request(app, "de"):
        assert language.t("test.hello", name="Ada") == "Hallo Ada"
        with pytest.raises(MissingKey):
            language.t("test.only_en")
        with pytest.raises(MissingKey):
            flask.render_template_string("{{ t('test.nothing') }}")


def test_missing_key_raises_in_strict_mode(app, test_catalogs):
    # The app tests' apps are strict (app_helpers.strict), without Flask's testing mode.
    assert app.config[STRICT] and not app.testing and not app.debug
    with in_request(app, "de"):
        with pytest.raises(MissingKey):
            language.t("test.only_en")


def test_a_page_with_a_missing_key_fails_in_strict_mode(client, monkeypatch, caplog):
    empty = Catalog("en", {})
    monkeypatch.setattr(language, "catalog", lambda lang: empty)
    response = client.get(f"{BASE}/chats")
    assert response.status_code == 500
    assert any(isinstance(record.exc_info and record.exc_info[1], MissingKey)
               for record in caplog.records)
    client.application.config[STRICT] = False
    page = parse(client.get(f"{BASE}/chats").get_data(as_text=True))
    assert "base.nav.chats" in page.one("nav").text            # in use: the key, not a 500


def test_missing_key_falls_back_in_production(app, test_catalogs, caplog):
    app.config[STRICT] = False
    assert not app.testing and not app.debug
    with in_request(app, "de"):
        assert language.t("test.only_en") == "English only"
        assert language.t("test.nothing") == "test.nothing"
    assert [record.levelname for record in caplog.records] == ["WARNING", "WARNING"]
    assert "test.only_en" in caplog.records[0].getMessage()


# --- the core's messages ------------------------------------------------------------------------

SAME_BANK = messages.Message("config.manual_bank_shared", {"name": "c", "other": "m"})


def test_core_text_shows_a_coded_message_in_the_page_language(app):
    german = ("[sinks.c]: derselbe Anbieter und dieselbe Bank wie 'm'; ein Ziel mit approval = "
              "\"manual\" braucht eine eigene Bank")
    with in_request(app, "de"):
        assert language.core_text(messages.coded_text(SAME_BANK)) == german
        # After the place the core names first (the page names it itself): the message.
        for place in ("sink 'x': ", "sink \"it's\": ", "config error: ", "backup failed: ",
                      "delete: ", "wiki: ", "wiki edit: ", "wiki edit: perplexity:a: ",
                      "[enrich] thinking_off: "):
            held = messages.coded(f"{place}{SAME_BANK.text}", SAME_BANK)
            assert language.core_text(held) == german, place
    with in_request(app, "en"):
        assert language.core_text(messages.coded_text(SAME_BANK)) == (
            "[sinks.c]: same provider and bank as 'm'; a sink with approval = \"manual\" "
            "needs a bank of its own")


def test_core_text_of_a_sink_error_with_its_place_taken_off(app):
    # A consumer that takes the sink's place off (spine.check, queries.chats.delete_targets:
    # coded(error.removeprefix("sink 'x': "), error)) keeps the message translatable.
    home = messages.Message("sink.home.no_working_copy", {"home": "h", "path": "/w"})
    error = messages.coded(f"sink 'x': {home.text}", home)
    german = ("Das Home-Wiki „h“, von dem dieses Ziel kopiert, hat keine Arbeitskopie unter /w "
              "(spine wiki init ausführen)")
    with in_request(app, "de"):
        assert language.core_text(error) == german
        assert language.core_text(messages.coded(error.removeprefix("sink 'x': "), error)) == german


def test_a_chats_failure_shows_its_reason_in_the_page_language(app):
    # A sink names the chat before why it failed ("<id>: <reason>", spine.wiki.chatfile); the
    # page names the chat itself, so failed_chats takes the id off and keeps the code.
    from spine_app.queries.overview import failed_chats
    reason = messages.coded_text(messages.Message("chat_file.missing", {}))
    recorded = messages.record_messages(
        {"failed": [["a:1", messages.coded(f"a:1: {reason}", reason)], ["b:2", "HTTP 500"]]})
    shown = failed_chats(recorded["failed"], recorded["messages"])
    assert shown == (("a:1", "no chat file in the home wiki yet"), ("b:2", "HTTP 500"))
    with in_request(app, "de"):
        assert language.core_text(shown[0][1]) == "Noch keine Chatdatei im Home-Wiki"


def test_core_text_takes_off_the_command_before_a_message(app):
    # A run's error after its command (`run: <message>`): the card "Letzter Lauf" names the
    # command itself.
    m = messages.Message("tags.sink.no_copy", {"name": "home"})
    with in_request(app, "de"):
        german = language.t("core.tags.sink.no_copy", name="home")
        for command in ("run", "ingest", "enrich", "import", "sync"):
            assert language.core_text(messages.coded(f"{command}: {m.text}", m)) == german
        # Another word before it is no command: as it is.
        assert language.core_text(messages.coded(f"runs: {m.text}", m)) == f"runs: {m.text}"


def test_core_text_keeps_any_other_text_as_it_is(app):
    other = messages.Message("config.app_not_table", {})
    with in_request(app, "de"):
        assert language.core_text("a plain text") == "a plain text"
        # A text that does not end with the message it holds, or holds two: as it is.
        assert language.core_text(messages.coded(f"{SAME_BANK.text}; more", SAME_BANK)) == (
            f"{SAME_BANK.text}; more")
        two = messages.coded(f"{other.text}: {SAME_BANK.text}", other, SAME_BANK)
        assert language.core_text(two) == f"{other.text}: {SAME_BANK.text}"
        # Before it anything but a place (what stands there may matter): as it is.
        for before in ("sink 'x': the home wiki 'h': ", "x: ", "sink x: "):
            held = messages.coded(f"{before}{SAME_BANK.text}", SAME_BANK)
            assert language.core_text(held) == f"{before}{SAME_BANK.text}", before
        # A code the core does not know (a newer core's): as it is, never a failure.
        new = messages.CodedText("new", (messages.Message("x.new", {}),))
        assert language.core_text(new) == "new"


def test_a_failed_run_shows_its_coded_refusal_in_the_page_language(app):
    refusal = messages.Message("config.app_not_table", {})
    with in_request(app, "de"):
        assert language.run_refusal("config error: [app] must be a table\n", [refusal]) == (
            "[app] muss eine Tabelle sein")
        # Without the code, with more than one line, or with a code it does not end with: the
        # output as it is.
        assert language.run_refusal("config error: [app] must be a table\n", []) == (
            "config error: [app] must be a table")
        assert language.run_refusal("WARNING: x\nconfig error: [app] must be a table",
                                    [refusal]) == ("WARNING: x\nconfig error: [app] must be a "
                                                   "table")
        assert language.run_refusal("config error: other\n", [refusal]) == "config error: other"
        # A run's message of a known code without its parameters is no refusal.
        assert language.run_refusal("x\n", [messages.Message("config.bad_name", {})]) == "x"
        assert language.run_refusal("", [refusal]) == ""


# --- the switcher -----------------------------------------------------------------------------

def _lang_cookie(client, inst):
    cookie = client.get_cookie(language_cookie(inst), domain="127.0.0.1")
    return None if cookie is None else cookie.value


def test_switch_sets_cookie_and_redirects_back(client, inst):
    response = client.post(f"{BASE}/language", data={"lang": "en", "next": "/chats?x=1"},
                           headers=OWN)
    assert response.status_code == 303
    assert response.headers["Location"] == "/chats?x=1"
    set_cookie = response.headers["Set-Cookie"]
    assert set_cookie.startswith(f"spine_lang_{inst.instance_id}=en;")
    for attribute in ("HttpOnly", "SameSite=Strict", "Max-Age=31536000", "Path=/"):
        assert attribute in set_cookie
    page = parse(client.get(f"{BASE}/chats").get_data(as_text=True))
    assert page.one("html")["lang"] == "en"


def test_switch_refuses_unknown_language(client, inst):
    for data in ({"lang": "fr", "next": "/"}, {"next": "/"}):
        response = client.post(f"{BASE}/language", data=data, headers=OWN)
        assert response.status_code == 400
        assert _lang_cookie(client, inst) == "de"            # as the test client set it


@pytest.mark.parametrize("target", ["//evil.example", "http://evil.example/", "evil", "",
                                    "/\\evil.example", "/\t/evil.example"])
def test_switch_ignores_foreign_next(client, target):
    response = client.post(f"{BASE}/language", data={"lang": "en", "next": target}, headers=OWN)
    assert response.status_code == 303
    assert response.headers["Location"] == "/"


def test_switch_without_next_goes_to_the_start(client):
    response = client.post(f"{BASE}/language", data={"lang": "de"}, headers=OWN)
    assert response.status_code == 303 and response.headers["Location"] == "/"


def test_switch_works_with_broken_spine_toml(client, inst):
    inst.config_path.write_text("this is [ no toml\n", encoding="utf-8")
    response = client.post(f"{BASE}/language", data={"lang": "en", "next": "/settings"},
                           headers=OWN)
    assert response.status_code == 303
    assert _lang_cookie(client, inst) == "en"


def test_switch_needs_app_origin(client, inst):
    response = client.post(f"{BASE}/language", data={"lang": "en", "next": "/"})
    assert response.status_code == 403
    assert _lang_cookie(client, inst) == "de"


def test_page_lang_attribute_follows_cookie(client, inst):
    for lang in ("en", "de"):
        client.set_cookie(language_cookie(inst), lang, domain="127.0.0.1")
        page = parse(client.get(f"{BASE}/chats").get_data(as_text=True))
        assert page.one("html")["lang"] == lang
    # An unknown value counts as none: the browser's Accept-Language decides, else English.
    client.set_cookie(language_cookie(inst), "fr", domain="127.0.0.1")
    page = parse(client.get(f"{BASE}/chats", headers={"Accept-Language": "de-CH"})
                 .get_data(as_text=True))
    assert page.one("html")["lang"] == "de"
    client.delete_cookie(language_cookie(inst), domain="127.0.0.1")
    page = parse(client.get(f"{BASE}/chats").get_data(as_text=True))
    assert page.one("html")["lang"] == "en"


def test_the_sidebar_offers_each_language_in_its_own_name(client, inst):
    client.set_cookie(language_cookie(inst), "en", domain="127.0.0.1")
    page = parse(client.get(f"{BASE}/chats").get_data(as_text=True))
    switch = page.one("form[action='/language']")
    buttons = switch.all("button[name=lang]")
    assert [(b["value"], b.text) for b in buttons] == [("en", "English"), ("de", "Deutsch")]
    assert [b.get("aria-pressed") for b in buttons] == ["true", "false"]
    assert switch.one("input[name=next]")["value"] == "/chats"
    nav = page.one("nav")
    assert "Settings" in nav.text and "Einstellungen" not in nav.text
    quit_form = page.one("form[action='/quit']")
    assert quit_form.pos < switch.pos                     # under "Quit"


def test_the_switcher_returns_to_the_page_without_its_query(client, app):
    # The page reflects no request value, and a one-shot notice (?error=, ?saved=) is not shown
    # again after the switch: `next` is the page's path, with only the parameters a page needs
    # to be itself (a chat's page: test_app_chats).
    for path in ("/chats", "/chats?q=zzmark&error=busy"):
        raw = client.get(f"{BASE}{path}").get_data(as_text=True)
        assert parse(raw).one("form[action='/language'] input[name=next]")["value"] == "/chats"
        assert "zzmark" not in raw
    # A page that a POST showed returns to the start: a GET of its address would not find it.
    with app.test_request_context(f"{BASE}/quit?a=1", method="POST"):
        assert language.template_context()["here"] == "/"


# --- dates, times and names by language ---------------------------------------------------------

DAY = date(2026, 11, 14)                    # a Saturday


@contextmanager
def _time_zone(zone: str):
    """The process in the time zone `zone` (local_time shows a timestamp in local time), and
    back in its own afterwards."""
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("TZ", zone)
            time.tzset()
            yield
    finally:
        time.tzset()


@pytest.fixture
def utc():
    with _time_zone("UTC"):
        yield


def test_long_date_en(app):
    with in_request(app, "en"):
        assert long_date(DAY) == "Saturday, November 14"
        assert flask.render_template_string("{{ day|long_date }}", day=DAY) == (
            "Saturday, November 14")


def test_long_date_de(app):
    with in_request(app, "de"):
        assert long_date(DAY) == "Samstag, 14. November"
    assert long_date(date(2026, 3, 2), "de") == "Montag, 2. März"     # no request: as asked


def test_local_time_en(app, utc):
    with in_request(app, "en"):
        assert local_time("2026-11-14T09:41:00+00:00") == "14 November 2026, 09:41"
        assert flask.render_template_string(
            "{{ ts|local_time }}", ts="2026-01-05T17:03:00+00:00") == "5 January 2026, 17:03"


def test_local_time_de(app, utc):
    with in_request(app, "de"):
        assert local_time("2026-11-14T09:41:00+00:00") == "14. November 2026, 09:41"
    assert local_time("2026-03-01T23:59:00+00:00", "de") == "1. März 2026, 23:59"


def test_local_time_is_in_local_time():
    with _time_zone("America/Anchorage"):
        assert local_time("2026-11-14T08:00:00+00:00", "en") == "13 November 2026, 23:00"


def test_local_time_keeps_non_iso_value(app):
    for value in ("", "yesterday", "2026-13-40"):
        assert local_time(value, "en") == value
        with in_request(app, "de"):
            assert local_time(value) == value


def test_format_names_by_language(app):
    with in_request(app, "en"):
        assert format_name("claude-chat-export") == "claude.ai – official export"
        assert format_name("claude-chat") == "claude.ai – console (with attachments)"
        assert format_name("chatgpt") == "ChatGPT"                      # a proper name
        assert format_name("own-format") == "own-format"                # unknown: as it is
        assert [pr_term("gitlab"), pr_term("forgejo"), pr_term(None)] == [
            "merge request", "pull request", "pull request"]
    with in_request(app, "de"):
        assert format_name("claude-chat-export") == "claude.ai – offizieller Export"
        assert format_name("claude-chat") == "claude.ai – Konsole (mit Anhängen)"
        assert format_name("claude-code") == "Claude Code"
        assert [pr_term("gitlab"), pr_term("forgejo")] == ["Merge-Request", "Pull-Request"]


def test_a_filter_of_a_literal_follows_each_request_s_language(app):
    # Jinja folds a filter of a literal ("claude-chat"|format_name) once, when it compiles the
    # template, here in an English request: the text would keep the language of the first
    # request that rendered it.
    with in_request(app, "en"):
        template = app.jinja_env.from_string(
            '{{ "claude-chat"|format_name }} · {{ "gitlab"|pr_term }}')
        assert template.render() == "claude.ai – console (with attachments) · merge request"
    with in_request(app, "de"):
        assert template.render() == "claude.ai – Konsole (mit Anhängen) · Merge-Request"


# --- no German left in the app's code -----------------------------------------------------------

UMLAUT_CHAR = re.compile("[äöüÄÖÜß]")
# German words no English text has: the commonest without an umlaut.
GERMAN_WORDS = (" der ", " die ", " das ", " und ", " nicht ", " ist ", " eine ")
JINJA_TAG = re.compile(r"\{\{.*?\}\}|\{%.*?%\}|\{#.*?#\}", re.S)
JINJA_COMMENT = re.compile(r"\{#.*?#\}", re.S)
JS_COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*", re.S)


def _string_literals(path: Path):
    """The string literals of the module at `path`, (line, text), its docstrings left out (a
    piece of an f-string is a literal of its own)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = {id(ast_node.body[0].value) for ast_node in ast.walk(tree)
                  if isinstance(ast_node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                           ast.AsyncFunctionDef))
                  and ast.get_docstring(ast_node, clean=False) is not None}
    for ast_node in ast.walk(tree):
        if (isinstance(ast_node, ast.Constant) and isinstance(ast_node.value, str)
                and id(ast_node) not in docstrings):
            yield ast_node.lineno, ast_node.value


def _german(text: str) -> bool:
    return UMLAUT_CHAR.search(text) is not None or any(word in text for word in GERMAN_WORDS)


def test_no_german_left_in_app_code():
    # Every text the app shows comes from the catalogs: no German in a string literal of its
    # Python (comments and docstrings aside), in its script (comments aside) or in its
    # templates (comments aside; outside {{ }} and {% %} not even a German word).
    found = [f"{path.relative_to(APP_DIR)}:{line}: {text!r}"
             for path in sorted(APP_DIR.rglob("*.py"))
             for line, text in _string_literals(path) if _german(text)]
    script = JS_COMMENT.sub("", (APP_DIR / "web" / "static" / "app.js").read_text(
        encoding="utf-8"))
    # Its button texts too, which have no umlaut: they are the button's data- attributes.
    found += [f"app.js: {line.strip()!r}" for line in script.splitlines()
              if _german(line) or "Kopier" in line]
    for path in sorted((APP_DIR / "web" / "templates").glob("*.html")):
        source = JINJA_COMMENT.sub("", path.read_text(encoding="utf-8"))
        found += [f"{path.name}: {line.strip()!r}" for line in source.splitlines()
                  if UMLAUT_CHAR.search(line)]
        found += [f"{path.name}: {line.strip()!r}"
                  for line in JINJA_TAG.sub("", source).splitlines()
                  if any(word in line for word in GERMAN_WORDS)]
    assert found == []
