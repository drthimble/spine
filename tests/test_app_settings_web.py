"""spine_app.web.settings: what the four settings pages (spec §5.7, §5.8: Sources,
Processing, Sinks, Data & instance) share. The start logic opens them while the instance is not
configured; a saved form is confirmed at its card, a refused request gets a German page, a broken
spine.toml is said, "Prüfen" runs `spine check` as a job (tests/app_fake_spine.py in place of
`python -m spine`), the cards fold, and the pages are shown in English too. The tests of each page
are in test_app_settings_{sources,processing,sinks,data}.py, their helpers in
tests/app_settings_helpers.py.

The pages are read as a user sees them (tests/app_html.py): a card by its data-card, a row by its
data-sink/data-source, a message by its data-note, a form by its action and fields. A test about
cards reads the settings as a whole (_page without a part): wherever a card stands."""
import io
import json
import shutil

import pytest

flask = pytest.importorskip("flask")
pytest.importorskip("tomlkit")

from spine.config import load_config                            # noqa: E402
from spine.normalizer import NORMALIZERS                        # noqa: E402
from spine.wiki.repo import MissingWorkingCopy                  # noqa: E402
from spine_app.queries.settings import read_settings            # noqa: E402
from tests.app_helpers import (BASE, OWN, PORT, TIMEOUT, app, client, in_english,  # noqa: E402,F401
                               in_request, runner, secret, wait_until)
from tests.app_html import (Node, disabled, english_page, fields, form, is_open,  # noqa: E402
                            options, parse, posts_to)
from tests.app_settings_helpers import (CARDS, COMPLETE, EXPORT, HKEY, HOME,  # noqa: E402,F401
                                        HOME_WIKI, KEY, LLM, NEEDS_AUTHOR, NEXT_LOCAL, NO_USER,
                                        NOT_INSTALLED, COLLICULUS_NOT_INSTALLED,
                                        PARTS, SOURCE, TAGS, TEAM_WEB, TOKEN, WEB, _add, _bank,
                                        _card, complete, _edit, _enrich, _enrich_toml, _entry,
                                        _export_url, _fold, _followed, _form_of, _forms, _help,
                                        _home_toml, _infos, inst, _manifest_file, _no_companion, _ok,
                                        _opened, _own_packs, _page, _parsed, _path_field, _raw,
                                        _row, _run, _send_manifest, _source_rows, _states,
                                        _summary_form, _summary_hint, _summary_language, _tags,
                                        _text, _upload, _warns, _wiki)
from tests.helpers import AUTHOR                                # noqa: E402
from tests.wiki_helpers import copy_pack                        # noqa: E402


# --- the start logic --------------------------------------------------------------------------

def test_unconfigured_instance_opens_settings(client, inst):
    # A fresh instance (no [[sources]]) and one the core rejects both open the settings.
    response = client.get(f"{BASE}/")
    assert response.status_code == 303 and response.headers["Location"] == "/settings"
    page = _page(client)
    assert page.one("h2").text == "Einstellungen" and _card(page, "sources").one("h3").text \
        == "Quellen"
    first, *others = _infos(page)
    # The wiki card's (no author yet: a wiki needs one) and those of the companion apps.
    assert others == [NEEDS_AUTHOR, NOT_INSTALLED, COLLICULUS_NOT_INSTALLED]
    assert first.startswith("Zuerst eine Quelle eintragen Eine Quelle ist ein Weg, auf dem deine "
                            "Chats hereinkommen (claude.ai, Claude Code, …). Sobald eine "
                            "eingetragen ist,")
    inst.config_path.write_text(SOURCE + "[enrich]\nmodel = 1\n", encoding="utf-8")
    response = client.get(f"{BASE}/")
    assert response.status_code == 303 and response.headers["Location"] == "/settings"
    [warning] = _warns(_page(client))
    assert warning.startswith("Die spine.toml lässt sich nicht verwenden")
    assert "[enrich]" in warning and str(inst.config_path) in warning
    # A known error code goes along; anything else does not.
    response = client.get(f"{BASE}/", query_string={"error": "nosource"})
    assert response.headers["Location"] == "/settings?error=nosource"
    response = client.get(f"{BASE}/", query_string={"error": "<b>frei</b>"})
    assert response.headers["Location"] == "/settings"
    assert "Die spine.toml hat noch keine Quelle." in _page(client, "?error=nosource").text
    # /settings goes on to the page that needs something, the address's parameters along.
    response = client.get(f"{BASE}/settings", query_string={"error": "nosource"})
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sources?error=nosource"


def test_settings_goes_to_the_page_that_needs_something_or_the_first(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")       # its folder "chats" is missing
    assert client.get(f"{BASE}/settings").headers["Location"] == "/settings/sources"
    (inst.home / "chats").mkdir()
    (inst.home / "chats" / "claude-export-1.json").write_text("[]", encoding="utf-8")
    assert client.get(f"{BASE}/settings").headers["Location"] == "/settings/sources"
    (inst.home / "tags.txt").write_text("ai\n", encoding="utf-8")       # tags, no model
    response = client.get(f"{BASE}/settings", query_string={"open": ["wiki", "tags"]})
    assert response.headers["Location"] == "/settings/processing?open=wiki&open=tags"


def test_the_tab_bar_links_the_four_pages(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    for part, title in zip(PARTS, ("Eingang", "Verarbeitung", "Ziele", "Daten & Instanz")):
        page = _page(client, part=part)
        tabs = page.one("[role=navigation]")
        assert [link["href"] for link in tabs.all("a")] == [f"/settings/{p}" for p in PARTS]
        assert tabs.one("a[aria-current=page]").text.startswith(title)
        assert page.one("title").raw_text == f"{title} · Einstellungen · Spine"
        # the sidebar's item "Einstellungen" stays marked on every page
        assert page.one("nav a[aria-current=page]")["href"] == "/settings"
    # A page with a card that needs something says what in the tab bar (the source's folder is
    # missing: SOURCE names "chats", which no one created), by the source's name.
    tabs = _page(client, part="sinks").one("[role=navigation]")
    assert tabs.one('a[href="/settings/sources"]').chips == ["Ordner fehlt (claude-chat)"]
    assert tabs.one('a[href="/settings/sinks"]').chips == []


def test_configured_instance_opens_overview(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    response = client.get(f"{BASE}/")
    assert response.status_code == 200
    assert _parsed(response).one("h2").text == "Übersicht"


def test_navigation_marks_the_current_page(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    overview = _parsed(client.get(f"{BASE}/"))
    settings = _page(client)
    assert overview.one("nav a[aria-current=page]")["href"] == "/"
    assert not overview.one('nav a[href="/settings"]').has("aria-current")
    assert settings.one("nav a[aria-current=page]")["href"] == "/settings"
    assert not settings.one('nav a[href="/"]').has("aria-current")


# --- the confirmation of a saved form ---------------------------------------------------------

@pytest.mark.parametrize("query, card, text", [
    ("saved=sources", "sources", "Gespeichert."),
    ("uploaded=sources", "sources", "Datei hochgeladen."),
    ("removed=sources", "sources", "Entfernt."),
    ("saved=tags", "tags", "Gespeichert."),
    ("saved=enrich", "enrich", "Gespeichert."),
    ("checking=enrich", "enrich", "Gespeichert. Das Sprachmodell wird jetzt geprüft."),
    ("unchecked=enrich", "enrich", "Gespeichert. Das Prüfen läuft nicht von selbst, weil gerade "
                                   "ein Lauf oder eine andere Aktion läuft; drück später auf "
                                   "Prüfen."),
    ("removed=enrich", "enrich", "Entfernt."),
    ("saved=author", "author", "Gespeichert."),
    ("removed=author", "author", "Entfernt."),
    ("saved=wiki", "wiki", "Gespeichert."),
    ("saved=hindsight", "hindsight", "Gespeichert."),
    ("removed=hindsight", "hindsight", "Entfernt."),
    ("tags_removed=wiki", "wiki", "Tags entfernt."),            # not the sink: its tags
    ("tags_removed=hindsight", "hindsight", "Tags entfernt.")])
def test_a_saved_form_says_so_at_its_section(client, query, card, text):
    page = _page(client, f"?{query}")
    [note] = page.all("[data-note=ok]")                  # one confirmation on the whole page
    assert note.text == text and note["role"] == "status"     # read out by a screen reader
    assert _ok(_card(page, card)) == [text]


def test_the_confirmation_stands_above_the_form(client):
    enrich = _card(_page(client, "?saved=enrich"), "enrich")
    assert enrich.one("[data-note=ok]").pos < form(enrich, "/settings/enrich").pos


@pytest.mark.parametrize("query", [
    "saved=nope", "saved=%3Cb%3Ezzmark%3C%2Fb%3E", "saved=", "saved=Sources", "saved=sources%20",
    "removed=zzmark", "done=sources", "gespeichert=wiki"])
def test_an_unknown_confirmation_shows_nothing(client, query):
    raw = _raw(client, f"?{query}")
    page = parse(raw)
    assert _ok(page) == [] and not page.all("[role=status]") and "zzmark" not in raw
    assert "Gespeichert." not in page.text and "Entfernt." not in page.text


def test_only_known_sections_are_confirmed():
    # The page looks up its own section names only; the route keeps no other text either: the
    # message is the key of its text.
    from spine_app.web.settings import _confirmations
    args = {"saved": "<b>zzmark</b>", "removed": "wiki", "uploaded": "", "done": "tags"}
    assert _confirmations(args) == {"wiki": "settings.done.removed"}


def test_a_refused_form_never_says_saved(client, inst):
    # Not at its own section, nor at another one an address might name.
    response = client.post(f"{BASE}/settings/tags?saved=tags&removed=wiki",
                           data={"tags": "Not A Slug\n"}, headers=OWN)
    assert response.status_code == 422
    page = _parsed(response)
    assert any(text.startswith("Die Tags lassen sich so nicht speichern")
               for text in _warns(_card(page, "tags")))
    assert _ok(page) == []


# --- the guard's refusals ---------------------------------------------------------------------

def test_foreign_form_is_refused_in_german(client, inst):
    before = inst.config_path.read_bytes()
    for headers in ({}, {"Origin": "http://evil.example"}):
        response = client.post(f"{BASE}/settings/sources/add",
                               data={"format": "claude-chat", "path": ""}, headers=headers)
        assert response.status_code == 403
        page = response.get_data(as_text=True)
        assert "Diese Anfrage nimmt die App nicht an" in page
        assert "Forbidden" not in page
    assert inst.config_path.read_bytes() == before
    assert not (inst.home / "knowledge").exists()


def test_wrong_key_and_foreign_host_get_the_apps_page(app, secret):
    # Without the language cookie (a foreign host gets none) the page is in English.
    client = app.test_client()
    for url in (f"{BASE}/start?key={secret}x", f"http://evil.example:{PORT}/settings"):
        response = client.get(url)
        assert response.status_code == 403
        page = response.get_data(as_text=True)
        assert "The app does not accept this request" in page
        assert "Forbidden" not in page
        assert secret not in page


# --- Check ------------------------------------------------------------------------------------

def test_check_button_runs_spine_check(client, inst, runner):
    inst.config_path.write_text(
        SOURCE + '[hindsight.own]\nurl = "http://h:1"\n[sinks.own]\n'
                 'provider = "hindsight"\nhindsight = "own"\nbank = "b"\n', encoding="utf-8")
    for part, title, argv in (("sources", "Prüfen: Quellen", ["check", "--sources"]),
                              ("enrich", "Prüfen: Sprachmodell", ["check", "--enrich"]),
                              ("sink-own", "Prüfen: own", ["check", "--sink", "own"])):
        response = client.post(f"{BASE}/settings/check/{part}", headers=OWN)
        page_part = {"sources": "sources", "enrich": "processing"}.get(part, "sinks")
        assert response.status_code == 303
        assert response.headers["Location"] == f"/settings/{page_part}"   # its card's page
        job = runner.current()
        assert job is not None and job.title == title
        assert job.wait(TIMEOUT)
        line = "argv " + json.dumps(argv + ["--config", str(inst.config_path.resolve())])
        assert line in job.tail(100)
        assert _run(_page(client, part=page_part)).one("h3").text == title
    # The run panel of a page of the settings polls with back=<its page> and returns there.
    for part in PARTS:
        response = client.get(f"{BASE}/run", query_string={"back": part})
        assert response.headers["HX-Redirect"] == f"/settings/{part}"
    for back in ("overview", "settings", "elsewhere", "https://evil.example/"):
        response = client.get(f"{BASE}/run", query_string={"back": back})
        assert response.headers["HX-Redirect"] == "/"


def test_the_run_panel_of_the_settings_has_its_hints_and_copy_button(client, inst, runner):
    # "Prüfen" of a wiki whose working copy is missing: the core says so, the panel in German.
    inst.config_path.write_text(
        SOURCE + '[hindsight.own]\nurl = "http://h:1"\n[sinks.own]\n'
                 'provider = "hindsight"\nhindsight = "own"\nbank = "b"\n', encoding="utf-8")
    missing = MissingWorkingCopy("/w").message
    line = "fail  sink 'own': " + missing.text
    (inst.home / "fake.json").write_text(json.dumps([{"lines": [missing.json_line(), line],
                                                      "rc": 1}]), encoding="utf-8")
    assert client.post(f"{BASE}/settings/check/sink-own", headers=OWN).status_code == 303
    assert runner.current().wait(TIMEOUT)
    page = _page(client)
    assert page.text.count("Die Arbeitskopie des Wikis fehlt noch: in den Einstellungen beim "
                           "Wiki „Arbeitskopie anlegen“.") == 1
    run = _run(page)
    assert "Die Arbeitskopie des Wikis fehlt noch" in " ".join(_infos(run))
    copy = run.one("button", text="Kopieren")
    assert copy["type"] == "button" and copy["data-copy"] == "run-out"
    assert line in run.one("pre#run-out").raw_text           # what it copies: the output


def test_the_language_models_check_writes_what_it_found(client, inst, runner):
    # The core's check finds the way that turns the model's thinking off; once it ended, the job
    # writes it into [enrich] extra_body and the panel says so in German.
    inst.config_path.write_text(
        SOURCE + '[enrich]\nbase_url = "http://llm:4000"\nmodel = "m"\ntags = "tags.txt"\n'
                 'extra_body = { top_k = 5 }  # by hand\n', encoding="utf-8")
    setting = ('thinking-setting: {"model":"m","way":"chat_template_kwargs.enable_thinking",'
               '"extra_body":{"chat_template_kwargs":{"enable_thinking":false}}}')
    (inst.home / "fake.json").write_text(json.dumps([{"lines": [setting]}]), encoding="utf-8")
    assert client.post(f"{BASE}/settings/check/enrich", headers=OWN).status_code == 303
    job = runner.current()
    assert job.title == "Prüfen: Sprachmodell" and job.wait(TIMEOUT)
    assert job.tail(1) == ["spine-app: wrote [enrich] extra_body to spine.toml"]
    assert load_config(inst.config_path).enrich.extra_body == {
        "top_k": 5, "chat_template_kwargs": {"enable_thinking": False}}
    assert "# by hand" in inst.config_path.read_text(encoding="utf-8")
    assert _page(client).text.count("Der Denkmodus ist abgeschaltet; die Einstellung steht in "
                                    "der spine.toml unter [enrich] extra_body.") == 1


def test_check_of_an_unknown_part_is_not_found(client, inst, runner):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    for part in ("sink-nope", "everything", "sink-"):
        assert client.post(f"{BASE}/settings/check/{part}", headers=OWN).status_code == 404
    assert runner.current() is None


def test_check_while_running_shows_busy(client, inst, runner):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    (inst.home / "fake.json").write_text('[{"wait_for": "go"}]', encoding="utf-8")
    assert client.post(f"{BASE}/settings/check/sources", headers=OWN).status_code == 303
    job = runner.current()
    wait_until(lambda: "waiting" in job.tail(100))
    assert _run(_page(client))["hx-get"] == "/run?back=sources"          # it polls
    response = client.post(f"{BASE}/settings/check/sources", headers=OWN)
    assert response.headers["Location"] == "/settings/sources?error=busy"
    assert "Es läuft schon ein Lauf." in _warns(_page(client, "?error=busy"))
    response = client.post(f"{BASE}/run/cancel", data={"back": "sources"}, headers=OWN)
    assert response.headers["Location"] == "/settings/sources"
    assert job.wait(TIMEOUT)


# --- a broken spine.toml ----------------------------------------------------------------------

def _all_locked(page: Node) -> bool:
    """Whether every button that changes the settings is locked (the download of a backup
    changes nothing)."""
    buttons = [button for button in page.all("form button[type=submit]")
               if posts_to(button).startswith("/settings/")
               and posts_to(button) != "/settings/backup"]
    return bool(buttons) and all(disabled(button) for button in buttons)


def test_broken_toml_shows_message_and_locks_forms(client, inst):
    inst.config_path.write_text("[[sources]\npath = 1\n", encoding="utf-8")
    before = inst.config_path.read_bytes()
    page = _page(client)
    [warning] = _warns(page)
    assert warning.startswith("Die spine.toml lässt sich nicht verwenden")
    assert str(inst.config_path) in warning
    assert _all_locked(page)
    response = _add(client, "claude-chat")
    assert response.status_code == 422
    assert inst.config_path.read_bytes() == before
    assert not (inst.home / "knowledge").exists()        # nothing made for a refused save
    inst.config_path.write_bytes(b"db = \"\xff\"\n")
    page = _page(client)
    assert "ist kein UTF-8-Text" in " ".join(_warns(page)) and _all_locked(page)


def test_the_core_s_config_error_shows_in_the_page_language(client, inst):
    # The core's message for spine.toml (a coded ConfigError) is translated; in English it is
    # the core's text.
    inst.config_path.write_text("app = 3\n" + SOURCE, encoding="utf-8")
    assert "[app] muss eine Tabelle sein" in " ".join(_warns(_page(client)))
    page = english_page(in_english(client).get(f"{BASE}/settings/sinks"))
    assert "[app] must be a table" in " ".join(_warns(page))
    # A form the core refuses: its message at the form, in English too.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    response = _bank(client, name="team", bank="team", approval="manual")
    assert response.status_code == 303
    response = _bank(client, name="mine", bank="team", approval="manual")
    assert response.status_code == 422
    assert ("[sinks.mine]: same bank as 'team'; a sink with approval = "
            "\"manual\" needs a bank of its own") in " ".join(_warns(english_page(response, 422)))


def test_a_path_whose_tilde_cannot_be_expanded_counts_as_missing(client, inst):
    # The core refuses it (a config error), the pages show that and open; nothing fails.
    inst.config_path.write_text(
        f'[[sources]]\npath = "{NO_USER}"\nformat = "claude-code"\n'
        f'[archive]\npath = "{NO_USER}"\n'
        f'[enrich]\nbase_url = "http://llm:4000"\nmodel = "m"\ntags = "{NO_USER}"\n'
        f'thinking_off = "{NO_USER}"\napi_key_file = "{NO_USER}"\n'
        f'extra_body = {{ think = false }}\n'
        f'[sinks.wiki]\nprovider = "wiki"\nrepo = "{NO_USER}"\n'
        f'token_file = "{NO_USER}"\n'
        f'[hindsight.own]\nurl = "http://h:1"\ntoken_file = "{NO_USER}"\n'
        f'[sinks.own]\nprovider = "hindsight"\nhindsight = "own"\n'
        f'bank = "b"\n', encoding="utf-8")
    for url in ("/", "/chats", "/approvals", "/run"):
        assert client.get(f"{BASE}{url}", follow_redirects=True).status_code == 200, url
    page = _page(client)                                    # every part answers 200
    view = read_settings(inst)
    assert "the ~ cannot be expanded" in view.config_error
    [source] = view.sources
    assert (source.path, source.resolved, source.exists, source.files) == (NO_USER, None, False,
                                                                          None)
    assert view.archive_size is None and view.enrich.key_set is False
    assert view.wiki.repo_exists is False and view.wiki.key_set is False
    assert view.tags_elsewhere == NO_USER
    [row] = _source_rows(page)
    assert NO_USER in row.text
    # A form that saves still refuses to write what the core refuses.
    before = inst.config_path.read_bytes()
    assert client.post(f"{BASE}/settings/author", data={"author": "A"},
                       headers=OWN).status_code == 422
    assert inst.config_path.read_bytes() == before


def test_another_folder_whose_tilde_cannot_be_expanded_is_refused(client, inst):
    before = inst.config_path.read_bytes()
    response = _add(client, "claude-code", path=NO_USER)
    assert response.status_code == 422
    assert _warns(_card(_parsed(response), "sources")) == [
        f"Der Ordner {NO_USER} lässt sich nicht finden: das ~ am Anfang lässt sich nicht "
        "auflösen (kein solcher Benutzer oder kein Benutzerordner)."]
    assert _path_field(_parsed(response))["value"] == NO_USER
    assert inst.config_path.read_bytes() == before


# --- what the page shows of the other sections ------------------------------------------------

def test_secrets_show_only_whether_they_are_set(client, inst):
    (inst.home / "tags.txt").write_text("Homelab: Server\n", encoding="utf-8")
    inst.config_path.write_text(
        SOURCE + '[enrich]\nbase_url = "http://llm:4000"\nmodel = "m"\ntags = "tags.txt"\n'
                 'api_key_file = "secrets/llm-api-key"\n'
                 '[hindsight.own]\nurl = "http://h:1"\ntoken_env = "OWN_KEY"\n'
                 '[sinks.own]\nprovider = "hindsight"\nhindsight = "own"\n'
                 'bank = "b"\n', encoding="utf-8")
    (inst.secrets_dir / "llm-api-key").write_text("sk-VERY-SECRET\n", encoding="utf-8")
    view = read_settings(inst)
    assert view.editable and view.config_error is None
    assert view.enrich.key_set and view.enrich.key_env is None
    assert view.tags_text == "Homelab: Server\n"
    assert view.hindsight[0].key_set and view.hindsight[0].key_env == "OWN_KEY"
    raw = _raw(client)
    assert "sk-VERY-SECRET" not in raw
    assert "Schlüssel gesetzt" in _card(parse(raw), "enrich").chips
    assert "Schlüssel gesetzt (Umgebungsvariable OWN_KEY)" in _row(
        _card(parse(raw), "hindsight"), "own").chips
    (inst.secrets_dir / "llm-api-key").write_text("", encoding="utf-8")       # empty: not set
    assert not read_settings(inst).enrich.key_set


def test_a_secret_placed_by_hand_counts_as_set(inst):
    inst.config_path.write_text(
        SOURCE + '[sinks.w]\nprovider = "wiki"\nrepo = "wikis/w"\n', encoding="utf-8")
    assert not read_settings(inst).wiki.key_set
    (inst.secrets_dir / "wiki-w-token").write_text("tok\n", encoding="utf-8")
    view = read_settings(inst)
    assert view.wiki.name == "w" and view.wiki.key_set


def test_a_url_with_credentials_is_never_shown(client, inst):
    inst.config_path.write_text(
        SOURCE + '[hindsight.own]\nurl = "http://user:pass@host:1"\n[sinks.own]\n'
                 'provider = "hindsight"\nhindsight = "own"\nbank = "b"\n', encoding="utf-8")
    raw = _raw(client)
    assert "[hindsight.own]: url must not hold a user or password" in parse(raw).text  # refused
    assert "pass@" not in raw and "user:" not in raw


def test_a_claude_code_source_offers_no_upload(client, inst, tmp_path):
    # Claude Code is read where it keeps its transcripts, never copied into (spec §5.8).
    projects = tmp_path / "projects"
    projects.mkdir()
    assert _add(client, "claude-code", str(projects)).status_code == 303
    page = _page(client)
    assert str(projects) in page.text
    assert page.all('form[action^="/settings/sources/0/upload"]') == []
    response = _upload(client, 0, "x.jsonl", path=str(projects))
    assert response.status_code == 422
    assert list(projects.iterdir()) == []


@pytest.mark.parametrize("hand_written", ['sources = "x"\n', "sources = 3\n",
                                          '[sources]\npath = "a"\n'])
def test_a_source_list_of_another_type_is_refused(client, inst, hand_written):
    inst.config_path.write_text('db = "spine.db"\n' + hand_written, encoding="utf-8")
    before = inst.config_path.read_bytes()
    response = _add(client, "claude-chat")
    assert response.status_code == 422
    assert "sources muss eine Liste von Tabellen ([[sources]]) sein" in _text(response)
    assert inst.config_path.read_bytes() == before
    assert not (inst.home / "knowledge").exists()        # nothing made for a refused save
    response = _add(in_english(client), "claude-chat")
    assert ("sources must be an array of tables ([[sources]]); spine.toml has something "
            "else there") in english_page(response, 422).text


# --- the final review's fixes -----------------------------------------------------------------

def test_an_app_table_the_app_cannot_use_is_said(client, inst):
    inst.config_path.write_text(SOURCE + "[app]\nfoo = 1\n", encoding="utf-8")
    [warning] = _warns(_page(client))
    assert warning.startswith("Der Abschnitt [app] der spine.toml lässt sich nicht verwenden")
    assert ("[app]: unbekannte Schlüssel: foo; gültig: colliculus, enrich_batch, port, "
            "summary_versions, thalamus, update_check" in warning)
    assert "lehnen die Formulare jede Änderung ab" in warning
    assert read_settings(inst).app_error \
        == ("[app]: unknown key(s): foo; valid: colliculus, enrich_batch, port, "
            "summary_versions, thalamus, update_check")
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert read_settings(inst).app_error is None
    assert "lehnen die Formulare jede Änderung ab" not in _page(client).text


@pytest.mark.parametrize("app_table, german, english", [
    ("[app]\nfoo = 1\n",
     "[app]: unbekannte Schlüssel: foo; gültig: colliculus, enrich_batch, port, "
     "summary_versions, thalamus, update_check",
     "[app]: unknown key(s): foo; valid: colliculus, enrich_batch, port, "
     "summary_versions, thalamus, update_check"),
    ("[app]\nport = 80\n", "[app] port muss eine ganze Zahl von 1024 bis 65535 sein",
     "[app] port must be an integer from 1024 to 65535"),
    ("[app]\nenrich_batch = 0\n", "[app] enrich_batch muss eine ganze Zahl von 1 bis 10000 sein",
     "[app] enrich_batch must be an integer from 1 to 10000"),
    ("[app]\nsummary_versions = 0\n",
     "[app] summary_versions muss eine ganze Zahl von 1 bis 100 sein",
     "[app] summary_versions must be an integer from 1 to 100"),
    ("[app]\nthalamus = 1\n", "[app] thalamus muss true oder false sein",
     "[app] thalamus must be a boolean"),
    ("[app]\nupdate_check = \"no\"\n", "[app] update_check muss true oder false sein",
     "[app] update_check must be a boolean"),
    ("[app]\ncolliculus = 1\n", "[app] colliculus muss true oder false sein",
     "[app] colliculus must be a boolean")])
def test_the_app_table_s_error_shows_in_the_page_language(client, inst, app_table, german,
                                                          english):
    inst.config_path.write_text(SOURCE + app_table, encoding="utf-8")
    assert german in " ".join(_warns(_page(client)))
    page = english_page(in_english(client).get(f"{BASE}/settings/sources"))
    assert english in " ".join(_warns(page))


# --- collapsible cards ------------------------------------------------------------------------

CHAT = "Claude"                                    # claude-chat by its name
BACKUP_STATE = "Datenbank, Home-Wiki und Konfiguration"        # the card "Sicherung" has no setup


def test_a_fresh_instance_opens_the_sources_only(client):
    page = _page(client)
    # the cards that fold, on their pages in order; "Instanz" only shows paths
    assert [card["data-card"] for card in page.all("[data-card]")] == CARDS + ["instance"]
    assert _opened(page) == {"sources"}
    assert "Zuerst eine Quelle eintragen" in page.text
    assert _states(page) == {"sources": "keine", "archive": "aus", "tags": "keine",
                             "enrich": "nicht eingerichtet", "author": "kein Autor",
                             "wiki": "keine", "hindsight": "keine",
                             "backup": BACKUP_STATE, "thalamus": "nicht installiert",
                             "colliculus": "nicht installiert"}
    # The head of each card, which shows while it is closed: its title and its state.
    assert [_fold(_card(page, card)).one("summary h3").text for card in CARDS] == [
        "Quellen", "Rohdaten archivieren", "Tags", "Sprachmodell", "Autor", "Wiki", "Hindsight",
        "Sicherung", "Thalamus", "Colliculus"]


def test_a_complete_instance_shows_every_card_closed_with_its_state(client, complete):
    page = _page(client)
    assert _opened(page) == set()
    assert _states(page) == {"sources": CHAT, "archive": "aus", "tags": "2",
                             "enrich": "ExampleLLM", "author": AUTHOR,
                             "wiki": f"{HOME} (Arbeitskopie vorhanden) · veröffentlicht direkt in main",
                             "hindsight": "1 Bank", "backup": BACKUP_STATE,
                             "thalamus": "nicht installiert",
                             "colliculus": "nicht installiert"}


def test_the_state_lines(client, complete):
    inst = complete
    projects = inst.home / "projects"
    projects.mkdir()
    (projects / "s.jsonl").write_text("", encoding="utf-8")
    (inst.secrets_dir / "hindsight-team-key").write_text("made-up\n", encoding="utf-8")
    _edit(inst, 'format = "claude-chat"\n',
          'format = "claude-chat"\n[[sources]]\npath = "projects"\nformat = "claude-code"\n'
          '[[sources]]\npath = "chats"\nformat = "claude-chat"\nname = "chats"\n')
    _edit(inst, 'provider = "wiki"\n', 'provider = "wiki"\nhome = true\n')
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('[hindsight.team]\nurl = "http://h:1"\n'
                 'token_file = "secrets/hindsight-team-key"\n[sinks.team]\n'
                 'provider = "hindsight"\nhindsight = "team"\nbank = "team"\n'
                 '[sinks.teamwiki]\nprovider = "wiki"\nrepo = "wikis/teamwiki"\n')
    (inst.home / "wikis" / "teamwiki").mkdir()
    shutil.rmtree(inst.home / "wikis" / HOME)
    page = _page(client)
    assert read_settings(inst).config_error is None
    states = _states(page)
    # Each source by its name: a default name (the format's) as the format, another one with
    # the format behind it.
    assert states["sources"] == f"{CHAT}, Claude Code, chats · {CHAT}"
    assert states["wiki"] == f"{HOME} (ohne Arbeitskopie) · veröffentlicht direkt in main · 1 weiteres"
    assert states["hindsight"] == "2 Banken"
    (inst.home / "tags.txt").write_text("Not A Slug\n", encoding="utf-8")
    _edit(inst, 'model = "ExampleLLM"\n', "")
    assert _states(_page(client))["tags"] == "Liste ungültig"
    assert _states(_page(client))["enrich"] == "ohne Modell"


def test_state_line_says_denkmodus_aus(client, complete):
    # "Denkmodus aus" while extra_body holds a way of the list, each of its leaves with exactly
    # the way's value; the list is the one thinking_off names, if any (relative to the folder of
    # spine.toml), and one that cannot be read shows nothing.
    inst = complete
    _edit(inst, 'model = "ExampleLLM"\n', 'model = "ExampleLLM"\nextra_body = { chat_template_kwargs '
                                        '= { enable_thinking = false }, top_k = 5 }\n')
    assert _states(_page(client))["enrich"] == "ExampleLLM · Denkmodus aus"
    (inst.secrets_dir / "llm-api-key").unlink()
    assert _states(_page(client))["enrich"] == ("ExampleLLM · Denkmodus aus · Schlüssel nicht "
                                                "gesetzt")
    (inst.secrets_dir / "llm-api-key").write_text("made-up\n", encoding="utf-8")
    _edit(inst, "enable_thinking = false", "enable_thinking = true")
    assert _states(_page(client))["enrich"] == "ExampleLLM"
    (inst.home / "ways.json").write_text('[{"name": "think", "extra_body": {"think": false}}]',
                                         encoding="utf-8")
    _edit(inst, "top_k = 5 }", 'think = false }\nthinking_off = "ways.json"')
    assert _states(_page(client))["enrich"] == "ExampleLLM · Denkmodus aus"
    _edit(inst, '"ways.json"', '"missing.json"')
    assert read_settings(inst).config_error is None
    assert _states(_page(client))["enrich"] == "ExampleLLM"


def test_the_state_lines_never_show_an_address_or_a_secret(client, complete):
    page = _page(client)
    summaries = page.all("summary")
    # "Ändern" and "… hinzufügen" (wiki, bank, source); "Anderer Ordner…"
    # (sources); "Mehr dazu" in every help but the author's, the
    # archive's, the backup's and the companion apps'; what the sink forms share in the help of the page
    # "Ziele"; the folded card "Alles neu zusammenfassen" (no card of CARDS); "Erweitert" in the
    # language model's form, and in the forms of the wiki and of a new one (with pages).
    assert len(summaries) == len(CARDS) + 5 + 1 + len(CARDS) - 5 + 1 + 1 + 1 + 2
    for summary in summaries:
        text = summary.text
        assert "http" not in text and "made-up" not in text and "secrets/" not in text


def test_a_summary_holds_the_title_and_no_control(client, complete):
    # A control inside <summary> is invalid HTML and toggles the card: "Prüfen" stands in the
    # card, the summary holds its title (a heading) and the state line only.
    page = _page(client)
    for summary in page.all("summary"):
        assert summary.all("form, button, a, input, select, textarea") == [], summary
    for card, part in (("sources", "sources"), ("enrich", "enrich"), ("wiki", f"sink-{HOME}"),
                       ("hindsight", "sink-own")):
        check = form(_card(page, card), f"/settings/check/{part}")
        assert check.one("button").text == "Prüfen" and not disabled(check.one("button"))


def _no_file(inst):
    (inst.home / "chats" / "claude-export-1.json").unlink()


def _no_enrich(inst):
    _edit(inst, 'base_url = "http://llm:1"\nmodel = "ExampleLLM"\ntags = "tags.txt"\n'
                'api_key_file = "secrets/llm-api-key"\n', "")
    _edit(inst, "[enrich]\n", "")


@pytest.mark.parametrize("change, card", [
    (lambda inst: shutil.rmtree(inst.home / "chats"), "sources"),           # the path is gone
    (lambda inst: (inst.home / "tags.txt").unlink(), "tags"),               # [enrich] needs it
    (lambda inst: (inst.home / "tags.txt").write_text("Not A Slug\n", encoding="utf-8"),
     "tags"),                                                               # the core refuses it
    (_no_enrich, "enrich"),                                 # tags saved: the language model next
    (lambda inst: inst.config_path.write_text(
        COMPLETE + "[app]\nfoo = 1\n", encoding="utf-8"), "enrich"),       # its [app] form repairs
    (lambda inst: shutil.rmtree(inst.home / "wikis" / HOME), "wiki"),       # no working copy
])
def test_a_card_opens_while_its_setup_misses_something(client, complete, change, card):
    change(complete)
    page = _page(client)
    assert read_settings(complete).config_error is None
    assert _opened(page) == {card}


@pytest.mark.parametrize("change, part, chip", [
    (lambda inst: shutil.rmtree(inst.home / "chats"), "sources", "Ordner fehlt (claude-chat)"),
    (lambda inst: (inst.home / "tags.txt").unlink(), "processing", "Tag-Liste fehlt"),
    (lambda inst: (inst.home / "tags.txt").write_text("Not A Slug\n", encoding="utf-8"),
     "processing", "Tags ungültig"),
    (_no_enrich, "processing", "Sprachmodell fehlt"),
    (lambda inst: inst.config_path.write_text(
        COMPLETE + "[app]\nfoo = 1\n", encoding="utf-8"), "processing", "[app] fehlerhaft"),
    (lambda inst: shutil.rmtree(inst.home / "wikis" / HOME), "sinks", "Arbeitskopie fehlt"),
])
def test_the_tab_chip_names_each_reason(client, complete, change, part, chip):
    # The chip says what the page's card misses, on every page; the other tabs stay plain, and
    # its title keeps the general sentence.
    change(complete)
    assert read_settings(complete).config_error is None
    for shown in PARTS:
        tabs = _page(client, part=shown).one("[role=navigation]")
        assert {p: tabs.one(f'a[href="/settings/{p}"]').chips for p in PARTS} \
            == {p: [chip] if p == part else [] for p in PARTS}
        assert tabs.one("[data-chip]")["title"] == "Braucht Aufmerksamkeit"


def test_one_reason_names_every_source_it_holds(client, inst):
    # Two sources with the same reason make one part of the chip that names both, in the order
    # of spine.toml; another reason is a part of its own, after it.
    inst.config_path.write_text(
        'db = "spine.db"\n'
        '[[sources]]\npath = "a"\nformat = "claude-chat"\nname = "a"\n'
        '[[sources]]\npath = "code"\nformat = "claude-code"\n'
        '[[sources]]\npath = "b"\nformat = "claude-chat"\nname = "b"\n', encoding="utf-8")
    (inst.home / "code").mkdir()
    assert read_settings(inst).config_error is None
    tabs = _page(client, part="sinks").one("[role=navigation]")
    assert tabs.one('a[href="/settings/sources"]').chips \
        == ["Ordner fehlt (a, b) · keine Datei (claude-code)"]


def test_an_emptied_upload_folder_needs_nothing(client, complete):
    # Its format consumes its files (claude-chat: each run removes the files it read), so an
    # empty folder is how every successful run leaves it, not a gap: no card opens, no tab is
    # marked, and its row says "0 Dateien" as plainly as any count. This holds for a path
    # written by hand ("chats") as for the folder of the instance.
    _no_file(complete)
    page = _page(client)
    assert _opened(page) == set()
    tabs = page.one("[role=navigation]")
    assert tabs.one('a[href="/settings/sources"]').chips == []
    [row] = _source_rows(page)
    assert row.chips == ["0 Dateien"]


def test_a_claude_code_folder_without_files_flags_and_says_so(client, inst, tmp_path):
    # claude-code reads its files where Claude Code keeps them and removes none: a folder
    # without a single one of them is likely the wrong folder, so the card opens and the row
    # says what it looked for in red instead of a plain "0 Dateien".
    folder = tmp_path / "projects"
    folder.mkdir()
    inst.config_path.write_text(
        f'db = "spine.db"\n[[sources]]\npath = "{folder}"\nformat = "claude-code"\n',
        encoding="utf-8")
    page = _page(client)
    assert "sources" in _opened(page)
    tabs = page.one("[role=navigation]")
    assert tabs.one('a[href="/settings/sources"]').chips == ["keine Datei (claude-code)"]
    [row] = _source_rows(page)
    pattern = NORMALIZERS["claude-code"].files_glob
    assert row.chips == [f"keine Datei nach dem Muster {pattern}"]
    assert "red" in row.one("[data-chip]")["class"].split()
    # One file of its pattern, and it is a count like any other again.
    (folder / "session.jsonl").write_text("", encoding="utf-8")
    page = _page(client)
    assert "sources" not in _opened(page)
    [row] = _source_rows(page)
    assert row.chips == ["1 Datei"]


def test_a_missing_key_alone_opens_no_card_but_the_state_says_so(client, complete):
    # Keys and tokens are optional in the core (an endpoint without a key, Hindsight without
    # auth, pushes with your own git credentials): "nicht gesetzt" opens nothing, but the state
    # line of the closed card says it, as the row does.
    inst = complete
    for name in ("llm-api-key", f"wiki-{HOME}-token", "hindsight-own-key"):
        (inst.secrets_dir / name).unlink()
    page = _page(client)
    assert _opened(page) == set()
    assert _states(page) == {
        "sources": CHAT, "archive": "aus", "tags": "2",
        "enrich": "ExampleLLM · Schlüssel nicht gesetzt",
        "author": AUTHOR,
        "wiki": f"{HOME} (Arbeitskopie vorhanden) · veröffentlicht direkt in main · Token nicht gesetzt",
        "hindsight": "1 Bank · Schlüssel nicht gesetzt", "backup": BACKUP_STATE,
        "thalamus": "nicht installiert",
                             "colliculus": "nicht installiert"}
    assert "Schlüssel nicht gesetzt" in _card(page, "enrich").chips     # the chip in the row
    # With several, the line names those without one.
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('[hindsight.team]\nurl = "http://h:1"\ntoken_env = "TEAM_KEY"\n'
                 '[sinks.team]\nprovider = "hindsight"\nhindsight = "team"\n'
                 'bank = "team"\n')
    assert _states(_page(client))["hindsight"] == "2 Banken · Schlüssel nicht gesetzt: own"


def test_without_enrich_and_tags_nothing_misses(client, complete):
    # Tags and the language model are optional: neither card opens while both are absent.
    _no_enrich(complete)
    (complete.home / "tags.txt").unlink()
    assert _opened(_page(client)) == set()


def test_a_further_wiki_without_working_copy_opens_the_wiki_card(client, complete):
    # A wiki without a forge takes no token (the core refuses one): it never misses it, and its
    # row shows no token at all.
    _edit(complete, 'provider = "wiki"\n', 'provider = "wiki"\nhome = true\n')
    with complete.config_path.open("a", encoding="utf-8") as fh:
        fh.write('[sinks.teamwiki]\nprovider = "wiki"\nrepo = "wikis/teamwiki"\n')
    page = _page(client)
    assert read_settings(complete).config_error is None
    card = _card(page, "wiki")
    assert _opened(page) == {"wiki"} and "Token" not in _row(card, "teamwiki").text
    assert "Token gesetzt" in _row(card, HOME).chips
    # Without a forge there is nothing to clone: the line says what to do instead.
    assert _infos(card) == [NEXT_LOCAL]
    assert _states(page)["wiki"] == f"{HOME} (Arbeitskopie vorhanden) · veröffentlicht direkt in main · 1 weiteres"
    (complete.home / "wikis" / "teamwiki").mkdir()
    page = _page(client)
    assert _opened(page) == set() and NEXT_LOCAL not in page.text


@pytest.mark.parametrize("text", [COMPLETE + "[enrich]\nmodel = 1\n", COMPLETE + "bogus = 1\n",
                                  "not toml ["])
def test_every_card_opens_while_the_core_rejects_the_file(client, complete, text):
    # Its message may be about any section: when unsure, open.
    complete.config_path.write_text(text, encoding="utf-8")
    page = _page(client)
    assert read_settings(complete).config_error is not None
    assert _opened(page) == set(CARDS)


@pytest.mark.parametrize("url, data, card", [
    ("/settings/sources/add", {"format": "nope", "path": ""}, "sources"),
    ("/settings/tags", {"tags": "Not A Slug\n"}, "tags"),
    ("/settings/enrich", {"base_url": "ftp://llm", "model": "m", "language": "", "api_key": ""},
     "enrich"),
    ("/settings/enrich", {"base_url": "", "model": "", "enrich_batch": "0"}, "enrich"),
    ("/settings/author", {"author": " "}, "author"),
    ("/settings/wiki", {"name": "Bad Name", "original_name": HOME, "web_url": WEB}, "wiki"),
    ("/settings/hindsight", {"name": "Bad Name", "original_name": "own"}, "hindsight"),
])
def test_a_refused_form_opens_its_card(client, complete, url, data, card):
    response = client.post(f"{BASE}{url}", data=data, headers=OWN)
    assert response.status_code == 422
    assert _opened(_parsed(response)) == {card}


@pytest.mark.parametrize("url, data, part", [
    ("/settings/sources/add", {"format": "nope", "path": ""}, "sources"),
    ("/settings/tags", {"tags": "Not A Slug\n"}, "processing"),
    ("/settings/author", {"author": " "}, "sinks"),
    ("/settings/restore", {}, "data"),
])
def test_a_refused_form_shows_the_page_of_its_card(client, complete, url, data, part):
    # Only that page, its tab marked; its run panel returns there.
    response = client.post(f"{BASE}{url}", data=data, headers=OWN)
    assert response.status_code == 422
    page = _parsed(response)
    assert page.one("[data-part]")["data-part"] == part
    assert page.one("[role=navigation] a[aria-current=page]")["href"] == f"/settings/{part}"
    from spine_app.web.run_panel import PAGE_BACK
    assert PAGE_BACK[part] == part


def test_a_too_large_upload_opens_the_sources(client, complete, app):
    app.config["MAX_CONTENT_LENGTH"] = 10
    response = _upload(client, 0, "claude-export-2.json", b"[" + b" " * 100 + b"]", path="chats")
    assert response.status_code == 413
    assert _opened(_parsed(response)) == {"sources"}


@pytest.mark.parametrize("query, card", [
    ("saved=sources", "sources"), ("uploaded=sources", "sources"), ("removed=sources", "sources"),
    ("saved=tags", "tags"), ("saved=enrich", "enrich"), ("removed=enrich", "enrich"),
    ("saved=author", "author"), ("removed=author", "author"),
    ("saved=wiki", "wiki"), ("removed=wiki", "wiki"), ("saved=hindsight", "hindsight"),
    ("removed=hindsight", "hindsight"), ("saved=archive", "archive")])
def test_a_saved_form_opens_its_card(client, complete, query, card):
    assert _opened(_page(client, f"?{query}")) == {card}


@pytest.mark.parametrize("query, cards", [
    ("open=wiki", {"wiki"}), ("open=wiki&open=tags", {"wiki", "tags"}),
    ("open=author", {"author"}),
    ("open=hindsight&saved=tags", {"hindsight", "tags"}), ("open=app", set()),
    ("open=nope", set()), ("open=", set()), ("open=Wiki", set()),
    ("open=%3Cb%3Ezzmark%3C%2Fb%3E", set())])
def test_the_address_opens_the_card_it_names(client, complete, query, cards):
    # A link to a card (#wiki) names it as ?open=wiki as well: the browser never sends the anchor.
    raw = _raw(client, f"?{query}")
    assert _opened(parse(raw)) == cards and "zzmark" not in raw


def test_open_cards_takes_known_cards_only(complete):
    # The page looks up its own card names only; nothing of the address goes into the page.
    from spine_app.web.settings import open_cards
    view = read_settings(complete)
    asked = ["app", "wiki", "<b>zzmark</b>", "", "Tags"]
    assert open_cards(view, {}, {}, asked) == {"wiki"}
    assert open_cards(view, {"enrich": "nein"}, {}, []) == {"enrich"}
    assert open_cards(view, {}, {"wiki": "Gespeichert."}, ["tags"]) == {"wiki", "tags"}


def test_links_to_a_card_open_it(client, complete):
    shutil.rmtree(complete.home / "wikis" / HOME)
    overview = _parsed(client.get(f"{BASE}/"))
    assert overview.all(f'a[href="/settings/sinks?open=wiki#sink-{HOME}"]')       # at its row
    approvals = _parsed(client.get(f"{BASE}/approvals"))
    assert approvals.all('a[href="/settings/sinks?open=hindsight#hindsight"]')


def test_the_wiki_folds_its_form(client, complete):
    page = _page(client)
    closed = [("Ändern", False), ("Wiki hinzufügen", False)]
    assert _forms(_card(page, "wiki")) == closed
    response = _wiki(client, original_name=HOME, name="Bad Name")
    assert response.status_code == 422
    assert _forms(_card(_parsed(response), "wiki")) == [
        ("Ändern", True), ("Wiki hinzufügen", False)]
    response = _wiki(client, name="Bad Name")
    assert response.status_code == 422
    assert _forms(_card(_parsed(response), "wiki")) == [
        ("Ändern", False), ("Wiki hinzufügen", True)]
    response = _wiki(client, original_name=HOME, name=HOME)
    assert response.headers["Location"] == f"/settings/sinks?saved=wiki&item={HOME}#wiki"
    page = _followed(client, response)
    assert _forms(_card(page, "wiki")) == [("Ändern", True), ("Wiki hinzufügen", False)]
    # Without a wiki its form adds one, open: there is nothing else in the card.
    complete.config_path.write_text(SOURCE, encoding="utf-8")
    wiki = _card(_page(client), "wiki")
    assert _forms(wiki) == [("Wiki hinzufügen", True)] and "Kein Home-Wiki." in wiki.text


def test_the_banks_fold_their_forms(client, complete):
    inst = complete
    (inst.secrets_dir / "hindsight-team-key").write_text("made-up\n", encoding="utf-8")
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('[hindsight.team]\nurl = "http://h:1"\n'
                 'token_file = "secrets/hindsight-team-key"\n[sinks.team]\n'
                 'provider = "hindsight"\nhindsight = "team"\nbank = "team"\n')
    closed = [("Ändern", False), ("Ändern", False), ("Bank hinzufügen", False)]
    assert _forms(_card(_page(client), "hindsight")) == closed
    # A refused form opens only itself.
    response = _bank(client, original_name="team", name="Bad Name")
    assert response.status_code == 422
    banks = _card(_parsed(response), "hindsight")
    assert _forms(banks) == [("Ändern", False), ("Ändern", True), ("Bank hinzufügen", False)]
    # The open one is team's.
    assert is_open(_form_of(banks, "team").closest("details"))
    response = _bank(client, name="Bad Name")
    assert response.status_code == 422
    banks = _card(_parsed(response), "hindsight")
    assert _forms(banks) == [("Ändern", False), ("Ändern", False), ("Bank hinzufügen", True)]
    # A saved one opens again (the address names it); a name the page does not have opens none.
    response = _bank(client, original_name="team", name="team", bank="team")
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sinks?saved=hindsight&item=team#hindsight"
    page = _followed(client, response)
    assert _forms(_card(page, "hindsight")) == [
        ("Ändern", False), ("Ändern", True), ("Bank hinzufügen", False)]
    for query in ("saved=hindsight", "saved=hindsight&item=gone", "item=team"):
        assert _forms(_card(_page(client, f"?{query}"), "hindsight")) == closed, query
    # Without a bank the form that adds one is open.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    banks = _card(_page(client), "hindsight")
    assert _forms(banks) == [("Bank hinzufügen", True)] and "Keine Bank." in banks.text


def test_a_refused_form_opens_at_its_message_beside_it(client, complete):
    # A form's action names its place by an anchor, which the browser keeps: the page of a
    # refusal opens there, and the message stands right at the form, said at once
    # (role="alert"), the field it is about marked and pointing at it.
    wiki = _card(_page(client), "wiki")
    assert _form_of(wiki, HOME)["action"] == f"/settings/wiki#sink-{HOME}"
    assert _form_of(wiki)["action"] == "/settings/wiki#wiki-new"
    page = _parsed(_wiki(client, original_name=HOME, name="Bad Name"))
    place = page.one(f"#sink-{HOME}")
    [message] = place.all("[data-note=warn]")
    assert message["role"] == "alert" and message.text.startswith("Ein Ziel behält")
    name = _form_of(place, HOME).one("input[name=name]")
    assert name["aria-invalid"] == "true"
    assert name["aria-describedby"].split() == [message["id"], "wiki-name-help",
                                                f"name-kept-sink-{HOME}"]
    assert page.all(f'[id="{message["id"]}"]') == [message]
    assert message.pos < name.pos
    assert _warns(_card(page, "wiki")) == [message.text]     # once: not at the card's top too
    # The form that adds one has its own place.
    page = _parsed(_wiki(client, name="Bad Name"))
    [message] = page.one("#wiki-new").all("[data-note=warn]")
    assert _form_of(page.one("#wiki-new")).one("input[name=name]")["aria-invalid"] == "true"
    assert page.one(f"#sink-{HOME}").all("[data-note=warn]") == []
    # A form of its own in its card: the language model with "Chats je Aktualisierung".
    page = _parsed(client.post(f"{BASE}/settings/enrich", headers=OWN, data={
        "base_url": "http://llm:1", "model": "m", "enrich_batch": "0"}))
    model = form(page.one("#enrich"), "/settings/enrich")
    assert model["action"] == "/settings/enrich#enrich"
    [message] = page.one("#enrich").all("[data-note=warn]")
    assert message.text == ("Bitte bei „Chats je Aktualisierung“ eine ganze Zahl von 1 bis 10000 "
                            "angeben.")
    assert model.one("input[name=enrich_batch]")["aria-invalid"] == "true"
    assert fields(model)["model"] == "m"                    # the other fields kept
    # A source's row and the form that adds a source.
    assert form(_page(client), "/settings/sources/0/upload")["action"] \
        == "/settings/sources/0/upload#source-0"
    page = _parsed(_add(client, "nope"))
    [message] = page.one("#source-new").all("[data-note=warn]")
    assert message.text == "Bitte eine Quelle wählen."
    assert form(page, "/settings/sources/add").one("select[name=format]")["aria-invalid"] \
        == "true"
    # A form of a card of its own: its message at the card's top, its field marked.
    for path, data, field in (("/settings/tags", {"tags": "Not A Slug"}, "textarea[name=tags]"),
                              ("/settings/author", {"author": " "}, "input[name=author]")):
        page = _parsed(client.post(f"{BASE}{path}", data=data, headers=OWN))
        card = page.one(path.replace("/settings/", "#"))
        [message] = card.all("[data-note=warn]")
        marked = form(card, path).one(field)
        # The author's fields point at their hint too, after the message.
        assert marked["aria-invalid"] == "true"
        assert marked["aria-describedby"].split()[0] == message["id"]
        assert message["role"] == "alert", path
    # A warning that stands on the page anyway is no alert: only a refusal is.
    assert _page(client).all("[role=alert]") == []


# --- the home wiki ----------------------------------------------------------------------------

def test_the_ids_of_the_settings_page_are_unique(client, inst):
    # Several wikis and banks render a form each: an id stays unique on the page, and every
    # aria-describedby points at one element that is there.
    _home_toml(inst)
    assert _wiki(client).status_code == 303
    assert _wiki(client, name="team", web_url=TEAM_WEB).status_code == 303
    assert _bank(client).status_code == 303
    page = _page(client)
    ids = [node["id"] for node in page.all("[id]")]
    assert ids and len(ids) == len(set(ids))
    targets = [node["aria-describedby"] for node in page.all("[aria-describedby]")]
    # 3 wiki forms with their address and language, 2 bank forms, the summaries' language at
    # the home wiki, the author's name and e-mail, the language model's two token limits and
    # its sampling table of two rows of six fields (each also at its help in "Erweitert"), the
    # five page rules of each wiki form with pages (team, wiki, the one that adds; not the
    # home wiki), and the box of the topic pages and the group of what it accepts of each wiki
    # form without working copy (team, wiki, the one that adds)
    assert len(targets) == 14 + 2 + 2 * 6 + 3 * 5 + 3 * 2
    assert sum("tokens_help" in target for target in targets) == 2
    assert sum("advanced_help" in target for target in targets) == 2 * 6
    for target in targets:
        assert all(part in ids for part in target.split()), target


# --- in English -------------------------------------------------------------------------------

def test_settings_frame_renders_in_english(client, inst):
    # The frame of every page: its title, head and tab bar, and what it says on top.
    client = in_english(client)
    page = english_page(client.get(f"{BASE}/settings/sources"))
    assert page.one("title").raw_text == "Sources · Settings · Spine"
    assert page.one("h2").text == "Settings" and page.one("h2").parent.text.startswith("Setup")
    tabs = page.one("[role=navigation]")
    assert tabs["aria-label"] == "Settings pages"
    assert [link.text for link in tabs.all("a")] == ["Sources no source", "Processing", "Sinks",
                                                     "Data & instance"]
    assert tabs.one("[data-chip]")["title"] == "Needs attention"
    assert _infos(page)[0] == (
        "Add a source first A source is a way your chats come in (claude.ai, Claude Code, …). "
        "Once one is added, the overview shows the instance, and “Update now” imports the chats.")
    # Another page links to the Sources page (its own texts are not translated yet).
    page = parse(client.get(f"{BASE}/settings/sinks").get_data(as_text=True))
    assert page.one("title").raw_text == "Sinks · Settings · Spine"
    assert ("A source is a way your chats come in (claude.ai, Claude Code, …); add one under "
            "Sources. Once one is added," in page.text)
    assert page.one('a[href="/settings/sources?open=sources#sources"]', text="Sources")
    # [app] unusable: what the forms refuse, with the link to the language model's form.
    inst.config_path.write_text(SOURCE + '[app]\nenrich_batch = "x"\n', encoding="utf-8")
    page = english_page(client.get(f"{BASE}/settings/sources"))
    assert ("Until then, the forms refuse any change that does not repair [app]. “Chats per "
            "update” (under Language model) sets enrich_batch; anything else in [app] has to be "
            "repaired by hand in the file." in page.text)
    assert page.one('a[href="/settings/processing?open=enrich#enrich"]').text == "Language model"
    # A file that is no TOML locks the forms.
    inst.config_path.write_text("not toml [", encoding="utf-8")
    page = english_page(client.get(f"{BASE}/settings/sources"))
    assert "The forms are locked until the file has been repaired by hand." in page.text
    assert _all_locked(page)
    # The core's coded text, in the page's language, naming the file once.
    assert f"invalid TOML in {inst.config_path}: " in page.text
    assert page.text.count(str(inst.config_path)) == 2     # the message and "File:"


def test_sources_renders_in_english(client, inst, monkeypatch):
    # A fresh instance: no source, no archive; the cards' forms and their help.
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    with inst.config_path.open("a", encoding="utf-8") as config:    # with the console way too
        config.write('\n[app]\nunlock = ["unsupported"]\n')
    client = in_english(client)
    page = english_page(client.get(f"{BASE}/settings/sources"))
    assert page.all("[data-help]")[0].text == (
        "Where your chats come from: each source is a way they come in, and “Update now” on the "
        "overview imports them. “Archive raw data” is for further development and normally stays "
        "off.")
    card = _card(page, "sources")
    assert card.one("h3").text == "Sources" and card.one("[data-state]").text == "none"
    adds = form(card, "/settings/sources/add")
    assert adds.all("label")[0].text.startswith("Source Claude")
    assert adds.one("optgroup")["label"] == "Older formats"
    assert adds.one("details summary").text == "Other folder…"
    assert "Claude Code folder" in adds.one("details").text
    assert adds.one("button[type=submit]").text == "Save"
    # It folds under "Add source", open while there is no source.
    fold = card.one("#source-new")
    assert fold.all("summary")[0].text == "Add source" and fold.has("open")
    help_ = _help(card)
    assert help_.text.startswith(
        "Every source except Claude Code gets its files through “Add files”; the next run "
        "imports them and then deletes them.")
    more = help_.one("summary", text="More").closest("details").text
    for text in ("Claude: Request the export on claude.ai, under Settings ›",
                 "Claude, the second way: a script fetches the chats along with their text",
                 "add the downloaded claude-export-<date>.json through “Add files”.",
                 "Claude Code: Spine reads ~/.claude/projects (on Windows "
                 "%USERPROFILE%\\.claude\\projects; if CLAUDE_CONFIG_DIR is set, its projects "
                 "folder) directly, without copying anything. Claude Code deletes transcripts "
                 "after",
                 "(30 by default, set in ~/.claude/settings.json)",
                 "Older formats (likely to go): ChatGPT: the conversations.json"):
        assert text in more, text
    archive = _card(page, "archive")
    assert archive.one("h3").text == "Archive raw data"
    assert archive.one("[data-state]").text == "off"
    assert archive.one("label").text == "Archive every imported file"
    assert archive.one("button[type=submit]").text == "Save"
    assert ("While the box is unticked, imported uploads do not go into the archive; once "
            "imported, they are gone." in _help(archive).text)
    # With CLAUDE_CONFIG_DIR, the help names its projects folder.
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/cc")
    page = english_page(client.get(f"{BASE}/settings/sources"))
    assert ("Claude Code: Spine reads /cc/projects (the projects folder in CLAUDE_CONFIG_DIR) "
            "directly, without copying anything." in _help(_card(page, "sources")).text)
    # Refused sources.
    for fmt, path, message in (
            ("", "", "Please choose a source."),
            ("claude-chat", "/x", "Only Claude Code can use another folder; the other sources "
                                  "get their files through “Add files”."),
            ("claude-code", NO_USER, f"The folder {NO_USER} cannot be found: the ~ at its start "
                                     "cannot be expanded (no such user, or no home folder).")):
        response = _add(client, fmt, path)
        assert _warns(_card(english_page(response, 422), "sources")) == [message]
    assert _add(client, "claude-chat-export").status_code == 303
    assert _add(client, "claude-chat").status_code == 303
    response = _add(client, "claude-chat")
    assert _warns(_card(english_page(response, 422), "sources")) == [
        "Another source already has the name claude-chat; give this source a name of its own."]
    # The two sources' rows: the export's manifest and the console script.
    assert client.post(f"{BASE}/settings/archive", data={"keep": "on"},
                       headers=OWN).status_code == 303
    page = english_page(client.get(f"{BASE}/settings/sources?saved=archive"))
    export, console = _source_rows(page)
    manifest = form(export, "/settings/sources/0/manifest")
    assert manifest.one("input[type=file]")["aria-label"] == "Manifest file"
    assert manifest.one("button").text == "Upload manifest"
    upload = form(export, "/settings/sources/0/upload")
    assert upload.one("input[type=file]")["aria-label"] == "Files for this source"
    assert upload.one("button").text == "Add files"
    assert ("The downloaded chats: claude-export*.json, conversations*.zip, conversations*.json"
            in upload.text)
    remove = form(export, "/settings/sources/0/remove").one("button")
    assert remove.text == "Remove"
    assert remove["title"] == "Removes the entry from spine.toml; the files stay"
    script = console.one("details.script")
    assert script.one("summary").text == "Script to copy"
    assert script.one("textarea")["aria-label"] == (
        "Script for the browser console of a claude.ai tab you are signed in to")
    assert script.one("button[data-copy]").text == "Copy"
    archive = _card(page, "archive")
    assert archive.one("[data-state]").text == "on" and "under 1 MB" in archive.text
    assert _ok(archive) == ["Saved."]
    # The other confirmations, and a job's refusal at the card, else on top.
    for query, done in (("uploaded=sources", "Uploaded."), ("removed=sources", "Removed.")):
        assert _ok(english_page(client.get(f"{BASE}/settings/sources?{query}"))) == [done]
    card = _card(english_page(client.get(f"{BASE}/settings/sources?saved=sources&error=busy")),
                 "sources")
    assert _warns(card) == ["A run is already in progress."]
    page = english_page(client.get(f"{BASE}/settings/sources?error=home"))
    assert ("The home wiki cannot be set up; logs/app.log says why. The app will try again the "
            "next time it starts." in _warns(page))
    page = english_page(client.get(f"{BASE}/settings/sources?error=homelater"))
    assert ("The home wiki is not set up yet because a run or another action is in progress. The "
            "app sets it up the next time it starts, or you can save here again later."
            in _warns(page))


def test_sources_refusals_render_in_english(app, client, inst, runner, monkeypatch):
    from spine_app.web.settings import sources
    client = in_english(client)
    assert _add(client, "claude-chat-export").status_code == 303
    assert _add(client, "claude-chat").status_code == 303

    def refused(response, status: int = 422) -> list[str]:
        return _warns(_card(english_page(response, status), "sources"))

    assert refused(_upload(client, 0, "notes.json", path=EXPORT)) == [
        "The file does not fit this source: its name must match "
        "claude-export*.json, conversations*.zip, conversations*.json."]
    assert refused(_upload(client, 0, "conversations-1.zip", path="elsewhere")) == [
        "The sources in spine.toml have changed in the meantime. Please reload the page and try "
        "again."]
    response = client.post(f"{BASE}/settings/sources/0/upload", data={"path": EXPORT},
                           content_type="multipart/form-data", headers=OWN)
    assert refused(response) == ["Please choose a file."]
    # A manifest: links with the hint, the entries not shown, and what is no manifest.
    good = _entry("conversations", "conversations-000.zip", _export_url(1))
    bad = _entry("conversations", "conversations-001.zip", "https://evil.example/x", 1)
    page = english_page(_send_manifest(client, 0, _manifest_file(good, bad)))
    card = _card(page, "sources")
    assert ("Stay signed in to claude.ai. The links are valid for 24 hours and often work only "
            "once, so let each download finish; if one fails, request a new export. Then "
            "add the files below." in card.text)
    assert "1 manifest entry was not shown (no claude.ai link)." in card.text
    page = english_page(_send_manifest(client, 0, _manifest_file(bad, bad)))
    assert "2 manifest entries were not shown (no claude.ai link)." in page.text
    for content, message in (
            (b"[]", "This is not a claude.ai export manifest."),
            (_manifest_file(_entry("projects", "projects-000.zip", _export_url(2))),
             "The manifest names no chat files (conversations)."),
            (b" " * (64 * 1024 + 1), "The manifest file is too large.")):
        assert refused(_send_manifest(client, 0, content)) == [message]
    assert _add(client, "chatgpt").status_code == 303
    assert refused(_send_manifest(client, 2, _manifest_file(good), path="knowledge/chatgpt")) == [
        "Only a Claude source takes a manifest."]
    # A name that is taken after the first file of an upload was saved (chatgpt reads exactly
    # conversations.json), a write that fails, and a file too large.
    response = client.post(
        f"{BASE}/settings/sources/2/upload",
        data={"path": "knowledge/chatgpt",
              "file": [(io.BytesIO(b"[]"), "conversations.json") for _ in range(2)]},
        content_type="multipart/form-data", headers=OWN)
    assert refused(response) == [
        "A file named conversations.json is already in the folder, and this source only reads "
        "files matching conversations.json. Already saved: conversations.json."]

    def broken(source, target, length=0):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(sources.shutil, "copyfileobj", broken)
    assert refused(_upload(client, 0, "conversations-1.zip", path=EXPORT)) == [
        "The file cannot be saved: No space left on device"]
    monkeypatch.undo()
    monkeypatch.setitem(app.config, "MAX_CONTENT_LENGTH", 10)
    response = _upload(client, 0, "conversations-2.zip", b"x" * 100, path=EXPORT)
    assert refused(response, 413) == ["The file is too large: the app accepts at most 10 bytes."]
    # "Check" starts its job titled in the language of the request that starts it.
    assert client.post(f"{BASE}/settings/check/sources", headers=OWN).status_code == 303
    job = runner.current()
    assert job.title == "Check: Sources" and job.wait(TIMEOUT)
    assert _run(english_page(client.get(f"{BASE}/settings/sources"))).one("h3").text == \
        "Check: Sources"


def test_processing_renders_in_english(client, inst):
    # The Processing page without tags and language model: its help, both cards, their forms.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    client = in_english(client)
    page = english_page(client.get(f"{BASE}/settings/processing"))
    assert page.one("[data-part=processing] > [data-help]").text == (
        "The language model summarizes each chat and tags it. Each click on “Update "
        "now” does this for as many chats as “Chats per update” says; the rest are not "
        "summarized yet and get their turn with the following clicks. Without a language model, "
        "chats are imported and passed on but not summarized. Save the tags first, then the "
        "language model.")
    card = _card(page, "tags")
    assert card.one("h3").text == "Tags" and card.one("[data-state]").text == "none"
    tags = form(card, "/settings/tags")
    assert tags.one("label").text.startswith("One tag per line, in the instance's tags.txt")
    assert tags.one("textarea")["aria-label"] == (
        "Tags: one tag per line, in the instance's tags.txt")
    assert tags.one("button[type=submit]").text == "Save"
    assert _help(card).text.startswith(
        "One tag per line, as a short name of lowercase letters, digits and -, optionally "
        "followed by a colon and a hint at what belongs to it. For example:")
    assert ("Blank lines and lines starting with # are ignored. Tags are the top level"
            in _help(card).one("summary", text="More").closest("details").text)
    card = _card(page, "enrich")
    assert card.one("h3").text == "Language model"
    assert card.one("[data-state]").text == "not set up"
    assert "Not set up: chats are imported and passed on but not summarized." in card.text
    labels = [label.text for label in form(card, "/settings/enrich").all("label")]
    for label in ("Address (base_url)", "Model", "Key", "Chats per update"):
        assert any(text.startswith(label) for text in labels), label
    assert not any(text.startswith("Language") for text in labels)
    help_ = _help(card)
    assert help_.text.startswith("An endpoint that speaks the OpenAI API (such as LiteLLM or "
                                 "Ollama), at its address http(s)://host[:port][/path]")
    assert 'the tags must be saved first (tags = "tags.txt").' in help_.text
    assert "You choose the language of the summaries at the home wiki (Sinks)." in help_.text
    more = help_.one("summary", text="More").closest("details").text
    for text in ("Chats per update ([app] enrich_batch): at most this many chats one click on "
                 "“Update now” summarizes; the rest are not summarized yet and get their turn "
                 "with the following clicks. That way you decide how much goes to the language model "
                 "at once and how many approvals are open afterwards.",
                 "The key is kept in the instance's secrets/llm-api-key, never in spine.toml",
                 "A new key replaces the old one, including an environment variable",
                 "Thinking: a model that thinks first uses up its output",
                 "once thinking is off, the card says “thinking off” at the top.",
                 "If the model still cuts off answers or its thinking cannot be turned off"):
        assert text in more, text
    # The refusals of both forms; a key typed in is not kept.
    response = _enrich(client, api_key=KEY)
    assert _warns(_card(english_page(response, 422), "enrich")) == [
        "Save the tags first (in the Tags section): without a valid tag file tags.txt, the "
        "core refuses the language model. The key you entered has not been saved; enter it again "
        "the next time you save."]
    response = _enrich(client, enrich_batch="0")
    assert _warns(_card(english_page(response, 422), "enrich")) == [
        "Please enter a whole number from 1 to 10000 for “Chats per update”."]
    [refusal] = _warns(_card(english_page(_tags(client, "Not A Slug\n"), 422), "tags"))
    assert refusal.startswith("The tags cannot be saved like this: Line 1: ")
    # Saved tags, then a language model (state lines with and without a key, thinking off).
    assert _tags(client, TAGS).status_code == 303
    page = english_page(client.get(f"{BASE}/settings/processing?saved=tags"))
    assert _states(page)["tags"] == "2" and _ok(_card(page, "tags")) == ["Saved."]
    _enrich_toml(inst, "m", 'extra_body = { chat_template_kwargs = { enable_thinking = false } }\n')
    page = english_page(client.get(f"{BASE}/settings/processing"))
    assert _states(page)["enrich"] == "m · thinking off · key not set"
    card = _card(page, "enrich")
    assert "http://llm:4000/v1" in card.text and "Language:" not in card.text
    assert card.one("[data-chip]").text == "Key not set"
    assert card.one('button[title^="Removes"]')["title"] == (
        "Removes [enrich] from spine.toml; the key file and the tags stay")
    _edit(inst, 'model = "m"\n', "")
    assert _states(english_page(client.get(f"{BASE}/settings/processing")))["enrich"] == (
        "no model · thinking off · key not set")
    # What a save of the language model says.
    for query, done in (
            ("checking=enrich", "Saved. The language model is being checked now."),
            ("unchecked=enrich", "Saved. The check didn't start because a run or another action "
                                 "is in progress; click “Check” later.")):
        page = english_page(client.get(f"{BASE}/settings/processing?{query}"))
        assert _ok(_card(page, "enrich")) == [done]


def test_the_language_choice_renders_in_english(client, inst):
    # The language of the summaries at the home wiki: its label, hint, an unknown language, a
    # broken pack, the home wiki's own language by hand, and an own packs' folder that is a file.
    _home_toml(inst, 'language = "German"\n', pages=True)
    client = in_english(client)
    changes = ("A change applies to the summaries of new and growing chats; existing summaries "
               "stay as they are.")
    assert _summary_hint(client).text == (
        f"{changes} In the home wiki, README.md, INDEX.md, the year lists and the page headings "
        "are in the new language with the next run; the text of a page follows when the page is "
        "next rebuilt, all pages at once with spine wiki regen --all.")
    _home_toml(inst, 'language = "German"\n', 'language = "en"\n', pages=True)
    copy_pack(_own_packs(inst) / "xx", **{"year.md": None})
    card = _card(english_page(client.get(f"{BASE}/settings/sinks")), "wiki")
    form_ = _summary_form(card)
    select = form_.one("select[name=language]")
    assert select.closest("label").text.startswith("Language of the summaries and the home wiki")
    assert select.one("option[selected]").text == "German (unknown)"
    assert form_.one(f'#{select["aria-describedby"]}').text == changes
    assert _infos(card.one("#summary-language")) == [
        "The home wiki has a language of its own in spine.toml (English); it applies to its "
        "pages instead of this one."]
    assert ("Language of the summaries and the home wiki ([enrich] language): the choice holds "
            "the shipped language packs and those in the folder languages/ next to spine.toml. "
            "The other wikis take it while their language is “as the summaries”."
            ) in _help(card).one("summary", text="More").closest("details").text
    assert "The language pack “xx” is not in the list: year.md is missing" in _warns(card)
    response = _summary_language(client, "zz")
    assert _warns(_card(english_page(response, 422), "wiki").one("#summary-language")) == [
        "[enrich]: language 'zz' is no language pack; available: de, en"]
    inst.config_path.write_text(SOURCE + HOME_WIKI, encoding="utf-8")     # no language model
    response = _summary_language(client, "en")
    assert ("The language model is no longer set up in spine.toml; without it there are no "
            "summaries. Please reload the page.") in _warns(_card(english_page(response, 422),
                                                                   "wiki"))
    shutil.rmtree(_own_packs(inst))
    _own_packs(inst).write_text("", encoding="utf-8")
    card = _card(english_page(client.get(f"{BASE}/settings/sinks")), "wiki")
    assert (f"The folder of your own language packs is broken: {_own_packs(inst)} is a file, "
            "not a folder of language packs") in _warns(card)


def test_the_tag_list_renders_in_english(client, inst):
    # What the Tags card says about the lists: the wikis', descriptions that differ, a tag
    # file named by hand, and why there is no list.
    team = '[sinks.team]\nprovider = "wiki"\nrepo = "wikis/team"\n'
    inst.config_path.write_text(SOURCE + HOME_WIKI + team + '[enrich]\nbase_url = "http://llm:1"\n'
                                'model = "m"\ntags = "mine.txt"\n', encoding="utf-8")
    for name, text in (("tags.txt", TAGS), ("mine.txt", TAGS)):
        (inst.home / name).write_text(text, encoding="utf-8")
    for name, text in (("home", "garden\n"), ("team", "homelab: company servers, VPN\n")):
        (inst.home / "wikis" / name / "_meta").mkdir(parents=True)
        (inst.home / "wikis" / name / "_meta" / "tags.txt").write_text(text, encoding="utf-8")
    client = in_english(client)
    card = _card(english_page(client.get(f"{BASE}/settings/processing")), "tags")
    assert "from wiki home: garden" in card.text and "from wiki team: homelab" in card.text
    assert _infos(card) == [
        "The language model currently reads the tags from mine.txt (set by hand). This field "
        "writes tags.txt; the language model switches to it once you save it with “Use tags "
        "from tags.txt” ticked.",
        "“homelab” is described differently: your list: servers, network · wiki team: company "
        "servers, VPN"]
    enrich = form(english_page(client.get(f"{BASE}/settings/processing")), "/settings/enrich")
    assert enrich.one("input[name=own_tags]").closest("label").text == "Use tags from tags.txt"
    # The home wiki's list invalid, then the own one: the core's message on it in English
    # (processing.tag_message), its reason as the core gives it.
    (inst.home / "wikis" / "home" / "_meta" / "tags.txt").write_text("Not A Slug\n",
                                                                     encoding="utf-8")
    _edit(inst, 'tags = "mine.txt"', 'tags = "tags.txt"')
    page = english_page(client.get(f"{BASE}/settings/processing"))
    assert _states(page)["tags"] == "a wiki's list is invalid"
    [error] = _warns(_card(page, "tags"))
    assert error.startswith("The tag list of the wiki “home” (_meta/tags.txt) is invalid: ")
    assert "'Not A Slug' is not a lowercase slug" in error
    (inst.home / "tags.txt").write_text("Not A Slug\n", encoding="utf-8")
    page = english_page(client.get(f"{BASE}/settings/processing"))
    assert _states(page)["tags"] == "list invalid"
    [error] = _warns(_card(page, "tags"))
    assert error.startswith("Your tag list is invalid: ")
    assert "'Not A Slug' is not a lowercase slug" in error


def test_sinks_renders_in_english(client, complete):
    # Every card of the Sinks page set up: the help, the rows, the forms and their help.
    inst = complete
    team = ('[wikis.team]\nweb_url = "https://gitlab.com/g/team"\n'
            'forge = "gitlab"\n'
            '[sinks.team]\nprovider = "wiki"\nrepo = "wikis/team"\n'
            'wiki = "team"\nlanguage = "en"\n'
            'tags = ["ai", "old"]\n')
    local_wiki = '[sinks.local]\nprovider = "wiki"\nrepo = "wikis/local"\n'
    _edit(inst, 'provider = "wiki"\n', 'provider = "wiki"\nhome = true\n')
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write(team + local_wiki)
    (inst.secrets_dir / f"wiki-{HOME}-token").unlink()
    client = in_english(client)
    page = english_page(client.get(f"{BASE}/settings/sinks"))
    help_ = page.one("[data-part=sinks] > [data-help]")
    assert help_.all("p")[0].text == (
        "Where your chats go: into wikis (the home wiki and others, such as a team wiki) and into "
        "Hindsight banks. Each sink decides which chats it gets; the author applies to all of "
        "them.")
    shared = help_.one("summary", text="What both forms share").closest("details").text
    for text in ('Approval: by me (approval = "manual"): only chats you approve under '
                 "“Approvals” go in;",
                 "Tags (tags): only chats the language model gives a ticked tag go in",
                 "With author (with_author, banks only) adds the name from Author to every "
                 "chat",
                 "Tokens and keys are kept in the instance's secrets/ (a wiki's token in "
                 "secrets/wiki-<name>-token"):
        assert text in shared, text
    # The author.
    card = _card(page, "author")
    assert card.one("h3").text == "Author" and card.one("[data-state]").text == AUTHOR
    author = form(card, "/settings/author")
    name, email = author.all("label")
    assert name.text == "Name" and name.one("input")["placeholder"] == "Jane Doe"
    assert email.text == "E-mail (optional)"
    assert email.one("input")["placeholder"] == "jane@example.org"
    assert author.one(".hint").text.startswith(
        "Shown as the author of every commit Spine makes in a wiki, self-declared and not "
        "checked")
    assert _help(card).text.startswith("The name in the chat files and commits of every wiki, "
                                       "the maintainer of a new wiki, and the name a bank with "
                                       "“with author” adds (author at the top of spine.toml)")
    # The wikis: the state line, the rows with their badges, buttons and notes.
    card = _card(page, "wiki")
    assert card.one("[data-state]").text == (
        f"{HOME} (has working copy) · publishes directly to main · 2 more wikis · token not set: {HOME}, "
        "team")
    home = card.one(f"#sink-{HOME}")
    assert home.one("[data-sink]").all("[data-chip]")[0].text == "home wiki"
    assert "Token not set" in [chip.text for chip in home.all("[data-chip]")]
    assert home.first('button[title^="Removes"]') is None       # it stays with [enrich]
    row = card.one("#sink-team")
    assert row.one('button[title^="Removes"]')["title"] == (
        "Removes the entry from spine.toml; the token file and the working copy stay")
    assert "no working copy" in [chip.text for chip in row.all("[data-chip]")]
    init = form(row, "/settings/wiki/team/init").one("button")
    assert init.text == "Create working copy"
    assert init["title"] == (
        "Clones the repository from GitLab into the working copy (spine wiki init)")
    assert _infos(row)[0] == (
        "Without a working copy, “Update now” does not write to this wiki, and the tags it "
        "brings are missing. The app clones the repository itself on saving; if that fails "
        "(the run says why), “Create working copy” tries again.")
    assert "No longer in the list: old" in row.text
    local = card.one("#sink-local")
    assert [chip.text for chip in local.all("[data-chip]")][:2] == ["local", "no working copy"]
    assert local.one('button[title^="Creates"]')["title"] == (
        "Creates the working copy as a git repository (spine wiki init)")
    assert local.one('button[title^="Removes"]')["title"] == (
        "Removes the entry from spine.toml; the working copy stays")
    assert _infos(local)[0].startswith("Next: “Create working copy” sets it up as a git "
                                       "repository;")
    # The team wiki's form under "Edit", and the one that adds a wiki.
    edit = row.one("summary", text="Edit").closest("details")
    wiki_form = form(edit, "/settings/wiki")
    labels = [label.text for label in wiki_form.all("label")]
    for label in ("Name", "Forge", "Repository address (https)",
                  "Branch", "Language of the wiki",
                  "Token", "Build topic pages", "Approval"):
        assert any(text.startswith(label) for text in labels), label
    assert wiki_form.first("input[name=with_author]") is None      # a bank's box only
    assert wiki_form.first("select[name=mode]") is None            # spine only pushes
    assert options(wiki_form.one("select[name=language]")) == [
        ("", "as the summaries (Deutsch)", False), ("de", "Deutsch", False),
        ("en", "English", True)]
    assert ("After a change of language, README.md, INDEX.md, the year lists and the page "
            "headings are in the new language with the next run. The text of a page follows when "
            "the page is next rebuilt, all pages at once with spine wiki regen --all."
            ) in wiki_form.text
    assert wiki_form.one("button[type=submit]").text == "Save"
    adds = card.one("#wiki-new")
    assert adds.first("summary").text == "Add wiki"
    assert form(adds, "/settings/wiki").one("button[type=submit]").text == "Save"
    assert form(adds, "/settings/wiki").one("input[name=web_url]")["placeholder"] == (
        "https://gitlab.com/group/project")
    help_ = _help(card)
    assert help_.text.startswith("The app creates the home wiki once the language model is set "
                                 "up: the instance's wikis/home")
    assert help_.one("#wiki-name-help").text.startswith("Name: the sink's name in Spine")
    more = help_.one("summary", text="More").closest("details").text
    for text in ("Setup: an additional wiki lives on a forge, Forgejo, GitLab",
                 "Token: on Forgejo, an access token with write access",
                 "GitLab: the first push to an empty project needs a Maintainer",
                 "Publish: Spine writes every change straight into the branch, so the token "
                 "needs push rights there",
                 "Topic pages: whether the wiki uses the language model to write topic pages",
                 "Language of the wiki: that of the topic pages, the README.md, the INDEX.md and "
                 "the year lists. The chat files stay in the language of their summary.",
                 "Several wikis: every additional wiki copies its chat files from the home wiki",
                 "Remove only takes the entry out of spine.toml;",
                 "By hand in spine.toml: other keys of the sink's [sinks.<name>] (such as "
                 "push_attempts or page_prompt) or of its connection; the form leaves them as "
                 "they are.",
                 "Local: a wiki without a forge stays on this computer"):
        assert text in more, text
    # The banks.
    card = _card(page, "hindsight")
    assert card.one("[data-state]").text == "1 bank"
    own = card.one("#sink-own")
    assert "Key set" in [chip.text for chip in own.all("[data-chip]")]
    assert own.one('button[title^="Removes"]')["title"] == (
        "Removes the entry from spine.toml; the key file stays")
    bank_form = form(card.one("#hindsight-new"), "/settings/hindsight")
    assert card.one("#hindsight-new summary").text == "Add bank"
    assert bank_form.one("input[name=name]")["placeholder"] == "personal"
    labels = [label.text for label in bank_form.all("label")]
    for label in ("Name", "Server URL (url)", "Bank", "Content", "Key"):
        assert any(text.startswith(label) for text in labels), label
    assert [option.text for option in bank_form.one("select[name=content]").all("option")] == [
        "whole chats", "summaries"]
    help_ = _help(card)
    assert help_.text.startswith("Content: your own bank is best given whole chats")
    assert help_.one("#bank-name-help").text.startswith("Name: the sink's name in Spine")
    more = help_.one("summary", text="More").closest("details").text
    for text in ('Whole chats (content = "chat"): Hindsight recommends keeping the richest form.',
                 "A sink with summaries or with “Approval: by me” needs a bank of its own.",
                 "Key: the API key of the Hindsight instance, if it requires one;",
                 "Send async (async_sources): the chats of the ticked sources go out last",
                 "(such as timeout)"):
        assert text in more, text
    _edit(inst, local_wiki, "")
    assert _states(english_page(client.get(f"{BASE}/settings/sinks")))["wiki"].startswith(
        f"{HOME} (has working copy) · publishes directly to main · 1 more wiki · ")
    # No bank, two banks with a key unset, no wiki.
    _edit(inst, 'token_file = "secrets/hindsight-own-key"\n',
          'token_file = "secrets/hindsight-own-key"\n[hindsight.two]\nurl = "http://h:1"\n'
          '[sinks.two]\nprovider = "hindsight"\nhindsight = "two"\nbank = "two"\n')
    page = english_page(client.get(f"{BASE}/settings/sinks"))
    assert _states(page)["hindsight"] == "2 banks · key not set: two"
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    page = english_page(client.get(f"{BASE}/settings/sinks"))
    assert _states(page)["wiki"] == "none" and _states(page)["hindsight"] == "none"
    assert ("No home wiki yet. The app creates it once the language model is set up."
            in _card(page, "wiki").text)
    assert "No banks." in _card(page, "hindsight").text


def test_the_tags_of_a_sink_render_in_english(client, inst):
    # The tags at a sink's row (settings.tag_notes) and what their buttons say.
    team = '[sinks.team]\nprovider = "wiki"\nrepo = "wikis/team"\ntags = ["ai", "alt"]\n'
    bank = ('[hindsight.bank]\nurl = "http://h:1"\n[sinks.bank]\n'
            'provider = "hindsight"\nhindsight = "bank"\nbank = "b"\n'
            'tags = ["alt"]\n')
    inst.config_path.write_text(SOURCE + HOME_WIKI + team + bank, encoding="utf-8")
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    (inst.home / "wikis" / "home").mkdir(parents=True)
    (inst.home / "wikis" / "team" / "_meta").mkdir(parents=True)
    (inst.home / "wikis" / "team" / "_meta" / "tags.txt").write_text("ai\nkunden\n",
                                                                     encoding="utf-8")
    client = in_english(client)
    page = english_page(client.get(f"{BASE}/settings/sinks"))
    row = page.one("#sink-team")
    assert "The wiki has tags that your filter leaves out: kunden" in row.text
    take_in = form(row, "/settings/sinks/team/tags/take-in").one("button")
    assert take_in.text == "Add"
    assert take_in["title"] == "Adds these tags to this sink's filter"
    assert "No longer in the list: alt" in row.text
    remove = form(row, "/settings/sinks/team/tags/remove").one("button")
    assert remove.text == "Remove"
    assert remove["title"] == "Takes these tags out of this sink's filter"
    row = page.one("#sink-bank")
    assert "The sink then takes all tags." in row.text
    assert form(row, "/settings/sinks/bank/tags/remove").one("button").text == (
        "Remove (drops the filter)")
    response = client.post(f"{BASE}/settings/sinks/bank/tags/remove", data={"tags": ["alt"]},
                           headers=OWN)
    assert response.headers["Location"] == "/settings/sinks?tags_removed=hindsight#hindsight"
    page = english_page(client.get(f"{BASE}/settings/sinks?tags_removed=hindsight"))
    assert _ok(_card(page, "hindsight")) == ["Tags removed."]
    # A page shown before the change: its tags are stale.
    response = client.post(f"{BASE}/settings/sinks/bank/tags/remove", data={"tags": ["alt"]},
                           headers=OWN)
    assert _warns(_card(english_page(response, 422), "hindsight")) == [
        "The wikis and banks in spine.toml have changed in the meantime. Please reload the page "
        "and try again."]


def test_sinks_refusals_render_in_english(client, inst, runner, monkeypatch):
    from spine_app.web import settings
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    client = in_english(client)

    def refused(response, card: str) -> list[str]:
        return _warns(_card(english_page(response, 422), card))

    assert refused(client.post(f"{BASE}/settings/author", data={"author": " "}, headers=OWN),
                   "author") == [
        "Please enter a name or an e-mail. For no author, use “Remove” (possible as long as no "
        "wiki and no bank with “with author” needs it)."]
    rule = ("The name may only contain lowercase letters, digits and underscores, must start "
            "with a letter, and can be at most 40 characters long.")
    not_kept = ("The token you entered has not been saved; enter it again the next time you "
                "save.")
    assert refused(_wiki(client, name="My Wiki", token=TOKEN), "wiki") == [
        f"{rule} For example: “my_wiki”. {not_kept}"]
    assert refused(_bank(client, name="___"), "hindsight") == [rule]
    assert refused(_wiki(client, forge="gitea"), "wiki") == [
        "Unknown forge: the app sets up wikis with Forgejo, GitHub or GitLab."]
    assert refused(_wiki(client, tags="ai"), "wiki") == [
        "A tag filter needs a valid tag list: save the tags first (in the Tags section)."]
    assert _tags(client, TAGS).status_code == 303
    assert refused(_bank(client, tags="nope"), "hindsight") == [
        "These tags are not in the tag list: nope. Add them in the Tags section first."]
    assert _bank(client, approval="manual").status_code == 303
    assert refused(_bank(client, original_name="own", name="renamed"), "hindsight") == [
        "A sink keeps its name, the one its approvals are kept under. For another name, remove it "
        "and add a new one."]
    assert _wiki(client, name="team").status_code == 303
    assert refused(_bank(client, name="team"), "hindsight") == [
        "The name “team” is already taken: every sink needs a name of its own."]
    # The home wiki stays while there is a language model; a wiki without a forge has no form.
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write(HOME_WIKI + LLM)
    assert refused(client.post(f"{BASE}/settings/wiki/home/remove", headers=OWN), "wiki") == [
        "The home wiki stays: it is the home of your summaries, and the other wikis and the "
        "banks copy from it. If you remove it from spine.toml by hand, the app sets it up again "
        "at the next start."]
    assert refused(_wiki(client, original_name="home", name="home"), "wiki") == [
        "This wiki has no connection: the form sets up wikis with a forge (Forgejo, GitLab or GitHub); "
        "a wiki without a connection is changed by hand in spine.toml."]
    # spine.toml that cannot be written, with a key typed in.
    def broken(path, change):
        raise OSError(13, "Permission denied")

    monkeypatch.setattr(settings, "edit_config", broken)
    assert refused(_bank(client, name="new", api_key=HKEY), "hindsight") == [
        "spine.toml cannot be saved: Permission denied. The key you entered has not been saved; "
        "enter it again the next time you save."]
    monkeypatch.undo()
    # A secret that cannot be written, after spine.toml took the change.
    from spine_app.web.settings import sinks

    def no_secret(instance, name, value):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(sinks, "write_secret", no_secret)
    assert refused(_wiki(client, name="team", original_name="team", token=TOKEN), "wiki") == [
        f"The token cannot be saved: No space left on device. {not_kept}"]
    assert refused(_bank(client, name="own", original_name="own", api_key=HKEY,
                         approval="manual"), "hindsight") == [
        "The key cannot be saved: No space left on device. The key you entered has not been "
        "saved; enter it again the next time you save."]
    # "Create working copy" starts its job titled in the language of the request.
    (inst.home / "wikis").mkdir(exist_ok=True)
    assert client.post(f"{BASE}/settings/wiki/team/init", headers=OWN).status_code == 303
    job = runner.current()
    assert job.title == "Create working copy" and job.wait(TIMEOUT)


@pytest.mark.parametrize("lang, names, text", [
    ("en", ["Forgejo"], "Forgejo"), ("en", ["Forgejo", "GitLab"], "Forgejo or GitLab"),
    ("en", ["A", "B", "C"], "A, B or C"), ("de", ["Forgejo", "GitLab"], "Forgejo oder GitLab")])
def test_either_names_one_choice_alone(app, lang, names, text):
    from spine_app.web.settings.sinks import either
    with in_request(app, lang):
        assert either(names) == text
