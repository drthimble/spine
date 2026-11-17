"""spine_app.web: the settings page (spec §5.7, §5.8). The start logic opens it while the instance
is not configured; its forms change spine.toml through the core's check (config_edit), uploads
land in the source's folder only, "Prüfen" runs `spine check` as a job (tests/app_fake_spine.py
in place of `python -m spine`), and a refused request gets a German page."""
import html
import io
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")
pytest.importorskip("tomlkit")

from spine.config import load_config                            # noqa: E402
from spine.normalizer import NORMALIZERS                        # noqa: E402
from spine_app.actions import Runner                            # noqa: E402
from spine_app.instance import load_or_create_secret, open_instance  # noqa: E402
from spine_app.queries.settings import (FORMAT_NAMES, MAIN_FORMATS,  # noqa: E402
                                        OLDER_FORMATS, read_settings)
from spine_app.settings import read_app_settings                # noqa: E402
from spine_app.web import create_app                            # noqa: E402
from spine_app.web.routes import RUN_HINTS                      # noqa: E402
from spine_app.web.settings_routes import suggested_name        # noqa: E402

FAKE = Path(__file__).parent / "app_fake_spine.py"
REPO = Path(__file__).parent.parent
STATIC = REPO / "spine_app" / "web" / "static"
TIMEOUT = 20.0
PORT = 47117
BASE = f"http://127.0.0.1:{PORT}"
OWN = {"Origin": BASE}
SOURCE = 'db = "spine.db"\n[[knowledge]]\npath = "chats"\nformat = "claude-chat"\n'


@pytest.fixture
def inst(tmp_path):
    return open_instance(None, home=tmp_path / "inst")       # fresh: no source yet


@pytest.fixture
def secret(inst):
    return load_or_create_secret(inst)


@pytest.fixture
def runner(inst):
    runner = Runner(inst.config_path, inst.logs_dir, command=(sys.executable, str(FAKE)))
    yield runner
    runner.shutdown()


@pytest.fixture
def app(inst, secret, runner):
    return create_app(inst, secret=secret, port=PORT, shutdown=lambda: None, runner=runner)


@pytest.fixture
def client(app, secret):
    client = app.test_client()
    response = client.get(f"{BASE}/start", query_string={"key": secret})
    assert response.status_code == 303
    return client


def _page(client) -> str:
    response = client.get(f"{BASE}/settings")
    assert response.status_code == 200
    return response.get_data(as_text=True)


def _add(client, fmt, path=""):
    return client.post(f"{BASE}/settings/sources/add", data={"format": fmt, "path": path},
                       headers=OWN)


def _upload(client, index, name, content=b"[]", path="knowledge/claude-chat"):
    return client.post(f"{BASE}/settings/sources/{index}/upload",
                       data={"path": path, "file": (io.BytesIO(content), name)},
                       content_type="multipart/form-data", headers=OWN)


def _wait_until(condition, timeout: float = TIMEOUT) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached in time")
        time.sleep(0.01)


def _card(page: str, section: str) -> str:
    """The card `section` of the settings page."""
    start = page.index(f'<section class="card" id="{section}">')
    return page[start:page.index("</section>", start)]


def _note(text: str) -> str:
    """The confirmation `text` of a saved form, as the page shows it at its section."""
    return f'<div class="note ok inset" role="status"><p>{text}</p></div>'


# --- the start logic --------------------------------------------------------------------------

def test_unconfigured_instance_opens_settings(client, inst):
    # A fresh instance (no [[knowledge]]) and one the core rejects both open the settings.
    response = client.get(f"{BASE}/")
    assert response.status_code == 303 and response.headers["Location"] == "/settings"
    page = _page(client)
    assert "<h2>Einstellungen</h2>" in page and "Quellen" in page
    assert "Zuerst eine Quelle eintragen" in page
    assert ("<p>Eine Quelle ist ein Weg, auf dem deine Chats hereinkommen (claude.ai, Claude "
            "Code, …). Sobald eine eingetragen ist,") in page
    inst.config_path.write_text(SOURCE + "[enrich]\nmodel = 1\n", encoding="utf-8")
    response = client.get(f"{BASE}/")
    assert response.status_code == 303 and response.headers["Location"] == "/settings"
    page = _page(client)
    assert "Die spine.toml lässt sich nicht verwenden" in page
    assert "[enrich]" in page and str(inst.config_path) in page
    # A known error code goes along; anything else does not.
    response = client.get(f"{BASE}/", query_string={"error": "nosource"})
    assert response.headers["Location"] == "/settings?error=nosource"
    response = client.get(f"{BASE}/", query_string={"error": "<b>frei</b>"})
    assert response.headers["Location"] == "/settings"
    page = client.get(f"{BASE}/settings?error=nosource").get_data(as_text=True)
    assert "Die spine.toml hat noch keine Quelle." in page


def test_configured_instance_opens_overview(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    response = client.get(f"{BASE}/")
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert "<h2>Übersicht</h2>" in page


def test_navigation_marks_the_current_page(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    overview = client.get(f"{BASE}/").get_data(as_text=True)
    settings = _page(client)
    assert '<a class="on" href="/">' in overview and '<a href="/settings">' in overview
    assert '<a href="/">' in settings and '<a class="on" href="/settings">' in settings


# --- the confirmation of a saved form ---------------------------------------------------------

@pytest.mark.parametrize("query, card, text", [
    ("saved=sources", "sources", "Gespeichert."),
    ("uploaded=sources", "sources", "Datei hochgeladen."),
    ("removed=sources", "sources", "Entfernt."),
    ("saved=areas", "areas", "Gespeichert."),
    ("saved=enrich", "enrich", "Gespeichert."),
    ("checking=enrich", "enrich", "Gespeichert. Das Sprachmodell wird jetzt geprüft."),
    ("unchecked=enrich", "enrich", "Gespeichert. Das Prüfen läuft nicht von selbst, weil gerade "
                                   "ein Lauf läuft; drück später auf Prüfen."),
    ("removed=enrich", "enrich", "Entfernt."),
    ("saved=app", "enrich", "Gespeichert."),
    ("saved=author", "author", "Gespeichert."),
    ("removed=author", "author", "Entfernt."),
    ("saved=wiki", "wiki", "Gespeichert."),
    ("saved=hindsight", "hindsight", "Gespeichert."),
    ("removed=hindsight", "hindsight", "Entfernt."),
    ("areas_removed=wiki", "wiki", "Bereiche entfernt."),       # not the sink: its areas
    ("areas_removed=hindsight", "hindsight", "Bereiche entfernt.")])
def test_a_saved_form_says_so_at_its_section(client, query, card, text):
    page = client.get(f"{BASE}/settings?{query}").get_data(as_text=True)
    assert page.count('role="status"') == 1 and _note(text) in _card(page, card)


def test_the_confirmation_stands_at_the_form_it_is_for(client):
    # [app] and [enrich] share a card: each confirmation stands above its own form.
    enrich = _card(client.get(f"{BASE}/settings?saved=enrich").get_data(as_text=True), "enrich")
    assert enrich.index('role="status"') < enrich.index('action="/settings/enrich"')
    app = _card(client.get(f"{BASE}/settings?saved=app").get_data(as_text=True), "enrich")
    assert app.index('action="/settings/enrich"') < app.index('role="status"') \
        < app.index('action="/settings/app"')


@pytest.mark.parametrize("query", [
    "saved=nope", "saved=%3Cb%3Ezzmark%3C%2Fb%3E", "saved=", "saved=Sources", "saved=sources%20",
    "removed=zzmark", "done=sources", "gespeichert=wiki"])
def test_an_unknown_confirmation_shows_nothing(client, query):
    page = client.get(f"{BASE}/settings?{query}").get_data(as_text=True)
    assert 'role="status"' not in page and "zzmark" not in page
    assert "Gespeichert." not in page and "Entfernt." not in page


def test_only_known_sections_are_confirmed():
    # The page looks up its own section names only; the route keeps no other text either.
    from spine_app.web.settings_routes import _confirmations
    args = {"saved": "<b>zzmark</b>", "removed": "wiki", "uploaded": "", "done": "areas"}
    assert _confirmations(args) == {"wiki": "Entfernt."}


def test_a_refused_form_never_says_saved(client, inst):
    # Not at its own section, nor at another one an address might name.
    response = client.post(f"{BASE}/settings/areas?saved=areas&removed=wiki",
                           data={"areas": "Not A Slug\n"}, headers=OWN)
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert "Die Bereiche lassen sich so nicht speichern" in page and 'role="status"' not in page


# --- sources ----------------------------------------------------------------------------------

def _select(page: str) -> str:
    """The add-source form's "Quelle" select."""
    return re.search(r'<select name="format">(.*?)</select>', page, re.S).group(1)


def _offered_formats(page: str) -> list[str]:
    """The options of the add-source form's "Quelle" select, in their order."""
    return re.findall(r'<option value="([^"]*)"', _select(page))


def _source_rows(page: str) -> list[str]:
    """The rows of the card "Quellen", one per source, without their hidden inputs (the path a
    form sends back is no folder the row shows)."""
    card = _card(page, "sources")
    rows = card.split('<div class="row top-aligned">')[1:]
    return [re.sub(r'<input type="hidden"[^>]*>', "", row.split('<form class="row form"')[0])
            for row in rows]


def _path_field(page: str) -> str:
    """The add-source form's path field, the tag itself."""
    return re.search(r'<input type="text" name="path"[^>]*>', _card(page, "sources")).group(0)


def test_every_core_format_has_a_name():
    # A new normalizer without a name fails here, rather than missing from the form.
    assert set(FORMAT_NAMES) == set(NORMALIZERS)
    assert set(MAIN_FORMATS) | set(OLDER_FORMATS) == set(NORMALIZERS)
    assert not set(MAIN_FORMATS) & set(OLDER_FORMATS)


def test_the_add_source_form_offers_every_format(client, inst):
    # Regression: the card's line of state once set the template's `formats` to the configured
    # sources' formats, so a fresh instance offered only "claude-chat" and one with a claude-chat
    # source nothing else either.
    page = _page(client)
    assert _offered_formats(page) == [*MAIN_FORMATS, *OLDER_FORMATS]
    assert _add(client, "claude-chat").status_code == 303
    page = _page(client)
    assert _offered_formats(page) == [*MAIN_FORMATS, *OLDER_FORMATS]
    select = _select(page)
    # The official export first and chosen; the older formats in a group of their own.
    assert re.findall(r'<option value="([^"]*)" selected>', select) == ["claude-chat-export"]
    older = select[select.index('<optgroup label="Ältere Formate">'):]
    assert re.findall(r'<option value="([^"]*)"', older) == list(OLDER_FORMATS)
    assert older.index("</optgroup>") > older.rindex("<option")
    for fmt in (*MAIN_FORMATS, *OLDER_FORMATS):
        assert re.search(rf'<option value="{fmt}"[^>]*>{re.escape(FORMAT_NAMES[fmt])}</option>',
                         select), fmt
    assert '<label class="field">Quelle\n' in _card(page, "sources")


@pytest.mark.parametrize("fmt", ["claude-chat", "chatgpt", "perplexity", "hermes"])
def test_upload_formats_get_their_instance_folder(client, inst, fmt):
    assert _add(client, fmt).status_code == 303
    assert [(e.format, e.path) for e in load_config(inst.config_path).knowledge] == [
        (fmt, f"knowledge/{fmt}")]
    assert (inst.home / "knowledge" / fmt).is_dir()


def test_instance_source_row_shows_no_folder(client, inst):
    # Its files are there only until the next run has read them: the folder says nothing.
    assert _add(client, "chatgpt").status_code == 303
    page = _page(client)
    [row] = _source_rows(page)
    assert "ChatGPT" in row and "knowledge/chatgpt" not in row
    assert '<div class="d"' not in row
    head = re.search(r"<summary.*?</summary>", _card(page, "sources"), re.S).group(0)
    assert "ChatGPT" in head and "knowledge/chatgpt" not in head and "chatgpt" not in head


def test_missing_instance_folder_names_itself_on_its_chip(client, inst):
    # The row shows no folder, so the chip says which one is missing.
    assert _add(client, "chatgpt").status_code == 303
    (inst.home / "knowledge" / "chatgpt").rmdir()
    [row] = _source_rows(_page(client))
    assert '<span class="chip red" title="knowledge/chatgpt fehlt">fehlt</span>' in row
    assert '<div class="d"' not in row


def test_hand_written_path_is_shown(client, inst, tmp_path):
    # A path written by hand is no folder of the instance: the row says where it reads.
    folder = tmp_path / "v1"
    folder.mkdir()
    inst.config_path.write_text(f'db = "spine.db"\n[[knowledge]]\nformat = "chatgpt"\n'
                                f'path = "{folder}"\n', encoding="utf-8")
    [row] = _source_rows(_page(client))
    assert "ChatGPT" in row and f">{folder}</div>" in row


def test_claude_code_row_shows_its_path(client, inst, tmp_path):
    projects = tmp_path / "projects"
    projects.mkdir()
    assert _add(client, "claude-code", str(projects)).status_code == 303
    [row] = _source_rows(_page(client))
    assert "Claude Code" in row and f">{projects}</div>" in row


def test_console_source_offers_the_script(client, inst):
    # The console script ships with the app: its row shows it to copy, as it is in the package.
    assert _add(client, "claude-chat").status_code == 303
    [row] = _source_rows(_page(client))
    assert '<details class="script"><summary>Skript zum Kopieren</summary>' in row
    field = re.search(r'<textarea readonly[^>]*id="([^"]+)"[^>]*>(.*?)</textarea>', row, re.S)
    assert field is not None
    assert html.unescape(field.group(2)) == (STATIC / "claude_chat_export.js").read_text(
        encoding="utf-8")
    assert f'<button type="button" class="btn plain" data-copy="{field.group(1)}">' in row


@pytest.mark.parametrize("fmt", ["claude-chat-export", "claude-code"])
def test_only_the_console_source_offers_the_script(client, inst, tmp_path, fmt):
    assert _add(client, fmt, str(tmp_path) if fmt == "claude-code" else "").status_code == 303
    [row] = _source_rows(_page(client))
    assert 'class="script"' not in row


def test_script_ships_in_the_package():
    # The package's static files are in the wheel; the old place in the repository is gone.
    assert (STATIC / "claude_chat_export.js").is_file()
    assert not (REPO / "tools" / "claude_chat_export.js").exists()


def test_path_for_an_upload_format_is_refused(client, inst):
    before = inst.config_path.read_bytes()
    response = _add(client, "chatgpt", path="/x")
    assert response.status_code == 422
    assert ("Einen anderen Ordner gibt es nur bei Claude Code; die übrigen Quellen bekommen ihre "
            "Dateien per „Datei hinzufügen“.") in response.get_data(as_text=True)
    assert inst.config_path.read_bytes() == before
    assert not (inst.home / "knowledge").exists()


def test_claude_code_takes_another_folder(client, inst, tmp_path):
    assert _add(client, "claude-code", path=str(tmp_path)).status_code == 303
    assert [(e.format, e.path) for e in load_config(inst.config_path).knowledge] == [
        ("claude-code", str(tmp_path))]


def test_same_source_twice_is_refused(client, inst, tmp_path):
    assert _add(client, "chatgpt").status_code == 303
    before = inst.config_path.read_bytes()
    response = _add(client, "chatgpt")
    assert response.status_code == 422
    assert "ChatGPT ist schon eingetragen." in response.get_data(as_text=True)
    assert inst.config_path.read_bytes() == before
    # An entry written by hand counts as well.
    inst.config_path.write_text('db = "spine.db"\n[[knowledge]]\npath = "knowledge/chatgpt"\n'
                                'format = "chatgpt"\n', encoding="utf-8")
    response = _add(client, "chatgpt")
    assert response.status_code == 422
    assert "ChatGPT ist schon eingetragen." in response.get_data(as_text=True)
    # Claude Code may come twice, from two folders.
    for name in ("a", "b"):
        assert _add(client, "claude-code", path=str(tmp_path / name)).status_code == 303
    assert len(load_config(inst.config_path).knowledge) == 3


def test_unknown_format_is_refused(client, inst):
    before = inst.config_path.read_bytes()
    response = _add(client, "nope")
    assert response.status_code == 422
    assert "Bitte eine Quelle wählen." in response.get_data(as_text=True)
    assert inst.config_path.read_bytes() == before


def test_other_folder_field_has_no_value(client, inst, tmp_path, monkeypatch):
    # A value would be sent with every format, while the field is hidden: only the placeholder
    # shows Claude Code's default, and the field folds under "Anderer Ordner…".
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cc"))
    page = _page(client)
    field = _path_field(page)
    assert "value=" not in field
    assert f'placeholder="{tmp_path / "cc" / "projects"}"' in field
    card = _card(page, "sources")
    fold = card.index('<details class="other-folder">')
    assert card.index("<summary>Anderer Ordner…</summary>") > fold
    assert fold < card.index('name="path" placeholder') < card.index("</details>", fold)
    # After a refusal it shows what was sent, unfolded.
    response = _add(client, "chatgpt", path="some/where")
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert 'value="some/where"' in _path_field(page)
    assert '<details class="other-folder" open>' in page


def test_the_other_folder_shows_for_claude_code_only():
    # Pure CSS: hidden, shown while Claude Code is chosen, and while it holds text (else a text
    # left from Claude Code would be sent, refused, and could not be seen to be cleared).
    css = (Path(__file__).parent.parent / "spine_app" / "web" / "static" / "app.css").read_text(
        encoding="utf-8")
    assert ".other-folder{display:none}" in css
    assert 'form:has(option[value="claude-code"]:checked) .other-folder' in css
    assert "form:has(.other-folder input:not(:placeholder-shown)) .other-folder" in css


def test_help_names_the_ways_in_order(client):
    help_ = _card(_page(client), "sources")
    help_ = help_[help_.index('<div class="help">'):]
    first = help_[:help_.index('<details class="more">')]
    assert ("Jede Quelle außer Claude Code bekommt ihre Dateien über „Datei hinzufügen“; der "
            "nächste Lauf liest sie ein und löscht sie danach. Die Verläufe von Claude Code liest "
            "Spine dort, wo Claude Code sie ablegt.") in first
    names = ["claude.ai – offizieller Export", "claude.ai – Konsole (mit Anhängen)", "Claude Code",
             "Ältere Formate"]
    places = [help_.index(f"<b>{name}</b>") for name in names]
    assert places == sorted(places)
    assert "Settings › Privacy › Your data: Export data" in help_
    assert "Anhänge enthält dieser Export nicht." in help_
    assert "Beide Wege lassen sich mischen, ohne dass Chats doppelt entstehen." in help_
    assert "gib den Ordner unter „Anderer Ordner…“ an" in help_
    for text in ("ChatGPT", "<code>conversations.json</code>", "Perplexity", "Hermes",
                 "<code>session_export*.jsonl</code>", "ohne Zeitstempel gilt der Zeitpunkt "
                 "des Einlesens"):
        assert text in help_[places[-1]:], text


def test_add_and_remove_source_round_trip(client, inst, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    response = _add(client, "claude-chat")              # empty path: the instance's own folder
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?saved=sources#sources"
    page = client.get(f"{BASE}{response.headers['Location']}").get_data(as_text=True)
    assert _note("Gespeichert.") in _card(page, "sources")       # the save is confirmed
    assert (inst.home / "knowledge" / "claude-chat").is_dir()
    response = _add(client, "claude-code", "~/.claude/projects")
    assert response.status_code == 303
    projects = str(tmp_path / "home" / ".claude" / "projects")       # ~ expanded when saved
    entries = [(e.format, e.path) for e in load_config(inst.config_path).knowledge]
    assert entries == [("claude-chat", "knowledge/claude-chat"), ("claude-code", projects)]
    rows = _source_rows(_page(client))
    assert "claude.ai – Konsole (mit Anhängen)" in rows[0] and projects in rows[1]
    response = client.post(f"{BASE}/settings/sources/0/remove",
                           data={"path": "knowledge/claude-chat"}, headers=OWN)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?removed=sources#sources"
    entries = [(e.format, e.path) for e in load_config(inst.config_path).knowledge]
    assert entries == [("claude-code", projects)]
    assert (inst.home / "knowledge" / "claude-chat").is_dir()     # the folder stays
    client.post(f"{BASE}/settings/sources/0/remove", data={"path": projects}, headers=OWN)
    assert load_config(inst.config_path).knowledge == []
    assert "knowledge" not in inst.config_path.read_text(encoding="utf-8")
    assert client.get(f"{BASE}/").headers["Location"] == "/settings"


def test_claude_code_without_a_path_takes_the_suggestion(client, inst, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    assert _add(client, "claude-code").status_code == 303
    assert load_config(inst.config_path).knowledge[0].path == str(
        tmp_path / "home" / ".claude" / "projects")
    page = _page(client)
    assert "Spine liest <code>~/.claude/projects</code>" in page
    assert "cleanupPeriodDays" in page and "~/.claude/settings.json" in page
    assert "ist <code>CLAUDE_CONFIG_DIR</code> gesetzt, dessen Ordner" in page
    # Read on "Jetzt aktualisieren" only, never in the background (not "while the app is open").
    assert ("Spine liest sie nur bei „Jetzt aktualisieren“, nie im Hintergrund: Wer seltener "
            "als alle <code>cleanupPeriodDays</code> Tage aktualisiert, verliert Chats.") in page
    assert "solange sie offen ist" not in page


@pytest.mark.parametrize("value", ["", None])
def test_an_empty_or_missing_claude_config_dir_keeps_the_default(client, inst, tmp_path,
                                                                 monkeypatch, value):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    if value is None:
        monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    else:
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", value)
    assert "Spine liest <code>~/.claude/projects</code>" in _page(client)
    assert _add(client, "claude-code").status_code == 303
    assert load_config(inst.config_path).knowledge[0].path == str(
        tmp_path / "home" / ".claude" / "projects")


def test_claude_config_dir_moves_the_suggestion(client, inst, tmp_path, monkeypatch):
    # Set after the app was made: the suggestion is read on each render and save, not at import.
    config_dir = tmp_path / "claude-config"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config_dir))
    page = _page(client)
    assert f"Spine liest <code>{config_dir / 'projects'}</code>" in page
    assert "der Ordner <code>projects</code> in <code>CLAUDE_CONFIG_DIR</code>" in page
    assert f"<code>{config_dir / 'settings.json'}</code>" in page
    assert "~/.claude" not in _card(page, "sources")
    assert _add(client, "claude-code").status_code == 303
    assert load_config(inst.config_path).knowledge[0].path == str(config_dir / "projects")
    assert f'path = "{config_dir / "projects"}"' in inst.config_path.read_text(encoding="utf-8")


def test_rejected_source_keeps_the_input_and_the_file(client, inst):
    before = inst.config_path.read_bytes()
    response = _add(client, "hermes", "some/where")
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert "Einen anderen Ordner gibt es nur bei Claude Code" in page
    assert 'value="some/where"' in page                           # the input is kept
    assert re.findall(r'<option value="([^"]*)" selected>', _select(page)) == ["hermes"]
    assert inst.config_path.read_bytes() == before
    assert not (inst.home / "spine.toml.new").exists()
    assert _add(client, "hermes", "  ").status_code == 303        # blank: its own folder
    assert load_config(inst.config_path).knowledge[0].path == "knowledge/hermes"


def test_remove_of_a_changed_list_is_refused(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    before = inst.config_path.read_bytes()
    for index, path in ((0, "other"), (3, "chats")):
        response = client.post(f"{BASE}/settings/sources/{index}/remove", data={"path": path},
                               headers=OWN)
        assert response.status_code == 422
        assert "inzwischen geändert" in response.get_data(as_text=True)
    assert inst.config_path.read_bytes() == before


# --- uploads ----------------------------------------------------------------------------------

@pytest.fixture
def chat_folder(client, inst):
    assert _add(client, "claude-chat").status_code == 303
    return inst.home / "knowledge" / "claude-chat"


def test_upload_lands_in_the_source_folder(client, chat_folder):
    response = _upload(client, 0, "claude-export-2026-11-15.json", b'[{"x": 1}]')
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?uploaded=sources#sources"
    assert (chat_folder / "claude-export-2026-11-15.json").read_bytes() == b'[{"x": 1}]'
    page = _page(client)
    assert "1 Datei" in page


def test_upload_name_must_match_the_pattern(client, chat_folder):
    response = _upload(client, 0, "notes.txt")
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert "claude-export*.json" in page
    assert list(chat_folder.iterdir()) == []


def test_upload_never_overwrites(client, chat_folder):
    for content in (b"[1]", b"[2]", b"[3]"):
        assert _upload(client, 0, "claude-export.json", content).status_code == 303
    assert (chat_folder / "claude-export.json").read_bytes() == b"[1]"
    assert (chat_folder / "claude-export-1.json").read_bytes() == b"[2]"
    assert (chat_folder / "claude-export-2.json").read_bytes() == b"[3]"


def test_upload_whose_new_name_misses_the_pattern_is_refused(client, inst):
    # chatgpt reads exactly conversations.json: a second one cannot get another name.
    assert _add(client, "chatgpt").status_code == 303
    folder = inst.home / "knowledge" / "chatgpt"
    (folder / "conversations.json").write_bytes(b"old")
    response = _upload(client, 0, "conversations.json", b"new", path="knowledge/chatgpt")
    assert response.status_code == 422
    assert "liegt schon" in response.get_data(as_text=True)
    assert sorted(p.name for p in folder.iterdir()) == ["conversations.json"]
    assert (folder / "conversations.json").read_bytes() == b"old"


def test_upload_path_traversal_stays_inside(client, inst, chat_folder):
    (chat_folder / "claude-export").mkdir()            # a folder fnmatch's * would walk through
    for name in ("../../claude-export.json", "/tmp/claude-export.json",
                 "..\\..\\claude-export.json", "claude-export/../../claude-export-evil.json"):
        response = _upload(client, 0, name)
        assert response.status_code in (303, 422), name
    inside = sorted(p.name for p in chat_folder.iterdir() if p.is_file())
    assert all(name.startswith("claude-export") for name in inside) and inside
    assert not (inst.home / "claude-export.json").exists()
    assert not (inst.home / "knowledge" / "claude-export.json").exists()
    assert not (inst.home.parent / "claude-export.json").exists()
    assert not (inst.home / "knowledge" / "claude-export-evil.json").exists()
    assert list((chat_folder / "claude-export").iterdir()) == []
    for name in ("..", ".json", ""):
        response = _upload(client, 0, name)
        assert response.status_code in (400, 422), name


def test_upload_too_large_is_refused_in_german(app, client, chat_folder):
    app.config["MAX_CONTENT_LENGTH"] = 1000
    response = _upload(client, 0, "claude-export.json", b"x" * 5000)
    assert response.status_code == 413
    page = response.get_data(as_text=True)
    assert "zu groß" in page and "Request Entity Too Large" not in page
    assert list(chat_folder.iterdir()) == []


def test_the_upload_limit_is_512_mb(app):
    assert app.config["MAX_CONTENT_LENGTH"] == 512 * 1024 * 1024


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0,
                    reason="a folder mode that keeps its owner out (POSIX, not root)")
def test_upload_into_a_folder_that_cannot_be_written_shows_why(client, chat_folder):
    chat_folder.chmod(0o500)
    try:
        response = _upload(client, 0, "claude-export.json")
    finally:
        chat_folder.chmod(0o700)
    assert response.status_code == 422
    assert "Die Datei lässt sich nicht speichern" in response.get_data(as_text=True)


def _upload_many(client, index, files, path):
    """POST several (name, content) `files` as one upload of the source `index`."""
    return client.post(f"{BASE}/settings/sources/{index}/upload",
                       data={"path": path,
                             "file": [(io.BytesIO(content), name) for name, content in files]},
                       content_type="multipart/form-data", headers=OWN)


def test_upload_takes_several_files(client, export_folder):
    response = _upload_many(client, 0, [("conversations-000.zip", b"zip0"),
                                        ("conversations-001.zip", b"zip1")],
                            path="knowledge/claude-chat-export")
    assert response.status_code == 303
    assert (export_folder / "conversations-000.zip").read_bytes() == b"zip0"
    assert (export_folder / "conversations-001.zip").read_bytes() == b"zip1"


def test_upload_of_several_files_saves_none_if_one_name_misses(client, export_folder):
    response = _upload_many(client, 0, [("conversations-000.zip", b"zip0"),
                                        ("notes.txt", b"x")],
                            path="knowledge/claude-chat-export")
    assert response.status_code == 422
    assert "conversations-*.zip" in response.get_data(as_text=True)
    assert list(export_folder.iterdir()) == []


# --- the official claude.ai export: its manifest ----------------------------------------------

EXPORT = "knowledge/claude-chat-export"
NO_MANIFEST = "Das ist keine Manifest-Datei des claude.ai-Exports."
NO_CHAT_FILES = "Das Manifest nennt keine Chat-Dateien (conversations)."
LINK_HINT = ("Bei claude.ai angemeldet sein. Die Links gelten 24 Stunden und oft nur einmal: "
             "Download vollständig durchlaufen lassen; bricht er ab, einen neuen Export "
             "anfordern. Danach die Zips unten hochladen.")


@pytest.fixture
def export_folder(client, inst):
    assert _add(client, "claude-chat-export").status_code == 303
    return inst.home / "knowledge" / "claude-chat-export"


def _export_url(n: int) -> str:
    """A made-up link of the shape claude.ai's manifest has."""
    return f"https://claude.ai/export/{n:08d}-0000-4000-8000-000000000000/download/{n:032x}"


def _manifest_file(*entries: dict) -> bytes:
    """A manifest of the shape claude.ai sends (version 1.0) with `entries` as its data_files."""
    return json.dumps({"instructions": "Download each file.", "created_at": "2026-11-17T08:00:00Z",
                       "total_files": len(entries), "data_files": list(entries),
                       "version": "1.0"}).encode()


def _entry(category: str, filename: str, url: str, part: int = 0) -> dict:
    return {"batch_index": 0, "export_url": url, "category": category, "part": part,
            "filename": filename}


def _send_manifest(client, index, content: bytes, path=EXPORT):
    return client.post(f"{BASE}/settings/sources/{index}/manifest",
                       data={"path": path,
                             "manifest": (io.BytesIO(content), "member-manifest-1.json")},
                       content_type="multipart/form-data", headers=OWN)


def _hrefs(page: str) -> list[str]:
    return re.findall(r'href="([^"]*)"', page)


def test_export_source_suggests_its_own_folder(client, inst, export_folder):
    assert [(e.format, e.path) for e in load_config(inst.config_path).knowledge] == [
        ("claude-chat-export", EXPORT)]
    assert export_folder.is_dir()                   # created on saving, as claude-chat's
    card = _card(_page(client), "sources")
    assert 'action="/settings/sources/0/manifest"' in card and "conversations-*.zip" in card
    assert '<button class="btn plain" type="submit">Manifest hochladen</button>' in card
    assert 'name="file" multiple' in card


def test_only_an_export_source_offers_the_manifest(client, chat_folder):
    card = _card(_page(client), "sources")
    assert "/manifest" not in card
    assert '<button class="btn plain" type="submit">Manifest hochladen</button>' not in card


def test_the_help_names_the_export_format_and_that_both_chat_formats_delete(client):
    page = _page(client)
    assert "<b>claude.ai – offizieller Export</b>" in page
    # Said once for every source but Claude Code, both claude.ai ways among them.
    assert "der nächste Lauf liest sie ein und löscht sie danach" in page


def test_manifest_lists_only_conversations_links(client, export_folder):
    # A zip in the folder: the card would be closed (it needs nothing) but for the links.
    (export_folder / "conversations-old.zip").write_bytes(b"zip")
    chats = _export_url(5)
    manifest = _manifest_file(
        _entry("light_metadata", "light_metadata.zip", _export_url(1)),
        _entry("projects", "projects-000.zip", _export_url(2)),
        _entry("memories", "memories.zip", _export_url(3)),
        _entry("frames", "frames-000.zip", _export_url(4)),
        _entry("conversations", "conversations-000.zip", chats))
    response = _send_manifest(client, 0, manifest)
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    card = _card(page, "sources")
    assert [h for h in _hrefs(page) if h.startswith("https://claude.ai/export/")] == [chats]
    assert (f'<a href="{chats}" target="_blank" rel="noopener noreferrer">'
            f'conversations-000.zip</a>') in card
    assert LINK_HINT in card
    assert "nicht angezeigt" not in page
    for other in ("light_metadata.zip", "projects-000.zip", "memories.zip", "frames-000.zip"):
        assert other not in page
    # The links stand above the upload of the zips, in the source's open card.
    assert card.index(chats) < card.index('name="file"')
    assert '<details class="fold" open>' in card


def test_manifest_drops_foreign_links(client, export_folder):
    manifest = _manifest_file(
        _entry("conversations", "conversations-000.zip", "javascript:alert(1)"),
        _entry("conversations", "conversations-001.zip", "https://evil.example/export/x", 1))
    response = _send_manifest(client, 0, manifest)
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert "javascript:" not in page and "evil.example" not in page
    assert not any(h.startswith(("javascript", "https://evil")) for h in _hrefs(page))
    assert ("2 Einträge des Manifests wurden nicht angezeigt (kein Link von claude.ai)."
            in _card(page, "sources"))


@pytest.mark.parametrize("entry", [
    {"category": "conversations", "filename": "notes.zip", "export_url": _export_url(1)},
    {"category": "conversations", "filename": "../conversations-000.zip",
     "export_url": _export_url(1)},
    {"category": "conversations", "filename": 7, "export_url": _export_url(1)},
    {"category": "conversations", "filename": "conversations-000.zip", "export_url": None},
    {"category": "conversations", "filename": "conversations-000.zip",
     "export_url": "http://claude.ai/export/x"},
    {"category": "conversations"},
])
def test_manifest_drops_an_entry_without_a_zip_name_or_link(client, export_folder, entry):
    good = _entry("conversations", "conversations-001.zip", _export_url(9), 1)
    response = _send_manifest(client, 0, _manifest_file(entry, good, "not an entry"))
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert [h for h in _hrefs(page) if "export" in h] == [_export_url(9)]
    assert "1 Einträge des Manifests wurden nicht angezeigt" in page


def test_manifest_entries_are_escaped(client, export_folder):
    url = 'https://claude.ai/export/x"><script>alert(1)</script>'
    manifest = _manifest_file(_entry("conversations", "conversations-<b>0</b>.zip", url))
    response = _send_manifest(client, 0, manifest)
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert "<script>alert(1)" not in page and "<b>0</b>" not in page
    assert "conversations-&lt;b&gt;0&lt;/b&gt;.zip" in page


@pytest.mark.parametrize("content", [
    b"not json", b"\xff\xfe{}", b"[]", b'"data_files"', b"{}", b'{"data_files": {}}',
    b'{"data_files": null}', b"[" * 60000,
])
def test_manifest_rejects_non_manifest(client, export_folder, content):
    response = _send_manifest(client, 0, content)
    assert response.status_code == 422
    assert NO_MANIFEST in _card(response.get_data(as_text=True), "sources")


@pytest.mark.parametrize("entries", [
    [], [_entry("projects", "projects-000.zip", _export_url(1))], ["conversations"],
])
def test_manifest_without_conversations(client, export_folder, entries):
    response = _send_manifest(client, 0, _manifest_file(*entries))
    assert response.status_code == 422
    assert NO_CHAT_FILES in _card(response.get_data(as_text=True), "sources")


def test_manifest_too_large(client, export_folder):
    entry = _entry("conversations", "conversations-000.zip", _export_url(1))
    manifest = _manifest_file(entry)
    big = manifest[:-1] + b", " + b" " * (64 * 1024 - len(manifest)) + b'"pad": 1}'
    assert len(big) > 64 * 1024 and json.loads(big)       # valid, just too large
    response = _send_manifest(client, 0, big)
    assert response.status_code == 422
    assert "Die Manifest-Datei ist zu groß." in _card(response.get_data(as_text=True), "sources")
    exact = manifest + b" " * (64 * 1024 - len(manifest))           # at the limit: taken
    assert _send_manifest(client, 0, exact).status_code == 200


def test_manifest_for_other_format_is_refused(client, chat_folder):
    entry = _entry("conversations", "conversations-000.zip", _export_url(1))
    response = _send_manifest(client, 0, _manifest_file(entry), path="knowledge/claude-chat")
    assert response.status_code == 422
    assert ("Ein Manifest gehört zu einer Quelle im Format claude-chat-export."
            in response.get_data(as_text=True))


def test_manifest_of_a_changed_list_is_refused(client, export_folder):
    entry = _entry("conversations", "conversations-000.zip", _export_url(1))
    for index, path in ((0, "other"), (3, EXPORT)):
        response = _send_manifest(client, index, _manifest_file(entry), path=path)
        assert response.status_code == 422
        assert "inzwischen geändert" in response.get_data(as_text=True)


def test_manifest_without_a_file_is_refused(client, export_folder):
    response = client.post(f"{BASE}/settings/sources/0/manifest", data={"path": EXPORT},
                           content_type="multipart/form-data", headers=OWN)
    assert response.status_code == 422
    assert "Bitte eine Datei wählen." in response.get_data(as_text=True)


def test_manifest_is_not_stored(client, inst, export_folder):
    before = sorted(p.relative_to(inst.home) for p in inst.home.rglob("*"))
    entry = _entry("conversations", "conversations-000.zip", _export_url(1))
    assert _send_manifest(client, 0, _manifest_file(entry)).status_code == 200
    assert list(export_folder.iterdir()) == []
    after = sorted(p.relative_to(inst.home) for p in inst.home.rglob("*"))
    assert [p for p in after if p not in before and p.parts[0] != "logs"] == []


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


def test_wrong_key_and_foreign_host_get_the_german_page(app, secret):
    client = app.test_client()
    for url in (f"{BASE}/start?key={secret}x", f"http://evil.example:{PORT}/settings"):
        response = client.get(url)
        assert response.status_code == 403
        page = response.get_data(as_text=True)
        assert "Diese Anfrage nimmt die App nicht an" in page
        assert secret not in page


# --- Prüfen -----------------------------------------------------------------------------------

def test_check_button_runs_spine_check(client, inst, runner):
    inst.config_path.write_text(
        SOURCE + '[[sink]]\nname = "own"\nprovider = "hindsight"\nbase_url = "http://h:1"\n'
                 'bank = "b"\n', encoding="utf-8")
    for part, title, argv in (("sources", "Prüfen: Quellen", ["check", "--sources"]),
                              ("enrich", "Prüfen: Sprachmodell", ["check", "--enrich"]),
                              ("sink-own", "Prüfen: own", ["check", "--sink", "own"])):
        response = client.post(f"{BASE}/settings/check/{part}", headers=OWN)
        assert response.status_code == 303 and response.headers["Location"] == "/settings"
        job = runner.current()
        assert job is not None and job.title == title
        assert job.wait(TIMEOUT)
        line = "argv " + json.dumps(argv + ["--config", str(inst.config_path.resolve())])
        assert line in job.tail(100)
        page = _page(client)
        assert title in page
    # The run panel of the settings polls with back=settings and returns there.
    response = client.get(f"{BASE}/run", query_string={"back": "settings"})
    assert response.headers["HX-Redirect"] == "/settings"
    for back in ("overview", "elsewhere", "https://evil.example/"):
        response = client.get(f"{BASE}/run", query_string={"back": back})
        assert response.headers["HX-Redirect"] == "/"


def test_the_run_panel_of_the_settings_has_its_hints_and_copy_button(client, inst, runner):
    # "Prüfen" of a wiki whose working copy is missing: the core says so, the panel in German.
    inst.config_path.write_text(
        SOURCE + '[[sink]]\nname = "own"\nprovider = "hindsight"\nbase_url = "http://h:1"\n'
                 'bank = "b"\n', encoding="utf-8")
    line = "[FAIL] sink own: wiki repo /w does not exist (run spine wiki init)"
    (inst.home / "fake.json").write_text(json.dumps([{"lines": [line], "rc": 1}]),
                                         encoding="utf-8")
    assert client.post(f"{BASE}/settings/check/sink-own", headers=OWN).status_code == 303
    assert runner.current().wait(TIMEOUT)
    page = _page(client)
    assert page.count("Die Arbeitskopie der Wiki fehlt noch: in den Einstellungen bei der Wiki "
                      "„Arbeitskopie anlegen“.") == 1
    assert 'type="button" data-copy="run-out">Kopieren</button>' in page
    assert '<pre id="run-out">' in page


def test_the_language_models_check_writes_what_it_found(client, inst, runner):
    # The core's check finds the way that turns the model's thinking off; once it ended, the job
    # writes it into [enrich] extra_body and the panel says so in German.
    inst.config_path.write_text(
        SOURCE + '[enrich]\nbase_url = "http://llm:4000"\nmodel = "m"\nareas = "areas.txt"\n'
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
    assert _page(client).count("Der Denkmodus ist abgeschaltet; die Einstellung steht in der "
                               "spine.toml unter [enrich] extra_body.") == 1


def test_the_language_models_check_cannot_be_stopped_after_its_step(client, inst, runner):
    # "Anhalten" is for the portions of an update: stopping the check would skip what its job
    # writes after it. "Abbrechen" stays.
    inst.config_path.write_text(
        SOURCE + '[enrich]\nbase_url = "http://llm:4000"\nmodel = "m"\nareas = "areas.txt"\n',
        encoding="utf-8")
    (inst.home / "fake.json").write_text('[{"wait_for": "go"}]', encoding="utf-8")
    assert client.post(f"{BASE}/settings/check/enrich", headers=OWN).status_code == 303
    job = runner.current()
    _wait_until(lambda: "waiting" in job.tail(100))
    page = _page(client)
    assert "Abbrechen" in page and "Anhalten" not in page
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)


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
    _wait_until(lambda: "waiting" in job.tail(100))
    page = _page(client)
    assert 'hx-get="/run?back=settings"' in page
    response = client.post(f"{BASE}/settings/check/sources", headers=OWN)
    assert response.headers["Location"] == "/settings?error=busy"
    assert "Es läuft schon ein Lauf." in client.get(
        f"{BASE}/settings?error=busy").get_data(as_text=True)
    response = client.post(f"{BASE}/run/cancel", data={"back": "settings"}, headers=OWN)
    assert response.headers["Location"] == "/settings"
    assert job.wait(TIMEOUT)


# --- a broken spine.toml ----------------------------------------------------------------------

def test_broken_toml_shows_message_and_locks_forms(client, inst):
    inst.config_path.write_text("[[knowledge]\npath = 1\n", encoding="utf-8")
    before = inst.config_path.read_bytes()
    page = _page(client)
    assert "Die spine.toml lässt sich nicht verwenden" in page
    assert str(inst.config_path) in page
    assert "<fieldset disabled>" in page and "<fieldset>" not in page
    response = _add(client, "claude-chat")
    assert response.status_code == 422
    assert inst.config_path.read_bytes() == before
    assert not (inst.home / "knowledge").exists()        # nothing made for a refused save
    inst.config_path.write_bytes(b"db = \"\xff\"\n")
    page = _page(client)
    assert "is not UTF-8 text" in page and "<fieldset disabled>" in page


# --- what the page shows of the other sections ------------------------------------------------

def test_secrets_show_only_whether_they_are_set(client, inst):
    (inst.home / "areas.txt").write_text("Homelab: Server\n", encoding="utf-8")
    inst.config_path.write_text(
        SOURCE + '[enrich]\nbase_url = "http://llm:4000"\nmodel = "m"\nareas = "areas.txt"\n'
                 'api_key_file = "secrets/llm-api-key"\n'
                 '[[sink]]\nname = "own"\nprovider = "hindsight"\nbase_url = "http://h:1"\n'
                 'bank = "b"\napi_key_env = "OWN_KEY"\n', encoding="utf-8")
    (inst.secrets_dir / "llm-api-key").write_text("sk-VERY-SECRET\n", encoding="utf-8")
    view = read_settings(inst)
    assert view.editable and view.config_error is None
    assert view.enrich.key_set and view.enrich.key_env is None
    assert view.areas_text == "Homelab: Server\n"
    assert view.hindsight[0].key_set and view.hindsight[0].key_env == "OWN_KEY"
    page = _page(client)
    assert "sk-VERY-SECRET" not in page and "gesetzt" in page
    (inst.secrets_dir / "llm-api-key").write_text("", encoding="utf-8")       # empty: not set
    assert not read_settings(inst).enrich.key_set


def test_a_secret_placed_by_hand_counts_as_set(inst):
    inst.config_path.write_text(
        SOURCE + '[[sink]]\nname = "w"\nprovider = "wiki"\nrepo = "wikis/w"\n', encoding="utf-8")
    assert not read_settings(inst).wiki.key_set
    (inst.secrets_dir / "wiki-w-token").write_text("tok\n", encoding="utf-8")
    view = read_settings(inst)
    assert view.wiki.name == "w" and view.wiki.key_set


def test_a_url_with_credentials_is_never_shown(client, inst):
    inst.config_path.write_text(
        SOURCE + '[[sink]]\nname = "own"\nprovider = "hindsight"\n'
                 'base_url = "http://user:pass@host:1"\nbank = "b"\n', encoding="utf-8")
    page = _page(client)
    assert "base_url must not hold a user or password" in page        # the core refuses it
    assert "pass@" not in page and "user:" not in page


def test_a_claude_code_source_offers_no_upload(client, inst, tmp_path):
    # Claude Code is read where it keeps its transcripts, never copied into (spec §5.8).
    projects = tmp_path / "projects"
    projects.mkdir()
    assert _add(client, "claude-code", str(projects)).status_code == 303
    page = _page(client)
    assert str(projects) in page and "/settings/sources/0/upload" not in page
    response = _upload(client, 0, "x.jsonl", path=str(projects))
    assert response.status_code == 422
    assert list(projects.iterdir()) == []


@pytest.mark.parametrize("hand_written", ['knowledge = "x"\n', "knowledge = 3\n",
                                          '[knowledge]\npath = "a"\n'])
def test_a_source_list_of_another_type_is_refused(client, inst, hand_written):
    inst.config_path.write_text('db = "spine.db"\n' + hand_written, encoding="utf-8")
    before = inst.config_path.read_bytes()
    response = _add(client, "claude-chat")
    assert response.status_code == 422
    assert "knowledge must be an array of tables" in response.get_data(as_text=True)
    assert inst.config_path.read_bytes() == before
    assert not (inst.home / "knowledge").exists()        # nothing made for a refused save


# --- Sprachmodell, Bereiche, [app] ----------------------------------------------------------

KEY = "sk-test-123"          # made up
AREAS = "homelab: servers, network\nai\n"
# The text field of the areas, named for a screen reader (its visible label in the name).
AREAS_FIELD = ('<textarea name="areas" rows="10" '
               'aria-label="Bereiche: ein Bereich je Zeile, in areas.txt der Instanz">')


def _areas(client, text):
    return client.post(f"{BASE}/settings/areas", data={"areas": text}, headers=OWN)


def _enrich(client, **fields):
    data = {"base_url": "http://llm:4000/v1", "model": "m", "language": "", "api_key": ""}
    return client.post(f"{BASE}/settings/enrich", data=data | fields, headers=OWN)


def _no_key_anywhere(inst, *texts):
    for text in texts:
        assert KEY not in text
    for path in (inst.home / "logs").rglob("*"):
        if path.is_file():
            assert KEY.encode() not in path.read_bytes(), path
    assert KEY not in inst.config_path.read_text(encoding="utf-8")


def test_areas_round_trip_and_invalid_area_is_refused(client, inst):
    page = _page(client)
    # Help with the format and the example of areas.txt.example; no list filled in.
    example = (Path(__file__).parent.parent / "areas.txt.example").read_text(encoding="utf-8")
    areas = [line for line in example.splitlines() if line and not line.startswith("#")]
    assert len(areas) >= 3 and "\n".join(areas) in page
    assert f'{AREAS_FIELD}</textarea>' in page                      # with an accessible name
    response = _areas(client, "homelab: Server\r\nai\r\n")
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?saved=areas#areas"
    areas = inst.home / "areas.txt"
    assert areas.read_bytes() == b"homelab: Server\nai\n"
    assert "[enrich]" not in inst.config_path.read_text(encoding="utf-8")
    assert "homelab: Server\nai\n</textarea>" in _page(client)        # edited from here on
    for text, message in (("Homelab: Server\n", "Zeile 1: area &#39;Homelab&#39; is not"),
                          ("ai\nai\n", "Zeile 2: duplicate area &#39;ai&#39;"),
                          ("# only a comment\n", "no areas"), ("", "no areas")):
        response = _areas(client, text)
        assert response.status_code == 422, text
        page = response.get_data(as_text=True)
        assert message in page and "Bereiche" in page
        assert f'{AREAS_FIELD}{text}</textarea>' in page                  # kept
        assert ".areas" not in page                                   # no temporary path
    assert areas.read_bytes() == b"homelab: Server\nai\n"
    assert sorted(p.name for p in inst.home.iterdir() if p.name.startswith(".")) == []


def test_areas_named_elsewhere_by_hand_are_said(client, inst):
    (inst.home / "mine.txt").write_text("only-mine\n", encoding="utf-8")
    inst.config_path.write_text(
        SOURCE + '[enrich]\nbase_url = "http://llm:4000"\nmodel = "m"\nareas = "mine.txt"\n',
        encoding="utf-8")
    page = _page(client)
    assert "mine.txt" in page and "only-mine" not in page
    assert "erst, nachdem „Sprachmodell“ gespeichert ist" in page


def test_enrich_saves_with_key_file_and_never_echoes_the_key(client, inst, caplog):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _areas(client, AREAS).status_code == 303
    response = _enrich(client, api_key=KEY)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?checking=enrich#enrich"
    enrich = load_config(inst.config_path).enrich
    assert enrich.base_url == "http://llm:4000/v1" and enrich.model == "m"
    assert enrich.language == "German"                              # the default
    assert enrich.areas == str(inst.home / "areas.txt")
    assert enrich.api_key_file == str(inst.home / "secrets" / "llm-api-key")
    assert 'api_key_file = "secrets/llm-api-key"' in inst.config_path.read_text(encoding="utf-8")
    secret_file = inst.secrets_dir / "llm-api-key"
    assert secret_file.read_text(encoding="utf-8") == KEY + "\n"
    if sys.platform != "win32":
        assert secret_file.stat().st_mode & 0o777 == 0o600
    page = _page(client)
    assert "Schlüssel gesetzt" in page and 'value="m"' in page
    assert '<input type="password" name="api_key" autocomplete="new-password">' in page
    _no_key_anywhere(inst, response.get_data(as_text=True), page, caplog.text)


def test_enrich_rejected_writes_no_secret_and_shows_no_url(client, inst, caplog):
    # The core refuses a base_url with a user or password; neither it nor the key comes back,
    # and the key is not written (B3-R3: spine.toml first).
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _areas(client, AREAS).status_code == 303
    before = inst.config_path.read_bytes()
    response = _enrich(client, base_url="http://user:pw@llm:4000", model="mine", api_key=KEY)
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert "base_url must not hold a user or password" in page
    assert "pw@" not in page and 'value="mine"' in page              # other inputs kept
    assert inst.config_path.read_bytes() == before
    assert not (inst.secrets_dir / "llm-api-key").exists()
    _no_key_anywhere(inst, page, caplog.text)


def test_enrich_without_areas_is_refused_unchanged(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    before = inst.config_path.read_bytes()
    response = _enrich(client, model="mine", api_key=KEY)
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert "„Bereiche“" in page and 'value="mine"' in page
    assert "Der eingegebene Schlüssel ist nicht gespeichert" in page
    assert inst.config_path.read_bytes() == before
    assert not (inst.secrets_dir / "llm-api-key").exists()
    (inst.home / "areas.txt").write_text("Not A Slug\n", encoding="utf-8")   # invalid by hand
    response = _enrich(client, api_key=KEY)
    assert response.status_code == 422
    assert "„Bereiche“" in response.get_data(as_text=True)
    assert inst.config_path.read_bytes() == before


def test_enrich_blank_key_keeps_the_old_one(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _areas(client, AREAS).status_code == 303
    assert _enrich(client, api_key=KEY).status_code == 303
    assert _enrich(client, model="other", language="English").status_code == 303
    enrich = load_config(inst.config_path).enrich
    assert enrich.model == "other" and enrich.language == "English"
    assert enrich.api_key_file == str(inst.home / "secrets" / "llm-api-key")
    assert (inst.secrets_dir / "llm-api-key").read_text(encoding="utf-8") == KEY + "\n"
    # A new key replaces the old one.
    assert _enrich(client, api_key="sk-test-456").status_code == 303
    assert (inst.secrets_dir / "llm-api-key").read_text(encoding="utf-8") == "sk-test-456\n"


def test_enrich_takes_a_key_file_placed_by_hand(client, inst):
    # Without a key in spine.toml, a blank field and secrets/llm-api-key placed by hand: the
    # form names that file, so the key never has to be typed into a browser.
    (inst.home / "areas.txt").write_text(AREAS, encoding="utf-8")
    inst.config_path.write_text(
        SOURCE + '[enrich]\nbase_url = "http://llm:4000"\nmodel = "m"\nareas = "areas.txt"\n',
        encoding="utf-8")
    assert _enrich(client).status_code == 303
    assert load_config(inst.config_path).enrich.api_key_file is None      # none there: none named
    (inst.secrets_dir / "llm-api-key").write_text(KEY + "\n", encoding="utf-8")
    assert "Schlüssel gesetzt" in _page(client)
    assert _enrich(client).status_code == 303
    assert load_config(inst.config_path).enrich.api_key_file == str(
        inst.secrets_dir / "llm-api-key")
    assert (inst.secrets_dir / "llm-api-key").read_text(encoding="utf-8") == KEY + "\n"


def test_enrich_keeps_hand_made_keys_and_a_new_key_replaces_the_env(client, inst):
    (inst.home / "areas.txt").write_text(AREAS, encoding="utf-8")
    inst.config_path.write_text(
        SOURCE + '\n# my model\n[enrich]\nbase_url = "http://old:1"\nmodel = "m"  # fast\n'
                 'areas = "areas.txt"\napi_key_env = "MY_LLM_KEY"\ntimeout = 60\n'
                 'extra_body = { think = false }\n', encoding="utf-8")
    assert "gesetzt (Umgebungsvariable MY_LLM_KEY)" in _page(client)
    assert _enrich(client, model="n").status_code == 303           # blank: the env stays
    text = inst.config_path.read_text(encoding="utf-8")
    assert "# my model" in text and 'model = "n"  # fast' in text
    enrich = load_config(inst.config_path).enrich
    assert enrich.api_key_env == "MY_LLM_KEY" and enrich.api_key_file is None
    assert enrich.timeout == 60 and enrich.extra_body == {"think": False}
    assert _enrich(client, api_key=KEY).status_code == 303
    enrich = load_config(inst.config_path).enrich
    assert enrich.api_key_env is None
    assert enrich.api_key_file == str(inst.secrets_dir / "llm-api-key")
    assert enrich.timeout == 60 and enrich.extra_body == {"think": False}


def test_enrich_remove_keeps_the_key_file(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _areas(client, AREAS).status_code == 303
    assert _enrich(client, api_key=KEY).status_code == 303
    response = client.post(f"{BASE}/settings/enrich/remove", headers=OWN)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?removed=enrich#enrich"
    assert load_config(inst.config_path).enrich is None
    assert "[enrich]" not in inst.config_path.read_text(encoding="utf-8")
    assert (inst.secrets_dir / "llm-api-key").read_text(encoding="utf-8") == KEY + "\n"
    assert (inst.home / "areas.txt").exists()
    assert "Nicht eingerichtet" in _page(client)


def test_enrich_batch_saved(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    response = client.post(f"{BASE}/settings/app", data={"enrich_batch": " 7 "}, headers=OWN)
    assert response.status_code == 303     # [app] has its form in the card of the language model
    assert response.headers["Location"] == "/settings?saved=app#enrich"
    assert read_app_settings(inst.config_path).enrich_batch == 7
    assert 'name="enrich_batch" value="7"' in _page(client)
    before = inst.config_path.read_bytes()
    for value in ("0", "-1", "x", "", "2.5", "10001", "99999999999999999999"):
        response = client.post(f"{BASE}/settings/app", data={"enrich_batch": value}, headers=OWN)
        assert response.status_code == 422, value
        page = response.get_data(as_text=True)
        assert "ganze Zahl von 1 bis 10000" in page
        assert f'name="enrich_batch" value="{value}"' in page
    assert inst.config_path.read_bytes() == before
    response = client.post(f"{BASE}/settings/app", data={"enrich_batch": "10000"}, headers=OWN)
    assert response.status_code == 303
    assert read_app_settings(inst.config_path).enrich_batch == 10000


def test_the_hints_point_at_the_check_and_at_help_that_names_both_keys(client, inst):
    # The run panel's hint for answers cut off at max_output_tokens sends to "Prüfen" of
    # "Sprachmodell"; the one of a check that finds no way to turn the thinking off sends to the
    # help of "Sprachmodell": that help says what "Prüfen" does and when it runs by itself, and
    # names the keys to set by hand, as docs/enrichment.md does.
    hints = dict(RUN_HINTS)
    assert "Beim Sprachmodell auf „Prüfen“" in hints["raise [enrich] max_output_tokens"]
    assert "Hilfe beim Sprachmodell" in hints["thinks first and no known way turns it off"]
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    card = _card(_page(client), "enrich")
    help_ = card[card.index('<div class="help">'):]
    assert "Ein Modell, das zuerst nachdenkt" in help_
    assert ("schaltet „Prüfen“ den Denkmodus ab (in <code>extra_body</code>) oder erhöht die "
            "Ausgabegrenze") in help_
    assert "„Prüfen“ läuft von selbst, wenn man hier ein Modell einrichtet oder wechselt." in help_
    assert "Ein neues Modell bekommt seine eigene Einstellung" in help_
    assert "Wer das Denken will, drückt nicht auf „Prüfen“" in help_
    for key in ("max_output_tokens", "max_input_tokens", "extra_body", "thinking_off"):
        assert f"<code>{key}</code>" in help_, key
    assert "Abgeschnittene Antworten:" not in help_          # the paragraph it replaces


# --- the language model's check by itself, and a change of the model --------------------------

CHECKING = "Gespeichert. Das Sprachmodell wird jetzt geprüft."
UNCHECKED = ("Gespeichert. Das Prüfen läuft nicht von selbst, weil gerade ein Lauf läuft; drück "
             "später auf Prüfen.")
OFF = ('thinking-setting: {"model":"m","way":"chat_template_kwargs.enable_thinking",'
       '"extra_body":{"chat_template_kwargs":{"enable_thinking":false}}}')


def _enrich_toml(inst, model: str = "old", extra: str = "") -> None:
    """spine.toml with a source and [enrich] (the form's base_url, `model`, `extra` lines)."""
    (inst.home / "areas.txt").write_text(AREAS, encoding="utf-8")
    inst.config_path.write_text(
        SOURCE + f'[enrich]\nbase_url = "http://llm:4000/v1"\nmodel = "{model}"\n'
                 f'areas = "areas.txt"\n{extra}', encoding="utf-8")


def test_a_new_model_starts_the_check(client, inst, runner):
    # The first save of [enrich] starts "Prüfen" of the language model, the job of the button:
    # it writes the way the check found.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _areas(client, AREAS).status_code == 303
    (inst.home / "fake.json").write_text(json.dumps([{"lines": [OFF]}]), encoding="utf-8")
    response = _enrich(client, api_key=KEY)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?checking=enrich#enrich"
    job = runner.current()
    assert job is not None and job.title == "Prüfen: Sprachmodell" and job.wait(TIMEOUT)
    argv = ["check", "--enrich", "--config", str(inst.config_path.resolve())]
    assert "argv " + json.dumps(argv) in job.tail(100)
    assert job.tail(1) == ["spine-app: wrote [enrich] extra_body to spine.toml"]
    assert load_config(inst.config_path).enrich.extra_body == {
        "chat_template_kwargs": {"enable_thinking": False}}
    page = client.get(f"{BASE}/settings?checking=enrich").get_data(as_text=True)
    assert _note(CHECKING) in _card(page, "enrich")


def test_a_language_change_starts_no_check(client, inst, runner):
    # Only a new [enrich], base_url or model starts it: not the language, nor a new key.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _areas(client, AREAS).status_code == 303
    assert _enrich(client).headers["Location"] == "/settings?checking=enrich#enrich"
    job = runner.current()
    assert job.wait(TIMEOUT)
    for fields in ({"language": "English"}, {"language": "English", "api_key": KEY}):
        response = _enrich(client, **fields)
        assert response.status_code == 303
        assert response.headers["Location"] == "/settings?saved=enrich#enrich", fields
        assert runner.current() is job
    assert load_config(inst.config_path).enrich.language == "English"


def test_a_busy_runner_says_unchecked(client, inst, runner):
    # A job runs already: the form saves, starts no check and says to press "Prüfen" later.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _areas(client, AREAS).status_code == 303
    (inst.home / "fake.json").write_text('[{"wait_for": "go"}]', encoding="utf-8")
    assert client.post(f"{BASE}/settings/check/sources", headers=OWN).status_code == 303
    job = runner.current()
    _wait_until(lambda: "waiting" in job.tail(100))
    response = _enrich(client)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?unchecked=enrich#enrich"
    assert load_config(inst.config_path).enrich.model == "m"
    assert runner.current() is job
    page = client.get(f"{BASE}/settings?unchecked=enrich").get_data(as_text=True)
    assert _note(UNCHECKED) in _card(page, "enrich")
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)


def test_a_check_whose_log_cannot_be_created_says_so_after_saving(client, inst, runner,
                                                                    monkeypatch):
    # The form saved; the check did not start: both are said, no bare 500.
    def no_log(title, plan):
        raise OSError("no space left")

    monkeypatch.setattr(runner, "start", no_log)
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _areas(client, AREAS).status_code == 303
    response = _enrich(client)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?saved=enrich&error=log#enrich"
    assert load_config(inst.config_path).enrich.model == "m"
    page = client.get(f"{BASE}/settings?saved=enrich&error=log").get_data(as_text=True)
    assert _note("Gespeichert.") in _card(page, "enrich")
    assert "Der Lauf ist nicht gestartet: Die Logdatei unter logs/ lässt sich nicht anlegen." \
        in page


def test_model_change_strips_only_ways(client, inst, runner):
    # A way set for the old model can trouble the new one: a change of model or base_url takes
    # every leaf a way of the list sets, with exactly the way's value, out of extra_body. Other
    # keys stay, so does a leaf with another value, and the comments; an extra_body left empty
    # goes.
    _enrich_toml(inst, extra='extra_body = { chat_template_kwargs = { enable_thinking = false, '
                             'a = 1 }, top_k = 5 }  # by hand\n')
    response = _enrich(client, model="new")
    assert response.headers["Location"] == "/settings?checking=enrich#enrich"
    assert load_config(inst.config_path).enrich.extra_body == {
        "chat_template_kwargs": {"a": 1}, "top_k": 5}
    assert "# by hand" in inst.config_path.read_text(encoding="utf-8")
    assert runner.current().wait(TIMEOUT)
    _enrich_toml(inst, extra='extra_body = { chat_template_kwargs = { enable_thinking = true }, '
                             'reasoning_effort = "none" }\n')
    assert _enrich(client, model="old", base_url="http://other:1/v1").status_code == 303
    assert load_config(inst.config_path).enrich.extra_body == {
        "chat_template_kwargs": {"enable_thinking": True}}
    assert runner.current().wait(TIMEOUT)
    _enrich_toml(inst, extra='timeout = 60\n\n[enrich.extra_body]\n# mine\n'
                             'reasoning_effort = "minimal"\n')
    assert _enrich(client, model="new").status_code == 303
    text = inst.config_path.read_text(encoding="utf-8")
    assert "extra_body" not in text and "timeout = 60" in text
    assert load_config(inst.config_path).enrich.extra_body == {}
    assert runner.current().wait(TIMEOUT)


def test_model_change_strips_the_ways_of_the_own_list(client, inst, runner):
    # thinking_off names a list of one's own, relative to the folder of spine.toml as the core
    # anchors it: its ways come out, the shipped list's stay. A list that cannot be read refuses
    # the change, which would keep the old model's way, and starts no check.
    (inst.home / "ways.json").write_text('[{"name": "think", "extra_body": {"think": false}}]',
                                         encoding="utf-8")
    body = 'extra_body = { think = false, chat_template_kwargs = { enable_thinking = false } }\n'
    _enrich_toml(inst, extra=f'thinking_off = "ways.json"\n{body}')
    assert _enrich(client, model="new").status_code == 303
    assert load_config(inst.config_path).enrich.extra_body == {
        "chat_template_kwargs": {"enable_thinking": False}}
    job = runner.current()
    assert job.wait(TIMEOUT)
    _enrich_toml(inst, extra=f'thinking_off = "missing.json"\n{body}')
    before = inst.config_path.read_bytes()
    response = _enrich(client, model="new")
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert f"[enrich] thinking_off: {inst.home / 'missing.json'}: cannot read" in page
    assert inst.config_path.read_bytes() == before and runner.current() is job


def test_same_model_keeps_the_way(client, inst, runner):
    _enrich_toml(inst, model="m",
                 extra="extra_body = { chat_template_kwargs = { enable_thinking = false } }\n")
    response = _enrich(client, language="English")
    assert response.headers["Location"] == "/settings?saved=enrich#enrich"
    enrich = load_config(inst.config_path).enrich
    assert enrich.language == "English"
    assert enrich.extra_body == {"chat_template_kwargs": {"enable_thinking": False}}
    assert runner.current() is None


@pytest.mark.parametrize("url, data, hand_written, message", [
    ("/settings/enrich", {"model": "m", "base_url": "http://llm:1"}, "enrich = 3\n",
     "[enrich] must be a table"),
    ("/settings/app", {"enrich_batch": "5"}, "app = 3\n", "[app] must be a table"),
    ("/settings/hindsight", {"name": "own", "base_url": "http://h:1", "bank": "b"}, "sink = 3\n",
     "sink must be an array of tables"),
    ("/settings/wiki", {"web_url": "https://f.example/me/wiki"}, 'sink = "x"\n',
     "sink must be an array of tables")])
def test_a_table_of_another_type_is_refused(client, inst, url, data, hand_written, message):
    (inst.home / "areas.txt").write_text(AREAS, encoding="utf-8")
    inst.config_path.write_text(hand_written + SOURCE, encoding="utf-8")
    before = inst.config_path.read_bytes()
    response = client.post(f"{BASE}{url}", data=data, headers=OWN)
    assert response.status_code == 422
    assert message in response.get_data(as_text=True)
    assert inst.config_path.read_bytes() == before


# --- Wiki (Forgejo) and Hindsight -------------------------------------------------------------

TOKEN = "forgejo-test-token-789"     # made up
HKEY = "hs-test-key-321"             # made up
WEB = "https://forgejo.example/me/wiki"
NEXT_INIT = ("Als Nächstes: „Arbeitskopie anlegen“ klont das Repository; erst dann schreibt "
             "„Jetzt aktualisieren“ in diese Wiki.")
NEXT_LOCAL = ("Als Nächstes: „Arbeitskopie anlegen“ legt sie als git-Repository an; erst dann "
              "schreibt „Jetzt aktualisieren“ in diese Wiki.")


def _wiki(client, **fields):
    """Post the wiki form; a field given as None is not sent (an unticked box). As the page
    sends it with the area boxes unlocked (areas_editable); areas_editable=None as it sends it
    with them locked."""
    data = {"name": "", "original_name": "", "web_url": WEB, "branch": "", "language": "",
            "token": "", "maintain_pages": "on", "areas_editable": "1"}
    data = {key: value for key, value in (data | fields).items() if value is not None}
    return client.post(f"{BASE}/settings/wiki", data=data, headers=OWN)


def _bank(client, **fields):
    """Post the bank form, like _wiki."""
    data = {"name": "own", "original_name": "", "base_url": "http://hindsight:8888",
            "bank": "own", "content": "chat", "approval": "auto", "api_key": "",
            "areas_editable": "1"}
    data = {key: value for key, value in (data | fields).items() if value is not None}
    return client.post(f"{BASE}/settings/hindsight", data=data, headers=OWN)


def test_wiki_saved_with_forge_and_token_file(client, inst):
    inst.config_path.write_text("# mine\n" + SOURCE, encoding="utf-8")
    page = _page(client)
    assert "Keine eigene Wiki" in page and "leeres Repository" in page
    response = _wiki(client, token=TOKEN)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?saved=wiki&item=wiki#wiki"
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
    page = _page(client)
    assert "Token gesetzt" in page and f'value="{WEB}"' in page and "ohne Arbeitskopie" in page
    assert '<input type="password" name="token" autocomplete="new-password">' in page
    # Edit: hand-made keys stay, a blank token keeps the one that is set.
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write("push_attempts = 5\n")
    assert _wiki(client, original_name="wiki", name="wiki", branch="dev").status_code == 303
    sink = load_config(inst.config_path).sinks["wiki"]
    assert sink.branch == "dev" and sink.push_attempts == 5
    assert sink.token_file == str(token_file)
    assert token_file.read_text(encoding="utf-8") == TOKEN + "\n"
    # A name of the wrong form, or one another [[sink]] has, is refused at the form.
    assert _bank(client).status_code == 303
    before = inst.config_path.read_bytes()
    for name, message in (("Mein Wiki", "Kleinbuchstaben"), ("own", "schon vergeben")):
        response = _wiki(client, original_name="wiki", name=name)
        assert response.status_code == 422, name
        page = response.get_data(as_text=True)
        assert message in page and f'value="{name}"' in page
    assert inst.config_path.read_bytes() == before
    # A rename keeps the working copy and the token file it has.
    assert _wiki(client, original_name="wiki", name="mine").status_code == 303
    sinks = load_config(inst.config_path).sinks
    assert "wiki" not in sinks and sinks["mine"].repo == str(inst.home / "wikis" / "wiki")
    assert sinks["mine"].token_file == str(token_file)


def test_wiki_init_button_runs_wiki_init(client, inst, runner):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert NEXT_INIT not in _page(client)                           # no wiki yet
    response = client.post(f"{BASE}/settings/wiki/team-wiki/init", headers=OWN)
    assert response.status_code == 422
    assert "inzwischen geändert" in response.get_data(as_text=True)
    assert runner.current() is None
    assert _wiki(client, name="team-wiki").status_code == 303
    page = _page(client)
    assert 'action="/settings/wiki/team-wiki/init"' in page and "ohne Arbeitskopie" in page
    # Without a working copy, cloning is the next step: the main button, and a line says so.
    init = page[page.index('action="/settings/wiki/team-wiki/init"'):]
    assert 'class="btn primary"' in init[:init.index("</form>")]
    assert NEXT_INIT in _card(page, "wiki")
    assert 'action="/settings/check/sink-team-wiki"' in page          # "Prüfen" of the wiki
    response = client.post(f"{BASE}/settings/wiki/team-wiki/init", headers=OWN)
    assert response.status_code == 303 and response.headers["Location"] == "/settings"
    job = runner.current()
    assert job is not None and job.title == "Arbeitskopie anlegen"
    assert job.wait(TIMEOUT)
    argv = ["wiki", "init", "--sink", "team-wiki", "--config", str(inst.config_path.resolve())]
    assert "argv " + json.dumps(argv) in job.tail(100)
    (inst.home / "wikis" / "team-wiki").mkdir(parents=True)
    page = _page(client)
    assert "Arbeitskopie vorhanden" in page and '/init"' not in page
    assert NEXT_INIT not in page
    assert "<h3>Arbeitskopie anlegen</h3>" in page          # the job in the run panel


def test_wiki_language_hint(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    hint = "deutsche Überschriften"
    assert _wiki(client, language="English").status_code == 303
    assert load_config(inst.config_path).sinks["wiki"].language == "English"
    page = _page(client)
    assert hint in page and "page_template" in page and 'value="English"' in page
    assert _wiki(client, original_name="wiki", language="").status_code == 303
    assert load_config(inst.config_path).sinks["wiki"].language is None    # like [enrich]
    assert "language" not in inst.config_path.read_text(encoding="utf-8")
    assert hint not in _page(client)
    # Empty follows [enrich] language; a page_template of its own needs no hint.
    (inst.home / "areas.txt").write_text(AREAS, encoding="utf-8")
    text = inst.config_path.read_text(encoding="utf-8")
    inst.config_path.write_text(
        text.replace(SOURCE, SOURCE + '[enrich]\nbase_url = "http://llm:1"\nmodel = "m"\n'
                                      'areas = "areas.txt"\nlanguage = "English"\n'),
        encoding="utf-8")
    assert load_config(inst.config_path).enrich.language == "English"
    assert hint in _page(client)
    assert _wiki(client, original_name="wiki", language="German").status_code == 303
    assert hint not in _page(client)
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('page_template = "mine.md"\n')
    assert _wiki(client, original_name="wiki", language="English").status_code == 303
    assert hint not in _page(client)


def test_the_name_of_a_sink_is_explained(client, inst):
    # "Name" is the sink's name in Spine, not the repository's (or the bank's): the help says so,
    # and every name field points at it for a screen reader.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _bank(client).status_code == 303                 # a bank: its form "Ändern" as well
    page = _page(client)
    wiki, banks = _card(page, "wiki"), _card(page, "hindsight")
    assert ('<p id="wiki-name-help"><b>Name:</b> der Name des Ziels in Spine (frei wählbar, etwa '
            'wiki), nicht der Name des Repositorys.') in wiki
    assert wiki.count('aria-describedby="wiki-name-help"') == 1       # "Wiki hinzufügen"
    assert ('<p id="bank-name-help"><b>Name:</b> der Name des Ziels in Spine (frei wählbar, etwa '
            'eigene), nicht der Name der Bank in Hindsight.') in banks
    assert banks.count('aria-describedby="bank-name-help"') == 2      # "Ändern" and the new one
    assert page.count('aria-describedby="') == 3


NAME_RULE = ("Der Name darf nur Kleinbuchstaben, Ziffern und Bindestriche enthalten, nicht mit "
             "einem Bindestrich beginnen und höchstens 40 Zeichen lang sein.")
TOKEN_NOT_KEPT = ("Das eingegebene Token ist nicht gespeichert; gib es beim nächsten Speichern "
                  "noch einmal ein.")
KEY_NOT_KEPT = ("Der eingegebene Schlüssel ist nicht gespeichert; gib ihn beim nächsten "
                "Speichern noch einmal ein.")


@pytest.mark.parametrize("given, expected", [
    ("my_test_wiki", "my-test-wiki"), ("Team Bank", "team-bank"), ("Prüf_Wiki", "pruef-wiki"),
    ("-wiki-", "wiki"), ("___", None), ("a" * 45, "a" * 40),
    ("a" * 39 + "_b", "a" * 39)])           # cut to 40, then the "-" at the end goes
def test_suggested_name(given, expected):
    assert suggested_name(given) == expected


def test_bad_name_says_the_rule_and_suggests_a_name(client, inst):
    # A refused name gets the rule in plain words and a valid name built from the input; the
    # secret file the name goes into is an inner detail the page does not name (finding 29).
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    before = inst.config_path.read_bytes()
    response = _wiki(client, name="my_test_wiki")
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert f"{NAME_RULE} Zum Beispiel: „my-test-wiki“." in page
    assert "Geheimnis-Datei" not in page and 'value="my_test_wiki"' in page
    # Nothing valid to build from the input: the rule alone.
    response = _bank(client, name="___")
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert NAME_RULE in page and "Zum Beispiel" not in page
    assert inst.config_path.read_bytes() == before


def test_a_refused_form_says_a_typed_secret_is_not_kept(client, inst, caplog):
    # A refused form never fills a secret in again, so its message says the one typed in is not
    # saved: else the next save, with the field empty, leaves the sink without one (finding 30).
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _areas(client, AREAS).status_code == 303
    before, files = inst.config_path.read_bytes(), sorted(inst.secrets_dir.iterdir())
    response = _wiki(client, name="my_test_wiki", token=TOKEN)
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert f"„my-test-wiki“. {TOKEN_NOT_KEPT}" in page
    assert TOKEN not in page
    # Nothing typed in: nothing to say.
    response = _wiki(client, name="my_test_wiki")
    assert response.status_code == 422
    assert "eingegebene" not in response.get_data(as_text=True)
    # A bank's key, and the language model's key when the core refuses the form.
    response = _bank(client, name="Team Bank", api_key=HKEY)
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert f"„team-bank“. {KEY_NOT_KEPT}" in page and HKEY not in page
    response = _enrich(client, base_url="http://user:pw@llm:4000", api_key=KEY)
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert "base_url must not hold a user or password" in page and KEY_NOT_KEPT in page
    # The core's message has no final period: the sentence does not run into it.
    assert f"[/path]). {KEY_NOT_KEPT}" in page
    assert KEY not in page
    assert inst.config_path.read_bytes() == before
    assert sorted(inst.secrets_dir.iterdir()) == files              # no secret file written
    for value in (TOKEN, HKEY, KEY):
        assert value not in caplog.text


def test_hindsight_add_edit_remove(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    page = _page(client)
    assert "Keine Bank" in page and "Team-Bank" in page
    response = _bank(client, api_key=HKEY)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?saved=hindsight&item=own#hindsight"
    own = load_config(inst.config_path).sinks["own"]
    assert (own.provider, own.base_url, own.bank, own.content, own.approval, own.with_author) \
        == ("hindsight", "http://hindsight:8888", "own", "chat", "auto", False)
    key_file = inst.secrets_dir / "hindsight-own-key"
    assert own.api_key_file == str(key_file)
    assert key_file.read_text(encoding="utf-8") == HKEY + "\n"
    page = _page(client)
    assert "Schlüssel gesetzt" in page
    assert 'action="/settings/check/sink-own"' in page
    assert 'action="/settings/hindsight/own/remove"' in page
    # with_author needs a top-level author: the core says so, the file stays.
    before = inst.config_path.read_bytes()
    team = dict(name="team", bank="team", approval="manual", with_author="on")
    response = _bank(client, **team)
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert "needs a top-level author" in page and 'value="team"' in page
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
    # A rename keeps the key file the sink names.
    assert _bank(client, original_name="own", name="mine").status_code == 303
    sinks = load_config(inst.config_path).sinks
    assert "own" not in sinks and sinks["mine"].api_key_file == str(key_file)
    # Gone in the meantime, or a name another sink has: refused, the file unchanged.
    before = inst.config_path.read_bytes()
    for fields, message in (({"original_name": "gone", "name": "gone"}, "inzwischen geändert"),
                            ({"name": "team"}, "schon vergeben")):
        response = _bank(client, **fields)
        assert response.status_code == 422
        assert message in response.get_data(as_text=True)
    response = client.post(f"{BASE}/settings/hindsight/gone/remove", headers=OWN)
    assert response.status_code == 422
    assert inst.config_path.read_bytes() == before
    for name in ("team", "mine"):
        response = client.post(f"{BASE}/settings/hindsight/{name}/remove", headers=OWN)
        assert response.status_code == 303
        assert response.headers["Location"] == "/settings?removed=hindsight#hindsight"
    assert load_config(inst.config_path).sinks == {}
    assert "sink" not in inst.config_path.read_text(encoding="utf-8")
    assert key_file.read_text(encoding="utf-8") == HKEY + "\n"           # the key file stays


def test_summary_needs_a_wiki(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    page = _page(client)
    assert '<option value="summary" disabled>' in page
    before = inst.config_path.read_bytes()
    response = _bank(client, content="summary", api_key=HKEY)       # forced past the form
    assert response.status_code == 422
    assert "needs a wiki sink" in response.get_data(as_text=True)
    assert inst.config_path.read_bytes() == before
    assert not (inst.secrets_dir / "hindsight-own-key").exists()
    assert _wiki(client).status_code == 303
    page = _page(client)
    assert '<option value="summary">' in page and '<option value="summary" disabled>' not in page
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
    response = _bank(client, original_name="own", base_url="http://u:pw@h:1", api_key=secrets[3])
    assert response.status_code == 422
    texts.append(response.get_data(as_text=True))
    assert KEY_NOT_KEPT in texts[-1]
    texts.append(_page(client))
    assert (inst.secrets_dir / "wiki-wiki-token").read_text(encoding="utf-8") == TOKEN + "\n"
    assert (inst.secrets_dir / "hindsight-own-key").read_text(encoding="utf-8") == HKEY + "\n"
    texts += [caplog.text, inst.config_path.read_text(encoding="utf-8")]
    texts += [p.read_text(encoding="utf-8", errors="replace")
              for p in (inst.home / "logs").rglob("*") if p.is_file()]
    for text in texts:
        assert "u:pw@" not in text
        for value in secrets:
            assert value not in text
    assert '<input type="password" name="api_key" autocomplete="new-password">' in texts[4]


def test_rename_of_a_manual_sink_is_refused(client, inst):
    # Approvals are kept per sink name: a renamed manual sink would see every chat open again.
    inst.config_path.write_text('author = "Ada Example"\n' + SOURCE, encoding="utf-8")
    assert _bank(client, name="team", bank="team", approval="manual").status_code == 303
    before = inst.config_path.read_bytes()
    response = _bank(client, original_name="team", name="team2", bank="team", approval="manual")
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert "Freigaben hängen am Namen" in page and 'value="team2"' in page
    assert inst.config_path.read_bytes() == before
    # Unrenamed it saves; an auto sink renames.
    response = _bank(client, original_name="team", name="team", bank="team", approval="manual",
                     base_url="http://other:1")
    assert response.status_code == 303
    assert _bank(client).status_code == 303
    assert _bank(client, original_name="own", name="mine").status_code == 303
    assert set(load_config(inst.config_path).sinks) == {"team", "mine"}


# --- the final review's fixes -----------------------------------------------------------------

def test_upload_is_never_visible_half_written(client, chat_folder, monkeypatch):
    # A run in progress reads every claude-export*.json of the folder: while the upload is being
    # written, no file of the source's pattern may be there, and a failed write leaves nothing.
    from fnmatch import fnmatchcase
    from spine_app.web import settings_routes
    seen = []
    real_copy = settings_routes.shutil.copyfileobj

    def copy(source, target, length=0):
        seen.append(sorted(p.name for p in chat_folder.iterdir()))
        real_copy(source, target, length)

    monkeypatch.setattr(settings_routes.shutil, "copyfileobj", copy)
    for content in (b"[1]", b"[2]"):
        assert _upload(client, 0, "claude-export.json", content).status_code == 303
    # While written, the upload has a hidden name no pattern matches; only the first file is there.
    assert [[name for name in names if fnmatchcase(name, "claude-export*.json")]
            for names in seen] == [[], ["claude-export.json"]]
    assert all(len(names) == len(set(names)) and any(name.startswith(".") for name in names)
               for names in seen)
    assert sorted(p.name for p in chat_folder.iterdir()) == ["claude-export-1.json",
                                                              "claude-export.json"]
    assert (chat_folder / "claude-export-1.json").read_bytes() == b"[2]"

    def broken(source, target, length=0):
        target.write(b"[half")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(settings_routes.shutil, "copyfileobj", broken)
    response = _upload(client, 0, "claude-export.json", b"[3]")
    assert response.status_code == 422
    assert "No space left on device" in response.get_data(as_text=True)
    assert sorted(p.name for p in chat_folder.iterdir()) == ["claude-export-1.json",
                                                              "claude-export.json"]


def test_upload_without_hard_links_falls_back_to_rename(client, chat_folder, monkeypatch):
    from spine_app.web import settings_routes

    def no_link(source, target):
        raise OSError(1, "Operation not permitted")

    monkeypatch.setattr(settings_routes.os, "link", no_link)
    for content in (b"[1]", b"[2]"):
        assert _upload(client, 0, "claude-export.json", content).status_code == 303
    assert (chat_folder / "claude-export.json").read_bytes() == b"[1]"
    assert (chat_folder / "claude-export-1.json").read_bytes() == b"[2]"
    assert sorted(p.name for p in chat_folder.iterdir()) == ["claude-export-1.json",
                                                              "claude-export.json"]


def test_the_areas_come_before_the_language_model(client):
    page = _page(client)
    assert page.index('id="sources"') < page.index('id="areas"') < page.index('id="enrich"')


def test_an_app_table_the_app_cannot_use_is_said(client, inst):
    inst.config_path.write_text(SOURCE + "[app]\nfoo = 1\n", encoding="utf-8")
    page = _page(client)
    assert "[app]: unknown key(s): foo" in page
    assert "lehnen die Formulare jede Änderung ab" in page
    assert read_settings(inst).app_error == "[app]: unknown key(s): foo; valid: enrich_batch, port"
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert read_settings(inst).app_error is None
    assert "lehnen die Formulare jede Änderung ab" not in _page(client)


def test_wiki_language_hint_only_for_a_wiki_that_maintains_pages(inst):
    # Pages in English without a page_template of their own: the hint, unless the wiki writes
    # no pages (the home wiki, maintain_pages = false).
    (inst.home / "areas.txt").write_text(AREAS, encoding="utf-8")
    inst.config_path.write_text(
        SOURCE + HOME_WIKI + '[[sink]]\nname = "wiki"\nprovider = "wiki"\nrepo = "wikis/wiki"\n'
        '[enrich]\nbase_url = "http://llm:1"\nmodel = "m"\nareas = "areas.txt"\n'
        'language = "English"\n', encoding="utf-8")
    view = read_settings(inst)
    assert view.config_error is None
    assert view.wiki.name == "home" and view.wiki.language_hint is False
    assert [(w.name, w.language_hint) for w in view.other_wikis] == [("wiki", True)]


@pytest.mark.parametrize("language", ["german", "Deutsch", "GERMAN"])
def test_wiki_language_hint_takes_german_in_any_case(client, inst, language):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _wiki(client, language=language).status_code == 303
    assert "deutsche Überschriften" not in _page(client)


def test_source_count_stops_at_the_limit(client, inst, chat_folder, monkeypatch):
    from spine_app.queries import settings as settings_query
    monkeypatch.setattr(settings_query, "COUNT_LIMIT", 3, raising=False)
    for i in range(3):
        (chat_folder / f"claude-export-{i}.json").write_bytes(b"[]")
    (chat_folder / "notes.txt").write_bytes(b"x")
    assert read_settings(inst).sources[0].files == 3
    assert "3 Dateien" in _page(client) and "mehr als" not in _page(client)
    (chat_folder / "claude-export-3.json").write_bytes(b"[]")
    source = read_settings(inst).sources[0]
    assert (source.files, source.files_more) == (3, True)
    assert "mehr als 3 Dateien" in _page(client)


def test_a_recursive_source_in_a_huge_tree_is_not_counted(client, inst, tmp_path, monkeypatch):
    # A mistyped "~" for claude-code would walk the whole home folder on every page load.
    from spine_app.queries import settings as settings_query
    projects = tmp_path / "projects"
    for name in ("a/x", "b/y"):
        (projects / name).mkdir(parents=True)
        (projects / name / "s.jsonl").write_bytes(b"")
    (projects / "top.jsonl").write_bytes(b"")
    (projects / "a" / "x" / "no.txt").write_bytes(b"")
    assert _add(client, "claude-code", str(projects)).status_code == 303
    assert read_settings(inst).sources[0].files == 3
    monkeypatch.setattr(settings_query, "WALK_LIMIT", 4, raising=False)
    source = read_settings(inst).sources[0]
    assert (source.files, source.files_more) == (None, False)
    sources_card = _page(client).split('id="sources"')[1].split("</section>")[0]
    assert str(projects) in sources_card and '<span class="chip">' not in sources_card


def test_claude_chat_help_says_where_the_export_comes_from(client):
    # The script is in the app, not only in a repository a colleague has not got.
    help_text = _card(_page(client), "sources").split('<div class="help">')[1]
    assert ("Das Skript steht in der Zeile der Quelle unter „Skript zum Kopieren“, sobald die "
            "Quelle eingetragen ist.") in help_text
    assert "Repository" not in help_text and "tools/" not in help_text


# --- collapsible cards ------------------------------------------------------------------------

CARDS = ["sources", "archive", "areas", "enrich", "author", "wiki", "hindsight", "backup"]
CARD_HEAD = re.compile(r'<section class="card" id="([a-z]+)"><details class="fold"( open)?>')
SUMMARY = re.compile(r'<summary class="card-h"><h3>([^<]*)</h3><span class="state">([^<]*)</span>'
                     r'</summary>')
CHAT = "claude.ai – Konsole (mit Anhängen)"           # claude-chat by its name
BACKUP_STATE = "die ganze SSOT als eine Datei"         # the card "Sicherung" has no setup
FORM_HEAD = re.compile(r'<details class="edit[^"]*"( open)?><summary>([^<]*)</summary>')
HOME = "testpipelineinstall"
COMPLETE = f"""db = "spine.db"
[[knowledge]]
path = "chats"
format = "claude-chat"
[enrich]
base_url = "http://llm:1"
model = "ExampleLLM"
areas = "areas.txt"
api_key_file = "secrets/llm-api-key"
[[sink]]
name = "{HOME}"
provider = "wiki"
repo = "wikis/{HOME}"
forge = "forgejo"
web_url = "https://forgejo.example/me/wiki"
token_file = "secrets/wiki-{HOME}-token"
[[sink]]
name = "own"
provider = "hindsight"
base_url = "http://hindsight:8888"
bank = "own"
api_key_file = "secrets/hindsight-own-key"
"""


@pytest.fixture
def complete(inst):
    """An instance with every card set up, nothing missing: every card starts closed."""
    inst.config_path.write_text(COMPLETE, encoding="utf-8")
    (inst.home / "chats").mkdir()
    (inst.home / "chats" / "claude-export-1.json").write_text("[]", encoding="utf-8")
    (inst.home / "areas.txt").write_text(AREAS, encoding="utf-8")         # two areas
    for name in ("llm-api-key", f"wiki-{HOME}-token", "hindsight-own-key"):
        (inst.secrets_dir / name).write_text("made-up\n", encoding="utf-8")
    (inst.home / "wikis" / HOME).mkdir(parents=True)
    assert read_settings(inst).config_error is None
    return inst


def _opened(page: str) -> set[str]:
    """The cards the page shows open."""
    return {card for card, is_open in CARD_HEAD.findall(page) if is_open}


def _states(page: str) -> dict[str, str]:
    """{card: the state line of its summary}."""
    return {card: SUMMARY.search(_card(page, card)).group(2) for card in CARDS}


def _forms(card: str) -> list[tuple[str, bool]]:
    """(the label, open) of the forms that fold in `card` ("Ändern", "… hinzufügen")."""
    return [(label, bool(is_open)) for is_open, label in FORM_HEAD.findall(card)]


def _edit(inst, old: str, new: str) -> None:
    text = inst.config_path.read_text(encoding="utf-8")
    assert old in text
    inst.config_path.write_text(text.replace(old, new), encoding="utf-8")


def test_a_fresh_instance_opens_the_sources_only(client):
    page = _page(client)
    assert [card for card, _ in CARD_HEAD.findall(page)] == CARDS
    assert _opened(page) == {"sources"}
    assert "Zuerst eine Quelle eintragen" in page
    assert _states(page) == {"sources": "keine", "archive": "aus", "areas": "keine",
                             "enrich": "nicht eingerichtet", "author": "kein Autor",
                             "wiki": "keine", "hindsight": "keine",
                             "backup": BACKUP_STATE}
    assert [title for title, _ in SUMMARY.findall(page)] == [
        "Quellen", "Rohdaten", "Bereiche", "Sprachmodell", "Autor", "Wiki", "Hindsight",
        "Sicherung"]


def test_a_complete_instance_shows_every_card_closed_with_its_state(client, complete):
    page = _page(client)
    assert _opened(page) == set()
    assert _states(page) == {"sources": CHAT, "archive": "aus", "areas": "2",
                             "enrich": "ExampleLLM", "author": "kein Autor",
                             "wiki": f"{HOME} (Arbeitskopie vorhanden) · direkt nach main",
                             "hindsight": "1 Bank", "backup": BACKUP_STATE}


def test_the_state_lines(client, complete):
    inst = complete
    projects = inst.home / "projects"
    projects.mkdir()
    (projects / "s.jsonl").write_text("", encoding="utf-8")
    (inst.secrets_dir / "hindsight-team-key").write_text("made-up\n", encoding="utf-8")
    _edit(inst, 'format = "claude-chat"\n',
          'format = "claude-chat"\n[[knowledge]]\npath = "projects"\nformat = "claude-code"\n'
          '[[knowledge]]\npath = "chats"\nformat = "claude-chat"\n')
    _edit(inst, 'provider = "wiki"\n', 'provider = "wiki"\nhome = true\n')
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('[[sink]]\nname = "team"\nprovider = "hindsight"\nbase_url = "http://h:1"\n'
                 'bank = "team"\napi_key_file = "secrets/hindsight-team-key"\n'
                 '[[sink]]\nname = "teamwiki"\nprovider = "wiki"\nrepo = "wikis/teamwiki"\n')
    (inst.home / "wikis" / "teamwiki").mkdir()
    shutil.rmtree(inst.home / "wikis" / HOME)
    page = _page(client)
    assert read_settings(inst).config_error is None
    states = _states(page)
    assert states["sources"] == f"{CHAT}, Claude Code"        # each format once, by its name
    assert states["wiki"] == f"{HOME} (ohne Arbeitskopie) · direkt nach main · 1 weitere"
    assert states["hindsight"] == "2 Banken"
    (inst.home / "areas.txt").write_text("Not A Slug\n", encoding="utf-8")
    _edit(inst, 'model = "ExampleLLM"\n', "")
    assert _states(_page(client))["areas"] == "Liste ungültig"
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
    summaries = re.findall(r"<summary.*?</summary>", page, re.S)
    # "Ändern" and "… hinzufügen" (wiki, bank); "Anderer Ordner…" and the console source's
    # "Skript zum Kopieren" (sources); "Mehr dazu" in every help but the author's, the
    # archive's and the backup's.
    assert len(summaries) == len(CARDS) + 4 + 2 + len(CARDS) - 3
    for summary in summaries:
        assert "http" not in summary and "made-up" not in summary and "secrets/" not in summary


def test_a_summary_holds_the_title_and_no_control(client, complete):
    # A control inside <summary> is invalid HTML and toggles the card: "Prüfen" stands in the
    # card, the summary holds its title (a heading) and the state line only.
    page = _page(client)
    for summary in re.findall(r"<summary.*?</summary>", page, re.S):
        assert "<form" not in summary and "<button" not in summary and "<a " not in summary
    assert 'action="/settings/check/sources"' in _card(page, "sources")
    assert 'action="/settings/check/enrich"' in _card(page, "enrich")
    assert f'action="/settings/check/sink-{HOME}"' in _card(page, "wiki")
    assert 'action="/settings/check/sink-own"' in _card(page, "hindsight")


def _no_file(inst):
    (inst.home / "chats" / "claude-export-1.json").unlink()


def _no_enrich(inst):
    _edit(inst, 'base_url = "http://llm:1"\nmodel = "ExampleLLM"\nareas = "areas.txt"\n'
                'api_key_file = "secrets/llm-api-key"\n', "")
    _edit(inst, "[enrich]\n", "")


@pytest.mark.parametrize("change, card", [
    (_no_file, "sources"),                                                  # nothing to read
    (lambda inst: shutil.rmtree(inst.home / "chats"), "sources"),           # the path is gone
    (lambda inst: (inst.home / "areas.txt").unlink(), "areas"),             # [enrich] needs it
    (lambda inst: (inst.home / "areas.txt").write_text("Not A Slug\n", encoding="utf-8"),
     "areas"),                                                              # the core refuses it
    (_no_enrich, "enrich"),                                 # areas saved: the language model next
    (lambda inst: inst.config_path.write_text(
        COMPLETE + "[app]\nfoo = 1\n", encoding="utf-8"), "enrich"),       # its [app] form repairs
    (lambda inst: shutil.rmtree(inst.home / "wikis" / HOME), "wiki"),       # no working copy
])
def test_a_card_opens_while_its_setup_misses_something(client, complete, change, card):
    change(complete)
    page = _page(client)
    assert read_settings(complete).config_error is None
    assert _opened(page) == {card}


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
        "sources": CHAT, "archive": "aus", "areas": "2",
        "enrich": "ExampleLLM · Schlüssel nicht gesetzt",
        "author": "kein Autor",
        "wiki": f"{HOME} (Arbeitskopie vorhanden) · direkt nach main · Token nicht gesetzt",
        "hindsight": "1 Bank · Schlüssel nicht gesetzt", "backup": BACKUP_STATE}
    assert "Schlüssel nicht gesetzt" in _card(page, "enrich")       # the chip in the row
    # With several, the line names those without one.
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('[[sink]]\nname = "team"\nprovider = "hindsight"\nbase_url = "http://h:1"\n'
                 'bank = "team"\napi_key_env = "TEAM_KEY"\n')
    assert _states(_page(client))["hindsight"] == "2 Banken · Schlüssel nicht gesetzt: own"


def test_without_enrich_and_areas_nothing_misses(client, complete):
    # Areas and the language model are optional: neither card opens while both are absent.
    _no_enrich(complete)
    (complete.home / "areas.txt").unlink()
    assert _opened(_page(client)) == set()


def test_a_further_wiki_without_working_copy_opens_the_wiki_card(client, complete):
    # A wiki without a forge takes no token (the core refuses one): it never misses it, and its
    # row shows no token at all.
    _edit(complete, 'provider = "wiki"\n', 'provider = "wiki"\nhome = true\n')
    with complete.config_path.open("a", encoding="utf-8") as fh:
        fh.write('[[sink]]\nname = "teamwiki"\nprovider = "wiki"\nrepo = "wikis/teamwiki"\n')
    page = _page(client)
    assert read_settings(complete).config_error is None
    card = _card(page, "wiki")
    assert _opened(page) == {"wiki"} and "Token" not in _row(card, "teamwiki")
    assert "Token gesetzt" in _row(card, HOME)
    # Without a forge there is nothing to clone: the line says what to do instead.
    assert NEXT_INIT not in card and NEXT_LOCAL in card
    assert _states(page)["wiki"] == f"{HOME} (Arbeitskopie vorhanden) · direkt nach main · 1 weitere"
    (complete.home / "wikis" / "teamwiki").mkdir()
    page = _page(client)
    assert _opened(page) == set() and NEXT_LOCAL not in page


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
    ("/settings/areas", {"areas": "Not A Slug\n"}, "areas"),
    ("/settings/enrich", {"base_url": "ftp://llm", "model": "m", "language": "", "api_key": ""},
     "enrich"),
    ("/settings/app", {"enrich_batch": "0"}, "enrich"),
    ("/settings/author", {"author": " "}, "author"),
    ("/settings/wiki", {"name": "Bad Name", "original_name": HOME, "web_url": WEB}, "wiki"),
    ("/settings/hindsight", {"name": "Bad Name", "original_name": "own"}, "hindsight"),
])
def test_a_refused_form_opens_its_card(client, complete, url, data, card):
    response = client.post(f"{BASE}{url}", data=data, headers=OWN)
    assert response.status_code == 422
    assert _opened(response.get_data(as_text=True)) == {card}


def test_a_too_large_upload_opens_the_sources(client, complete, app):
    app.config["MAX_CONTENT_LENGTH"] = 10
    response = _upload(client, 0, "claude-export-2.json", b"[" + b" " * 100 + b"]", path="chats")
    assert response.status_code == 413
    assert _opened(response.get_data(as_text=True)) == {"sources"}


@pytest.mark.parametrize("query, card", [
    ("saved=sources", "sources"), ("uploaded=sources", "sources"), ("removed=sources", "sources"),
    ("saved=areas", "areas"), ("saved=enrich", "enrich"), ("removed=enrich", "enrich"),
    ("saved=app", "enrich"), ("saved=author", "author"), ("removed=author", "author"),
    ("saved=wiki", "wiki"), ("removed=wiki", "wiki"), ("saved=hindsight", "hindsight"),
    ("removed=hindsight", "hindsight"), ("saved=archive", "archive")])
def test_a_saved_form_opens_its_card(client, complete, query, card):
    page = client.get(f"{BASE}/settings?{query}").get_data(as_text=True)
    assert _opened(page) == {card}


@pytest.mark.parametrize("query, cards", [
    ("open=wiki", {"wiki"}), ("open=wiki&open=areas", {"wiki", "areas"}),
    ("open=author", {"author"}),
    ("open=hindsight&saved=areas", {"hindsight", "areas"}), ("open=app", set()),
    ("open=nope", set()), ("open=", set()), ("open=Wiki", set()),
    ("open=%3Cb%3Ezzmark%3C%2Fb%3E", set())])
def test_the_address_opens_the_card_it_names(client, complete, query, cards):
    # A link to a card (#wiki) names it as ?open=wiki as well: the browser never sends the anchor.
    page = client.get(f"{BASE}/settings?{query}").get_data(as_text=True)
    assert _opened(page) == cards and "zzmark" not in page


def test_open_cards_takes_known_cards_only(complete):
    # The page looks up its own card names only; nothing of the address goes into the page.
    from spine_app.web.settings_routes import open_cards
    view = read_settings(complete)
    asked = ["app", "wiki", "<b>zzmark</b>", "", "Areas"]
    assert open_cards(view, {}, {}, asked) == {"wiki"}
    assert open_cards(view, {"app": "nein"}, {}, []) == {"enrich"}           # [app]'s form
    assert open_cards(view, {}, {"wiki": "Gespeichert."}, ["areas"]) == {"wiki", "areas"}


def test_links_to_a_card_open_it(client, complete):
    shutil.rmtree(complete.home / "wikis" / HOME)
    overview = client.get(f"{BASE}/").get_data(as_text=True)
    assert 'href="/settings?open=wiki#wiki"' in overview
    approvals = client.get(f"{BASE}/approvals").get_data(as_text=True)
    assert 'href="/settings?open=hindsight#hindsight"' in approvals


def test_the_wiki_folds_its_form(client, complete):
    page = _page(client)
    closed = [("Ändern", False), ("Wiki hinzufügen", False)]
    assert _forms(_card(page, "wiki")) == closed
    response = _wiki(client, original_name=HOME, name="Bad Name")
    assert response.status_code == 422
    assert _forms(_card(response.get_data(as_text=True), "wiki")) == [
        ("Ändern", True), ("Wiki hinzufügen", False)]
    response = _wiki(client, name="Bad Name")
    assert response.status_code == 422
    assert _forms(_card(response.get_data(as_text=True), "wiki")) == [
        ("Ändern", False), ("Wiki hinzufügen", True)]
    response = _wiki(client, original_name=HOME, name=HOME)
    assert response.headers["Location"] == f"/settings?saved=wiki&item={HOME}#wiki"
    page = client.get(f"{BASE}{response.headers['Location']}").get_data(as_text=True)
    assert _forms(_card(page, "wiki")) == [("Ändern", True), ("Wiki hinzufügen", False)]
    # Without a wiki its form adds one, open: there is nothing else in the card.
    complete.config_path.write_text(SOURCE, encoding="utf-8")
    wiki = _card(_page(client), "wiki")
    assert _forms(wiki) == [("Wiki hinzufügen", True)] and "Keine eigene Wiki." in wiki


def test_the_banks_fold_their_forms(client, complete):
    inst = complete
    (inst.secrets_dir / "hindsight-team-key").write_text("made-up\n", encoding="utf-8")
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('[[sink]]\nname = "team"\nprovider = "hindsight"\nbase_url = "http://h:1"\n'
                 'bank = "team"\napi_key_file = "secrets/hindsight-team-key"\n')
    closed = [("Ändern", False), ("Ändern", False), ("Bank hinzufügen", False)]
    assert _forms(_card(_page(client), "hindsight")) == closed
    # A refused form opens only itself.
    response = _bank(client, original_name="team", name="Bad Name")
    assert response.status_code == 422
    banks = _card(response.get_data(as_text=True), "hindsight")
    assert _forms(banks) == [("Ändern", False), ("Ändern", True), ("Bank hinzufügen", False)]
    response = _bank(client, name="Bad Name")
    assert response.status_code == 422
    banks = _card(response.get_data(as_text=True), "hindsight")
    assert _forms(banks) == [("Ändern", False), ("Ändern", False), ("Bank hinzufügen", True)]
    # A saved one opens again (the address names it); a name the page does not have opens none.
    response = _bank(client, original_name="team", name="team", bank="team")
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?saved=hindsight&item=team#hindsight"
    page = client.get(f"{BASE}{response.headers['Location']}").get_data(as_text=True)
    assert _forms(_card(page, "hindsight")) == [
        ("Ändern", False), ("Ändern", True), ("Bank hinzufügen", False)]
    for query in ("saved=hindsight", "saved=hindsight&item=gone", "item=team"):
        page = client.get(f"{BASE}/settings?{query}").get_data(as_text=True)
        assert _forms(_card(page, "hindsight")) == closed, query
    # Without a bank the form that adds one is open.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    banks = _card(_page(client), "hindsight")
    assert _forms(banks) == [("Bank hinzufügen", True)] and "Keine Bank." in banks


# --- what the sinks do ------------------------------------------------------------------------

def _row_head(card: str, name: str) -> str:
    """The head of the row of the sink `name` in `card`: its name and chips."""
    start = card.index(f'<div class="t">{name}<')
    return card[start:card.index("</div>", start)]


def _row(card: str, name: str) -> str:
    """The row of the sink `name` in `card`: its facts, chips and buttons (not its form)."""
    head = card.index(f'<div class="t">{name}<')
    start = card.rindex('<div class="row', 0, head)
    return card[start:card.index("\n  </div>", head)]


def _chip(text: str) -> str:
    return f'<span class="chip">{text}</span>'


def test_the_rows_say_what_the_sinks_do(client, complete):
    inst = complete
    page = _page(client)
    wiki = _row_head(_card(page, "wiki"), HOME)
    assert _chip("direkt nach main") in wiki and _chip("alle Chats") in wiki
    assert "Bereiche" not in wiki and "mit Autor" not in wiki
    own = _row_head(_card(page, "hindsight"), "own")
    assert _chip("ganze Chats") in own and _chip("alle Chats") in own
    assert "Bereiche" not in own and "mit Autor" not in own
    # By hand: the home wiki as pull requests into its branch, with areas and the author; a
    # further wiki without a forge, approved by me; a bank with areas and the author.
    _edit(inst, 'provider = "wiki"\n',
          'provider = "wiki"\nhome = true\nmode = "pr_only"\nbranch = "dev"\n'
          'tags = ["ai", "homelab"]\ninclude_untagged = true\nwith_author = true\n')
    _edit(inst, 'bank = "own"\n', 'bank = "own"\ntags = ["homelab"]\nwith_author = true\n'
                                  'content = "summary"\n')
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('[[sink]]\nname = "teamwiki"\nprovider = "wiki"\nrepo = "wikis/teamwiki"\n'
                 'approval = "manual"\ntags = ["ai"]\n')
    inst.config_path.write_text('author = "Ada Example"\n'
                                + inst.config_path.read_text(encoding="utf-8"), encoding="utf-8")
    (inst.home / "wikis" / "teamwiki").mkdir()
    assert read_settings(inst).config_error is None
    page = _page(client)
    card = _card(page, "wiki")
    wiki = _row_head(card, HOME)
    assert _chip("Pull-Request") in wiki and "direkt nach" not in wiki
    assert _chip("Bereiche: ai, homelab + ohne Bereich") in wiki and _chip("mit Autor") in wiki
    assert "alle Chats" not in wiki             # auto with a filter: the areas say what goes in
    team = _row_head(card, "teamwiki")
    # No forge: it publishes nowhere. No SSOT yet: nothing open.
    assert "Pull-Request" not in team and "direkt nach" not in team
    assert '<a class="chip" href="/approvals">nur freigegebene · 0 offen</a>' in team
    assert _chip("Bereiche: ai") in team and "mit Autor" not in team    # manual and filtered
    own = _row_head(_card(page, "hindsight"), "own")
    assert _chip("Zusammenfassungen") in own and _chip("Bereiche: homelab") in own
    assert _chip("mit Autor") in own and "ohne Bereich" not in own and "alle Chats" not in own
    assert _states(page)["wiki"] == f"{HOME} (Arbeitskopie vorhanden) · Pull-Request · 1 weitere"


def test_the_settings_read_what_the_sinks_do_as_written(inst):
    # As written, a value of the wrong type as absent; a mode the core does not know shows none.
    inst.config_path.write_text(
        SOURCE + '[[sink]]\nname = "wiki"\nprovider = "wiki"\nrepo = "wiki"\nhome = true\n'
                 'forge = "forgejo"\nweb_url = "https://forgejo.example/me/wiki"\n'
                 'mode = "pr_only"\nbranch = "dev"\napproval = "manual"\ntags = ["ai"]\n'
                 'include_untagged = true\nwith_author = true\nmaintain_pages = false\n'
                 '[[sink]]\nname = "odd"\nprovider = "wiki"\nrepo = "odd"\nforge = "forgejo"\n'
                 'mode = "sometimes"\ntags = "ai"\ninclude_untagged = "yes"\nwith_author = 1\n'
                 'maintain_pages = "no"\n'
                 '[[sink]]\nname = "local"\nprovider = "wiki"\nrepo = "local"\n'
                 '[[sink]]\nname = "own"\nprovider = "hindsight"\ntags = ["ai", 3]\n'
                 'include_untagged = true\n', encoding="utf-8")
    view = read_settings(inst)
    assert view.config_error is not None                   # the core rejects "odd"
    wiki = view.wiki
    assert (wiki.mode, wiki.publish_branch, wiki.branch, wiki.approval, wiki.tags,
            wiki.include_untagged, wiki.with_author, wiki.forge, wiki.maintain_pages) == (
        "pr_only", "dev", "dev", "manual", ("ai",), True, True, "forgejo", False)
    odd, local = view.other_wikis
    assert (odd.mode, odd.publish_branch, odd.branch, odd.approval, odd.tags,
            odd.include_untagged, odd.with_author, odd.forge, odd.maintain_pages) == (
        None, None, "", "auto", (), False, False, "forgejo", True)
    assert (local.mode, local.publish_branch) == (None, None)      # no forge: publishes nowhere
    assert (local.forge, local.maintain_pages) == (None, True)
    (own,) = view.hindsight
    assert (own.tags, own.include_untagged) == (("ai",), True)
    # A forge wiki without mode and branch: direct to the default branch.
    inst.config_path.write_text(
        SOURCE + '[[sink]]\nname = "wiki"\nprovider = "wiki"\nrepo = "wiki"\n'
                 'forge = "forgejo"\nweb_url = "https://forgejo.example/me/wiki"\n',
        encoding="utf-8")
    wiki = read_settings(inst).wiki
    assert (wiki.mode, wiki.publish_branch, wiki.branch) == ("direct_write", "main", "")


# --- the author, and how a sink publishes and what it takes (plan E4) --------------------------

def _author(client, author):
    return client.post(f"{BASE}/settings/author", data={"author": author}, headers=OWN)


def _sink_form(card: str):
    """(the post of the form of `card`, the name it saves under by default)."""
    return (_wiki, "wiki") if card == "wiki" else (_bank, "own")


def _lines(inst, key: str) -> list[str]:
    """The lines of spine.toml that set `key`."""
    text = inst.config_path.read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line.split("=")[0].strip() == key]


def test_the_author_has_a_card_of_its_own(client, inst):
    # `author` is for every sink with "mit Autor", wiki and bank alike: its own card, not a
    # field of the banks' form.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    page = _page(client)
    card = _card(page, "author")
    assert "author" not in _opened(page)                    # an author is optional
    assert _states(page)["author"] == "kein Autor"
    assert 'action="/settings/author/remove"' not in card   # nothing to remove
    assert page.count('name="author"') == 1 and 'name="author" value=""' in card
    response = _author(client, " Ada Example ")
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?saved=author#author"
    assert load_config(inst.config_path).author == "Ada Example"
    page = client.get(f"{BASE}{response.headers['Location']}").get_data(as_text=True)
    card = _card(page, "author")
    assert _note("Gespeichert.") in card and "author" in _opened(page)
    assert 'name="author" value="Ada Example"' in card
    assert _states(page)["author"] == "Ada Example"
    assert 'action="/settings/author/remove"' in card
    # Empty is refused (no author is "Entfernen"), the file unchanged, the input kept.
    before = inst.config_path.read_bytes()
    response = _author(client, "  ")
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    card = _card(page, "author")
    assert "Bitte einen Namen angeben. Ohne Autor: „Entfernen“" in card
    assert 'name="author" value="  "' in card and "author" in _opened(page)
    assert inst.config_path.read_bytes() == before
    # A name replaces the one there.
    assert _author(client, "Bo").status_code == 303
    assert _lines(inst, "author") == ['author = "Bo"']


def test_removing_the_author(client, inst):
    inst.config_path.write_text('author = "Ada Example"\n' + SOURCE, encoding="utf-8")
    assert _bank(client, with_author="on").status_code == 303
    # The core refuses while a sink names the author: its message at the card.
    before = inst.config_path.read_bytes()
    response = client.post(f"{BASE}/settings/author/remove", headers=OWN)
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert "with_author = true needs a top-level author" in _card(page, "author")
    assert "author" in _opened(page)
    assert inst.config_path.read_bytes() == before
    assert _bank(client, original_name="own").status_code == 303          # "mit Autor" off
    response = client.post(f"{BASE}/settings/author/remove", headers=OWN)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?removed=author#author"
    assert load_config(inst.config_path).author is None
    assert "author" not in inst.config_path.read_text(encoding="utf-8")
    page = client.get(f"{BASE}{response.headers['Location']}").get_data(as_text=True)
    assert _note("Entfernt.") in _card(page, "author")


def test_with_author_points_at_the_author_card(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _wiki(client).status_code == 303 and _bank(client).status_code == 303
    page = _page(client)
    hint = "braucht einen Autor"
    assert _card(page, "wiki").count(hint) == 2               # "Ändern", "Wiki hinzufügen"
    assert _card(page, "hindsight").count(hint) == 2          # "Ändern", "Bank hinzufügen"
    before = inst.config_path.read_bytes()
    response = _wiki(client, original_name="wiki", with_author="on")
    assert response.status_code == 422
    wiki = _card(response.get_data(as_text=True), "wiki")
    assert "needs a top-level author" in wiki and 'name="with_author" checked' in wiki
    assert inst.config_path.read_bytes() == before
    assert _author(client, "Ada Example").status_code == 303
    assert hint not in _page(client)
    assert _wiki(client, original_name="wiki", with_author="on").status_code == 303
    assert load_config(inst.config_path).sinks["wiki"].with_author
    assert 'name="with_author" checked' in _card(_page(client), "wiki")
    assert _wiki(client, original_name="wiki").status_code == 303        # unticked
    assert not load_config(inst.config_path).sinks["wiki"].with_author
    assert _lines(inst, "with_author") == []


def test_the_wiki_publishes_directly_or_as_pull_requests(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    wiki = _card(_page(client), "wiki")
    assert '<option value="direct_write" selected>direkt in den Zweig</option>' in wiki
    assert '<option value="pr_only">als Pull-Request</option>' in wiki
    # A pull request needs a token: the core says so, the file stays, the choice is kept.
    before = inst.config_path.read_bytes()
    response = _wiki(client, mode="pr_only")
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert "needs forge, web_url and a token" in page
    assert '<option value="pr_only" selected>' in _card(page, "wiki")
    assert inst.config_path.read_bytes() == before
    assert _wiki(client, mode="pr_only", token=TOKEN).status_code == 303
    assert load_config(inst.config_path).sinks["wiki"].mode == "pr_only"
    assert '<option value="pr_only" selected>' in _card(_page(client), "wiki")
    # Directly is the default: the key goes, also a direct_write written by hand.
    assert _wiki(client, original_name="wiki", mode="direct_write").status_code == 303
    assert _lines(inst, "mode") == []
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('mode = "direct_write"\n')
    assert _wiki(client, original_name="wiki", mode="direct_write").status_code == 303
    assert _lines(inst, "mode") == [] and load_config(inst.config_path).sinks["wiki"].mode is None


@pytest.mark.parametrize("card", ["wiki", "hindsight"])
def test_the_approval_says_what_goes_in(client, inst, card):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    post, name = _sink_form(card)
    form = _card(_page(client), card)
    assert '<option value="auto" selected>automatisch (alle Chats)</option>' in form
    assert '<option value="manual">durch mich (nur freigegebene)</option>' in form
    assert post(client, approval="manual").status_code == 303
    assert load_config(inst.config_path).sinks[name].approval == "manual"
    assert '<option value="manual" selected>' in _card(_page(client), card)
    # Its approvals hang on its name: no rename while manual.
    before = inst.config_path.read_bytes()
    response = post(client, original_name=name, name="renamed", approval="manual")
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert "Freigaben hängen am Namen" in page and 'value="renamed"' in page
    assert inst.config_path.read_bytes() == before
    assert post(client, original_name=name, name=name, approval="auto").status_code == 303
    assert load_config(inst.config_path).sinks[name].approval == "auto"


@pytest.mark.parametrize("card", ["wiki", "hindsight"])
def test_the_area_filter_of_a_sink(client, inst, card):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    (inst.home / "areas.txt").write_text(AREAS, encoding="utf-8")         # homelab, ai
    assert read_settings(inst).area_names == ("homelab", "ai")
    post, name = _sink_form(card)
    form = _card(_page(client), card)
    for area in ("homelab", "ai"):
        assert f'<input type="checkbox" name="tags" value="{area}">' in form
    assert '<input type="checkbox" name="include_untagged">' in form
    # The boxes are unlocked: the form says so (only then does a save set the filter).
    assert '<input type="hidden" name="areas_editable" value="1">' in form
    assert post(client, tags=["ai"], include_untagged="on").status_code == 303
    sink = load_config(inst.config_path).sinks[name]
    assert (sink.tags, sink.include_untagged) == (("ai",), True)
    form = _card(_page(client), card)
    assert '<input type="checkbox" name="tags" value="ai" checked>' in form
    assert '<input type="checkbox" name="tags" value="homelab">' in form
    assert '<input type="checkbox" name="include_untagged" checked>' in form
    # No area ticked: every chat, so no tags, and "ohne Bereich" means nothing and goes too.
    assert post(client, original_name=name, include_untagged="on").status_code == 303
    assert _lines(inst, "tags") == [] and _lines(inst, "include_untagged") == []
    # An area not in the list is refused at the form (the core checks it only when it runs).
    before = inst.config_path.read_bytes()
    response = post(client, original_name=name, tags=["ai", "garden"])
    assert response.status_code == 422
    form = _card(response.get_data(as_text=True), card)
    assert "nicht in der Bereichsliste: garden" in form
    assert '<input type="checkbox" name="tags" value="ai" checked>' in form       # kept
    assert inst.config_path.read_bytes() == before


@pytest.mark.parametrize("card", ["wiki", "hindsight"])
def test_an_area_written_by_hand_stays_while_ticked(client, inst, card):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    (inst.home / "areas.txt").write_text(AREAS, encoding="utf-8")
    post, name = _sink_form(card)
    assert post(client).status_code == 303
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('tags = ["old", "ai"]\n')
    form = _card(_page(client), card)
    assert '<input type="checkbox" name="tags" value="old" checked>' in form
    assert "nicht in der Liste" in form
    assert post(client, original_name=name, tags=["ai", "old"]).status_code == 303
    assert load_config(inst.config_path).sinks[name].tags == ("ai", "old")
    assert post(client, original_name=name, tags=["ai"]).status_code == 303
    assert load_config(inst.config_path).sinks[name].tags == ("ai",)
    assert 'value="old"' not in _card(_page(client), card)
    assert post(client, original_name=name, tags=["old"]).status_code == 422    # gone now


@pytest.mark.parametrize("card", ["wiki", "hindsight"])
@pytest.mark.parametrize("areas", [None, "Not A Slug\n"])
def test_without_a_valid_area_list_the_filter_is_locked(client, inst, card, areas):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    if areas is not None:
        (inst.home / "areas.txt").write_text(areas, encoding="utf-8")
    post, name = _sink_form(card)
    assert post(client).status_code == 303
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('tags = ["ai"]\ninclude_untagged = true\n')
    form = _card(_page(client), card)
    assert '<input type="checkbox" name="tags" value="ai" checked disabled>' in form
    assert '<input type="checkbox" name="include_untagged" checked disabled>' in form
    assert 'href="/settings?open=areas#areas"' in form and "nicht in der Liste" not in form
    assert 'name="areas_editable"' not in form
    # A save keeps the filter as written (a locked box sends nothing); areas sent past the
    # form are refused.
    assert post(client, original_name=name, areas_editable=None).status_code == 303
    sink = load_config(inst.config_path).sinks[name]
    assert (sink.tags, sink.include_untagged) == (("ai",), True)
    before = inst.config_path.read_bytes()
    response = post(client, original_name=name, tags=["ai"])
    assert response.status_code == 422
    assert "gültige Bereichsliste" in _card(response.get_data(as_text=True), card)
    assert inst.config_path.read_bytes() == before
    # A form refused for another reason still shows the filter as written, not what it sent.
    response = post(client, original_name=name, name="Bad Name")
    assert response.status_code == 422
    form = _card(response.get_data(as_text=True), card)
    assert '<input type="checkbox" name="tags" value="ai" checked disabled>' in form
    assert '<input type="checkbox" name="include_untagged" checked disabled>' in form


@pytest.mark.parametrize("card", ["wiki", "hindsight"])
def test_a_form_rendered_locked_keeps_the_filter_once_the_list_is_valid(client, inst, card):
    # The page was rendered while the list was invalid (the boxes locked, no areas_editable);
    # meanwhile a valid list is saved (another tab). Its save sends no areas, and must not drop
    # the filter written by hand: a team sink would then take every chat.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    post, name = _sink_form(card)
    assert post(client).status_code == 303
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('tags = ["ai"]\ninclude_untagged = true\n')
    assert 'name="areas_editable"' not in _card(_page(client), card)
    (inst.home / "areas.txt").write_text(AREAS, encoding="utf-8")         # homelab, ai
    assert post(client, original_name=name, approval="manual",
                areas_editable=None).status_code == 303
    sink = load_config(inst.config_path).sinks[name]
    assert (sink.approval, sink.tags, sink.include_untagged) == ("manual", ("ai",), True)
    # Areas sent with no areas_editable never come from the page: refused, the file unchanged.
    before = inst.config_path.read_bytes()
    response = post(client, original_name=name, approval="manual", tags=["homelab"],
                    areas_editable=None)
    assert response.status_code == 422
    assert "gültige Bereichsliste" in _card(response.get_data(as_text=True), card)
    assert inst.config_path.read_bytes() == before
    # The page now shows the boxes (areas_editable): a save with none ticked drops the filter.
    assert 'name="areas_editable" value="1"' in _card(_page(client), card)
    assert post(client, original_name=name, approval="manual").status_code == 303
    assert _lines(inst, "tags") == [] and _lines(inst, "include_untagged") == []


def test_the_fields_are_explained(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    page = _page(client)
    wiki, banks, author = (_card(page, card) for card in ("wiki", "hindsight", "author"))
    assert "den du oder dein Team in der Forge mergt" in wiki
    for card in (wiki, banks):
        assert "die du unter „Freigaben“ freigibst" in card
        assert "die Seite steht in der Navigation, sobald es ein solches Ziel gibt" in card
        assert "Schon Übertragenes bleibt" in card
        assert "von wem ein Chat stammt" in card
    assert "Wiki wie Bank" in author


def test_the_help_shows_one_paragraph_and_folds_the_rest(client, inst):
    # A card's help opens with what the form needs; the details fold under "Mehr dazu", closed.
    # The help of the author, of the archive and of the backup has no fold.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    page = _page(client)
    for section in CARDS:
        help_ = _card(page, section)
        help_ = help_[help_.index('<div class="help">'):]
        if section in ("author", "archive", "backup"):
            assert '<details class="more">' not in help_
            continue
        fold = help_.index('<details class="more"><summary>Mehr dazu</summary>')
        assert help_.index("<p") < fold, section
    # What a fold holds: the language model's thinking, the wiki's token and GitLab's first push.
    for section, text in (("enrich", "<b>Denkmodus:</b>"), ("wiki", "<b>Token:</b>"),
                          ("wiki", "<b>GitLab:</b>"), ("hindsight", "<b>Ganze Chats</b>")):
        help_ = _card(page, section)
        assert help_.index('<details class="more">') < help_.index(text), (section, text)
    # A name field's explanation is what filling in the form needs: above the fold.
    for section, name_help in (("wiki", 'id="wiki-name-help"'), ("hindsight", 'id="bank-name-help"')):
        help_ = _card(page, section)
        assert help_.index(name_help) < help_.index('<details class="more">'), section
    # One text says where a secret lives, for each card with its own file (escaped).
    for section, path in (("enrich", "secrets/llm-api-key"),
                          ("wiki", "secrets/wiki-&lt;name&gt;-token"),
                          ("hindsight", "secrets/hindsight-&lt;name&gt;-key")):
        assert (f"liegt in <code>{path}</code> der Instanz, nie in der spine.toml, und wird nie "
                "angezeigt.") in _card(page, section), section
    # "Chats je Portion" stands above the language model's help, not below it.
    enrich = _card(page, "enrich")
    assert enrich.index('name="enrich_batch"') < enrich.index('<div class="help">')


# --- several wikis (plan E6) ------------------------------------------------------------------

TEAM_WEB = "https://forgejo.example/team/wiki"
# The home wiki as the app sets it up (spine_app.home_wiki.HOME_SINK).
HOME_WIKI = ('[[sink]]\nname = "home"\nprovider = "wiki"\nrepo = "wikis/home"\nhome = true\n'
             'maintain_pages = false\n')
# With a language model the home wiki stays (the app would set it up again); without, it can go.
LLM = '[enrich]\nbase_url = "http://llm:1"\nmodel = "m"\nareas = "areas.txt"\n'
HOME_LINE = "Heimat deiner Zusammenfassungen, bleibt auf diesem Rechner"
NO_HOME_REMOVAL = ("Die eigene Wiki bleibt: Sie ist die Heimat deiner Zusammenfassungen, die "
                   "weiteren Wikis und die Banken kopieren aus ihr. Nimmt man sie von Hand aus "
                   "der spine.toml, legt die App sie beim nächsten Start wieder an.")
FORGE_ONLY = "Wikis mit einer Forge (Forgejo oder GitLab) ein"


def _remove_wiki(client, name):
    return client.post(f"{BASE}/settings/wiki/{name}/remove", headers=OWN)


def test_several_wikis_add_change_remove(client, inst):
    (inst.home / "areas.txt").write_text(AREAS, encoding="utf-8")
    inst.config_path.write_text(SOURCE + LLM + HOME_WIKI, encoding="utf-8")
    assert _wiki(client).status_code == 303                       # a further wiki, "wiki"
    response = _wiki(client, name="team", web_url=TEAM_WEB, token=TOKEN)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?saved=wiki&item=team#wiki"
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
    # says it is one, has no form and stays.
    page = client.get(f"{BASE}{response.headers['Location']}").get_data(as_text=True)
    card = _card(page, "wiki")
    assert _forms(card) == [("Ändern", False), ("Ändern", True), ("Wiki hinzufügen", False)]
    for name in ("wiki", "team"):
        row = _row(card, name)
        for action in (f"/settings/check/sink-{name}", f"/settings/wiki/{name}/init",
                       f"/settings/wiki/{name}/remove"):
            assert f'action="{action}"' in row, (name, action)
        assert "Token " in row and f'name="original_name" value="{name}"' in card
    home = _row(card, "home")
    assert _chip("eigene Wiki") in home and HOME_LINE in home and "/remove" not in home
    assert "eigene Wiki" not in _row(card, "team")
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
    page = response.get_data(as_text=True)
    assert NO_HOME_REMOVAL in _card(page, "wiki") and "wiki" in _opened(page)
    assert inst.config_path.read_bytes() == before
    # A further wiki goes; its token file and its working copy stay.
    (inst.home / "wikis" / "team").mkdir(parents=True)
    response = _remove_wiki(client, "team")
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?removed=wiki#wiki"
    assert set(load_config(inst.config_path).sinks) == {"home", "wiki", "third"}
    assert (inst.secrets_dir / "wiki-team-token").read_text(encoding="utf-8") == TOKEN + "\n"
    assert (inst.home / "wikis" / "team").is_dir()
    page = client.get(f"{BASE}{response.headers['Location']}").get_data(as_text=True)
    assert _note("Entfernt.") in _card(page, "wiki") and "wiki" in _opened(page)
    assert _remove_wiki(client, "third").status_code == 303
    assert _remove_wiki(client, "wiki").status_code == 303
    assert set(load_config(inst.config_path).sinks) == {"home"}
    # One gone in the meantime is refused.
    before = inst.config_path.read_bytes()
    response = _remove_wiki(client, "wiki")
    assert response.status_code == 422
    assert "inzwischen geändert" in response.get_data(as_text=True)
    assert inst.config_path.read_bytes() == before


def test_the_rules_of_several_wikis_show_at_the_form(client, inst):
    # The core checks them on save (a branch of its own, the areas within the home wiki's): its
    # message stands at the form that adds the wiki, the inputs kept, the file unchanged.
    inst.config_path.write_text(SOURCE + HOME_WIKI + 'tags = ["ai"]\n', encoding="utf-8")
    (inst.home / "areas.txt").write_text(AREAS, encoding="utf-8")         # homelab, ai
    assert _wiki(client, tags=["ai"]).status_code == 303
    before = inst.config_path.read_bytes()
    for fields, message in (
            ({"web_url": WEB, "tags": ["ai"]}, "same forge branch"),
            ({"web_url": TEAM_WEB}, "give this wiki a tags filter within them"),
            ({"web_url": TEAM_WEB, "tags": ["homelab"]}, "homelab not in the home wiki")):
        response = _wiki(client, name="team", **fields)
        assert response.status_code == 422, fields
        card = _card(response.get_data(as_text=True), "wiki")
        assert message in card, fields
        assert _forms(card) == [("Ändern", False), ("Wiki hinzufügen", True)]
        assert 'name="name" value="team"' in card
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
    assert "needs a wiki sink" in _card(response.get_data(as_text=True), "wiki")
    assert inst.config_path.read_bytes() == before


def test_each_wiki_clones_its_own_working_copy(client, inst, runner):
    inst.config_path.write_text(SOURCE + HOME_WIKI, encoding="utf-8")
    (inst.home / "wikis" / "home").mkdir(parents=True)
    assert _bank(client).status_code == 303
    assert _wiki(client).status_code == 303
    assert _wiki(client, name="team", web_url=TEAM_WEB).status_code == 303
    (inst.home / "wikis" / "wiki").mkdir()
    card = _card(_page(client), "wiki")
    assert "/init" not in _row(card, "wiki") and NEXT_INIT in card     # team has none yet
    # Only a wiki of spine.toml: a bank, or a name it does not have, starts nothing.
    for name in ("own", "gone"):
        response = client.post(f"{BASE}/settings/wiki/{name}/init", headers=OWN)
        assert response.status_code == 422, name
        assert "inzwischen geändert" in response.get_data(as_text=True)
        assert runner.current() is None
    response = client.post(f"{BASE}/settings/wiki/team/init", headers=OWN)
    assert response.status_code == 303
    job = runner.current()
    assert job is not None and job.title == "Arbeitskopie anlegen"
    assert job.wait(TIMEOUT)
    argv = ["wiki", "init", "--sink", "team", "--config", str(inst.config_path.resolve())]
    assert "argv " + json.dumps(argv) in job.tail(100)


def test_a_local_wiki_written_by_hand_keeps_working(client, complete, runner):
    # A further wiki without a forge (local), written by hand: the page shows it with "Prüfen"
    # and "Entfernen" (and "Arbeitskopie anlegen" while it has none); it has no form.
    inst = complete
    _edit(inst, 'provider = "wiki"\n', 'provider = "wiki"\nhome = true\n')
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('[[sink]]\nname = "local"\nprovider = "wiki"\nrepo = "wikis/local"\n')
    (inst.home / "wikis" / "local").mkdir()
    assert read_settings(inst).config_error is None
    card = _card(_page(client), "wiki")
    row = _row(card, "local")
    assert _chip("lokal") in row and "Token" not in row
    assert 'action="/settings/check/sink-local"' in row
    assert 'action="/settings/wiki/local/remove"' in row and "/init" not in row
    assert 'name="original_name" value="local"' not in card
    assert _forms(card) == [("Ändern", False), ("Wiki hinzufügen", False)]
    assert FORGE_ONLY in card                                       # the help says why
    # Its form forced past the page: refused at the card, the file unchanged, no job.
    refused = '<div class="note warn inset"><p>Diese Wiki hat keine Forge'
    before = inst.config_path.read_bytes()
    response = _wiki(client, original_name="local", name="local", web_url=TEAM_WEB)
    assert response.status_code == 422 and runner.current() is None
    card = _card(response.get_data(as_text=True), "wiki")
    assert refused in card and FORGE_ONLY in card[card.index(refused):card.index("</p>")]
    assert inst.config_path.read_bytes() == before
    assert _remove_wiki(client, "local").status_code == 303
    assert set(load_config(inst.config_path).sinks) == {HOME, "own"}


# --- the home wiki ----------------------------------------------------------------------------

HOME_FAILED = ("Die eigene Wiki lässt sich nicht anlegen; der Grund steht in logs/app.log. "
               "Die App versucht es beim nächsten Start wieder.")


def test_saving_the_language_model_sets_up_the_home_wiki(client, inst, runner):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _areas(client, AREAS).status_code == 303
    response = _enrich(client)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?checking=enrich#enrich"
    cfg = load_config(inst.config_path)
    home = cfg.sinks["home"]
    assert (home.provider, home.home, home.maintain_pages, home.forge) == (
        "wiki", True, False, None)
    assert (inst.home / "wikis" / "home" / ".git").is_dir()      # the real core's wiki init
    assert runner.current().wait(TIMEOUT)
    # Saved again: nothing more to do.
    before = inst.config_path.read_bytes()
    assert _enrich(client).status_code == 303
    assert inst.config_path.read_bytes() == before


def test_a_home_wiki_that_cannot_be_set_up_is_said_at_the_language_model(
        client, inst, runner, monkeypatch, caplog):
    from spine_app.web import settings_routes

    message = "Die eigene Wiki lässt sich nicht anlegen: ein Ziel heißt schon „home“."
    monkeypatch.setattr(settings_routes, "ensure_home_wiki", lambda config_path: message)
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _areas(client, AREAS).status_code == 303
    response = _enrich(client)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?checking=enrich&error=home#enrich"
    assert load_config(inst.config_path).enrich.model == "m"           # saved all the same
    assert message in caplog.text
    page = client.get(f"{BASE}/settings?checking=enrich&error=home").get_data(as_text=True)
    card = _card(page, "enrich")
    assert _note("Gespeichert. Das Sprachmodell wird jetzt geprüft.") in card
    assert f'<div class="note warn inset"><p>{HOME_FAILED}</p></div>' in card
    assert page.count(HOME_FAILED) == 1                 # not at the top of the page as well
    assert runner.current().wait(TIMEOUT)


def test_a_home_wiki_set_up_that_raises_is_said_at_the_language_model(
        client, inst, runner, monkeypatch, caplog):
    # An error the set-up did not foresee: logged with its traceback, the card says so, no 500.
    from spine_app.web import settings_routes

    def ensure(config_path):
        raise RuntimeError("boom")

    monkeypatch.setattr(settings_routes, "ensure_home_wiki", ensure)
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _areas(client, AREAS).status_code == 303
    response = _enrich(client)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?checking=enrich&error=home#enrich"
    assert load_config(inst.config_path).enrich.model == "m"           # saved all the same
    assert [r.exc_info[1].args for r in caplog.records if r.exc_info] == [("boom",)]
    assert runner.current().wait(TIMEOUT)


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
    inst.config_path.write_text(SOURCE + '[[sink]]\nname = "wiki"\nprovider = "wiki"\n'
                                'repo = "wikis/wiki"\nforge = "forgejo"\n'
                                f'web_url = "{WEB}"\n', encoding="utf-8")
    response = _wiki(client, name="team", web_url=TEAM_WEB)
    assert response.status_code == 422
    assert "set home = true on exactly one" in _card(response.get_data(as_text=True), "wiki")
    assert _lines(inst, "home") == []


def test_the_home_wiki_stays(client, inst):
    (inst.home / "areas.txt").write_text(AREAS, encoding="utf-8")
    inst.config_path.write_text(SOURCE + LLM + HOME_WIKI, encoding="utf-8")
    (inst.home / "wikis" / "home").mkdir(parents=True)
    card = _card(_page(client), "wiki")
    row = _row(card, "home")
    assert HOME_LINE in row and "/remove" not in row and "Entfernen" not in row
    assert "<code>wikis/home</code>" in row
    # The only wiki, forced past the page: refused at the card, the file unchanged.
    before = inst.config_path.read_bytes()
    response = _remove_wiki(client, "home")
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert NO_HOME_REMOVAL in _card(page, "wiki") and "wiki" in _opened(page)
    assert inst.config_path.read_bytes() == before


def test_the_home_wiki_goes_without_a_language_model(client, inst):
    # Without [enrich] the app does not set it up again (and every run would skip it): it can
    # be removed; its working copy stays.
    inst.config_path.write_text(SOURCE + HOME_WIKI, encoding="utf-8")
    (inst.home / "wikis" / "home").mkdir(parents=True)
    row = _row(_card(_page(client), "wiki"), "home")
    assert HOME_LINE in row and 'action="/settings/wiki/home/remove"' in row
    response = _remove_wiki(client, "home")
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?removed=wiki#wiki"
    assert load_config(inst.config_path).sinks == {}
    assert (inst.home / "wikis" / "home").is_dir()


def test_a_local_wiki_without_working_copy_gets_one_from_the_cli(client, inst, runner):
    # `spine wiki init` makes the folder of a wiki without a forge a git repository.
    inst.config_path.write_text(SOURCE + HOME_WIKI, encoding="utf-8")
    card = _card(_page(client), "wiki")
    assert 'action="/settings/wiki/home/init"' in _row(card, "home") and NEXT_LOCAL in card
    response = client.post(f"{BASE}/settings/wiki/home/init", headers=OWN)
    assert response.status_code == 303
    job = runner.current()
    assert job.title == "Arbeitskopie anlegen" and job.wait(TIMEOUT)
    argv = ["wiki", "init", "--sink", "home", "--config", str(inst.config_path.resolve())]
    assert "argv " + json.dumps(argv) in job.tail(100)


def test_the_hindsight_help_names_no_condition_of_a_wiki(client, complete):
    banks = _card(_page(client), "hindsight")
    assert "wenn eine Wiki eingerichtet ist" not in banks
    assert "gibt es, sobald das Sprachmodell eingerichtet ist" in banks


def test_seitenpflege_of_a_wiki(client, inst):
    # Ticked (the default) removes maintain_pages, unticked writes maintain_pages = false.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    card = _card(_page(client), "wiki")
    assert '<input type="checkbox" name="maintain_pages" checked> Seitenpflege' in card
    assert _wiki(client, maintain_pages=None).status_code == 303
    assert load_config(inst.config_path).sinks["wiki"].maintain_pages is False
    assert _lines(inst, "maintain_pages") == ["maintain_pages = false"]
    edit, add = _card(_page(client), "wiki").split("<summary>Wiki hinzufügen</summary>")
    assert '<input type="checkbox" name="maintain_pages"> Seitenpflege' in edit
    assert '<input type="checkbox" name="maintain_pages" checked> Seitenpflege' in add
    # A refused form keeps the box as it was sent.
    response = _wiki(client, original_name="wiki", name="Bad Name")
    assert response.status_code == 422
    edit = _card(response.get_data(as_text=True), "wiki").split("Wiki hinzufügen")[0]
    assert '<input type="checkbox" name="maintain_pages" checked> Seitenpflege' in edit
    assert _wiki(client, original_name="wiki").status_code == 303
    assert _lines(inst, "maintain_pages") == []
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write("maintain_pages = true\n")
    assert _wiki(client, original_name="wiki").status_code == 303
    assert _lines(inst, "maintain_pages") == []
    assert load_config(inst.config_path).sinks["wiki"].maintain_pages is None


def test_the_ids_of_the_settings_page_are_unique(client, inst):
    # Several wikis and banks render a form each: an id stays unique on the page, and every
    # aria-describedby points at one element that is there.
    inst.config_path.write_text(SOURCE + HOME_WIKI, encoding="utf-8")
    assert _wiki(client).status_code == 303
    assert _wiki(client, name="team", web_url=TEAM_WEB).status_code == 303
    assert _bank(client).status_code == 303
    page = _page(client)
    ids = re.findall(r'\sid="([^"]*)"', page)
    assert ids and len(ids) == len(set(ids))
    targets = re.findall(r'aria-describedby="([^"]*)"', page)
    assert len(targets) == 5                    # 3 wiki forms, 2 bank forms
    for target in targets:
        assert all(part in ids for part in target.split()), target


# --- wikis on GitLab --------------------------------------------------------------------------

GITLAB_WEB = "https://gitlab.com/g/s/p"         # in a subgroup: no Forgejo address
GITLAB_WIKI = ('[[sink]]\nname = "wiki"\nprovider = "wiki"\nrepo = "wikis/wiki"\n'
               f'forge = "gitlab"\nweb_url = "{GITLAB_WEB}"\n')
FORGE_SELECT = re.compile(r'<select name="forge">(.*?)</select>', re.S)


def _forge_options(form: str) -> list[tuple[str, bool]]:
    """(value, selected) of the options of the form's forge field."""
    (select,) = FORGE_SELECT.findall(form)
    return [(value, bool(selected))
            for value, selected in re.findall(r'<option value="([^"]*)"( selected)?>', select)]


def _refusal(card: str) -> str:
    """The message a refused form shows at its card."""
    start = card.index('<div class="note warn inset"><p>')
    return card[start:card.index("</p>", start)]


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
    card = _card(_page(client), "wiki")
    assert _forge_options(card) == [("forgejo", True), ("gitlab", False)]
    assert '<option value="forgejo" selected>Forgejo</option>' in card
    assert '<option value="gitlab">GitLab</option>' in card
    assert "Adresse des Repositorys (web_url)" in card
    assert 'placeholder="https://gitlab.com/gruppe/projekt"' in card
    inst.config_path.write_text(SOURCE + GITLAB_WIKI, encoding="utf-8")
    edit, add = _card(_page(client), "wiki").split("Wiki hinzufügen")[:2]
    assert _forge_options(edit) == [("forgejo", False), ("gitlab", True)]
    assert _forge_options(add) == [("forgejo", True), ("gitlab", False)]
    # A refused form keeps the forge it sent, not the wiki's (GitLab) nor a new one's (Forgejo).
    response = _wiki(client, original_name="wiki", name="Bad Name", web_url=GITLAB_WEB,
                     forge="forgejo")
    assert response.status_code == 422
    edit = _card(response.get_data(as_text=True), "wiki").split("Wiki hinzufügen")[0]
    assert _forge_options(edit) == [("forgejo", True), ("gitlab", False)]
    response = _wiki(client, name="Bad Name", web_url=GITLAB_WEB, forge="gitlab")
    assert response.status_code == 422
    add = _card(response.get_data(as_text=True), "wiki").split("Wiki hinzufügen")[1]
    assert _forge_options(add) == [("forgejo", False), ("gitlab", True)]


def test_an_unknown_forge_stays_in_the_form(client, inst):
    # A forge written by hand that the core does not know ("GitLab" for "gitlab") is shown as
    # it is, selected: saving the form unchanged is refused, never switched to Forgejo.
    inst.config_path.write_text(SOURCE + GITLAB_WIKI.replace('"gitlab"', '"GitLab"'),
                                encoding="utf-8")
    before = inst.config_path.read_bytes()
    edit, add = _card(_page(client), "wiki").split("Wiki hinzufügen")[:2]
    assert _forge_options(edit) == [("forgejo", False), ("gitlab", False), ("GitLab", True)]
    assert '<option value="GitLab" selected>GitLab (unbekannt)</option>' in edit
    assert _forge_options(add) == [("forgejo", True), ("gitlab", False)]
    response = _wiki(client, original_name="wiki", name="wiki", web_url=GITLAB_WEB,
                     forge="GitLab")
    assert response.status_code == 422
    edit = _card(response.get_data(as_text=True), "wiki").split("Wiki hinzufügen")[0]
    assert "Unbekannte Forge" in _refusal(edit)
    assert _forge_options(edit) == [("forgejo", False), ("gitlab", False), ("GitLab", True)]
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
    message = _refusal(_card(response.get_data(as_text=True), "wiki"))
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
    for forge in ("github", ""):
        response = _wiki(client, original_name=original, name="wiki", web_url=GITLAB_WEB,
                         forge=forge, token=TOKEN)
        assert response.status_code == 422, forge
        message = _refusal(_card(response.get_data(as_text=True), "wiki"))
        assert "Unbekannte Forge" in message and "Token ist nicht gespeichert" in message
        assert inst.config_path.read_bytes() == before
        assert not (inst.secrets_dir / "wiki-wiki-token").exists()


def test_wiki_help_names_both_forges(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    card = _card(_page(client), "wiki")
    help = card[card.index('<div class="help">'):]
    assert "Forgejo" in help and "GitLab" in help
    assert "Developer" in help and "<code>api</code>" in help
    assert "<code>write_repository</code>" in help and "<code>read_api</code>" in help
    assert "Der erste Push in ein leeres Projekt braucht einen Maintainer" in help
    assert "Merge-Request" in help


# --- Rohdaten: the raw-file archive ([archive]) -----------------------------------------------

ARCHIVE_HELP = ("Spine legt jede eingelesene Datei gepackt im Archiv ab, bevor es sie löscht, und "
                "spiegelt die Claude-Code-Ordner ganz. Aus dem Archiv löscht Spine nie etwas, auch "
                "nicht beim Löschen eines Chats.")
ARCHIVE_OFF = ("Solange der Haken aus ist, kommen eingelesene Uploads nicht ins Archiv; sie sind "
               "danach gelöscht.")


def _archive(client, keep: bool):
    return client.post(f"{BASE}/settings/archive", data={"keep": "on"} if keep else {},
                       headers=OWN)


def test_archive_card_switches_the_table(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    page = _page(client)
    card = _card(page, "archive")
    assert _states(page)["archive"] == "aus" and "archive" not in _opened(page)
    assert '<input type="checkbox" name="keep">' in card and "Alle Rohdaten behalten" in card
    assert ARCHIVE_HELP in card and ARCHIVE_OFF in card
    response = _archive(client, keep=True)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?saved=archive#archive"
    folder = inst.config_path.parent / "knowledge" / "archive"
    assert load_config(inst.config_path).archive.path == str(folder)
    assert _lines(inst, "path")[-1] == 'path = "knowledge/archive"'
    assert folder.is_dir()
    page = client.get(f"{BASE}{response.headers['Location']}").get_data(as_text=True)
    card = _card(page, "archive")
    assert _states(page)["archive"] == "an" and "archive" in _opened(page)
    assert _note("Gespeichert.") in card
    assert '<input type="checkbox" name="keep" checked>' in card
    assert ARCHIVE_HELP in card and ARCHIVE_OFF not in card
    assert "<code>knowledge/archive</code> · unter 1 MB" in card       # empty so far
    # Without the box the table goes; the archive on disk stays.
    (folder / "x.xz").write_bytes(b"kept")
    response = _archive(client, keep=False)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings?saved=archive#archive"
    assert load_config(inst.config_path).archive is None
    assert "archive" not in inst.config_path.read_text(encoding="utf-8")
    assert (folder / "x.xz").read_bytes() == b"kept"
    assert _states(_page(client))["archive"] == "aus"


def test_archive_card_keeps_a_hand_written_path_and_level(client, inst):
    # A table written by hand stays as it is: its own folder, its own level, its comment.
    text = SOURCE + '[archive]\npath = "/x/arc"  # elsewhere\nlevel = 9\n'
    inst.config_path.write_text(text, encoding="utf-8")
    page = _page(client)
    assert _states(page)["archive"] == "an"
    assert "<code>/x/arc</code> · unter 1 MB" in _card(page, "archive")      # no folder there
    assert _archive(client, keep=True).status_code == 303
    assert inst.config_path.read_text(encoding="utf-8") == text
    assert not Path("/x/arc").exists()                       # only the app's own folder is made
    assert _archive(client, keep=False).status_code == 303
    assert _lines(inst, "level") == [] and load_config(inst.config_path).archive is None


def test_archive_card_shows_folder_and_size(client, inst):
    # Whole MB in decimal, rounded down; below 1 MB "unter 1 MB". Every file below the folder
    # counts, a symlink does not (Spine never writes one there).
    inst.config_path.write_text(SOURCE + '[archive]\npath = "knowledge/archive"\n',
                                encoding="utf-8")
    folder = inst.config_path.parent / "knowledge" / "archive"
    (folder / "claude-code" / "p").mkdir(parents=True)
    (folder / "claude-code" / "p" / "s.jsonl.xz").write_bytes(b"x" * 999_999)
    assert "<code>knowledge/archive</code> · unter 1 MB" in _card(_page(client), "archive")
    (folder / "claude-chat").mkdir()
    (folder / "claude-chat" / "a.json.xz").write_bytes(b"x" * 1_000_001)
    big = inst.home / "big"
    big.write_bytes(b"x" * 5_000_000)
    (folder / "link.xz").symlink_to(big)
    assert read_settings(inst).archive_size == 2_000_000
    assert "<code>knowledge/archive</code> · 2 MB" in _card(_page(client), "archive")


def test_archive_view_without_the_table(inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    view = read_settings(inst)
    assert view.archive_path is None and view.archive_size is None
    inst.config_path.write_text("not toml [", encoding="utf-8")
    view = read_settings(inst)                               # locked: the defaults
    assert view.archive_path is None and view.archive_size is None
