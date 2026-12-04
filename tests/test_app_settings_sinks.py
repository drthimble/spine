"""spine_app.web.settings.sinks: the page Ziele. Wikis (local, Forgejo, GitLab) and Hindsight
banks with their connections, the author, what each sink takes and publishes, and the language of
the summaries and of a wiki. Helpers: tests/app_settings_helpers.py."""
import json
import os
import sys
import tomllib

import pytest

flask = pytest.importorskip("flask")
pytest.importorskip("tomlkit")

from spine.config import load_config                            # noqa: E402
from spine.wiki.language import SHIPPED_LANGUAGES               # noqa: E402
from spine_app.app_table import read_app_settings               # noqa: E402
from spine_app.i18n import catalog                              # noqa: E402
from spine_app.queries.settings import read_settings            # noqa: E402
from spine_app.web.run_panel import RUN_HINTS                   # noqa: E402
from spine_app.web.settings.sinks import suggested_name         # noqa: E402
from tests.app_helpers import (BASE, OWN, TIMEOUT, app, client, in_english,  # noqa: E402,F401
                               runner, secret)
from tests.app_html import (Node, disabled, english_page, fields, form, is_open,  # noqa: E402
                            options, parse)
from tests.app_settings_helpers import (CARDS, HKEY, HOME, HOME_WIKI, KEY, LLM,  # noqa: E402,F401
                                        NEEDS_AUTHOR, NEXT_LOCAL, SOURCE, SOURCE_WITHOUT_AUTHOR,
                                        TAGS, TEAM_WEB,
                                        TOKEN, WEB, _bank,
                                        _batch_only, _blank_secret, _card, complete, _edit, _enrich,
                                        _enrich_toml, _followed, _form_of, _forms, _help,
                                        _home_toml, _infos, inst, _lines, _more, _no_thalamus, _ok,
                                        _opened, _own_packs, _page, _parsed, _raw, _refusal, _row,
                                        _run, _states, _summary_form, _summary_hint,
                                        _summary_language, _tags, _text, _warns, _wiki)
from tests.helpers import AUTHOR                                 # noqa: E402
from spine.wiki.settings import read_settings as read_wiki_settings  # noqa: E402
from tests.wiki_helpers import copy_pack, write_wiki_settings   # noqa: E402


# --- the language of the summaries: chosen at the home wiki -----------------------------------

SUMMARY_LANGUAGE = "Sprache der Zusammenfassungen und des Home-Wikis"
SUMMARY_LANGUAGE_HINT = ("Ein Wechsel gilt für die Zusammenfassungen neuer und wachsender Chats; "
                         "bestehende Zusammenfassungen bleiben.")
# Only for a home wiki with pages that follows the summaries' language.
SUMMARY_PAGES_HINT = (
    "Im Home-Wiki stehen README.md, INDEX.md, die Jahreslisten und die Überschriften der Seiten "
    "beim nächsten Lauf in der neuen Sprache; den Text einer Seite schreibt erst ihr nächster "
    "Neubau in der neuen Sprache, alle Seiten auf einmal spine wiki regen --all.")
HOME_OVERRIDE = ("Das Home-Wiki hat in der spine.toml eine eigene Sprache (English); sie gilt für "
                 "seine Seiten statt dieser.")


def _language_select(client) -> Node:
    return _summary_form(_page(client, part="sinks")).one("select[name=language]")


def test_the_summary_language_is_chosen_at_the_home_wiki_s_row(client, inst):
    _home_toml(inst)
    card = _card(_page(client, part="sinks"), "wiki")
    form_ = _summary_form(card)
    assert form_.closest(".sink-item")["id"] == "sink-home"         # the home wiki's place
    assert form_.one("select[name=language]").closest("label").text.startswith(SUMMARY_LANGUAGE)
    assert form_["action"] == "/settings/summary-language#summary-language"
    assert form_.one("button[type=submit]").text == "Speichern"


def test_the_summary_language_folds_under_change_like_the_other_rows(client, inst):
    # Closed at first, as every wiki's form; open once saved or refused.
    _home_toml(inst)
    card = _card(_page(client, part="sinks"), "wiki")
    fold = _summary_form(card).closest("details")
    assert fold.one("summary").text == "Ändern" and not is_open(fold)
    assert fold.closest(".sink-item")["id"] == "sink-home"
    response = _summary_language(client, "en")
    assert response.headers["Location"] == "/settings/sinks?saved=wiki&item=home#wiki"
    page = _page(client, "?saved=wiki&item=home", part="sinks")
    assert is_open(_summary_form(page).closest("details"))
    response = _summary_language(client, "zz")
    assert response.status_code == 422
    assert is_open(_summary_form(_parsed(response)).closest("details"))
    # A home wiki with a forge (by hand) has one fold for both forms.
    _enrich_toml(inst, "m")
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write(HOME_FORGE)
    card = _card(_page(client, part="sinks"), "wiki")
    home = card.one("#sink-home")
    assert len(home.all("details.edit")) == 1
    assert _summary_form(home).closest("details") is _form_of(card, "home").closest("details")


def test_the_language_is_a_choice_of_the_packs(client, inst):
    _home_toml(inst)
    french = (SHIPPED_LANGUAGES / "en" / "pack.toml").read_text(encoding="utf-8").replace(
        'name = "English"', 'name = "Français"')
    copy_pack(_own_packs(inst) / "fr", **{"pack.toml": french})
    select = _language_select(client)
    assert [(option["value"], option.text) for option in select.all("option")] == [
        ("de", "Deutsch"), ("en", "English"), ("fr", "Français")]
    assert select.one("option[selected]")["value"] == "de"          # none written: the default


def test_saving_a_language_writes_its_id_into_enrich(client, inst):
    _home_toml(inst, 'timeout = 99\n')
    response = _summary_language(client, "en")
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sinks?saved=wiki&item=home#wiki"
    config = load_config(inst.config_path)
    assert config.enrich.language == "en" and config.enrich.timeout == 99
    assert config.sinks["home"].language is None                    # the home wiki follows it
    assert inst.config_path.read_text(encoding="utf-8").count("language") == 1
    assert _language_select(client).one("option[selected]")["value"] == "en"
    assert _ok(_card(_page(client, "?saved=wiki", part="sinks"), "wiki")) == ["Gespeichert."]


def test_a_language_outside_the_packs_shows_as_unknown_and_saving_repairs_it(client, inst):
    # A language the core knows no pack of (written by hand): the select shows it as unknown,
    # beside the core's config error; a save with a pack's id repairs [enrich].
    _home_toml(inst, 'language = "German"\n')
    page = _page(client, part="sinks")
    select = _summary_form(page).one("select[name=language]")
    assert [option["value"] for option in select.all("option")] == ["de", "en", "German"]
    assert select.one("option[selected]").text == "German (unbekannt)"
    assert "[enrich]: Sprache 'German' ist kein Sprachpaket; vorhanden: de, en" in page.text
    # A value outside the packs is refused by the core with its text, and nothing is written.
    before = inst.config_path.read_bytes()
    response = _summary_language(client, "zz")
    assert response.status_code == 422
    refused_ = _parsed(response)
    [message] = _warns(_card(refused_, "wiki").one("#summary-language"))
    assert "Sprache 'zz' ist kein Sprachpaket" in message
    select = _summary_form(refused_).one("select[name=language]")
    assert select.one("option[selected]")["value"] == "zz"            # as sent, marked
    assert select["aria-invalid"] == "true"
    assert inst.config_path.read_bytes() == before
    assert _summary_language(client, "de").status_code == 303
    assert load_config(inst.config_path).enrich.language == "de"


@pytest.mark.parametrize("pages, own, hint", [
    (False, "", SUMMARY_LANGUAGE_HINT),                     # as the app sets it up: no pages
    (False, 'language = "en"\n', SUMMARY_LANGUAGE_HINT),
    (True, "", f"{SUMMARY_LANGUAGE_HINT} {SUMMARY_PAGES_HINT}"),
    (True, 'language = "en"\n', SUMMARY_LANGUAGE_HINT),     # its pages follow its own language
])
def test_the_summary_language_says_what_changes_when(client, inst, pages, own, hint):
    # The hint names its subject; the home wiki's files only where they follow the choice.
    _home_toml(inst, home=own, pages=pages)
    assert _summary_hint(client).text == hint


def test_without_a_language_model_there_is_no_summary_language(client, inst):
    # No [enrich]: no summaries, no form (the default de applies); a post anyway writes nothing.
    inst.config_path.write_text(SOURCE + HOME_WIKI, encoding="utf-8")
    assert _summary_form(_page(client, part="sinks")) is None
    before = inst.config_path.read_bytes()
    response = _summary_language(client, "en")
    assert response.status_code == 422
    assert _warns(_card(_parsed(response), "wiki")) == [
        "Das Sprachmodell ist in der spine.toml nicht mehr eingerichtet; ohne es gibt es keine "
        "Zusammenfassungen. Bitte die Seite neu laden."]
    assert inst.config_path.read_bytes() == before


@pytest.mark.parametrize("pages, own, said", [
    (True, 'language = "en"\n', [HOME_OVERRIDE]),
    (False, 'language = "en"\n', []),          # without pages its own language does nothing
    (True, "", []),
])
def test_a_home_wiki_language_by_hand_is_said_and_kept(client, inst, pages, own, said):
    # The home wiki's own language (by hand) wins for its pages: the row says so, and saving
    # the summaries' language leaves it.
    _home_toml(inst, home=own, pages=pages)
    card = _card(_page(client, part="sinks"), "wiki")
    assert _infos(card.one("#summary-language")) == said
    assert _summary_language(client, "de").status_code == 303
    assert load_config(inst.config_path).sinks["home"].language == ("en" if own else None)


HOME_FORGE = ('[wikis.home]\nweb_url = "https://forgejo.example/me/home"\n'
              'forge = "forgejo"\n[sinks.home]\nprovider = "wiki"\n'
              'repo = "wikis/home"\nhome = true\nwiki = "home"\nlanguage = "en"\n')
TEAM = ('[wikis.team]\nweb_url = "https://forgejo.example/me/team"\n'
        'forge = "forgejo"\n[sinks.team]\nprovider = "wiki"\n'
        'repo = "wikis/team"\nwiki = "team"\n')


def test_the_home_wiki_s_form_has_no_language_of_its_own(client, inst):
    # The summaries' language is set once, at the home wiki's row: the home wiki's own form
    # (a forge and pages, by hand) has no language, and saving it keeps one set by hand.
    # Another wiki keeps its own.
    _enrich_toml(inst, "m")
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write(HOME_FORGE + TEAM)
    card = _card(_page(client, part="sinks"), "wiki")
    assert _form_of(card, "home").first("select[name=language]") is None
    assert _form_of(card, "team").first("select[name=language]") is not None
    assert _form_of(card).first("select[name=language]") is not None     # the one that adds
    sent = fields(_form_of(card, "home"))
    assert "language" not in sent
    response = client.post(f"{BASE}/settings/wiki", data=sent, headers=OWN)
    assert response.status_code == 303, _warns(_parsed(response))
    assert load_config(inst.config_path).sinks["home"].language == "en"


def test_without_a_language_model_the_only_wiki_keeps_its_language(client, inst):
    # No [enrich]: no choice at the row, so the wiki's own form keeps its language.
    inst.config_path.write_text(SOURCE + HOME_FORGE, encoding="utf-8")
    card = _card(_page(client, part="sinks"), "wiki")
    assert _summary_form(card) is None
    assert _form_of(card, "home").first("select[name=language]") is not None


def test_a_broken_pack_is_named_once(client, inst):
    # At the wikis, beside the language's choice; no longer at the language model.
    _home_toml(inst)
    copy_pack(_own_packs(inst) / "xx", **{"year.md": None})
    page = _page(client)
    broken = "Das Sprachpaket „xx“ fehlt in der Auswahl: year.md is missing"
    assert [text for text in _warns(page) if text == broken] == [broken]
    assert broken in _warns(_card(page, "wiki"))
    assert [option["value"] for option in _language_select(client).all("option")] == ["de", "en"]


def test_an_own_packs_folder_that_is_a_file_is_named_as_the_folder(client, inst):
    # languages/ a file: no pack can be used, and the page names the folder, not a pack.
    _own_packs(inst).write_text("", encoding="utf-8")
    card = _card(_page(client, part="sinks"), "wiki")
    assert _warns(card) == [f"Der Ordner der eigenen Sprachpakete ist kaputt: {_own_packs(inst)} "
                            "is a file, not a folder of language packs"]


def test_an_own_packs_folder_that_cannot_be_read_is_named_as_the_folder(client, inst):
    # The page does not fail: it names the folder with the OS's reason, as for a file there.
    own = _own_packs(inst)
    copy_pack(own / "fr")
    own.chmod(0)
    try:
        if os.access(own, os.R_OK):
            pytest.skip("the folder stays readable here (root, or no POSIX modes)")
        card = _card(_page(client, part="sinks"), "wiki")
    finally:
        own.chmod(0o755)
    assert _warns(card) == [f"Der Ordner der eigenen Sprachpakete ist kaputt: {own}: "
                            "Permission denied"]


@pytest.mark.parametrize("written", ["25.0", "true", '"25"'])
def test_a_batch_size_of_another_type_is_repaired(client, inst, written):
    inst.config_path.write_text(SOURCE + f"[app]\nenrich_batch = {written}\n", encoding="utf-8")
    assert _batch_only(client, "25").status_code == 303
    assert read_app_settings(inst.config_path).error is None


def test_the_form_repairs_a_broken_batch_size(client, inst):
    # [app] the app cannot use refuses every other change; the form of the language model
    # writes the batch size it shows (the default then) and so repairs it.
    inst.config_path.write_text(SOURCE + '[app]\nenrich_batch = "x"\n', encoding="utf-8")
    page = _page(client)
    assert fields(form(_card(page, "enrich"), "/settings/enrich"))["enrich_batch"] == "25"
    assert _batch_only(client, "25").status_code == 303
    assert read_app_settings(inst.config_path).error is None


def test_the_hints_point_at_the_check_and_at_help_that_names_both_keys(client, inst):
    # The run panel's hint for answers cut off at max_output_tokens sends to "Prüfen" of
    # "Sprachmodell"; the one of a check that finds no way to turn the thinking off sends to the
    # help of "Sprachmodell": that help says what "Prüfen" does and when it runs by itself, and
    # names the keys to set by hand, as docs/enrichment.md does.
    hints = {name: catalog("de").t(key, raise_to=0) for name, key in RUN_HINTS.items()}
    assert "Beim Sprachmodell auf „Prüfen“" in hints["enrich.answer_cut"]
    assert "Hilfe beim Sprachmodell" in hints["check.thinking.forced"]
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    help_ = _help(_card(_page(client), "enrich")).text
    assert "Ein Modell, das zuerst nachdenkt" in help_
    assert ("schaltet „Prüfen“ den Denkmodus ab (in extra_body) oder erhöht die "
            "Ausgabegrenze") in help_
    assert "„Prüfen“ läuft von selbst, wenn man hier ein Modell einrichtet oder wechselt." in help_
    assert "Ein neues Modell bekommt seine eigene Einstellung" in help_
    assert "Wer das Denken will, drückt nicht auf „Prüfen“" in help_
    assert ("hilft unter „Erweitert“ ein höheres max_output_tokens und dafür ein "
            "kleineres max_input_tokens") in help_
    assert "in extra_body oder in einer eigenen Liste der Wege (thinking_off)" in help_
    assert "Abgeschnittene Antworten:" not in help_          # the paragraph it replaces


# --- Wiki (Forgejo) and Hindsight -------------------------------------------------------------

CLONE_URL = WEB + ".git"
NEXT_INIT = ("Ohne Arbeitskopie schreibt „Jetzt aktualisieren“ nicht in dieses Wiki, und die Tags, "
             "die es mitbringt, fehlen. Die App klont das Repository beim Speichern selbst; "
             "schlägt das fehl (der Lauf sagt, warum), versucht es „Arbeitskopie anlegen“ "
             "erneut.")


def test_wiki_saved_with_forge_and_token_file(client, inst):
    inst.config_path.write_text("# mine\n" + SOURCE, encoding="utf-8")
    card = _card(_page(client), "wiki")
    assert "Kein Home-Wiki" in card.text and "leeres Repository" in _more(card).text
    response = _wiki(client, token=TOKEN)
    assert response.status_code == 303
    # Without its working copy, the save clones it (test_saving_a_wiki_without_working_copy_…).
    assert response.headers["Location"] == "/settings/sinks?cloning=wiki&item=wiki#wiki"
    sink = load_config(inst.config_path).sinks["wiki"]                # the default name
    assert (sink.provider, sink.forge, sink.web_url, sink.branch) == (
        "wiki", "forgejo", WEB, "main")
    assert sink.repo == str(inst.home / "wikis" / "wiki") and sink.language is None
    assert sink.token_file == str(inst.secrets_dir / "wiki-wiki-token")
    text = inst.config_path.read_text(encoding="utf-8")
    assert text.startswith("# mine\n")
    assert 'repo = "wikis/wiki"' in text and 'token_file = "secrets/wiki-wiki-token"' in text
    token_file = inst.secrets_dir / "wiki-wiki-token"
    assert token_file.read_text(encoding="utf-8") == TOKEN + "\n"
    if sys.platform != "win32":
        assert token_file.stat().st_mode & 0o777 == 0o600
    card = _card(_page(client), "wiki")
    row, edit = _row(card, "wiki"), _form_of(card, "wiki")
    assert "Token gesetzt" in row.chips and "ohne Arbeitskopie" in row.chips
    assert fields(edit)["web_url"] == WEB and WEB in row.text
    assert _blank_secret(edit.one("input[name=token]"))
    # Edit: hand-made keys stay, a blank token keeps the one that is set.
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write("push_attempts = 5\n")
    assert _wiki(client, original_name="wiki", name="wiki", branch="dev").status_code == 303
    sink = load_config(inst.config_path).sinks["wiki"]
    assert sink.branch == "dev" and sink.push_attempts == 5
    assert sink.token_file == str(token_file)
    assert token_file.read_text(encoding="utf-8") == TOKEN + "\n"
    # A new wiki's name of the wrong form, or one another sink has, is refused at the form.
    assert _bank(client).status_code == 303
    before = inst.config_path.read_bytes()
    for name, message in (("Mein Wiki", "Kleinbuchstaben"), ("own", "schon vergeben")):
        response = _wiki(client, name=name)
        assert response.status_code == 422, name
        card = _card(_parsed(response), "wiki")
        assert message in " ".join(_warns(card)) and fields(_form_of(card))["name"] == name
    # A wiki that exists keeps its name: another one is refused, its form shows its own.
    for name in ("Mein Wiki", "own", "mine"):
        response = _wiki(client, original_name="wiki", name=name)
        assert response.status_code == 422, name
        card = _card(_parsed(response), "wiki")
        assert "behält seinen Namen" in " ".join(_warns(card))
        assert fields(_form_of(card, "wiki"))["name"] == "wiki"
    assert inst.config_path.read_bytes() == before


def test_wiki_init_button_runs_wiki_init(client, inst, runner):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert NEXT_INIT not in _page(client).text                      # no wiki yet
    response = client.post(f"{BASE}/settings/wiki/team_wiki/init", headers=OWN)
    assert response.status_code == 422
    assert "inzwischen geändert" in _text(response)
    assert runner.current() is None
    assert _wiki(client, name="team_wiki").status_code == 303
    assert runner.current().wait(TIMEOUT)            # the clone the save started (fake: no copy)
    card = _card(_page(client), "wiki")
    row = _row(card, "team_wiki")
    init = form(row, "/settings/wiki/team_wiki/init").one("button")
    assert init.text == "Arbeitskopie anlegen" and not disabled(init)
    assert "ohne Arbeitskopie" in row.chips
    # Without a working copy, cloning is the next step: a line says so.
    assert _infos(card) == [NEXT_INIT]
    form(row, "/settings/check/sink-team_wiki")                       # "Prüfen" of the wiki
    response = client.post(f"{BASE}/settings/wiki/team_wiki/init", data={"init_pages": "on"},
                           headers=OWN)
    assert response.status_code == 303 and response.headers["Location"] == "/settings/sinks"
    job = runner.current()
    assert job is not None and job.title == "Arbeitskopie anlegen"
    assert job.wait(TIMEOUT)
    argv = ["wiki", "init", "--sink", "team_wiki", "--pages", "yes",
            "--config", str(inst.config_path.resolve())]
    assert "argv " + json.dumps(argv) in job.tail(100)
    write_wiki_settings(inst.home / "wikis" / "team_wiki")      # as the init leaves it
    page = _page(client)
    assert "Arbeitskopie vorhanden" in _row(_card(page, "wiki"), "team_wiki").chips
    assert page.all('form[action*="/init"]') == []
    assert NEXT_INIT not in page.text
    assert _run(page).one("h3").text == "Arbeitskopie anlegen"     # the job in the run panel


# --- the working copy, cloned on saving ---------------------------------------------------------

CLONING = ("Gespeichert. Die Arbeitskopie wird jetzt angelegt (spine wiki init); was dabei "
           "geschieht, zeigt der Lauf.")
NOT_CLONED = ("Gespeichert. Die Arbeitskopie legt die App nicht von selbst an, weil gerade ein "
              "Lauf oder eine andere Aktion läuft; drück später auf „Arbeitskopie anlegen“.")


def test_saving_a_wiki_without_working_copy_clones_it(client, inst, runner):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    response = _wiki(client, name="team")
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sinks?cloning=wiki&item=team#wiki"
    job = runner.current()
    assert job is not None and job.title == "Arbeitskopie anlegen"
    assert job.wait(TIMEOUT)
    argv = ["wiki", "init", "--sink", "team", "--pages", "yes",
            "--config", str(inst.config_path.resolve())]
    assert "argv " + json.dumps(argv) in job.tail(100)
    page = _page(client, "?cloning=wiki&item=team")
    assert _ok(_card(page, "wiki")) == [CLONING]
    assert _run(page).one("h3").text == "Arbeitskopie anlegen"     # the job in the run panel


def test_saving_a_wiki_with_its_working_copy_clones_nothing(client, inst, runner):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _wiki(client, name="team").status_code == 303
    assert runner.current().wait(TIMEOUT)
    (inst.home / "wikis" / "team").mkdir(parents=True)
    count = (inst.home / "fake.count").read_text()
    response = _wiki(client, name="team", original_name="team", branch="dev")
    assert response.headers["Location"] == "/settings/sinks?saved=wiki&item=team#wiki"
    assert (inst.home / "fake.count").read_text() == count             # no second run


def test_a_failed_clone_leaves_the_button_to_try_again(client, inst, runner):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    (inst.home / "fake.json").write_text(
        '[{"lines": ["fatal: repository not found"], "rc": 1}]', encoding="utf-8")
    assert _wiki(client, name="team").status_code == 303
    job = runner.current()
    assert job.wait(TIMEOUT)
    page = _page(client)
    card = _card(page, "wiki")
    row = _row(card, "team")
    assert "ohne Arbeitskopie" in row.chips
    retry = form(row, "/settings/wiki/team/init").one("button")
    assert retry.text == "Arbeitskopie anlegen" and not disabled(retry)
    assert _infos(card) == [NEXT_INIT]
    assert "fatal: repository not found" in _run(page).text
    # Saving again tries again.
    response = _wiki(client, name="team", original_name="team")
    assert response.headers["Location"] == "/settings/sinks?cloning=wiki&item=team#wiki"
    assert runner.current() is not job and runner.current().wait(TIMEOUT)


def test_a_busy_runner_saves_the_wiki_and_says_to_clone_later(client, inst, runner):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    with runner.hold("backup"):
        response = _wiki(client, name="team")
    assert response.headers["Location"] == "/settings/sinks?not_cloned=wiki&item=team#wiki"
    assert "team" in load_config(inst.config_path).sinks
    assert runner.current() is None
    assert _ok(_card(_page(client, "?not_cloned=wiki&item=team"), "wiki")) == [NOT_CLONED]


# --- the language of a wiki: a choice of the language packs -----------------------------------

def _wiki_language(client, name: str = "wiki") -> Node | None:
    """The language select of the form of the wiki `name` ("" the one that adds a wiki)."""
    return _form_of(_card(_page(client, part="sinks"), "wiki"), name).first(
        "select[name=language]")


def test_the_wiki_language_offers_same_as_the_summaries_first(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _wiki(client).status_code == 303
    for name in ("wiki", ""):                               # "Ändern" and the one that adds
        assert options(_wiki_language(client, name)) == [
            ("", "wie die Zusammenfassung (Deutsch)", True), ("de", "Deutsch", False),
            ("en", "English", False)]
    # The summaries' language is [enrich] language, named by its pack.
    _enrich_toml(inst, "m", 'language = "en"\n')
    # _enrich_toml writes spine.toml anew: the wiki goes back in, beside the home wiki (whose
    # form has no language with a language model), to show its form.
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write(HOME_WIKI + f'[wikis.wiki]\nweb_url = "{WEB}"\n'
                 f'forge = "forgejo"\n[sinks.wiki]\nprovider = "wiki"\n'
                 f'repo = "wikis/wiki"\nwiki = "wiki"\n')
    assert options(_wiki_language(client))[0] == ("", "wie die Zusammenfassung (English)", True)


def test_the_summaries_language_outside_the_packs_is_named_by_its_id(client, inst):
    # No pack of that id (written by hand): the first choice names the id as written.
    _enrich_toml(inst, "m", 'language = "German"\n')
    assert options(_wiki_language(client, ""))[0] == (
        "", "wie die Zusammenfassung (German)", True)


def test_saving_a_wiki_language_writes_its_id_and_same_removes_it(client, inst):
    # The form writes the wiki's `language`; "as the summaries" takes the key out.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _wiki(client, language="en").status_code == 303
    assert load_config(inst.config_path).sinks["wiki"].language == "en"
    assert fields(_form_of(_card(_page(client), "wiki"), "wiki"))["language"] == "en"
    assert _wiki(client, original_name="wiki", language="").status_code == 303
    assert load_config(inst.config_path).sinks["wiki"].language is None
    assert "language" not in inst.config_path.read_text(encoding="utf-8")
    assert fields(_form_of(_card(_page(client), "wiki"), "wiki"))["language"] == ""


def test_a_wiki_language_outside_the_packs_is_refused(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _wiki(client).status_code == 303
    before = inst.config_path.read_bytes()
    response = _wiki(client, original_name="wiki", language="xx")
    assert response.status_code == 422
    assert ("[sinks.wiki]: Sprache 'xx' ist kein Sprachpaket; vorhanden: de, en"
            in " ".join(_warns(_card(_parsed(response), "wiki"))))
    assert inst.config_path.read_bytes() == before


def test_a_wiki_language_outside_the_packs_shows_as_unknown(client, inst):
    inst.config_path.write_text(SOURCE + f'[wikis.wiki]\nweb_url = "{WEB}"\n'
                                         'forge = "forgejo"\n'
                                         '[sinks.wiki]\nprovider = "wiki"\nrepo = "wikis/wiki"\n'
                                         'wiki = "wiki"\nlanguage = "English"\n',
                                encoding="utf-8")
    assert options(_wiki_language(client))[1:] == [
        ("de", "Deutsch", False), ("en", "English", False),
        ("English", "English (unbekannt)", True)]


def test_a_wiki_without_pages_shows_no_language_and_keeps_it(client, inst):
    # Its _meta/wiki.toml says this instance builds no pages (pages = false).
    inst.config_path.write_text(SOURCE + f'[wikis.wiki]\nweb_url = "{WEB}"\n'
                                         'forge = "forgejo"\n'
                                         '[sinks.wiki]\nprovider = "wiki"\nrepo = "wikis/wiki"\n'
                                         'wiki = "wiki"\nlanguage = "en"\n', encoding="utf-8")
    write_wiki_settings(inst.home / "wikis" / "wiki", pages=False)
    form_ = _form_of(_card(_page(client), "wiki"), "wiki")
    assert form_.first("select[name=language]") is None
    sent = fields(form_)                                    # what the page sends: no language
    assert "language" not in sent
    response = client.post(f"{BASE}/settings/wiki", data=sent, headers=OWN)
    assert response.status_code == 303
    assert load_config(inst.config_path).sinks["wiki"].language == "en"
    # A refused form without the field still shows none, and the language stays as stored.
    response = client.post(f"{BASE}/settings/wiki", headers=OWN,
                           data=sent | {"name": "Mein Wiki"})
    assert response.status_code == 422
    refused = _form_of(_card(_parsed(response), "wiki"), "wiki")
    assert refused.first("select[name=language]") is None
    assert load_config(inst.config_path).sinks["wiki"].language == "en"


def test_the_wiki_language_says_what_changes_when(client, inst):
    # The hint stands right after the field, which points at it; each form has its own.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _wiki(client).status_code == 303
    card = _card(_page(client, part="sinks"), "wiki")
    for name in ("wiki", ""):
        select = _form_of(card, name).one("select[name=language]")
        hint = card.one(f'#{select["aria-describedby"]}')
        assert hint.text == (
            "Nach einem Wechsel der Sprache stehen README.md, INDEX.md, die Jahreslisten und die "
            "Überschriften der Seiten beim nächsten Lauf in der neuen Sprache. Den Text einer "
            "Seite schreibt erst ihr nächster Neubau in der neuen Sprache, alle Seiten auf einmal "
            "spine wiki regen --all.")
        fields_ = [child for child in select.closest("fieldset").children
                   if isinstance(child, Node)]
        assert fields_[fields_.index(select.closest("label")) + 1] is hint


def test_a_broken_pack_is_named_at_the_wikis(client, inst):
    copy_pack(_own_packs(inst) / "xx", **{"year.md": None})
    card = _card(_page(client, part="sinks"), "wiki")
    assert _warns(card) == ["Das Sprachpaket „xx“ fehlt in der Auswahl: year.md is missing"]


def test_the_name_of_a_sink_is_explained(client, inst):
    # "Name" is the sink's name in Spine, not the repository's (or the bank's): the help says so,
    # and every name field points at it for a screen reader.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _bank(client).status_code == 303                 # a bank: its form "Ändern" as well
    page = _page(client)
    wiki, banks = _card(page, "wiki"), _card(page, "hindsight")
    assert wiki.one("#wiki-name-help").text.startswith(
        "Name: der Name des Ziels in Spine (frei wählbar, etwa wiki), nicht der Name des "
        "Repositorys.")
    named = wiki.all('[aria-describedby="wiki-name-help"]')
    assert [(n["name"], n.closest("form") is _form_of(wiki)) for n in named] == [("name", True)]
    assert banks.one("#bank-name-help").text.startswith(
        "Name: der Name des Ziels in Spine (frei wählbar, etwa eigene), nicht der Name der Bank "
        "in Hindsight.")
    named = banks.all('[aria-describedby~="bank-name-help"]')      # "Ändern" and the new one
    assert [n.closest("form") for n in named] == [_form_of(banks, "own"), _form_of(banks)]
    assert all(n["name"] == "name" for n in named)
    # A sink that exists keeps its name: read-only, with the hint that says so, at "Ändern"
    # only, right after its name field.
    kept = banks.one("#name-kept-sink-own")
    assert kept.text == NAME_KEPT
    assert kept.closest("form") is _form_of(banks, "own")
    assert named[0]["aria-describedby"] == "bank-name-help name-kept-sink-own"
    assert named[0].has("readonly")
    assert named[1]["aria-describedby"] == "bank-name-help" and not named[1].has("readonly")
    # and the address and language of the new wiki (no language model: no language of the
    # summaries), its box of the topic pages and the group of what it accepts, and its five
    # page rules (the help of its "Erweitert"), the author's name and e-mail (their hint) and
    # the instance's name (its own hint), and the language model's two token limits and its
    # sampling table of two rows of six fields (their help in "Erweitert")
    assert len(page.all("[aria-describedby]")) == 7 + 1 + 1 + 5 + 2 + 1 + 2 * 6


NAME_KEPT = ("Ein Ziel behält seinen Namen, unter ihm stehen seine Freigaben. Für einen anderen "
             "Namen entferne es und lege ein neues an.")
NAME_RULE = ("Der Name darf nur Kleinbuchstaben, Ziffern und Unterstriche enthalten, muss mit "
             "einem Buchstaben beginnen und darf höchstens 40 Zeichen lang sein.")
TOKEN_NOT_KEPT = ("Das eingegebene Token ist nicht gespeichert; gib es beim nächsten Speichern "
                  "noch einmal ein.")
KEY_NOT_KEPT = ("Der eingegebene Schlüssel ist nicht gespeichert; gib ihn beim nächsten "
                "Speichern noch einmal ein.")


@pytest.mark.parametrize("given, expected", [
    ("My Wiki", "my_wiki"), ("team-wiki", "team_wiki"), ("Größe", "groesse"), ("1abc", "abc"),
    ("my-test-wiki", "my_test_wiki"), ("Team Bank", "team_bank"), ("Prüf-Wiki", "pruef_wiki"),
    ("-wiki-", "wiki"), ("_1_wiki", "wiki"), ("---", None), ("123", None), ("", None),
    ("a" * 45, "a" * 40),
    ("a" * 39 + "-b", "a" * 39)])           # cut to 40, then the "_" at the end goes
def test_suggested_name(given, expected):
    assert suggested_name(given) == expected


def test_bad_name_says_the_rule_and_suggests_a_name(client, inst):
    # A refused name gets the rule in plain words and a valid name built from the input; the
    # secret file the name goes into is an inner detail the page does not name (finding 29).
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    before = inst.config_path.read_bytes()
    response = _wiki(client, name="my-test-wiki")
    assert response.status_code == 422
    card = _card(_parsed(response), "wiki")
    assert _warns(card) == [f"{NAME_RULE} Zum Beispiel: „my_test_wiki“."]
    assert "Geheimnis-Datei" not in _text(response)
    assert fields(_form_of(card))["name"] == "my-test-wiki"
    # Nothing valid to build from the input: the rule alone.
    response = _bank(client, name="___")
    assert response.status_code == 422
    assert _warns(_card(_parsed(response), "hindsight")) == [NAME_RULE]
    assert inst.config_path.read_bytes() == before


@pytest.mark.parametrize("typed", ["", "   "])
@pytest.mark.parametrize("original", ["", "wiki"])
def test_an_empty_wiki_name_is_refused(client, inst, original, typed):
    # A wiki's name is never filled in for the one left blank: the form that adds a wiki (none
    # yet: `original` "") is refused with the name rule, as a bank's is, and shows the name as
    # typed. The form of the wiki "wiki" keeps its name: another one, blank too, is refused so,
    # and it shows its own.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    if original:
        assert _wiki(client, name=original).status_code == 303
    before = inst.config_path.read_bytes()
    response = _wiki(client, name=typed, original_name=original)
    assert response.status_code == 422
    card = _card(_parsed(response), "wiki")
    assert _warns(card) == ([NAME_KEPT] if original else [NAME_RULE])
    assert fields(_form_of(card, original))["name"] == (original or typed)
    assert inst.config_path.read_bytes() == before


def test_only_the_first_wikis_form_has_a_name_filled_in(client, inst):
    # The form that adds the very first wiki comes named "wiki"; once there is one, the form
    # that adds another comes blank (and sent blank is refused).
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert fields(_form_of(_card(_page(client), "wiki")))["name"] == "wiki"
    assert _wiki(client).status_code == 303
    assert fields(_form_of(_card(_page(client), "wiki")))["name"] == ""


def test_a_refused_form_says_a_typed_secret_is_not_kept(client, inst, caplog):
    # A refused form never fills a secret in again, so its message says the one typed in is not
    # saved: else the next save, with the field empty, leaves the sink without one (finding 30).
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    before, files = inst.config_path.read_bytes(), sorted(inst.secrets_dir.iterdir())
    response = _wiki(client, name="my-test-wiki", token=TOKEN)
    assert response.status_code == 422
    raw = response.get_data(as_text=True)
    assert f"„my_test_wiki“. {TOKEN_NOT_KEPT}" in " ".join(_warns(_card(parse(raw), "wiki")))
    assert TOKEN not in raw
    # Nothing typed in: nothing to say.
    response = _wiki(client, name="my-test-wiki")
    assert response.status_code == 422
    assert "eingegebene" not in _text(response)
    # A bank's key, and the language model's key when the core refuses the form.
    response = _bank(client, name="Team Bank", api_key=HKEY)
    assert response.status_code == 422
    raw = response.get_data(as_text=True)
    assert f"„team_bank“. {KEY_NOT_KEPT}" in " ".join(_warns(_card(parse(raw), "hindsight")))
    assert HKEY not in raw
    response = _enrich(client, base_url="http://user:pw@llm:4000", api_key=KEY)
    assert response.status_code == 422
    raw = response.get_data(as_text=True)
    [refusal] = _warns(_card(parse(raw), "enrich"))
    assert "base_url must not hold a user or password" in refusal
    # The core's message has no final period: the sentence does not run into it.
    assert refusal.endswith(f"[/path]). {KEY_NOT_KEPT}")
    assert KEY not in raw
    assert inst.config_path.read_bytes() == before
    assert sorted(inst.secrets_dir.iterdir()) == files              # no secret file written
    for value in (TOKEN, HKEY, KEY):
        assert value not in caplog.text


def test_hindsight_add_edit_remove(client, inst):
    inst.config_path.write_text(SOURCE_WITHOUT_AUTHOR, encoding="utf-8")
    card = _card(_page(client), "hindsight")
    assert "Keine Bank." in card.text and "Team-Bank" in _help(card).text
    response = _bank(client, api_key=HKEY)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sinks?saved=hindsight&item=own#hindsight"
    own = load_config(inst.config_path).sinks["own"]
    assert (own.provider, own.base_url, own.bank, own.content, own.approval, own.with_author) \
        == ("hindsight", "http://hindsight:8888", "own", "chat", "auto", False)
    key_file = inst.secrets_dir / "hindsight-own-key"
    assert own.api_key_file == str(key_file)
    assert key_file.read_text(encoding="utf-8") == HKEY + "\n"
    row = _row(_card(_page(client), "hindsight"), "own")
    assert "Schlüssel gesetzt" in row.chips
    assert form(row, "/settings/check/sink-own").one("button").text == "Prüfen"
    assert form(row, "/settings/hindsight/own/remove").one("button").text == "Entfernen"
    # with_author needs a top-level author: the core says so, the file stays.
    before = inst.config_path.read_bytes()
    team = dict(name="team", bank="team", approval="manual", with_author="on")
    response = _bank(client, **team)
    assert response.status_code == 422
    card = _card(_parsed(response), "hindsight")
    assert "braucht ein author = \"...\" auf oberster Ebene" in " ".join(_warns(card))
    assert fields(_form_of(card))["name"] == "team"
    assert inst.config_path.read_bytes() == before
    inst.config_path.write_text('author = "Ada Example"\n' + before.decode(), encoding="utf-8")
    assert _bank(client, **team).status_code == 303
    sink = load_config(inst.config_path).sinks["team"]
    assert sink.approval == "manual" and sink.with_author and sink.api_key_file is None
    # Edit: hand-made keys stay; an unticked box takes with_author away.
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write("timeout = 30\n")
    assert _bank(client, original_name="team", name="team", bank="team2").status_code == 303
    sink = load_config(inst.config_path).sinks["team"]
    assert (sink.bank, sink.approval, sink.with_author, sink.timeout) == (
        "team2", "auto", False, 30.0)
    # Another name is refused: a sink keeps its name, and the key file it names.
    assert _bank(client, original_name="own", name="mine").status_code == 422
    assert load_config(inst.config_path).sinks["own"].api_key_file == str(key_file)
    # Gone in the meantime, or a name another sink has: refused, the file unchanged.
    before = inst.config_path.read_bytes()
    for sent, message in (({"original_name": "gone", "name": "gone"}, "inzwischen geändert"),
                          ({"name": "team"}, "schon vergeben")):
        response = _bank(client, **sent)
        assert response.status_code == 422
        assert message in _text(response)
    response = client.post(f"{BASE}/settings/hindsight/gone/remove", headers=OWN)
    assert response.status_code == 422
    assert inst.config_path.read_bytes() == before
    for name in ("team", "own"):
        response = client.post(f"{BASE}/settings/hindsight/{name}/remove", headers=OWN)
        assert response.status_code == 303
        assert response.headers["Location"] == "/settings/sinks?removed=hindsight#hindsight"
    assert load_config(inst.config_path).sinks == {}
    assert "sink" not in inst.config_path.read_text(encoding="utf-8")
    assert key_file.read_text(encoding="utf-8") == HKEY + "\n"           # the key file stays


def _summary_offered(page: Node) -> list[bool]:
    """For each form of a bank: whether it offers "Zusammenfassungen" as its content."""
    return [not option.has("disabled") and option.text == "Zusammenfassungen"
            for option in page.all("select[name=content] option[value=summary]")]


def test_summary_needs_a_wiki(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _summary_offered(_page(client)) == [False]           # the form that adds a bank
    before = inst.config_path.read_bytes()
    response = _bank(client, content="summary", api_key=HKEY)       # forced past the form
    assert response.status_code == 422
    assert "braucht ein Wiki-Ziel" in _text(response)
    assert inst.config_path.read_bytes() == before
    assert not (inst.secrets_dir / "hindsight-own-key").exists()
    assert _wiki(client).status_code == 303
    assert _summary_offered(_page(client)) == [True]
    assert _bank(client, content="summary").status_code == 303
    assert load_config(inst.config_path).sinks["own"].content == "summary"


def test_secrets_never_echoed(client, inst, caplog):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    secrets = (TOKEN, HKEY, "forgejo-test-token-other", "hs-test-key-other")
    texts = [_wiki(client, token=TOKEN).get_data(as_text=True),
             _bank(client, api_key=HKEY).get_data(as_text=True)]
    # Refused (a URL with credentials): neither the secret nor the URL comes back, and no
    # secret file changes.
    response = _wiki(client, original_name="wiki", web_url="https://u:pw@forgejo.example/me/w",
                     token=secrets[2])
    assert response.status_code == 422
    texts.append(response.get_data(as_text=True))
    assert TOKEN_NOT_KEPT in texts[-1]          # the core's refusal says it as well
    response = _bank(client, original_name="own", url="http://u:pw@h:1", api_key=secrets[3])
    assert response.status_code == 422
    texts.append(response.get_data(as_text=True))
    assert KEY_NOT_KEPT in texts[-1]
    texts.append(_raw(client))
    assert (inst.secrets_dir / "wiki-wiki-token").read_text(encoding="utf-8") == TOKEN + "\n"
    assert (inst.secrets_dir / "hindsight-own-key").read_text(encoding="utf-8") == HKEY + "\n"
    texts += [caplog.text, inst.config_path.read_text(encoding="utf-8")]
    texts += [p.read_text(encoding="utf-8", errors="replace")
              for p in (inst.home / "logs").rglob("*") if p.is_file()]
    for text in texts:
        assert "u:pw@" not in text
        for value in secrets:
            assert value not in text
    banks = _card(parse(texts[4]), "hindsight")
    assert all(_blank_secret(field) for field in (_form_of(banks, "own").one("[name=api_key]"),
                                                  _form_of(banks).one("[name=api_key]")))


@pytest.mark.parametrize("approval", ["auto", "manual"])
def test_a_sink_keeps_its_name(client, inst, approval):
    # One rule for every sink, whatever its approval: the name is its identity (its approvals
    # are kept under it). Another name sent anyway is refused; the form shows its own again.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _bank(client, name="team", bank="team", approval=approval).status_code == 303
    assert _wiki(client, name="crew", approval=approval).status_code == 303
    before = inst.config_path.read_bytes()
    for post, card, name, more in ((_bank, "hindsight", "team", {"bank": "team"}),
                                   (_wiki, "wiki", "crew", {})):
        response = post(client, original_name=name, name=name + "2", approval=approval, **more)
        assert response.status_code == 422
        sinks = _card(_parsed(response), card)
        assert "behält seinen Namen" in " ".join(_warns(sinks))
        assert fields(_form_of(sinks, name))["name"] == name
    assert inst.config_path.read_bytes() == before
    # Its own name saves.
    assert _bank(client, original_name="team", name="team", bank="team", approval=approval,
                 url="http://other:1").status_code == 303
    assert set(load_config(inst.config_path).sinks) == {"team", "crew"}


# --- a sink and its connection ([sinks.<name>], [wikis.<name>], [hindsight.<name>]) -----------

def _toml(inst) -> dict:
    return tomllib.loads(inst.config_path.read_text(encoding="utf-8"))


def test_new_wiki_writes_connection_and_sink(client, inst):
    # The app names a sink's connection like the sink: the wiki's remote goes into
    # [wikis.<name>], the sink names it with `wiki`; web_url is its one address, the core
    # clones web_url + ".git" (no clone URL in the file or the form).
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _wiki(client, name="team", token=TOKEN).status_code == 303
    data = _toml(inst)
    assert data["wikis"]["team"] == {"web_url": WEB, "forge": "forgejo",
                                     "branch": "main",
                                     "token_file": "secrets/wiki-team-token"}
    assert data["sinks"]["team"] == {"provider": "wiki", "wiki": "team", "repo": "wikis/team",
                                     "approval": "auto"}
    assert "sink" not in data
    sink = load_config(inst.config_path).sinks["team"]
    assert (sink.web_url, sink.clone_url, sink.forge) == (WEB, CLONE_URL, "forgejo")
    form = fields(_form_of(_card(_page(client), "wiki"), "team"))
    assert form["web_url"] == WEB and "repo_url" not in form


def test_new_bank_writes_connection_and_sink(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _bank(client, api_key=HKEY).status_code == 303
    data = _toml(inst)
    assert data["hindsight"]["own"] == {"url": "http://hindsight:8888",
                                        "token_file": "secrets/hindsight-own-key"}
    assert data["sinks"]["own"] == {"provider": "hindsight", "hindsight": "own", "bank": "own",
                                    "content": "chat", "approval": "auto"}
    form = fields(_form_of(_card(_page(client), "hindsight"), "own"))
    assert (form["url"], form["bank"]) == ("http://hindsight:8888", "own")


def test_the_box_that_keeps_a_sync_from_creating_the_bank(client, inst):
    """Unticked (the default) a sync creates a missing bank, as Hindsight does on its first
    retain; ticked it writes create_bank = false. Saving with the box unticked takes the key
    away again, so the file holds it only where it differs from the default."""
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    box = _form_of(_card(_page(client), "hindsight")).one("input[name=no_create_bank]")
    assert not box.has("checked")
    assert _bank(client, no_create_bank="on").status_code == 303
    assert _toml(inst)["sinks"]["own"]["create_bank"] is False
    assert load_config(inst.config_path).sinks["own"].create_bank is False
    card = _card(_page(client), "hindsight")
    assert _form_of(card, "own").one("input[name=no_create_bank]").has("checked")
    assert "create_bank = false" in _help(card).text
    assert _bank(client, original_name="own").status_code == 303
    assert "create_bank" not in _toml(inst)["sinks"]["own"]
    assert load_config(inst.config_path).sinks["own"].create_bank is True


SOURCES = ["chatgpt", "claude-chat", "claude-code", "hermes", "openwebui", "perplexity"]


def _async_boxes(node: Node) -> list[str]:
    return [box["value"] for box in node.all("input[name=async_sources]")]


@pytest.mark.parametrize("content", ["chat", "summary"])
def test_the_boxes_that_send_a_source_async(client, inst, content):
    """One box per source of the chats (the core's EVENT_SOURCES), for whole chats and
    summaries alike: ticked they write async_sources in the order of the boxes, none ticked
    takes the key away."""
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    if content == "summary":
        assert _wiki(client).status_code == 303           # a summary bank needs a wiki
    new = _form_of(_card(_page(client), "hindsight"))
    assert _async_boxes(new) == SOURCES
    assert fields(new)["async_editable"] == "1"
    assert new.all("input[name=async_sources][checked]") == []
    assert _bank(client, content=content, async_editable="1",
                 async_sources=["hermes", "claude-code"]).status_code == 303
    assert _toml(inst)["sinks"]["own"]["async_sources"] == ["claude-code", "hermes"]
    assert load_config(inst.config_path).sinks["own"].async_sources == ("claude-code", "hermes")
    form_ = _form_of(_card(_page(client), "hindsight"), "own")
    assert fields(form_)["async_sources"] == ["claude-code", "hermes"]
    assert _bank(client, original_name="own", content=content,
                 async_editable="1").status_code == 303
    assert "async_sources" not in _toml(inst)["sinks"]["own"]


def test_a_post_without_the_boxes_keeps_async_sources(client, inst):
    """A page from before the boxes sends no async_editable: an unticked box sends nothing, so
    such a save must not take away an async_sources written by hand."""
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _bank(client).status_code == 303
    _edit(inst, 'content = "chat"\n', 'content = "chat"\nasync_sources = ["claude-code"]\n')
    assert _bank(client, original_name="own", async_editable=None).status_code == 303
    assert _toml(inst)["sinks"]["own"]["async_sources"] == ["claude-code"]


def test_an_unknown_async_source_is_refused_by_the_core(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    before = inst.config_path.read_bytes()
    response = _bank(client, async_editable="1", async_sources=["claude-chat-export"])
    assert response.status_code == 422
    assert "claude-chat-export" in " ".join(_warns(_card(_parsed(response), "hindsight")))
    assert inst.config_path.read_bytes() == before


def test_a_new_sink_never_takes_over_a_connection_of_that_name(client, inst):
    # A connection written by hand (for Thalamus, say) is no sink's: a new sink of its
    # name would overwrite it, so the form refuses.
    inst.config_path.write_text(SOURCE + '[hindsight.own]\nurl = "http://mini:1"\n',
                                encoding="utf-8")
    before = inst.config_path.read_bytes()
    response = _bank(client)
    assert response.status_code == 422
    assert "[hindsight.own]" in " ".join(_warns(_card(_parsed(response), "hindsight")))
    assert inst.config_path.read_bytes() == before


SHARED = ('[hindsight.mini]\nurl = "http://mini:30007"\n'
          'token_file = "secrets/hindsight-mini-key"\n'
          '[sinks.own]\nprovider = "hindsight"\nhindsight = "mini"\nbank = "own"\n'
          '[sinks.team]\nprovider = "hindsight"\nhindsight = "mini"\nbank = "team"\n')


def test_settings_read_a_hand_shared_connection(client, inst):
    # Two sinks, one connection (by hand): both forms show its url, each its own bank.
    inst.config_path.write_text(SOURCE + SHARED, encoding="utf-8")
    secret_file = inst.secrets_dir / "hindsight-mini-key"
    secret_file.parent.mkdir(exist_ok=True)
    secret_file.write_text(HKEY + "\n", encoding="utf-8")
    view = read_settings(inst)
    assert view.config_error is None
    assert [(b.name, b.url, b.bank, b.key_set) for b in view.hindsight] == [
        ("own", "http://mini:30007", "own", True), ("team", "http://mini:30007", "team", True)]
    card = _card(_page(client), "hindsight")
    for name in ("own", "team"):
        form = fields(_form_of(card, name))
        assert (form["url"], form["bank"]) == ("http://mini:30007", name)
        assert "Schlüssel gesetzt" in _row(card, name).chips
    # Saving one writes the connection it names, not one of its own name.
    assert _bank(client, original_name="own", name="own", url="http://mini:30008").status_code \
        == 303
    data = _toml(inst)
    assert set(data["hindsight"]) == {"mini"}
    assert data["hindsight"]["mini"]["url"] == "http://mini:30008"
    assert data["sinks"]["own"]["hindsight"] == "mini"
    assert load_config(inst.config_path).sinks["team"].base_url == "http://mini:30008"


def test_removing_a_sink_keeps_a_shared_connection(client, inst):
    inst.config_path.write_text(SOURCE + SHARED, encoding="utf-8")
    response = client.post(f"{BASE}/settings/hindsight/own/remove", headers=OWN)
    assert response.status_code == 303
    data = _toml(inst)
    assert set(data["sinks"]) == {"team"} and set(data["hindsight"]) == {"mini"}
    # The last sink that names it takes it along.
    assert client.post(f"{BASE}/settings/hindsight/team/remove", headers=OWN).status_code == 303
    data = _toml(inst)
    assert "sinks" not in data and "hindsight" not in data


def test_removing_a_wiki_takes_its_own_connection_along(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _wiki(client, name="team").status_code == 303
    assert client.post(f"{BASE}/settings/wiki/team/remove", headers=OWN).status_code == 303
    data = _toml(inst)
    assert "sinks" not in data and "wikis" not in data


def test_an_old_repo_url_is_refused_and_never_shown(client, inst):
    # A hand-written repo_url (the clone URL Spine no longer takes), with credentials: the core
    # refuses spine.toml for the unknown key, the page still shows the forms, but never the
    # token; the app does not read the key (no migration).
    conn = ('[wikis.wiki]\nweb_url = "' + WEB + '"\n'
            'repo_url = "https://oauth2:SECRETTOK@forgejo.example/me/wiki.git"\n'
            'forge = "forgejo"\n[sinks.wiki]\nprovider = "wiki"\nwiki = "wiki"\n'
            'repo = "wikis/wiki"\n')
    inst.config_path.write_text(SOURCE + conn, encoding="utf-8")
    view = read_settings(inst)
    assert "repo_url" in view.config_error
    assert "SECRETTOK" not in _raw(client)


# --- collapsible cards ------------------------------------------------------------------------

def _page_help(page: Node, part: str) -> Node:
    """The help of the page `part` of the settings, above its cards."""
    return page.one(f"[data-part={part}] > [data-help]")


# --- what the sinks do ------------------------------------------------------------------------

def _chips(card: Node, name: str) -> str:
    """The chips of the row of the sink `name`, one text (to look for a word in any of them)."""
    return " | ".join(_row(card, name).chips)


def test_the_rows_say_what_the_sinks_do(client, complete):
    inst = complete
    page = _page(client)
    wiki = _row(_card(page, "wiki"), HOME).chips
    assert "veröffentlicht direkt in main" in wiki and "alle Chats" in wiki
    assert "Tags" not in _chips(_card(page, "wiki"), HOME)
    assert "nennt den Autor" not in _chips(_card(page, "wiki"), HOME)
    own = _row(_card(page, "hindsight"), "own").chips
    assert "erhält ganze Chats" in own and "alle Chats" in own
    assert "Tags" not in _chips(_card(page, "hindsight"), "own")
    assert "nennt den Autor" not in _chips(_card(page, "hindsight"), "own")
    # By hand: the home wiki on another branch, with tags (a wiki's chat files
    # always name the author: no with_author there); a
    # further wiki without a forge, approved by me; a bank with tags and the author.
    _edit(inst, 'provider = "wiki"\n',
          'provider = "wiki"\nhome = true\n'
          'tags = ["ai", "homelab"]\ninclude_untagged = true\n')
    _edit(inst, 'forge = "forgejo"\n', 'forge = "forgejo"\nbranch = "dev"\n')
    _edit(inst, 'bank = "own"\n', 'bank = "own"\ntags = ["homelab"]\nwith_author = true\n'
                                  'content = "summary"\n')
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('[sinks.teamwiki]\nprovider = "wiki"\nrepo = "wikis/teamwiki"\n'
                 'approval = "manual"\ntags = ["ai"]\n')
    (inst.home / "wikis" / "teamwiki").mkdir()
    assert read_settings(inst).config_error is None
    page = _page(client)
    card = _card(page, "wiki")
    wiki = _row(card, HOME).chips
    assert "veröffentlicht direkt in dev" in wiki
    assert "Tags: ai, homelab + ohne Tag" in wiki and "nennt den Autor" not in wiki
    assert "alle Chats" not in _chips(card, HOME)   # auto with a filter: the tags say what goes in
    team = _row(card, "teamwiki")
    # No forge: it publishes nowhere. No SSOT yet: nothing open.
    assert "direkt" not in _chips(card, "teamwiki")
    approvals = team.one("a[data-chip]")                    # the chip links to the approvals
    assert approvals.text == "nur freigegebene"                 # no "· 0 Freigaben offen"
    assert approvals["href"] == "/approvals#sink-teamwiki"           # at the sink's card
    assert "Tags: ai" in team.chips                         # manual and filtered
    assert "nennt den Autor" not in _chips(card, "teamwiki")
    own = _row(_card(page, "hindsight"), "own").chips
    assert "erhält Zusammenfassungen" in own and "Tags: homelab" in own
    assert "nennt den Autor" in own and "ohne Tag" not in _chips(_card(page, "hindsight"), "own")
    assert "alle Chats" not in _chips(_card(page, "hindsight"), "own")
    assert _states(page)["wiki"] == (f"{HOME} (Arbeitskopie vorhanden) · veröffentlicht direkt "
                                     f"in dev · 1 weiteres")


def test_the_settings_read_what_the_sinks_do_as_written(inst):
    # As written, a value of the wrong type as absent.
    inst.config_path.write_text(
        SOURCE + '[wikis.wiki]\nweb_url = "https://forgejo.example/me/wiki"\n'
                 'forge = "forgejo"\nbranch = "dev"\n[sinks.wiki]\n'
                 'provider = "wiki"\nrepo = "wiki"\nhome = true\nwiki = "wiki"\n'
                 'approval = "manual"\ntags = ["ai"]\n'
                 'include_untagged = true\nwith_author = true\n'
                 '[wikis.odd]\nforge = "forgejo"\n[sinks.odd]\nprovider = "wiki"\n'
                 'repo = "odd"\nwiki = "odd"\nmode = "sometimes"\ntags = "ai"\n'
                 'include_untagged = "yes"\nwith_author = 1\n'
                 '[sinks.local]\nprovider = "wiki"\nrepo = "local"\n'
                 '[sinks.own]\nprovider = "hindsight"\ntags = ["ai", 3]\n'
                 'include_untagged = true\n', encoding="utf-8")
    # Whether this instance builds a wiki's pages is its working copy's _meta/wiki.toml; a wiki
    # without one yet gets pages, as `spine wiki init` writes them.
    write_wiki_settings(inst.home / "wiki", pages=False)
    view = read_settings(inst)
    assert view.config_error is not None                   # the core rejects "odd"
    wiki = view.wiki
    assert (wiki.publish_branch, wiki.branch, wiki.approval, wiki.tags,
            wiki.include_untagged, wiki.forge, wiki.pages) == (
        "dev", "dev", "manual", ("ai",), True, "forgejo", False)
    assert (wiki.settings.maintainer, wiki.settings.pages, wiki.maintains) == (
        "Ada Example", False, True)
    odd, local = view.other_wikis
    assert (odd.publish_branch, odd.branch, odd.approval, odd.tags,
            odd.include_untagged, odd.forge, odd.pages) == (
        "main", "", "auto", (), False, "forgejo", True)
    assert (odd.settings, odd.settings_error, odd.maintains) == (None, "", False)
    assert local.publish_branch is None                     # no forge: publishes nowhere
    assert (local.forge, local.pages) == (None, True)
    (own,) = view.hindsight
    assert (own.tags, own.include_untagged) == (("ai",), True)
    # A forge wiki without a branch: direct to the default branch.
    inst.config_path.write_text(
        SOURCE + '[wikis.wiki]\nweb_url = "https://forgejo.example/me/wiki"\n'
                 'forge = "forgejo"\n[sinks.wiki]\nprovider = "wiki"\n'
                 'repo = "wiki"\nwiki = "wiki"\n',
        encoding="utf-8")
    wiki = read_settings(inst).wiki
    assert (wiki.publish_branch, wiki.branch) == ("main", "")


# --- the author, and how a sink publishes and what it takes (plan E4) --------------------------

def _author(client, author):
    return client.post(f"{BASE}/settings/author", data={"author": author}, headers=OWN)


def _sink_form(card: str):
    """(the post of the form of `card`, the name it saves under by default)."""
    return (_wiki, "wiki") if card == "wiki" else (_bank, "own")


def _tag_boxes(sink_form: Node) -> list[tuple[str, bool, bool]]:
    """(tag, ticked, locked) of the tag boxes of a sink's form, in their order."""
    return [(box["value"], box.has("checked"), disabled(box))
            for box in sink_form.all("input[type=checkbox][name=tags]")]


def _untagged_box(sink_form: Node) -> tuple[bool, bool]:
    """(ticked, locked) of the box "auch Chats ohne Tag"."""
    box = sink_form.one("input[type=checkbox][name=include_untagged]")
    return box.has("checked"), disabled(box)


def test_the_author_has_a_card_of_its_own(client, inst):
    # `author` is for every sink with "mit Autor", wiki and bank alike: its own card, not a
    # field of the banks' form.
    inst.config_path.write_text(SOURCE_WITHOUT_AUTHOR, encoding="utf-8")
    page = _page(client)
    card = _card(page, "author")
    assert "author" not in _opened(page)                    # an author is optional
    assert _states(page)["author"] == "kein Autor"
    assert card.all('form[action^="/settings/author/remove"]') == []   # nothing to remove
    assert len(page.all("[name=author]")) == 1
    assert fields(form(card, "/settings/author")) == {"author": "", "author_email": "",
                                                      "instance": ""}
    response = _author(client, " Ada Example ")
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sinks?saved=author#author"
    assert load_config(inst.config_path).author == "Ada Example"
    page = _followed(client, response)
    card = _card(page, "author")
    assert _ok(card) == ["Gespeichert."] and "author" in _opened(page)
    assert fields(form(card, "/settings/author")) == {"author": "Ada Example", "author_email": "",
                                                      "instance": ""}
    assert _states(page)["author"] == "Ada Example"
    assert form(card, "/settings/author/remove").one("button").text == "Entfernen"
    # Empty is refused (no author is "Entfernen"), the file unchanged, the input kept.
    before = inst.config_path.read_bytes()
    response = _author(client, "  ")
    assert response.status_code == 422
    page = _parsed(response)
    card = _card(page, "author")
    [refusal] = _warns(card)
    assert refusal.startswith("Bitte einen Namen oder eine E-Mail angeben. Ohne Autor: „Entfernen“")
    assert fields(form(card, "/settings/author")) == {"author": "  ", "author_email": "",
                                                      "instance": ""}
    assert "author" in _opened(page)
    assert inst.config_path.read_bytes() == before
    # A name replaces the one there.
    assert _author(client, "Bo").status_code == 303
    assert _lines(inst, "author") == ['author = "Bo"']


def test_removing_the_author(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _bank(client, with_author="on").status_code == 303
    # The core refuses while a sink names the author: its message at the card.
    before = inst.config_path.read_bytes()
    response = client.post(f"{BASE}/settings/author/remove", headers=OWN)
    assert response.status_code == 422
    page = _parsed(response)
    assert "with_author = true braucht ein author" in " ".join(_warns(_card(page, "author")))
    assert "author" in _opened(page)
    assert inst.config_path.read_bytes() == before
    assert _bank(client, original_name="own").status_code == 303          # "mit Autor" off
    response = client.post(f"{BASE}/settings/author/remove", headers=OWN)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sinks?removed=author#author"
    assert load_config(inst.config_path).author is None
    assert "author" not in inst.config_path.read_text(encoding="utf-8")
    assert _ok(_card(_followed(client, response), "author")) == ["Entfernt."]


def _author_with(client, **data):
    return client.post(f"{BASE}/settings/author", data=data, headers=OWN)


def test_the_author_card_takes_an_email_beside_the_name(client, inst):
    """Name and e-mail side by side in one row (moderate widths, no `grow`; the fieldset wraps
    them on a narrow window), one hint under the row that both fields point at: the commits
    show them, self-declared. Either alone is saved (the other removed), neither is refused;
    an e-mail git would change is the core's refusal, the file unchanged."""
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    card = _card(_page(client), "author")
    row = form(card, "/settings/author").one("fieldset")
    name, email, instance = row.all("input[type=text]")
    assert (name["name"], email["name"], instance["name"]) == ("author", "author_email",
                                                                 "instance")
    assert [label["class"] for label in row.all("label")] == ["field", "field", "field"]
    hint, instance_hint = row.all(".hint")
    assert hint["class"] == instance_hint["class"] == "hint wide"
    assert [node.tag for node in row.children if not isinstance(node, str)] == [
        "label", "label", "button", "span", "label", "span"]   # each hint under its row
    assert name["aria-describedby"] == email["aria-describedby"] == hint["id"]
    assert instance["aria-describedby"] == instance_hint["id"]
    assert "jedem Commit" in hint.text and "selbst angegeben" in hint.text
    response = _author_with(client, author="Ada Example", author_email=" ada@example.org ")
    assert response.status_code == 303
    cfg = load_config(inst.config_path)
    assert (cfg.author, cfg.author_email) == ("Ada Example", "ada@example.org")
    card = _card(_followed(client, response), "author")
    assert fields(form(card, "/settings/author")) == {"author": "Ada Example",
                                                      "author_email": "ada@example.org",
                                                      "instance": ""}
    assert card.all(".row")[0].text == "Ada Example · ada@example.org Entfernen"
    # The e-mail alone: the name is removed.
    assert _author_with(client, author="", author_email="ada@example.org").status_code == 303
    cfg = load_config(inst.config_path)
    assert (cfg.author, cfg.author_email) == (None, "ada@example.org")
    assert _states(_page(client))["author"] == "ada@example.org"
    # The name alone: the e-mail is removed.
    assert _author_with(client, author="Bo", author_email=" ").status_code == 303
    cfg = load_config(inst.config_path)
    assert (cfg.author, cfg.author_email) == ("Bo", None)
    # An e-mail with angle brackets: the core refuses it, the file stays, the inputs are kept.
    before = inst.config_path.read_bytes()
    response = _author_with(client, author="Bo", author_email="<bo@example.org>")
    assert response.status_code == 422
    card = _card(_parsed(response), "author")
    [refusal] = _warns(card)
    assert "author_email" in refusal
    assert fields(form(card, "/settings/author")) == {"author": "Bo",
                                                      "author_email": "<bo@example.org>",
                                                      "instance": ""}
    assert inst.config_path.read_bytes() == before
    # "Entfernen" removes both.
    assert _author_with(client, author="Bo", author_email="bo@example.org").status_code == 303
    assert client.post(f"{BASE}/settings/author/remove", headers=OWN).status_code == 303
    cfg = load_config(inst.config_path)
    assert (cfg.author, cfg.author_email) == (None, None)


def test_the_author_card_takes_the_instance(client, inst):
    """The instance's name stands in the author card, beside the author it may share with
    another instance: saved stripped as the top-level `instance`, shown in the card's row, a
    name the core refuses (no file name in _facts/) refused with the inputs kept, removed with
    the author. A wiki that accepts facts says in its row that it needs it, until it is set."""
    from tests.wiki_helpers import write_wiki_settings
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _wiki(client).status_code == 303
    repo = inst.home / load_config(inst.config_path).sinks["wiki"].repo
    repo.mkdir(parents=True, exist_ok=True)
    write_wiki_settings(repo, accepts=["chats", "facts"], maintainer="Ada Example")
    page = _page(client)
    [needs] = _card(page, "wiki").all("[data-needs-instance]")
    assert needs.text.startswith("Dieses Wiki nimmt Fakten an: Diese Instanz braucht einen "
                                 "eigenen Namen")
    assert needs.one("a")["href"] == "/settings/sinks?open=author#author"
    hint = _card(page, "author").one("#author-instance")
    assert "_facts/<Name>.json" in hint.text and "Mac mini" in hint.text
    response = _author_with(client, author="Ada Example", instance=" mac-mini ")
    assert response.status_code == 303
    cfg = load_config(inst.config_path)
    assert (cfg.author, cfg.instance) == ("Ada Example", "mac-mini")
    assert _lines(inst, "instance") == ['instance = "mac-mini"']
    page = _followed(client, response)
    card = _card(page, "author")
    assert fields(form(card, "/settings/author")) == {"author": "Ada Example",
                                                      "author_email": "", "instance": "mac-mini"}
    assert card.one("[data-instance]").text == "Instanz: mac-mini"
    assert _card(page, "wiki").all("[data-needs-instance]") == []
    # A name that cannot name a facts file: the core's refusal, the file unchanged.
    before = inst.config_path.read_bytes()
    response = _author_with(client, author="Ada Example", instance="a/b")
    assert response.status_code == 422
    card = _card(_parsed(response), "author")
    [refusal] = _warns(card)
    assert "`instance` 'a/b' kann die Fakten-Datei _facts/a/b.json nicht benennen" in refusal
    assert fields(form(card, "/settings/author"))["instance"] == "a/b"
    assert inst.config_path.read_bytes() == before
    # Left empty, it is removed (the wiki needs the author: "Entfernen" is refused here).
    assert _author_with(client, author="Ada Example", instance=" ").status_code == 303
    assert load_config(inst.config_path).instance is None
    assert _card(_page(client), "wiki").all("[data-needs-instance]") != []


def test_with_author_points_at_the_author_card(client, inst):
    # Without an author the bank's forms point at the author card (the wiki card has a note of
    # its own: test_a_wiki_needs_an_author_first).
    inst.config_path.write_text(SOURCE_WITHOUT_AUTHOR, encoding="utf-8")
    assert _bank(client).status_code == 303
    page = _page(client)
    hint = "braucht einen Autor (Abschnitt Autor)"
    banks = _card(page, "hindsight")
    for each in (_form_of(banks, "own"), _form_of(banks)):
        assert each.text.count(hint) == 1
        assert each.one('a[href="/settings/sinks?open=author#author"]').text == "Autor"
    before = inst.config_path.read_bytes()
    response = _bank(client, original_name="own", with_author="on")
    assert response.status_code == 422
    banks = _card(_parsed(response), "hindsight")
    assert "braucht ein author = \"...\" auf oberster Ebene" in " ".join(_warns(banks))
    assert fields(_form_of(banks, "own"))["with_author"] == "on"       # kept ticked
    assert inst.config_path.read_bytes() == before
    assert _author(client, "Ada Example").status_code == 303
    assert "braucht einen Autor" not in _page(client).text
    assert _bank(client, original_name="own", with_author="on").status_code == 303
    assert load_config(inst.config_path).sinks["own"].with_author
    assert fields(_form_of(_card(_page(client), "hindsight"), "own"))["with_author"] == "on"
    assert _bank(client, original_name="own").status_code == 303         # unticked
    assert not load_config(inst.config_path).sinks["own"].with_author
    assert _lines(inst, "with_author") == []


def test_the_wiki_form_has_no_publish_choice(client, inst):
    """Spine only pushes straight to the branch: neither the form that adds a wiki nor the one
    that edits it has a field `mode`, and a `mode` sent anyway is not written."""
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    page = _page(client)
    assert 'name="mode"' not in str(_card(page, "wiki"))
    assert "mode" not in fields(_form_of(_card(page, "wiki")))
    assert _wiki(client, mode="pr_only", token=TOKEN).status_code == 303
    assert _lines(inst, "mode") == []
    assert 'name="mode"' not in str(_card(_page(client), "wiki"))


@pytest.mark.parametrize("card", ["wiki", "hindsight"])
def test_the_approval_says_what_goes_in(client, inst, card):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    post, name = _sink_form(card)
    add = _form_of(_card(_page(client), card))
    assert options(add.one("select[name=approval]")) == [
        ("auto", "automatisch (alle Chats)", True),
        ("manual", "durch mich (nur freigegebene)", False)]
    assert post(client, approval="manual").status_code == 303
    assert load_config(inst.config_path).sinks[name].approval == "manual"
    assert fields(_form_of(_card(_page(client), card), name))["approval"] == "manual"
    assert post(client, original_name=name, name=name, approval="auto").status_code == 303
    assert load_config(inst.config_path).sinks[name].approval == "auto"


@pytest.mark.parametrize("card", ["wiki", "hindsight"])
def test_the_tag_filter_of_a_sink(client, inst, card):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")           # homelab, ai
    assert read_settings(inst).tag_names == ("homelab", "ai")
    post, name = _sink_form(card)
    add = _form_of(_card(_page(client), card))
    assert _tag_boxes(add) == [("homelab", False, False), ("ai", False, False)]
    assert _untagged_box(add) == (False, False)
    assert add.one("[role=group][aria-label=Tags]")             # the boxes named as a group
    # The boxes are unlocked: the form says so (only then does a save set the filter).
    assert fields(add)["tags_editable"] == "1"
    assert post(client, tags=["ai"], include_untagged="on").status_code == 303
    sink = load_config(inst.config_path).sinks[name]
    assert (sink.tags, sink.include_untagged) == (("ai",), True)
    edit = _form_of(_card(_page(client), card), name)
    assert _tag_boxes(edit) == [("homelab", False, False), ("ai", True, False)]
    assert _untagged_box(edit) == (True, False)
    # No tag ticked: every chat, so no tags, and "ohne Tag" means nothing and goes too.
    assert post(client, original_name=name, include_untagged="on").status_code == 303
    assert _lines(inst, "tags") == [] and _lines(inst, "include_untagged") == []
    # A tag not in the list is refused at the form (the core checks it only when it runs).
    before = inst.config_path.read_bytes()
    response = post(client, original_name=name, tags=["ai", "garden"])
    assert response.status_code == 422
    sinks = _card(_parsed(response), card)
    assert "nicht in der Tag-Liste: garden" in " ".join(_warns(sinks))
    assert ("ai", True, False) in _tag_boxes(_form_of(sinks, name))              # kept
    assert inst.config_path.read_bytes() == before


@pytest.mark.parametrize("card", ["wiki", "hindsight"])
def test_an_tag_written_by_hand_stays_while_ticked(client, inst, card):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    post, name = _sink_form(card)
    assert post(client).status_code == 303
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('tags = ["old", "ai"]\n')
    edit = _form_of(_card(_page(client), card), name)
    assert _tag_boxes(edit) == [("homelab", False, False), ("ai", True, False),
                                ("old", True, False)]
    assert "old (nicht in der Liste)" in edit.text
    assert post(client, original_name=name, tags=["ai", "old"]).status_code == 303
    assert load_config(inst.config_path).sinks[name].tags == ("ai", "old")
    assert post(client, original_name=name, tags=["ai"]).status_code == 303
    assert load_config(inst.config_path).sinks[name].tags == ("ai",)
    assert _card(_page(client), card).all("input[name=tags][value=old]") == []
    assert post(client, original_name=name, tags=["old"]).status_code == 422    # gone now


@pytest.mark.parametrize("card", ["wiki", "hindsight"])
@pytest.mark.parametrize("tags", [None, "Not A Slug\n"])
def test_without_a_valid_tag_list_the_filter_is_locked(client, inst, card, tags):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    if tags is not None:
        (inst.home / "tags.txt").write_text(tags, encoding="utf-8")
    post, name = _sink_form(card)
    assert post(client).status_code == 303
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('tags = ["ai"]\ninclude_untagged = true\n')
    sinks = _card(_page(client), card)
    edit = _form_of(sinks, name)
    assert _tag_boxes(edit) == [("ai", True, True)] and _untagged_box(edit) == (True, True)
    assert edit.one('a[href="/settings/processing?open=tags#tags"]').text == "Tags"
    assert "Gesperrt, bis eine gültige Liste im Abschnitt Tags steht" in edit.text
    assert "nicht in der Liste" not in sinks.text
    assert sinks.all("input[name=tags_editable]") == []              # in no form of the card
    # A save keeps the filter as written (a locked box sends nothing); tags sent past the
    # form are refused.
    assert post(client, original_name=name, tags_editable=None).status_code == 303
    sink = load_config(inst.config_path).sinks[name]
    assert (sink.tags, sink.include_untagged) == (("ai",), True)
    before = inst.config_path.read_bytes()
    response = post(client, original_name=name, tags=["ai"])
    assert response.status_code == 422
    assert "gültige Tag-Liste" in " ".join(_warns(_card(_parsed(response), card)))
    assert inst.config_path.read_bytes() == before
    # A form refused for another reason still shows the filter as written, not what it sent.
    response = post(client, original_name=name, name="Bad Name")
    assert response.status_code == 422
    edit = _form_of(_card(_parsed(response), card), name)
    assert _tag_boxes(edit) == [("ai", True, True)] and _untagged_box(edit) == (True, True)


@pytest.mark.parametrize("card", ["wiki", "hindsight"])
def test_a_form_rendered_locked_keeps_the_filter_once_the_list_is_valid(client, inst, card):
    # The page was rendered while the list was invalid (the boxes locked, no tags_editable);
    # meanwhile a valid list is saved (another tab). Its save sends no tags, and must not drop
    # the filter written by hand: a team sink would then take every chat.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    post, name = _sink_form(card)
    assert post(client).status_code == 303
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('tags = ["ai"]\ninclude_untagged = true\n')
    assert _card(_page(client), card).all("input[name=tags_editable]") == []
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")           # homelab, ai
    assert post(client, original_name=name, approval="manual",
                tags_editable=None).status_code == 303
    sink = load_config(inst.config_path).sinks[name]
    assert (sink.approval, sink.tags, sink.include_untagged) == ("manual", ("ai",), True)
    # Tags sent with no tags_editable never come from the page: refused, the file unchanged.
    before = inst.config_path.read_bytes()
    response = post(client, original_name=name, approval="manual", tags=["homelab"],
                    tags_editable=None)
    assert response.status_code == 422
    assert "gültige Tag-Liste" in " ".join(_warns(_card(_parsed(response), card)))
    assert inst.config_path.read_bytes() == before
    # The page now shows the boxes (tags_editable): a save with none ticked drops the filter.
    assert fields(_form_of(_card(_page(client), card), name))["tags_editable"] == "1"
    assert post(client, original_name=name, approval="manual").status_code == 303
    assert _lines(inst, "tags") == [] and _lines(inst, "include_untagged") == []


def test_the_fields_are_explained(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    page = _page(client)
    wiki, banks, author = (_help(_card(page, card)).text for card in ("wiki", "hindsight",
                                                                          "author"))
    assert "Spine schreibt jede Änderung direkt in den Zweig" in wiki
    assert "Pull-Request" not in wiki and "Merge-Request" not in wiki
    # What both sink forms share is said once, in the help of the page "Ziele", folded.
    shared = _page_help(page, "sinks")
    more = shared.one("summary", text="Was beide Formulare gemeinsam haben").closest("details")
    assert not is_open(more)
    for text in ("die du unter „Freigaben“ freigibst",
                 "die Seite steht in der Navigation, sobald es ein solches Ziel gibt",
                 "Schon Übertragenes bleibt", "von wem ein Chat stammt"):
        assert text in more.text
        assert text not in wiki and text not in banks
    assert "der Maintainer eines neuen Wikis" in author and "mit Autor" in author
    assert "nur bei Banken" in more.text


def test_the_help_shows_one_paragraph_and_folds_the_rest(client, inst):
    # A card's help opens with what the form needs; the details fold under "Mehr dazu", closed.
    # The help of the author, of the archive, of the backup and of Thalamus has no fold.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    page = _page(client)
    for section in CARDS:
        help_ = _help(_card(page, section))
        if section in ("author", "archive", "backup", "thalamus"):
            assert help_.all("summary") == [], section
            continue
        more = _more(_card(page, section))
        assert not is_open(more), section
        assert help_.text.split(more.text)[0].strip(), section       # something above the fold
    # What a fold holds: the language model's thinking, the wiki's token and GitLab's first push.
    for section, text in (("enrich", "Denkmodus: Ein Modell"), ("wiki", "Token: bei Forgejo"),
                          ("wiki", "GitLab: Der erste Push"), ("hindsight", "Ganze Chats (")):
        assert text in _more(_card(page, section)).text, (section, text)
    # A name field's explanation is what filling in the form needs: above the fold.
    for section, name_help in (("wiki", "#wiki-name-help"), ("hindsight", "#bank-name-help")):
        card = _card(page, section)
        assert _help(card).one(name_help).pos < _more(card).pos, section
    # Where a secret lives: the language model's at its card; the wikis' and the banks' once in
    # the help of the page "Ziele", each card naming its file.
    assert ("liegt in secrets/llm-api-key der Instanz, nie in der spine.toml, und wird nie "
            "angezeigt.") in _more(_card(page, "enrich")).text
    assert "nie in der spine.toml, und werden nie angezeigt" in _page_help(page, "sinks").text
    for section, path in (("wiki", "secrets/wiki-<name>-token"),
                          ("hindsight", "secrets/hindsight-<name>-key")):
        assert f"liegt in {path}" in _more(_card(page, section)).text, section
    # "Chats je Aktualisierung" stands above the language model's help, not below it.
    enrich = _card(page, "enrich")
    assert enrich.one("input[name=enrich_batch]").pos < _help(enrich).pos


# --- several wikis (plan E6) ------------------------------------------------------------------

HOME_LINE = "Heimat deiner Zusammenfassungen, bleibt auf diesem Rechner"
NO_HOME_REMOVAL = ("Das Home-Wiki bleibt: Es ist die Heimat deiner Zusammenfassungen, die "
                   "weiteren Wikis und die Banken kopieren aus ihm. Nimmt man es von Hand aus "
                   "der spine.toml, legt die App es beim nächsten Start wieder an.")
FORGE_ONLY = "Wikis mit einer Forge (Forgejo, GitLab oder GitHub) ein"


def _remove_wiki(client, name):
    return client.post(f"{BASE}/settings/wiki/{name}/remove", headers=OWN)


def test_several_wikis_add_change_remove(client, inst, runner):
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(SOURCE + LLM + HOME_WIKI, encoding="utf-8")
    assert _wiki(client).status_code == 303                       # a further wiki, "wiki"
    assert runner.current().wait(TIMEOUT)                         # its clone
    response = _wiki(client, name="team", web_url=TEAM_WEB, token=TOKEN)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sinks?cloning=wiki&item=team#wiki"
    assert runner.current().wait(TIMEOUT)
    # Only the home wiki has home = true; the form writes none.
    sinks = load_config(inst.config_path).sinks
    assert sinks["home"].home is True and sinks["wiki"].home is None
    assert sinks["team"].home is None
    assert _lines(inst, "home") == ["home = true"]
    team = sinks["team"]
    assert (team.forge, team.web_url, team.branch, team.repo, team.token_file) == (
        "forgejo", TEAM_WEB, "main", str(inst.home / "wikis" / "team"),
        str(inst.secrets_dir / "wiki-team-token"))
    assert (inst.secrets_dir / "wiki-team-token").read_text(encoding="utf-8") == TOKEN + "\n"
    # Each wiki is a row with its buttons, a further one with its form "Ändern"; the home wiki
    # says it is one, has no wiki form (its "Ändern" holds the summaries' language) and stays.
    page = _followed(client, response)
    card = _card(page, "wiki")
    assert _forms(card) == [("Ändern", False), ("Ändern", False), ("Ändern", True),
                            ("Wiki hinzufügen", False)]
    for name in ("wiki", "team"):
        row = _row(card, name)
        for action, button in ((f"/settings/check/sink-{name}", "Prüfen"),
                               (f"/settings/wiki/{name}/init", "Arbeitskopie anlegen"),
                               (f"/settings/wiki/{name}/remove", "Entfernen")):
            assert form(row, action).one("button").text == button, (name, action)
        assert any(chip.startswith("Token ") for chip in row.chips)
        assert _form_of(card, name)                       # its form "Ändern"
    home = _row(card, "home")
    assert "Home-Wiki" in home.chips and HOME_LINE in home.text
    assert home.all('form[action*="/remove"]') == []
    assert card.all('input[name=original_name][value=home]') == []      # no form of its own
    assert "Home-Wiki" not in _row(card, "team").chips
    assert _states(page)["wiki"] == ("home (ohne Arbeitskopie) · 2 weitere"
                                     " · Token nicht gesetzt: wiki")
    # A third: still only the home wiki has home = true.
    assert _wiki(client, name="third", web_url=TEAM_WEB, branch="other").status_code == 303
    assert _lines(inst, "home") == ["home = true"]
    assert load_config(inst.config_path).sinks["third"].home is None
    # A further wiki changes through its form; its home stays unset.
    response = _wiki(client, original_name="team", name="team", web_url=TEAM_WEB, branch="dev")
    assert response.status_code == 303
    assert load_config(inst.config_path).sinks["team"].branch == "dev"
    assert _lines(inst, "home") == ["home = true"]
    # The home wiki stays: the file unchanged.
    before = inst.config_path.read_bytes()
    response = _remove_wiki(client, "home")
    assert response.status_code == 422
    page = _parsed(response)
    assert _warns(_card(page, "wiki")) == [NO_HOME_REMOVAL] and "wiki" in _opened(page)
    assert inst.config_path.read_bytes() == before
    # A further wiki goes; its token file and its working copy stay.
    (inst.home / "wikis" / "team").mkdir(parents=True)
    response = _remove_wiki(client, "team")
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sinks?removed=wiki#wiki"
    assert set(load_config(inst.config_path).sinks) == {"home", "wiki", "third"}
    assert (inst.secrets_dir / "wiki-team-token").read_text(encoding="utf-8") == TOKEN + "\n"
    assert (inst.home / "wikis" / "team").is_dir()
    page = _followed(client, response)
    assert _ok(_card(page, "wiki")) == ["Entfernt."] and "wiki" in _opened(page)
    assert _remove_wiki(client, "third").status_code == 303
    assert _remove_wiki(client, "wiki").status_code == 303
    assert set(load_config(inst.config_path).sinks) == {"home"}
    # One gone in the meantime is refused.
    before = inst.config_path.read_bytes()
    response = _remove_wiki(client, "wiki")
    assert response.status_code == 422
    assert "inzwischen geändert" in _text(response)
    assert inst.config_path.read_bytes() == before


def test_the_rules_of_several_wikis_show_at_the_form(client, inst):
    # The core checks them on save (a branch of its own, the tags within the home wiki's): its
    # message stands at the form that adds the wiki, the inputs kept, the file unchanged.
    inst.config_path.write_text(SOURCE + HOME_WIKI + 'tags = ["ai"]\n', encoding="utf-8")
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")           # homelab, ai
    assert _wiki(client, tags=["ai"]).status_code == 303
    before = inst.config_path.read_bytes()
    for sent, message in (
            ({"web_url": WEB, "tags": ["ai"]}, "derselbe Forge-Branch"),
            ({"web_url": TEAM_WEB}, "diesem Wiki einen Tag-Filter darin geben"),
            ({"web_url": TEAM_WEB, "tags": ["homelab"]}, "homelab nicht im Home-Wiki")):
        response = _wiki(client, name="team", **sent)
        assert response.status_code == 422, sent
        card = _card(_parsed(response), "wiki")
        [refusal] = _warns(card)
        assert message in refusal, sent
        assert _forms(card) == [("Ändern", False), ("Wiki hinzufügen", True)]
        assert fields(_form_of(card))["name"] == "team"
        assert inst.config_path.read_bytes() == before
    assert _wiki(client, name="team", web_url=TEAM_WEB, tags=["ai"]).status_code == 303
    assert load_config(inst.config_path).sinks["team"].tags == ("ai",)


def test_the_only_wiki_stays_while_a_summary_bank_needs_it(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _wiki(client).status_code == 303
    assert _bank(client, content="summary").status_code == 303
    before = inst.config_path.read_bytes()
    response = _remove_wiki(client, "wiki")
    assert response.status_code == 422
    assert "braucht ein Wiki-Ziel" in " ".join(_warns(_card(_parsed(response), "wiki")))
    assert inst.config_path.read_bytes() == before


def test_each_wiki_clones_its_own_working_copy(client, inst, runner):
    inst.config_path.write_text(SOURCE + HOME_WIKI, encoding="utf-8")
    (inst.home / "wikis" / "home").mkdir(parents=True)
    assert _bank(client).status_code == 303
    assert _wiki(client).status_code == 303
    assert runner.current().wait(TIMEOUT)                 # the clone the save started
    assert _wiki(client, name="team", web_url=TEAM_WEB).status_code == 303
    last = runner.current()
    assert last.wait(TIMEOUT)
    write_wiki_settings(inst.home / "wikis" / "wiki")          # as the init leaves it
    card = _card(_page(client), "wiki")
    assert _row(card, "wiki").all('form[action*="/init"]') == []
    assert _infos(card) == [NEXT_INIT]                                     # team has none yet
    form(_row(card, "team"), "/settings/wiki/team/init")
    # Only a wiki of spine.toml: a bank, or a name it does not have, starts nothing.
    for name in ("own", "gone"):
        response = client.post(f"{BASE}/settings/wiki/{name}/init", headers=OWN)
        assert response.status_code == 422, name
        assert "inzwischen geändert" in _text(response)
        assert runner.current() is last
    response = client.post(f"{BASE}/settings/wiki/team/init", headers=OWN)
    assert response.status_code == 303
    job = runner.current()
    assert job is not None and job.title == "Arbeitskopie anlegen"
    assert job.wait(TIMEOUT)
    # The box of its topic pages unticked: `--pages no`.
    argv = ["wiki", "init", "--sink", "team", "--pages", "no",
            "--config", str(inst.config_path.resolve())]
    assert "argv " + json.dumps(argv) in job.tail(100)


def test_a_local_wiki_written_by_hand_keeps_working(client, complete, runner):
    # A further wiki without a forge (local), written by hand: the page shows it with "Prüfen"
    # and "Entfernen" (and "Arbeitskopie anlegen" while it has none); it has no form.
    inst = complete
    _edit(inst, 'provider = "wiki"\n', 'provider = "wiki"\nhome = true\n')
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('[sinks.local]\nprovider = "wiki"\nrepo = "wikis/local"\n')
    # Its settings, maintained by another: no form of them either.
    write_wiki_settings(inst.home / "wikis" / "local", maintainer="Bo Other")
    assert read_settings(inst).config_error is None
    card = _card(_page(client), "wiki")
    row = _row(card, "local")
    assert "lokal" in row.chips and "Token" not in row.text
    form(row, "/settings/check/sink-local")
    form(row, "/settings/wiki/local/remove")
    assert row.all('form[action*="/init"]') == []
    assert card.all("input[name=original_name][value=local]") == []     # no form of its own
    assert _forms(card) == [("Ändern", False), ("Wiki hinzufügen", False)]
    assert FORGE_ONLY in _more(card).text                           # the help says why
    # Its form forced past the page: refused at the card, the file unchanged, no job.
    before = inst.config_path.read_bytes()
    response = _wiki(client, original_name="local", name="local", web_url=TEAM_WEB)
    assert response.status_code == 422 and runner.current() is None
    [refusal] = _warns(_card(_parsed(response), "wiki"))
    assert refusal.startswith("Dieses Wiki hat keine Verbindung") and FORGE_ONLY in refusal
    assert inst.config_path.read_bytes() == before
    assert _remove_wiki(client, "local").status_code == 303
    assert set(load_config(inst.config_path).sinks) == {HOME, "own"}


# --- the home wiki ----------------------------------------------------------------------------

def test_a_new_forge_wiki_is_a_further_wiki(client, inst):
    # The form writes no home, neither on the new wiki nor on another one.
    inst.config_path.write_text(SOURCE + HOME_WIKI, encoding="utf-8")
    assert _wiki(client).status_code == 303
    assert _wiki(client, name="team", web_url=TEAM_WEB).status_code == 303
    sinks = load_config(inst.config_path).sinks
    assert [(name, sink.home) for name, sink in sinks.items()] == [
        ("home", True), ("wiki", None), ("team", None)]
    assert _lines(inst, "home") == ["home = true"]
    # Without the home wiki the core asks for one: the app never makes a forge wiki the home.
    inst.config_path.write_text(SOURCE + f'[wikis.wiki]\nweb_url = "{WEB}"\n'
                                'forge = "forgejo"\n[sinks.wiki]\nprovider = "wiki"\n'
                                'repo = "wikis/wiki"\nwiki = "wiki"\n', encoding="utf-8")
    response = _wiki(client, name="team", web_url=TEAM_WEB)
    assert response.status_code == 422
    assert "home = true bei genau einem setzen" in " ".join(
        _warns(_card(_parsed(response), "wiki")))
    assert _lines(inst, "home") == []


def test_the_home_wiki_stays(client, inst):
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(SOURCE + LLM + HOME_WIKI, encoding="utf-8")
    (inst.home / "wikis" / "home").mkdir(parents=True)
    row = _row(_card(_page(client), "wiki"), "home")
    assert HOME_LINE in row.text and "Entfernen" not in row.text
    assert row.all('form[action*="/remove"]') == []
    assert f"{HOME_LINE} · wikis/home" in row.text                      # its working copy
    # The only wiki, forced past the page: refused at the card, the file unchanged.
    before = inst.config_path.read_bytes()
    response = _remove_wiki(client, "home")
    assert response.status_code == 422
    page = _parsed(response)
    assert _warns(_card(page, "wiki")) == [NO_HOME_REMOVAL] and "wiki" in _opened(page)
    assert inst.config_path.read_bytes() == before


def test_the_home_wiki_goes_without_a_language_model(client, inst):
    # Without [enrich] the app does not set it up again (and every run would skip it): it can
    # be removed; its working copy stays.
    inst.config_path.write_text(SOURCE + HOME_WIKI, encoding="utf-8")
    (inst.home / "wikis" / "home").mkdir(parents=True)
    row = _row(_card(_page(client), "wiki"), "home")
    assert HOME_LINE in row.text
    assert form(row, "/settings/wiki/home/remove").one("button").text == "Entfernen"
    response = _remove_wiki(client, "home")
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sinks?removed=wiki#wiki"
    assert load_config(inst.config_path).sinks == {}
    assert (inst.home / "wikis" / "home").is_dir()


def test_a_local_wiki_without_working_copy_gets_one_from_the_cli(client, inst, runner):
    # `spine wiki init` makes the folder of a wiki without a forge a git repository.
    inst.config_path.write_text(SOURCE + HOME_WIKI, encoding="utf-8")
    card = _card(_page(client), "wiki")
    form(_row(card, "home"), "/settings/wiki/home/init")
    assert _infos(card) == [NEXT_LOCAL]
    response = client.post(f"{BASE}/settings/wiki/home/init", headers=OWN)
    assert response.status_code == 303
    job = runner.current()
    assert job.title == "Arbeitskopie anlegen" and job.wait(TIMEOUT)
    argv = ["wiki", "init", "--sink", "home", "--pages", "no",
            "--config", str(inst.config_path.resolve())]
    assert "argv " + json.dumps(argv) in job.tail(100)


def test_the_hindsight_help_names_no_condition_of_a_wiki(client, complete):
    banks = _card(_page(client), "hindsight").text
    assert "wenn ein Wiki eingerichtet ist" not in banks
    assert "gibt es, sobald das Sprachmodell eingerichtet ist" in banks


# --- the settings of a wiki: its _meta/wiki.toml ----------------------------------------------

def _settings_line(card: Node, name: str) -> str:
    """The line of the wiki `name`'s row that says its _meta/wiki.toml."""
    return _row(card, name).one("[data-wiki-settings]").text


def _settings_form(card: Node, name: str) -> Node | None:
    """The form that changes the settings of the wiki `name`; None without one."""
    found = card.all(f'form[action^="/settings/wiki/{name}/settings"]')
    assert len(found) <= 1
    return found[0] if found else None


def _wiki_settings(client, name: str, **sent):
    """Post the settings form of the wiki `name` as the page sends it: the maintainer AUTHOR and
    the box "Chats" unless given; a box given as None is not sent (unticked)."""
    data = {"maintainer": AUTHOR, "accepts": ["chats"], **sent}
    data = {key: value for key, value in data.items() if value is not None}
    return client.post(f"{BASE}/settings/wiki/{name}/settings", data=data, headers=OWN)


def test_a_wiki_row_shows_its_settings_from_the_repository(client, complete):
    # Read from the working copy's _meta/wiki.toml, never written by the app itself.
    repo = complete.home / "wikis" / HOME
    card = _card(_page(client), "wiki")
    assert _settings_line(card, HOME) == (
        "keine _meta/wiki.toml: „Einstellungen anlegen“ schreibt sie")
    assert _settings_form(card, HOME) is None
    write_wiki_settings(repo, maintainer="Bo Other", pages=False, accepts=["chats", "facts"])
    card = _card(_page(client), "wiki")
    assert _settings_line(card, HOME) == (
        "Themenseiten: nein · Maintainer: Bo Other · nimmt an: Chats, Fakten · Agenten: nein")
    assert _settings_form(card, HOME) is None             # only the maintainer changes them
    write_wiki_settings(repo, agents=True)                # the author is the maintainer
    card = _card(_page(client), "wiki")
    assert _settings_line(card, HOME) == (
        f"Themenseiten: ja · Maintainer: {AUTHOR} · nimmt an: Chats · Agenten: ja")
    form_ = _settings_form(card, HOME)
    assert form_.closest(".sink-item")["id"] == f"sink-{HOME}"
    assert fields(form_) == {"maintainer": AUTHOR, "accepts": "chats", "topic_pages": "on",
                             "agents": "on"}
    assert form_.one("button[type=submit]").text == "Einstellungen ändern"
    # One that cannot be used says why; it has no form, and nothing offers to write it anew.
    (repo / "_meta" / "wiki.toml").write_text("maintainer = 3\n", encoding="utf-8")
    card = _card(_page(client), "wiki")
    assert _settings_line(card, HOME) == (
        "Einstellungen nicht lesbar: _meta/wiki.toml: maintainer must be a string")
    assert _settings_form(card, HOME) is None
    assert _row(card, HOME).all('form[action*="/init"]') == []


SET_UP_SETTINGS = "Einstellungen anlegen"


def test_a_working_copy_without_settings_gets_them_from_wiki_init(client, complete, runner):
    # A wiki set up anew on a working copy that stays (removed and added again, an instance from
    # before _meta/wiki.toml): `spine wiki init` writes the settings into it (the CLI finds the
    # repo present). The home wiki never builds pages: no box, always `--pages no`.
    inst = complete
    _edit(inst, 'provider = "wiki"\n', 'provider = "wiki"\nhome = true\n')
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('[sinks.local]\nprovider = "wiki"\nrepo = "wikis/local"\n')
    (inst.home / "wikis" / "local").mkdir()
    card = _card(_page(client), "wiki")
    config = str(inst.config_path.resolve())
    for name, box, pages in ((HOME, False, "no"), ("local", True, "yes")):
        row = _row(card, name)
        init = form(row, f"/settings/wiki/{name}/init")
        button = init.one("button")
        assert button.text == SET_UP_SETTINGS and not disabled(button)
        assert button["title"] == ("Schreibt die _meta/wiki.toml in die vorhandene Arbeitskopie "
                                   "(spine wiki init)")
        assert (init.first("input[name=init_pages]") is not None) is box, name
        if box:
            assert init.one("input[name=init_pages]").has("checked")
        response = client.post(f"{BASE}/settings/wiki/{name}/init", data={"init_pages": "on"},
                               headers=OWN)
        assert response.status_code == 303
        job = runner.current()
        assert job.title == SET_UP_SETTINGS and job.wait(TIMEOUT)
        argv = ["wiki", "init", "--sink", name, "--pages", pages, "--config", config]
        assert "argv " + json.dumps(argv) in job.tail(100), name
    # Once written, the row shows them and offers no init.
    write_wiki_settings(inst.home / "wikis" / "local")
    assert _row(_card(_page(client), "wiki"), "local").all('form[action*="/init"]') == []


def test_the_home_wiki_s_settings_form_has_no_box_for_pages(client, complete, runner):
    _edit(complete, 'provider = "wiki"\n', 'provider = "wiki"\nhome = true\n')
    write_wiki_settings(complete.home / "wikis" / HOME, pages=False)
    form_ = _settings_form(_card(_page(client), "wiki"), HOME)
    assert form_.first("input[name=topic_pages]") is None
    assert fields(form_) == {"maintainer": AUTHOR, "accepts": "chats"}
    assert _wiki_settings(client, HOME, topic_pages="on").status_code == 303
    job = runner.current()
    assert job.wait(TIMEOUT)
    assert '"--pages", "no"' in "\n".join(job.tail(100))
    # Without the box the form keeps what the settings say: pages set by hand stay on.
    write_wiki_settings(complete.home / "wikis" / HOME, pages=True)
    assert _wiki_settings(client, HOME).status_code == 303
    job = runner.current()
    assert job.wait(TIMEOUT)
    assert '"--pages", "yes"' in "\n".join(job.tail(100))


def test_the_settings_of_a_wiki_render_in_english(client, complete):
    write_wiki_settings(complete.home / "wikis" / HOME, accepts=["facts"])
    page = english_page(in_english(client).get(f"{BASE}/settings/sinks"))
    card = _card(page, "wiki")
    assert _settings_line(card, HOME) == (
        f"Topic pages: yes · Maintainer: {AUTHOR} · accepts: facts · Agents: no")
    form_ = _settings_form(card, HOME)
    assert [label.text for label in form_.all("label")] == [
        "Maintainer", "chats", "facts", "Build topic pages", "Agents may write"]
    assert form_.one("button[type=submit]").text == "Change settings"


def test_the_maintainer_changes_the_settings_by_a_job(client, complete, runner):
    write_wiki_settings(complete.home / "wikis" / HOME)
    response = _wiki_settings(client, HOME, accepts=["chats", "facts"], agents="on")
    assert response.status_code == 303 and response.headers["Location"] == "/settings/sinks"
    job = runner.current()
    assert job is not None and job.title == "Wiki-Einstellungen ändern"
    assert job.wait(TIMEOUT)
    argv = ["wiki", "settings", "--sink", HOME, f"--maintainer={AUTHOR}", "--accepts",
            "chats,facts", "--pages", "no", "--agents", "yes",
            "--config", str(complete.config_path.resolve())]
    assert "argv " + json.dumps(argv) in job.tail(100)
    # Nothing ticked: it accepts nothing (the CLI takes an empty list).
    response = _wiki_settings(client, HOME, accepts=None, topic_pages="on")
    assert response.status_code == 303
    job = runner.current()
    assert job.wait(TIMEOUT)
    argv = ["wiki", "settings", "--sink", HOME, f"--maintainer={AUTHOR}", "--accepts", "",
            "--pages", "yes", "--agents", "no", "--config", str(complete.config_path.resolve())]
    assert "argv " + json.dumps(argv) in job.tail(100)


def test_the_settings_of_a_wiki_are_refused_to_another_than_its_maintainer(
        client, complete, runner):
    repo = complete.home / "wikis" / HOME
    before = complete.config_path.read_bytes()
    # No settings file (or a sink that is gone): the page is stale.
    for name in (HOME, "gone"):
        response = _wiki_settings(client, name)
        assert response.status_code == 422, name
        assert "inzwischen geändert" in _text(response)
    write_wiki_settings(repo, maintainer="Bo Other")
    response = _wiki_settings(client, HOME)
    assert response.status_code == 422
    assert _warns(_card(_parsed(response), "wiki")) == [
        f"Nur der Maintainer „Bo Other“ ändert die Einstellungen dieses Wikis (du bist "
        f"„{AUTHOR}“)"]
    write_wiki_settings(repo)
    for maintainer in ("", "Bo:Other", " Bo"):
        response = _wiki_settings(client, HOME, maintainer=maintainer)
        assert response.status_code == 422, maintainer
        card = _card(_parsed(response), "wiki")
        assert _warns(card) == [
            "Der Maintainer ist ein Name: nicht leer, ohne Doppelpunkt und ohne Leerzeichen "
            "am Anfang oder Ende."]
        field = _settings_form(card, HOME).one("input[name=maintainer]")
        assert field["value"] == maintainer and field["aria-invalid"] == "true"
    assert runner.current() is None
    assert complete.config_path.read_bytes() == before


def test_with_author_is_a_box_of_the_banks_only(client, inst):
    # A wiki's chat files always name the author (a wiki does not take with_author): its forms
    # have no box, and one sent anyway is not written.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _bank(client).status_code == 303
    assert _wiki(client).status_code == 303
    page = _page(client)
    wikis, banks = _card(page, "wiki"), _card(page, "hindsight")
    for each in (_form_of(wikis), _form_of(wikis, "wiki")):
        assert each.first("input[name=with_author]") is None
    for each in (_form_of(banks), _form_of(banks, "own")):
        assert each.one("input[name=with_author]").closest("label").text == "mit Autor"
    assert _wiki(client, original_name="wiki", with_author="on").status_code == 303
    assert _lines(inst, "with_author") == []


HOME_NEEDS_AUTHOR = "Sobald er gesetzt ist, legt die App das Home-Wiki an."


def test_a_wiki_needs_an_author_first(client, inst, runner):
    inst.config_path.write_text(SOURCE_WITHOUT_AUTHOR, encoding="utf-8")
    card = _card(_page(client), "wiki")
    assert _infos(card) == [NEEDS_AUTHOR]
    assert card.one('a[href="/settings/sinks?open=author#author"]').text == "Autor"
    # Its form forced past the note: refused before the core sees it, nothing written.
    before = inst.config_path.read_bytes()
    response = _wiki(client)
    assert response.status_code == 422 and runner.current() is None
    assert _warns(_card(_parsed(response), "wiki")) == [NEEDS_AUTHOR]
    assert inst.config_path.read_bytes() == before
    assert _author(client, AUTHOR).status_code == 303
    assert NEEDS_AUTHOR not in _page(client).text
    assert _wiki(client).status_code == 303
    assert runner.current().wait(TIMEOUT)


def test_the_home_wiki_waits_for_the_author_and_comes_with_it(client, inst, runner):
    # With a language model and no author the app sets up no home wiki: the card says what is
    # missing; saving the author sets it up (`spine wiki init --pages no`).
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(SOURCE_WITHOUT_AUTHOR + LLM, encoding="utf-8")
    card = _card(_page(client), "wiki")
    assert _infos(card) == [f"{NEEDS_AUTHOR} {HOME_NEEDS_AUTHOR}"]
    response = _author(client, AUTHOR)
    assert response.headers["Location"] == "/settings/sinks?saved=author#author"
    assert load_config(inst.config_path).sinks["home"].home is True
    settings = read_wiki_settings(inst.home / "wikis" / "home")
    assert (settings.maintainer, settings.pages) == (AUTHOR, False)
    card = _card(_page(client), "wiki")
    assert _infos(card) == [] and _settings_line(card, "home") == (
        f"Themenseiten: nein · Maintainer: {AUTHOR} · nimmt an: Chats · Agenten: nein")


def test_creating_a_working_copy_asks_for_the_topic_pages(client, inst, runner):
    # `spine wiki init --pages yes|no`: what a new _meta/wiki.toml says (one the repository has
    # already wins). The home wiki never builds pages: no box, always `no`.
    inst.config_path.write_text(SOURCE + HOME_WIKI, encoding="utf-8")
    add = _form_of(_card(_page(client), "wiki"))
    box = add.one("input[type=checkbox][name=init_pages]")
    assert box.has("checked") and box.closest("label").text == "Themenseiten bauen"
    assert ("Hat das Repository schon eine _meta/wiki.toml, gelten deren Werte."
            in add.text)
    assert _wiki(client, name="team", web_url=TEAM_WEB, init_pages=None).status_code == 303
    job = runner.current()
    assert job.wait(TIMEOUT)
    config = str(inst.config_path.resolve())
    argv = ["wiki", "init", "--sink", "team", "--pages", "no", "--config", config]
    assert "argv " + json.dumps(argv) in job.tail(100)
    card = _card(_page(client), "wiki")
    init = form(_row(card, "team"), "/settings/wiki/team/init")
    assert init.one("input[type=checkbox][name=init_pages]").has("checked")
    assert _form_of(card, "team").one("input[name=init_pages]").has("checked")
    assert form(_row(card, "home"), "/settings/wiki/home/init").first(
        "input[name=init_pages]") is None
    for name, pages in (("team", "yes"), ("home", "no")):
        response = client.post(f"{BASE}/settings/wiki/{name}/init", data={"init_pages": "on"},
                               headers=OWN)
        assert response.status_code == 303
        job = runner.current()
        assert job.wait(TIMEOUT)
        argv = ["wiki", "init", "--sink", name, "--pages", pages, "--config", config]
        assert "argv " + json.dumps(argv) in job.tail(100), name
    # With its working copy there is nothing to set up: no box.
    (inst.home / "wikis" / "team").mkdir(parents=True)
    assert _form_of(_card(_page(client), "wiki"), "team").first(
        "input[name=init_pages]") is None


def test_creating_a_working_copy_asks_what_the_wiki_accepts(client, inst, runner):
    # `spine wiki init --accepts`: a wiki meant for facts must not get chats pushed into it.
    # The boxes stand beside the topic pages', chats ticked (the CLI's default); a page without
    # them (no marker init_accepts_box) leaves the default to the CLI.
    inst.config_path.write_text(SOURCE + HOME_WIKI, encoding="utf-8")
    add = _form_of(_card(_page(client), "wiki"))
    boxes = add.all("input[type=checkbox][name=init_accepts]")
    assert [(box["value"], box.has("checked")) for box in boxes] == [
        ("chats", True), ("facts", False)]
    assert [box.closest("label").text for box in boxes] == ["Chats", "Fakten"]
    assert "Ein Wiki nur für Fakten nimmt nur Fakten an" in add.text
    sent = fields(add) | {"name": "facts", "web_url": TEAM_WEB, "init_accepts": "facts"}
    assert client.post(f"{BASE}/settings/wiki", data=sent, headers=OWN).status_code == 303
    job = runner.current()
    assert job.wait(TIMEOUT)
    config = str(inst.config_path.resolve())
    argv = ["wiki", "init", "--sink", "facts", "--pages", "yes", "--accepts", "facts",
            "--config", config]
    assert "argv " + json.dumps(argv) in job.tail(100)
    # A refused form keeps the boxes as sent.
    refused = client.post(f"{BASE}/settings/wiki", data=sent | {"name": "Bad"}, headers=OWN)
    assert refused.status_code == 422
    boxes = _form_of(_card(_parsed(refused), "wiki")).all("input[name=init_accepts]")
    assert [(box["value"], box.has("checked")) for box in boxes] == [
        ("chats", False), ("facts", True)]
    # The row's button sends its boxes too: both, or none ("nothing").
    init = form(_row(_card(_page(client), "wiki"), "facts"), "/settings/wiki/facts/init")
    assert [(box["value"], box.has("checked"))
            for box in init.all("input[type=checkbox][name=init_accepts]")] == [
        ("chats", True), ("facts", False)]
    for accepts, given in ((["chats", "facts"], "chats,facts"), ([], "")):
        data = {"init_pages": "on", "init_accepts_box": "1", "init_accepts": accepts}
        response = client.post(f"{BASE}/settings/wiki/facts/init", data=data, headers=OWN)
        assert response.status_code == 303
        job = runner.current()
        assert job.wait(TIMEOUT)
        argv = ["wiki", "init", "--sink", "facts", "--pages", "yes", "--accepts", given,
                "--config", config]
        assert "argv " + json.dumps(argv) in job.tail(100), given
    # The home wiki's row has no boxes: it accepts chats, the CLI's default.
    assert form(_row(_card(_page(client), "wiki"), "home"), "/settings/wiki/home/init").first(
        "input[name=init_accepts]") is None


# --- the page rules of a wiki: its fold "Erweitert" ------------------------------------------

PAGE_KEYS = ("page_batch_tokens", "split_tokens", "related_limit", "related_min_shared",
             "split_excerpt_chars")


def _pages_fold(wiki_form: Node) -> Node | None:
    found = wiki_form.all("details.advanced")
    assert len(found) <= 1
    return found[0] if found else None


def test_a_wiki_with_pages_has_its_page_rules_under_advanced(client, inst):
    _enrich_toml(inst, "m", "max_output_tokens = 12000\n")
    assert _wiki(client).status_code == 303
    card = _card(_page(client), "wiki")
    fold = _pages_fold(_form_of(card, "wiki"))
    assert fold.one("summary").text == "Erweitert" and not is_open(fold)
    sent = fields(fold)
    assert list(sent) == list(PAGE_KEYS) and set(sent.values()) == {""}
    assert [fold.one(f"input[name={key}]")["placeholder"] for key in PAGE_KEYS] == [
        "Standard 20000", "Standard 4000", "Standard 5", "Standard 2", "Standard 600"]
    # The help names the rule of thumb, with the model's max_output_tokens.
    assert "ein Drittel" in fold.text and "12000" in fold.text and "4000" in fold.text
    assert _pages_fold(_form_of(card)) is not None                       # the one that adds


def test_the_page_rules_are_written_and_an_empty_field_takes_one_out(client, inst):
    _enrich_toml(inst, "m")
    assert _wiki(client).status_code == 303
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write("related_limit = 7\n")
    sent = fields(_form_of(_card(_page(client), "wiki"), "wiki"))
    assert sent["related_limit"] == "7"
    response = client.post(f"{BASE}/settings/wiki", headers=OWN,
                           data=sent | {"split_tokens": "10000", "related_limit": ""})
    assert response.status_code == 303, _warns(_parsed(response))
    sink = load_config(inst.config_path).sinks["wiki"]
    assert sink.page_rules == {"split_tokens": 10000}
    assert _lines(inst, "split_tokens") == ["split_tokens = 10000"]
    fold = _pages_fold(_form_of(_card(_page(client), "wiki"), "wiki"))
    assert is_open(fold) and fields(fold)["split_tokens"] == "10000"


def test_a_page_rule_the_request_lacks_stays_as_written(client, inst):
    _enrich_toml(inst, "m")
    assert _wiki(client).status_code == 303
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write("split_tokens = 9000\n")
    sent = {key: value for key, value in fields(_form_of(_card(_page(client), "wiki"), "wiki"))
            .items() if key not in PAGE_KEYS}
    assert client.post(f"{BASE}/settings/wiki", data=sent | {"branch": "dev"},
                       headers=OWN).status_code == 303
    assert load_config(inst.config_path).sinks["wiki"].page_rules == {"split_tokens": 9000}


@pytest.mark.parametrize("value", ["4k", "4000.5", "-1"])
def test_a_page_rule_that_is_no_whole_number_is_refused(client, inst, value):
    _enrich_toml(inst, "m")
    assert _wiki(client).status_code == 303
    before = inst.config_path.read_bytes()
    sent = fields(_form_of(_card(_page(client), "wiki"), "wiki"))
    response = client.post(f"{BASE}/settings/wiki", data=sent | {"split_tokens": value},
                           headers=OWN)
    assert response.status_code == 422
    card = _card(_parsed(response), "wiki")
    assert "Bitte bei „split_tokens“ eine ganze Zahl angeben" in " ".join(_warns(card))
    fold = _pages_fold(_form_of(card, "wiki"))
    assert is_open(fold) and fields(fold)["split_tokens"] == value
    assert inst.config_path.read_bytes() == before
    # Zero is the core's refusal.
    response = client.post(f"{BASE}/settings/wiki", data=sent | {"split_tokens": "0"},
                           headers=OWN)
    assert response.status_code == 422 and "split_tokens" in " ".join(
        _warns(_card(_parsed(response), "wiki")))
    assert inst.config_path.read_bytes() == before


def test_a_wiki_without_pages_has_no_page_rules_and_keeps_them(client, inst):
    # A wiki whose pages this instance does not build (its _meta/wiki.toml) shows no page
    # rules; a save sends none, so those written stay as they are.
    _enrich_toml(inst, "m")
    assert _wiki(client).status_code == 303
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write("split_tokens = 9000\n")
    write_wiki_settings(inst.home / "wikis" / "wiki", maintainer="Bea")
    form_ = _form_of(_card(_page(client), "wiki"), "wiki")
    assert _pages_fold(form_) is None
    response = client.post(f"{BASE}/settings/wiki", data=fields(form_), headers=OWN)
    assert response.status_code == 303, _warns(_parsed(response))
    assert load_config(inst.config_path).sinks["wiki"].page_rules == {"split_tokens": 9000}


# --- wikis on GitLab --------------------------------------------------------------------------

GITLAB_WEB = "https://gitlab.com/g/s/p"         # in a subgroup: no Forgejo address
GITLAB_WIKI = (f'[wikis.wiki]\nweb_url = "{GITLAB_WEB}"\n'
               'forge = "gitlab"\n[sinks.wiki]\n'
               'provider = "wiki"\nrepo = "wikis/wiki"\nwiki = "wiki"\n')


def _forge_options(wiki_form: Node) -> list[tuple[str, bool]]:
    """(value, selected) of the options of the form's forge field."""
    return [(value, chosen) for value, _, chosen in options(wiki_form.one("select[name=forge]"))]


def test_saving_a_gitlab_wiki_keeps_its_forge(client, inst):
    # Spec §7.1: saving a GitLab wiki never turns it into a Forgejo one, also from a page that
    # sends no forge (an older one), only the branch changed.
    inst.config_path.write_text(SOURCE + GITLAB_WIKI, encoding="utf-8")
    for forge, branch in ((None, "dev"), ("gitlab", "main")):
        response = _wiki(client, original_name="wiki", name="wiki", web_url=GITLAB_WEB,
                         branch=branch, forge=forge)
        assert response.status_code == 303, forge
        sink = load_config(inst.config_path).sinks["wiki"]
        assert (sink.forge, sink.web_url, sink.branch) == ("gitlab", GITLAB_WEB, branch)
        assert _lines(inst, "forge") == ['forge = "gitlab"']
        assert _lines(inst, "web_url") == [f'web_url = "{GITLAB_WEB}"']


def test_wiki_form_offers_the_forges(client, inst):
    # R-F1: a new wiki starts on Forgejo, GitLab is offered; a wiki shows its own forge.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    add = _form_of(_card(_page(client), "wiki"))
    assert options(add.one("select[name=forge]")) == [("forgejo", "Forgejo", True),
                                                      ("github", "GitHub", False),
                                                      ("gitlab", "GitLab", False)]
    # One address: the repository's page, which Spine clones (web_url + ".git") and links.
    url = add.one("input[name=web_url]")
    assert url.closest("label").text == "Adresse des Repositorys (https)"
    assert url["placeholder"] == "https://gitlab.com/gruppe/projekt"
    hint = add.one(f"#{url['aria-describedby']}")
    assert hint.text == ("Die Adresse des Repositorys im Browser, z. B. "
                         "https://git.example.org/ich/wiki; von ihr klont Spine, und daraus "
                         "bildet es die Links auf die Seiten.")
    assert add.all("input[name=repo_url]") == []
    inst.config_path.write_text(SOURCE + GITLAB_WIKI, encoding="utf-8")
    card = _card(_page(client), "wiki")
    assert _forge_options(_form_of(card, "wiki")) == [("forgejo", False), ("github", False), ("gitlab", True)]
    assert _forge_options(_form_of(card)) == [("forgejo", True), ("github", False), ("gitlab", False)]
    # A refused form keeps the forge it sent, not the wiki's (GitLab) nor a new one's (Forgejo).
    response = _wiki(client, original_name="wiki", name="Bad Name", web_url=GITLAB_WEB,
                     forge="forgejo")
    assert response.status_code == 422
    edit = _form_of(_card(_parsed(response), "wiki"), "wiki")
    assert _forge_options(edit) == [("forgejo", True), ("github", False), ("gitlab", False)]
    response = _wiki(client, name="Bad Name", web_url=GITLAB_WEB, forge="gitlab")
    assert response.status_code == 422
    add = _form_of(_card(_parsed(response), "wiki"))
    assert _forge_options(add) == [("forgejo", False), ("github", False), ("gitlab", True)]


def test_an_unknown_forge_stays_in_the_form(client, inst):
    # A forge written by hand that the core does not know ("GitLab" for "gitlab") is shown as
    # it is, selected: saving the form unchanged is refused, never switched to Forgejo.
    inst.config_path.write_text(SOURCE + GITLAB_WIKI.replace('"gitlab"', '"GitLab"'),
                                encoding="utf-8")
    before = inst.config_path.read_bytes()
    card = _card(_page(client), "wiki")
    edit = _form_of(card, "wiki")
    assert options(edit.one("select[name=forge]")) == [
        ("forgejo", "Forgejo", False), ("github", "GitHub", False), ("gitlab", "GitLab", False),
        ("GitLab", "GitLab (unbekannt)", True)]
    assert _forge_options(_form_of(card)) == [("forgejo", True), ("github", False), ("gitlab", False)]
    response = _wiki(client, original_name="wiki", name="wiki", web_url=GITLAB_WEB,
                     forge="GitLab")
    assert response.status_code == 422
    card = _card(_parsed(response), "wiki")
    assert "Unbekannte Forge" in _refusal(card)
    assert _forge_options(_form_of(card, "wiki")) == [
        ("forgejo", False), ("github", False), ("gitlab", False), ("GitLab", True)]
    assert inst.config_path.read_bytes() == before


def test_a_new_gitlab_wiki(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    response = _wiki(client, forge="gitlab", web_url=GITLAB_WEB, token=TOKEN)
    assert response.status_code == 303
    sink = load_config(inst.config_path).sinks["wiki"]
    assert (sink.provider, sink.forge, sink.web_url, sink.branch) == (
        "wiki", "gitlab", GITLAB_WEB, "main")
    assert _lines(inst, "forge") == ['forge = "gitlab"']
    assert (inst.secrets_dir / "wiki-wiki-token").read_text(encoding="utf-8") == TOKEN + "\n"


def test_switching_forge_checks_the_address_by_the_new_forge(client, inst):
    # A subgroup address is no Forgejo address: the core's message for Forgejo, which names the
    # address form and never the value; nothing written.
    inst.config_path.write_text(SOURCE + GITLAB_WIKI, encoding="utf-8")
    before = inst.config_path.read_bytes()
    response = _wiki(client, original_name="wiki", name="wiki", web_url=GITLAB_WEB,
                     forge="forgejo")
    assert response.status_code == 422
    message = _refusal(_card(_parsed(response), "wiki"))
    assert "http(s)://host/owner/repo" in message and GITLAB_WEB not in message
    assert inst.config_path.read_bytes() == before
    # The other way round, a Forgejo address on GitLab passes (owner/repo is a project path).
    assert _wiki(client, original_name="wiki", name="wiki", web_url=WEB,
                 forge="forgejo").status_code == 303
    assert load_config(inst.config_path).sinks["wiki"].forge == "forgejo"


@pytest.mark.parametrize("original", ["", "wiki"])
def test_an_unknown_forge_is_refused(client, inst, original):
    # Editing refuses on the GitLab wiki there is, a new wiki on a file without one.
    inst.config_path.write_text(SOURCE + GITLAB_WIKI if original else SOURCE, encoding="utf-8")
    before = inst.config_path.read_bytes()
    for forge in ("bitbucket", ""):
        response = _wiki(client, original_name=original, name="wiki", web_url=GITLAB_WEB,
                         forge=forge, token=TOKEN)
        assert response.status_code == 422, forge
        message = _refusal(_card(_parsed(response), "wiki"))
        assert "Unbekannte Forge" in message and "Token ist nicht gespeichert" in message
        assert inst.config_path.read_bytes() == before
        assert not (inst.secrets_dir / "wiki-wiki-token").exists()


def test_wiki_help_names_both_forges(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    help = _help(_card(_page(client), "wiki")).text
    assert "Forgejo" in help and "GitLab" in help
    assert "Developer" in help
    assert "mit den Scopes read_api und write_repository" in help
    assert "Der erste Push in ein leeres Projekt braucht einen Maintainer" in help
    assert "Gib dem Token dort Push-Rechte" in help
    assert "Zweigschutz gibt es bei einem privaten Repository nur mit GitHub Pro oder Team" in help


def _regen_form(card: Node, name: str) -> Node | None:
    """The form that rebuilds all topic pages of the wiki `name`; None without one."""
    found = card.all(f'form[action^="/settings/wiki/{name}/regen"]')
    assert len(found) <= 1
    return found[0] if found else None


def test_the_regen_button_is_the_maintainers_with_pages_only(client, complete):
    repo = complete.home / "wikis" / HOME
    write_wiki_settings(repo, pages=False)
    assert _regen_form(_card(_page(client), "wiki"), HOME) is None
    write_wiki_settings(repo, pages=True, maintainer="Bo Other")
    assert _regen_form(_card(_page(client), "wiki"), HOME) is None
    write_wiki_settings(repo, pages=True)
    form_ = _regen_form(_card(_page(client), "wiki"), HOME)
    assert form_.one("button[type=submit]").text == "Alle Themenseiten neu bauen"
    assert "Linklisten kosten nichts" in form_["onsubmit"]


def test_the_regen_button_rebuilds_all_pages_by_a_job(client, complete, runner):
    write_wiki_settings(complete.home / "wikis" / HOME, pages=True)
    response = client.post(f"{BASE}/settings/wiki/{HOME}/regen", headers=OWN)
    assert response.status_code == 303 and response.headers["Location"] == "/settings/sinks"
    job = runner.current()
    assert job is not None and job.title == "Alle Themenseiten neu bauen"
    assert job.wait(TIMEOUT)
    argv = ["wiki", "regen", "--sink", HOME, "--all",
            "--config", str(complete.config_path.resolve())]
    assert "argv " + json.dumps(argv) in job.tail(100)


def test_the_regen_is_refused_to_another_than_the_maintainer(client, complete, runner):
    repo = complete.home / "wikis" / HOME
    for kw in ({"maintainer": "Bo Other", "pages": True}, {"pages": False}):
        write_wiki_settings(repo, **kw)
        response = client.post(f"{BASE}/settings/wiki/{HOME}/regen", headers=OWN)
        assert response.status_code == 422
        assert runner.current() is None
    response = client.post(f"{BASE}/settings/wiki/gone/regen", headers=OWN)
    assert response.status_code == 422 and runner.current() is None
