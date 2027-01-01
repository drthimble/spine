"""spine_app.web.settings.data: the page Daten & Instanz, here its Thalamus card (backup and
restore: test_app_backup.py). Helpers: tests/app_settings_helpers.py."""
import json
import os
from datetime import datetime
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")
pytest.importorskip("tomlkit")

from spine_app.app_table import read_app_settings               # noqa: E402
from spine_app.companions import COLLICULUS, THALAMUS, CompanionError  # noqa: E402
from spine_app.release_check import Release                    # noqa: E402
from tests.app_helpers import (BASE, OWN, app, client, fake_colliculus, fake_thalamus,  # noqa: E402,F401
                               github_answers, github_fails, github_is_not_asked, in_english,
                               published, runner, secret, companion_handovers, companion_scenario)
from tests.app_html import Node, disabled, english_page, form, is_open  # noqa: E402
from tests.app_settings_helpers import (NOT_INSTALLED, SOURCE, _card, _fold,  # noqa: E402,F401
                                        _followed, _help, _infos, inst, _no_companion, _ok, _opened,
                                        _page, _parsed, _refusal, _states)


# --- Thalamus ---------------------------------------------------------------------------------

THALAMUS_TEXT = ("Thalamus lässt Claude Desktop und Claude Code deine Wikis und Banken lesen. Ist "
                 "der Schalter an, startet er mit Spine; die Karte auf der Übersicht und "
                 "„Thalamus ↗“ in der Seitenleiste öffnen ihn.")


def _thalamus_at(monkeypatch, exe: Path) -> None:
    """Thalamus is installed as `exe` (a fake_thalamus)."""
    monkeypatch.setattr(THALAMUS, "find", lambda argv0=None: exe)


def _switch(client, on: bool):
    """The Thalamus card's form as a browser sends it: `on` only while the box is ticked."""
    return client.post(f"{BASE}/settings/thalamus", data={"on": "on"} if on else {},
                       headers=OWN)


def _thalamus_box(card: Node) -> Node:
    box = form(card, "/settings/thalamus").one("input[type=checkbox][name=on]")
    assert box.closest("label").text == "Thalamus mit Spine starten"
    return box


def test_thalamus_switch_on_writes_and_starts(client, inst, fake_thalamus, monkeypatch):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    _thalamus_at(monkeypatch, fake_thalamus)
    page = _page(client, part="data")
    card = _card(page, "thalamus")
    assert _states(page)["thalamus"] == "aus" and "thalamus" not in _opened(page)
    assert _help(card).text == THALAMUS_TEXT
    assert not _thalamus_box(card).has("checked") and not disabled(_thalamus_box(card))
    assert NOT_INSTALLED not in card.text
    response = _switch(client, True)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/data?started=thalamus#thalamus"
    assert read_app_settings(inst.config_path).thalamus is True
    assert inst.config_path.read_text(encoding="utf-8") == SOURCE + "\n[app]\nthalamus = true\n"
    url = THALAMUS.running_url(fake_thalamus)
    assert url is not None
    starts = (fake_thalamus.parent / "starts.log").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in starts] == [
        ["app", "--include", str(inst.config_path), "--no-browser"]]
    assert "started" in (inst.logs_dir / THALAMUS.log_name).read_text(encoding="utf-8")
    page = _followed(client, response)
    card = _card(page, "thalamus")
    assert _states(page)["thalamus"] == "an" and "thalamus" in _opened(page)
    assert _ok(card) == ["Gespeichert. Thalamus läuft."]
    assert _thalamus_box(card).has("checked")
    # Saved once more while it runs: the include goes to the running one, no second start.
    assert _switch(client, True).status_code == 303
    assert THALAMUS.running_url(fake_thalamus) == url
    assert len((fake_thalamus.parent / "starts.log").read_text(encoding="utf-8").splitlines()) == 1
    assert companion_handovers(fake_thalamus, 1) == [
        ["app", "--include", str(inst.config_path), "--no-browser"]]


@pytest.mark.parametrize("app_before, app_after", [
    ("[app]\nthalamus = true\n", ""),
    ("[app]\nport = 47200\nthalamus = true\n", "[app]\nport = 47200\n")],
    ids=["app_goes", "app_stays"])
def test_thalamus_switch_off_removes_the_key_and_stops(client, inst, fake_thalamus, monkeypatch,
                                                      app_before, app_after):
    # Off, the key goes, and [app] with it when nothing else is left in it.
    inst.config_path.write_text(SOURCE + app_before, encoding="utf-8")
    _thalamus_at(monkeypatch, fake_thalamus)
    THALAMUS.start(fake_thalamus, inst.config_path, inst.logs_dir)
    page = _page(client, part="data")
    assert _states(page)["thalamus"] == "an"
    assert _thalamus_box(_card(page, "thalamus")).has("checked")
    response = _switch(client, False)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/data?stopped=thalamus#thalamus"
    assert inst.config_path.read_text(encoding="utf-8") == SOURCE + app_after
    assert THALAMUS.running_url(fake_thalamus) is None
    page = _followed(client, response)
    assert _states(page)["thalamus"] == "aus"
    assert _ok(_card(page, "thalamus")) == ["Gespeichert. Thalamus ist gestoppt."]
    # Off once more, with none running (or answering): nothing stopped, and it says so.
    response = _switch(client, False)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/data?not_running=thalamus#thalamus"
    assert inst.config_path.read_text(encoding="utf-8") == SOURCE + app_after
    assert _ok(_card(_followed(client, response), "thalamus")) == [
        "Gespeichert. Thalamus läuft nicht oder antwortet nicht."]


def test_thalamus_switch_confirmations_in_english(client, inst, fake_thalamus, monkeypatch):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    _thalamus_at(monkeypatch, fake_thalamus)
    client = in_english(client)
    for on, said in ((True, "Saved. Thalamus is running."),
                     (False, "Saved. Thalamus has stopped."),
                     (False, "Saved. Thalamus is not running or does not answer.")):
        response = _switch(client, on)
        assert response.status_code == 303
        page = english_page(client.get(f"{BASE}{response.headers['Location']}"))
        assert _ok(_card(page, "thalamus")) == [said]


def test_thalamus_start_without_output_names_the_log(client, inst, fake_thalamus, monkeypatch):
    # A start that printed nothing (an empty log) names the log instead, as the overview does.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    _thalamus_at(monkeypatch, fake_thalamus)

    def fails(exe, config_path, logs_dir):
        raise CompanionError("")

    monkeypatch.setattr(THALAMUS, "start", fails)
    response = _switch(client, True)
    assert response.status_code == 422
    [warning] = _card(_parsed(response), "thalamus").all("[data-note=warn]")
    assert warning.text == ("Gespeichert, aber Thalamus ist nicht gestartet: keine Ausgabe, "
                            "siehe logs/thalamus.log")


def test_thalamus_start_error_is_shown(client, inst, fake_thalamus, monkeypatch):
    # The switch is saved (the next start of Spine tries again); the card shows Thalamus' output
    # under its heading, line by line.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    _thalamus_at(monkeypatch, fake_thalamus)
    companion_scenario(fake_thalamus, fail_start=True)
    response = _switch(client, True)
    assert response.status_code == 422
    assert read_app_settings(inst.config_path).thalamus is True
    card = _card(_parsed(response), "thalamus")
    assert is_open(_fold(card))
    [warning] = card.all("[data-note=warn]")
    assert warning.text.startswith("Gespeichert, aber Thalamus ist nicht gestartet:")
    assert warning.text.endswith("fake thalamus: cannot start")
    assert len(warning.all("br")) >= 1                      # the heading on a line of its own
    assert _thalamus_box(card).has("checked")
    # A stop that fails says so the same way; the key is gone all the same.
    companion_scenario(fake_thalamus)
    THALAMUS.start(fake_thalamus, inst.config_path, inst.logs_dir)
    companion_scenario(fake_thalamus, fail_quit=True)
    response = _switch(client, False)
    assert response.status_code == 422
    assert read_app_settings(inst.config_path).thalamus is False
    [warning] = _card(_parsed(response), "thalamus").all("[data-note=warn]")
    assert warning.text.startswith("Gespeichert, aber Thalamus ist nicht gestoppt:")
    assert warning.text.endswith("fake thalamus: cannot quit")


def test_switch_disabled_when_not_installed(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    page = _page(client, part="data")
    card = _card(page, "thalamus")
    assert _states(page)["thalamus"] == "nicht installiert"
    assert _infos(card) == [NOT_INSTALLED]
    assert disabled(_thalamus_box(card))
    # Sent all the same (a page from before Thalamus went): refused, nothing saved.
    response = _switch(client, True)
    assert response.status_code == 422
    assert _refusal(_card(_parsed(response), "thalamus")) == NOT_INSTALLED
    assert inst.config_path.read_text(encoding="utf-8") == SOURCE
    # Switched on before it went: it can still be switched off.
    inst.config_path.write_text(SOURCE + "[app]\nthalamus = true\n", encoding="utf-8")
    card = _card(_page(client, part="data"), "thalamus")
    assert _thalamus_box(card).has("checked") and not disabled(_thalamus_box(card))
    response = _switch(client, False)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/data?saved=thalamus#thalamus"
    assert inst.config_path.read_text(encoding="utf-8") == SOURCE


def test_not_installed_shown_once_on_refusal(client, inst):
    # The refusal says it: the info note under it goes, so the card does not say it twice.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    response = _switch(client, True)
    assert response.status_code == 422
    card = _card(_parsed(response), "thalamus")
    assert _refusal(card) == NOT_INSTALLED
    assert _infos(card) == []
    assert card.text.count(NOT_INSTALLED) == 1


def test_thalamus_card_in_english(client, inst):
    client = in_english(client)
    card = _card(english_page(client.get(f"{BASE}/settings/data")), "thalamus")
    assert card.one("[data-state]").text == "not installed"
    assert _infos(card) == ["Thalamus is not installed; reinstall Spine with Dr.Thimble."]
    assert _help(card).text == (
        "Thalamus lets Claude Desktop and Claude Code read your wikis and banks. While the "
        "switch is on, it starts with Spine; the card on the overview and “Thalamus ↗” in the "
        "sidebar open it.")


# --- Colliculus, the same card of its own ------------------------------------------------------

def _switch_colliculus(client, on: bool):
    return client.post(f"{BASE}/settings/colliculus", data={"on": "on"} if on else {},
                       headers=OWN)


def test_colliculus_switch_leaves_thalamus_alone(client, inst, fake_thalamus, fake_colliculus,
                                                 monkeypatch):
    inst.config_path.write_text(SOURCE + "[app]\nthalamus = true\n", encoding="utf-8")
    monkeypatch.setattr(THALAMUS, "find", lambda argv0=None: fake_thalamus)
    monkeypatch.setattr(COLLICULUS, "find", lambda argv0=None: fake_colliculus)
    thalamus = THALAMUS.start(fake_thalamus, inst.config_path, inst.logs_dir)
    page = _page(client, part="data")
    assert _states(page)["colliculus"] == "aus"
    card = _card(page, "colliculus")
    box = form(card, "/settings/colliculus").one("input[type=checkbox][name=on]")
    assert box.closest("label").text == "Colliculus mit Spine starten" and not box.has("checked")
    assert _help(card).text.startswith("Colliculus findet Fragen in den Chats deines Home-Wikis")

    response = _switch_colliculus(client, on=True)
    assert response.headers["Location"] == "/settings/data?started=colliculus#colliculus"
    assert COLLICULUS.running_url(fake_colliculus) is not None
    settings = read_app_settings(inst.config_path)
    assert settings.thalamus is True and settings.colliculus is True
    page = _followed(client, response)
    assert _ok(_card(page, "colliculus")) == ["Gespeichert. Colliculus läuft."]
    assert _ok(_card(page, "thalamus")) == []

    response = _switch_colliculus(client, on=False)
    assert response.headers["Location"] == "/settings/data?stopped=colliculus#colliculus"
    assert COLLICULUS.running_url(fake_colliculus) is None
    assert THALAMUS.running_url(fake_thalamus) == thalamus
    assert inst.config_path.read_text(encoding="utf-8") == SOURCE + "[app]\nthalamus = true\n"


def test_colliculus_cannot_be_switched_on_when_not_installed(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    response = _switch_colliculus(client, on=True)
    assert response.status_code == 422
    page = _parsed(response)
    assert _refusal(_card(page, "colliculus")) == NOT_INSTALLED.replace("Thalamus", "Colliculus")
    assert _infos(_card(page, "thalamus")) == [NOT_INSTALLED]       # no refusal there
    assert inst.config_path.read_text(encoding="utf-8") == SOURCE


def test_a_companion_s_confirmation_at_another_card_is_a_plain_one(client, inst):
    # An address typed by hand: no text about an app without a name.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    page = _parsed(client.get(f"{BASE}/settings/data?started=backup&stopped=sources"))
    assert "{name}" not in page.text and "Gespeichert.  " not in page.text


# --- New versions -----------------------------------------------------------------------------

NEW = Release("27a14p20", "Finds more.")


def _post_versions(client, on: bool):
    return client.post(f"{BASE}/settings/versions", data={"on": "on"} if on else {}, headers=OWN)


def _check_now(client):
    return client.post(f"{BASE}/settings/versions/check", headers=OWN)


def test_versions_card_needs_a_published_build(client, inst, monkeypatch):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    calls = github_answers(monkeypatch, github_is_not_asked)
    published(monkeypatch, None)
    assert not _page(client, part="data").all("[data-card=versions]")
    assert _post_versions(client, False).status_code == 404
    assert _check_now(client).status_code == 404
    assert calls == [] and inst.config_path.read_text(encoding="utf-8") == SOURCE


@pytest.mark.parametrize("before, off, on", [
    ("[app]\nupdate_check = true\n", "[app]\nupdate_check = false\n", ""),
    ("\n[app]\nport = 50000\n", "\n[app]\nport = 50000\nupdate_check = false\n",
     "\n[app]\nport = 50000\n")])
def test_versions_switch_writes_only_off(client, inst, monkeypatch, before, off, on):
    inst.config_path.write_text(SOURCE + before, encoding="utf-8")
    github_answers(monkeypatch, github_is_not_asked)
    published(monkeypatch, "26l30o11")
    page = _page(client, part="data")
    assert _states(page)["versions"] == "noch nicht geprüft"
    assert form(_card(page, "versions"), "/settings/versions").one("[name=on]").has("checked")
    response = _post_versions(client, False)
    assert response.headers["Location"] == "/settings/data?saved=versions#versions"
    assert inst.config_path.read_text(encoding="utf-8") == SOURCE + off
    page = _followed(client, response)
    assert _states(page)["versions"] == "aus" and _ok(_card(page, "versions")) == ["Gespeichert."]
    assert not form(_card(page, "versions"), "/settings/versions").one("[name=on]").has("checked")
    assert _post_versions(client, True).status_code == 303
    assert inst.config_path.read_text(encoding="utf-8") == SOURCE + on
    # Off and on again and again leaves no trace: the file does not grow.
    texts = set()
    for _ in range(3):
        _post_versions(client, False)
        _post_versions(client, True)
        texts.add(inst.config_path.read_text(encoding="utf-8"))
    assert len(texts) == 1


def test_check_now_asks_although_a_check_is_fresh(client, inst, monkeypatch):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    calls = github_answers(monkeypatch, lambda: NEW)
    published(monkeypatch, "26l30o11")
    assert _check_now(client).status_code == 303
    response = _check_now(client)
    assert calls == [True, True]
    assert response.headers["Location"] == "/settings/data?checked=versions#versions"
    page = _followed(client, response)
    card = _card(page, "versions")
    assert _ok(card) == ["Geprüft."] and _states(page)["versions"] == "27a14p20 ist da"
    assert "Zuletzt geprüft" in card.text
    assert card.one("a.btn").get("href") == NEW.url
    published(monkeypatch, "27a14p20")
    page = _page(client, part="data")
    assert _states(page)["versions"] == "aktuell" and not _card(page, "versions").all("a.btn")


def test_check_now_works_while_switched_off(client, inst, monkeypatch):
    inst.config_path.write_text(SOURCE + "\n[app]\nupdate_check = false\n", encoding="utf-8")
    calls = github_answers(monkeypatch, lambda: NEW)
    published(monkeypatch, "26l30o11")
    card = _card(_followed(client, _check_now(client)), "versions")
    assert calls == [True] and card.one("a.btn").get("href") == NEW.url
    assert not _parsed(client.get(f"{BASE}/")).all("#release")


@pytest.mark.parametrize("kind, detail, said", [
    ("unreachable", "no <route>", "GitHub hat nicht geantwortet: no <route>"),
    ("answer", "", "Die Antwort von GitHub nennt kein Release von Dr.Thimble.")])
def test_a_failed_check_is_told_here(client, inst, monkeypatch, kind, detail, said):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    github_answers(monkeypatch, github_fails(kind, detail))
    published(monkeypatch, "26l30o11")
    page = _followed(client, _check_now(client))
    card = _card(page, "versions")
    assert [note.text for note in card.all("[data-note=warn]")] == [said]
    assert _ok(card) == [] and "versions" in _opened(page)
    assert _states(page)["versions"] == "letzte Prüfung gescheitert"
    assert "Zuletzt geprüft" in card.text


def test_versions_card_names_the_last_backup(client, inst, monkeypatch):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    published(monkeypatch, "26l30o11")
    backup = inst.updates_dir / "backup-27a14p20"
    backup.mkdir(parents=True)
    assert str(backup) not in _card(_page(client, part="data"), "versions").text   # not whole
    manifest = backup / "manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    made = datetime(2027, 1, 1, 9, 41).timestamp()
    os.utime(manifest, (made, made))
    card = _card(_page(client, part="data"), "versions")
    assert card.one("code").text == str(backup)
    assert "1. Januar 2027, 09:41" in card.text


def test_versions_card_in_english(client, inst, monkeypatch):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    github_answers(monkeypatch, lambda: NEW)
    published(monkeypatch, "26l30o11")
    client = in_english(client)
    response = _check_now(client)
    page = english_page(client.get(f"{BASE}{response.headers['Location']}"))
    assert _ok(_card(page, "versions")) == ["Checked."]


def test_a_foreign_page_checks_nothing(client, inst, monkeypatch):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    calls = github_answers(monkeypatch, github_is_not_asked)
    published(monkeypatch, "26l30o11")
    assert client.post(f"{BASE}/settings/versions/check").status_code == 403
    assert client.post(f"{BASE}/settings/versions").status_code == 403
    assert calls == [] and inst.config_path.read_text(encoding="utf-8") == SOURCE


def test_check_now_works_with_a_config_that_cannot_be_used(client, inst, monkeypatch):
    inst.config_path.write_text("[app]\nport = 1\n", encoding="utf-8")
    github_answers(monkeypatch, lambda: NEW)
    published(monkeypatch, "26l30o11")
    card = _card(_followed(client, _check_now(client)), "versions")
    assert card.one("a.btn").get("href") == NEW.url
