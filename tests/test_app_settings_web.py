"""spine_app.web: the settings (spec §5.7, §5.8), four pages (Eingang, Verarbeitung, Ziele, Daten &
Instanz). The start logic opens them while the instance is not configured; their forms change
spine.toml through the core's check (config_edit), uploads land in the source's folder only,
"Prüfen" runs `spine check` as a job (tests/app_fake_spine.py in place of `python -m spine`), and
a refused request gets a German page.

The pages are read as a user sees them (tests/app_html.py): a card by its data-card, a row by its
data-sink/data-source, a message by its data-note, a form by its action and fields. A test about
cards reads the settings as a whole (_page without a part): wherever a card stands."""
import io
import json
import os
import shutil
import sys
import tomllib
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")
pytest.importorskip("tomlkit")

from spine.config import load_config                            # noqa: E402
from spine.log import EventLog                                  # noqa: E402
from spine.normalizer import NORMALIZERS                        # noqa: E402
from spine.wiki.language import SHIPPED_LANGUAGES               # noqa: E402
from spine.wiki.repo import MissingWorkingCopy                  # noqa: E402
from spine_app import config_edit, thalamus                     # noqa: E402
from spine_app.app_table import read_app_settings               # noqa: E402
from spine_app.i18n import catalog                              # noqa: E402
from spine_app.instance import open_instance                    # noqa: E402
from spine_app.queries.settings import (FORMAT_NAMES, MAIN_FORMATS,  # noqa: E402
                                        OLDER_FORMATS, read_settings)
from spine_app.thalamus import LOG_NAME, running_url            # noqa: E402
from spine_app.web.run_panel import RUN_HINTS                   # noqa: E402
from spine_app.web.settings import data as data_part, processing  # noqa: E402
from spine_app.web.settings.sinks import suggested_name         # noqa: E402
from tests.app_helpers import (BASE, OWN, PORT, SETTINGS_PARTS, TIMEOUT, app,  # noqa: E402,F401
                               client, fake_thalamus, in_english, in_request, runner, secret,
                               settings_page, settings_raw, thalamus_scenario, wait_until)
from tests.app_html import (Node, disabled, english_page, fields, form, is_open,  # noqa: E402
                            notes, options, parse, posts_to)
from tests.helpers import make_event                            # noqa: E402
from tests.wiki_helpers import copy_pack                        # noqa: E402

REPO = Path(__file__).parent.parent
STATIC = REPO / "spine_app" / "web" / "static"
SOURCE = 'db = "spine.db"\n[[sources]]\npath = "chats"\nformat = "claude-chat"\n'


@pytest.fixture
def inst(tmp_path):
    return open_instance(None, home=tmp_path / "inst")       # fresh: no source yet


@pytest.fixture(autouse=True)
def _no_thalamus(monkeypatch):
    """Thalamus is not installed (whatever this computer has), unless a test puts a fake in its
    place (_thalamus_at)."""
    monkeypatch.setattr(thalamus, "find_thalamus", lambda argv0=None: None)


# The pages of the settings, in the order of their tab bar, and the page of each card.
PARTS = SETTINGS_PARTS
PART_OF = {"sources": "sources", "archive": "sources", "tags": "processing",
           "enrich": "processing", "author": "sinks", "wiki": "sinks", "hindsight": "sinks",
           "backup": "data", "thalamus": "data"}


def _raw(client, query: str = "", part: str | None = None) -> str:
    """The page `part` of the settings as sent; without `part` the four, one after the other (for
    what must not be in any of them: secrets, escaping)."""
    return settings_raw(client, query, (part,) if part else PARTS)


def _page(client, query: str = "", part: str | None = None) -> Node:
    """The page `part` of the settings (`query` e.g. "?saved=wiki"), as the user sees it;
    without `part` the settings as a whole (settings_page)."""
    return settings_page(client, query, (part,) if part else PARTS)


def _at(section: str, query: str) -> str:
    """The address a form of `section` goes back to: its page with `query` at its card."""
    return f"/settings/{PART_OF[section]}?{query}#{section}"


def _parsed(response) -> Node:
    """The page a response (a refused form, another page) shows."""
    return parse(response.get_data(as_text=True))


def _text(response) -> str:
    """The visible text of the page a response shows."""
    return _parsed(response).text


def _followed(client, response) -> Node:
    """The page a saved form redirects to."""
    return parse(client.get(f"{BASE}{response.headers['Location']}").get_data(as_text=True))


def _add(client, fmt, path="", **more):
    """Post the add-source form as a browser does: every field, empty unless given (`more`:
    name, url, api_key)."""
    data = {"format": fmt, "path": path, "name": "", "url": "", "api_key": "", **more}
    return client.post(f"{BASE}/settings/sources/add", data=data, headers=OWN)


def _save_fetch(client, index, path, url="", api_key=""):
    """Post the URL and key form of the source `index` (its folder `path`, as the page shows it)."""
    return client.post(f"{BASE}/settings/sources/{index}/fetch",
                       data={"path": path, "url": url, "api_key": api_key}, headers=OWN)


def _upload(client, index, name, content=b"[]", path="knowledge/claude-chat"):
    return client.post(f"{BASE}/settings/sources/{index}/upload",
                       data={"path": path, "file": (io.BytesIO(content), name)},
                       content_type="multipart/form-data", headers=OWN)


def _card(page: Node, section: str) -> Node:
    """The card `section` of the settings page."""
    return page.one(f"[data-card={section}]")


def _fold(card: Node) -> Node:
    """The fold of a card: the <details> whose summary holds the card's state line."""
    return card.one("[data-state]").closest("details")


def _of_kind(node: Node, kind: str) -> list[str]:
    """The texts of the messages of `kind` (ok, warn, info) in `node`, in their order."""
    return [text for each, text in notes(node) if each == kind]


def _ok(node: Node) -> list[str]:
    """The confirmations (of a saved form) in `node`."""
    return _of_kind(node, "ok")


def _warns(node: Node) -> list[str]:
    """The warnings (a refusal, what a save could not do) in `node`."""
    return _of_kind(node, "warn")


def _infos(node: Node) -> list[str]:
    return _of_kind(node, "info")


def _help(card: Node) -> Node:
    """The help block of a card."""
    return card.one("[data-help]")


def _more(card: Node) -> Node:
    """The fold "Mehr dazu" of a card's help."""
    return _help(card).one("summary", text="Mehr dazu").closest("details")


def _run(page: Node) -> Node:
    """The run panel (the current or last job)."""
    return page.one("[data-card=run]")


# --- the start logic --------------------------------------------------------------------------

def test_unconfigured_instance_opens_settings(client, inst):
    # A fresh instance (no [[sources]]) and one the core rejects both open the settings.
    response = client.get(f"{BASE}/")
    assert response.status_code == 303 and response.headers["Location"] == "/settings"
    page = _page(client)
    assert page.one("h2").text == "Einstellungen" and _card(page, "sources").one("h3").text \
        == "Quellen"
    first, *others = _infos(page)
    assert others == [NOT_INSTALLED]                         # the Thalamus card's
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


# --- sources ----------------------------------------------------------------------------------

def _add_form(page: Node) -> Node:
    """The form that adds a source."""
    return form(_card(page, "sources"), "/settings/sources/add")


def _select(page: Node) -> Node:
    """The add-source form's "Quelle" select."""
    return _add_form(page).one("select[name=format]")


def _offered_formats(page: Node) -> list[str]:
    """The options of the add-source form's "Quelle" select, in their order."""
    return [value for value, _, _ in options(_select(page))]


def _source_rows(page: Node) -> list[Node]:
    """The rows of the card "Quellen", one per source (a hidden path a form sends back is no
    folder the row shows: it is no text)."""
    return _card(page, "sources").all("[data-source]")


def _path_field(page: Node) -> Node:
    """The add-source form's path field."""
    return _add_form(page).one("input[name=path]")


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
    assert [value for value, _, chosen in options(select) if chosen] == ["claude-chat-export"]
    older = select.one('optgroup[label="Ältere Formate"]')
    assert [value for value, _, _ in options(older)] == list(OLDER_FORMATS)
    assert [(value, text) for value, text, _ in options(select)] == [
        ("claude-chat-export", "claude.ai – offizieller Export"),
        ("claude-chat", "claude.ai – Konsole (mit Anhängen)"), ("claude-code", "Claude Code"),
        ("hermes", "Hermes"), ("openwebui", "OpenWebUI"), ("chatgpt", "ChatGPT"),
        ("perplexity", "Perplexity"), ("hermes-legacy", "Hermes – altes Format")]
    assert select.closest("label").text.startswith("Quelle ")         # the field's name


@pytest.mark.parametrize("fmt", ["claude-chat", "chatgpt", "perplexity", "hermes",
                                 "hermes-legacy"])
def test_upload_formats_get_their_instance_folder(client, inst, fmt):
    assert _add(client, fmt).status_code == 303
    assert [(e.format, e.path) for e in load_config(inst.config_path).sources] == [
        (fmt, f"knowledge/{fmt}")]
    assert (inst.home / "knowledge" / fmt).is_dir()


def test_instance_source_row_shows_no_folder(client, inst):
    # Its files are there only until the next run has read them: the folder says nothing.
    assert _add(client, "chatgpt").status_code == 303
    page = _page(client)
    [row] = _source_rows(page)
    assert "ChatGPT" in row.text and "knowledge/chatgpt" not in row.text
    head = _card(page, "sources").one("[data-state]").closest("summary")
    assert "ChatGPT" in head.text and "chatgpt" not in head.text


def test_missing_instance_folder_names_itself_on_its_chip(client, inst):
    # The row shows no folder, so the chip says which one is missing.
    assert _add(client, "chatgpt").status_code == 303
    (inst.home / "knowledge" / "chatgpt").rmdir()
    [row] = _source_rows(_page(client))
    [chip] = row.all("[data-chip]")
    assert chip.text == "Datei oder Ordner fehlt – wird nicht eingelesen" and chip["title"] == "knowledge/chatgpt fehlt"
    assert "knowledge/chatgpt" not in row.text


def test_hand_written_path_is_shown(client, inst, tmp_path):
    # A path written by hand is no folder of the instance: the row says where it reads.
    folder = tmp_path / "v1"
    folder.mkdir()
    inst.config_path.write_text(f'db = "spine.db"\n[[sources]]\nformat = "chatgpt"\n'
                                f'path = "{folder}"\n', encoding="utf-8")
    [row] = _source_rows(_page(client))
    assert "ChatGPT" in row.text and str(folder) in row.text


def test_claude_code_row_shows_its_path(client, inst, tmp_path):
    projects = tmp_path / "projects"
    projects.mkdir()
    assert _add(client, "claude-code", str(projects)).status_code == 303
    [row] = _source_rows(_page(client))
    assert "Claude Code" in row.text and str(projects) in row.text


def _script_fold(row: Node) -> list[Node]:
    """The fold "Skript zum Kopieren" of a source's row, if it has one."""
    return [summary.closest("details") for summary in row.all("summary")
            if summary.text == "Skript zum Kopieren"]


def test_console_source_offers_the_script(client, inst):
    # The console script ships with the app: its row shows it to copy, as it is in the package.
    assert _add(client, "claude-chat").status_code == 303
    [row] = _source_rows(_page(client))
    [fold] = _script_fold(row)
    field = fold.one("textarea")
    assert field.has("readonly")
    assert field.raw_text == (STATIC / "claude_chat_export.js").read_text(encoding="utf-8")
    copy = fold.one("button", text="Kopieren")              # copies the field (app.js)
    assert copy["type"] == "button" and copy["data-copy"] == field["id"]


@pytest.mark.parametrize("fmt", ["claude-chat-export", "claude-code"])
def test_only_the_console_source_offers_the_script(client, inst, tmp_path, fmt):
    assert _add(client, fmt, str(tmp_path) if fmt == "claude-code" else "").status_code == 303
    [row] = _source_rows(_page(client))
    assert _script_fold(row) == [] and row.all("textarea") == []


def test_script_ships_in_the_package():
    # The package's static files are in the wheel; the old place in the repository is gone.
    assert (STATIC / "claude_chat_export.js").is_file()
    assert not (REPO / "tools" / "claude_chat_export.js").exists()


def test_path_for_an_upload_format_is_refused(client, inst):
    before = inst.config_path.read_bytes()
    response = _add(client, "chatgpt", path="/x")
    assert response.status_code == 422
    assert _warns(_card(_parsed(response), "sources")) == [(
        "Einen anderen Ordner gibt es nur bei Claude Code; die übrigen Quellen bekommen ihre "
        "Dateien per „Datei hinzufügen“.")]
    assert inst.config_path.read_bytes() == before
    assert not (inst.home / "knowledge").exists()


def test_claude_code_takes_another_folder(client, inst, tmp_path):
    assert _add(client, "claude-code", path=str(tmp_path)).status_code == 303
    assert [(e.format, e.path) for e in load_config(inst.config_path).sources] == [
        ("claude-code", str(tmp_path))]


def _name_field(page: Node) -> Node:
    """The add-source form's name field."""
    return _add_form(page).one("input[name=name]")


def _raw_sources(inst) -> list[dict]:
    """The [[sources]] entries of the instance's spine.toml, as written."""
    return tomllib.loads(inst.config_path.read_text(encoding="utf-8")).get("sources", [])


def test_add_form_name_field_blank_means_the_format(client, inst):
    # The form has no JavaScript: a value could not follow the chosen format, so the field is
    # blank and a blank name is the chosen format's (the name a source has without one), while
    # no source has it.
    field = _name_field(_page(client))
    assert field.closest("label").text.startswith("Name")
    assert fields(_add_form(_page(client)))["name"] == ""
    assert field["placeholder"] == "leer: wie das Format"
    assert _add(client, "chatgpt").status_code == 303
    assert _raw_sources(inst) == [{"path": "knowledge/chatgpt", "format": "chatgpt",
                                   "name": "chatgpt"}]          # always written


def test_add_source_writes_the_name_and_its_folder(client, inst):
    assert _add(client, "openwebui", name="home").status_code == 303
    assert _add(client, "chatgpt", name=" old ").status_code == 303   # trimmed
    assert _raw_sources(inst) == [
        {"path": "knowledge/home", "format": "openwebui", "name": "home"},
        {"path": "knowledge/old", "format": "chatgpt", "name": "old"}]
    assert [(e.name, e.format, e.path) for e in load_config(inst.config_path).sources] == [
        ("home", "openwebui", "knowledge/home"), ("old", "chatgpt", "knowledge/old")]
    assert (inst.home / "knowledge" / "home").is_dir()
    assert (inst.home / "knowledge" / "old").is_dir()
    assert not (inst.home / "knowledge" / "openwebui").exists()


def test_name_taken_is_refused(client, inst, tmp_path):
    taken = ["Den Namen chatgpt hat schon eine Quelle; gib dieser Quelle einen eigenen Namen."]
    assert _add(client, "chatgpt").status_code == 303
    before = inst.config_path.read_bytes()
    response = _add(client, "chatgpt")
    assert response.status_code == 422
    page = _parsed(response)
    assert _warns(_card(page, "sources")) == taken
    assert _name_field(page)["aria-invalid"] == "true"
    assert inst.config_path.read_bytes() == before
    # A name taken by a source of another format, written as `name` ...
    assert _add(client, "openwebui", name="home").status_code == 303
    response = _add(client, "chatgpt", name="home")
    assert _warns(_card(_parsed(response), "sources")) == [taken[0].replace("chatgpt", "home")]
    # ... and an entry written by hand without one: its name is its format.
    inst.config_path.write_text('db = "spine.db"\n[[sources]]\npath = "knowledge/chatgpt"\n'
                                'format = "chatgpt"\n', encoding="utf-8")
    response = _add(client, "chatgpt")
    assert response.status_code == 422
    assert _warns(_card(_parsed(response), "sources")) == taken
    # Claude Code from a second folder takes a name of its own.
    assert _add(client, "claude-code", path=str(tmp_path / "a")).status_code == 303
    response = _add(client, "claude-code", path=str(tmp_path / "b"))
    assert response.status_code == 422
    assert _warns(_card(_parsed(response), "sources")) == [
        taken[0].replace("chatgpt", "claude-code")]
    assert _add(client, "claude-code", path=str(tmp_path / "b"), name="work").status_code == 303
    assert [(e.name, e.path) for e in load_config(inst.config_path).sources][1:] == [
        ("claude-code", str(tmp_path / "a")), ("work", str(tmp_path / "b"))]


@pytest.mark.parametrize("name", ["Home", "1x", "a b", "a.b", "-a", "x" * 41, "ä"])
def test_bad_name_is_refused(client, inst, name):
    before = inst.config_path.read_bytes()
    response = _add(client, "openwebui", name=name)
    assert response.status_code == 422
    page = _parsed(response)
    assert _warns(_card(page, "sources")) == [
        f"Name „{name}“: ein Kleinbuchstabe, dann bis zu 39 Kleinbuchstaben, Ziffern, _ oder -."]
    assert _name_field(page)["aria-invalid"] == "true"
    assert fields(_add_form(page))["name"] == name               # kept to correct
    assert inst.config_path.read_bytes() == before
    assert not (inst.home / "knowledge").exists()


KEY = "sk-made-up-0123456789"           # an API key typed into a form, never shown again


def test_a_fetching_source_with_an_empty_folder_needs_nothing(client, inst):
    # Its folder is empty between runs (each run fetches, reads and removes the file): that is
    # no gap in the setup, so neither the tab nor the row asks for files.
    _add(client, "openwebui", name="home", url="https://chat.example.org", api_key=KEY)
    tabs = _page(client, part="sinks").one("[role=navigation]")
    assert tabs.one('a[href="/settings/sources"]').chips == []
    [row] = _source_rows(_page(client))
    assert [chip.text for chip in row.all("[data-chip]")] == ["API-Key gesetzt"]
    # A missing folder is still one.
    shutil.rmtree(inst.config_path.parent / "knowledge" / "home")
    tabs = _page(client, part="sinks").one("[role=navigation]")
    assert tabs.one('a[href="/settings/sources"]').chips == ["Ordner fehlt (home)"]


def test_openwebui_add_with_url_and_key(client, inst):
    response = _add(client, "openwebui", name="home", url="https://chat.example.org",
                    api_key=f" {KEY} ")
    assert response.status_code == 303
    key_file = inst.secrets_dir / "source-home-api-key"
    assert key_file.read_text(encoding="utf-8") == f"{KEY}\n"
    assert key_file.stat().st_mode & 0o777 == 0o600
    assert _raw_sources(inst) == [{"path": "knowledge/home", "format": "openwebui",
                                   "name": "home", "url": "https://chat.example.org",
                                   "api_key_file": "secrets/source-home-api-key"}]
    [entry] = load_config(inst.config_path).sources
    assert (entry.url, entry.api_key_file) == ("https://chat.example.org", str(key_file))
    assert KEY not in inst.config_path.read_text(encoding="utf-8")
    assert KEY not in response.get_data(as_text=True)
    assert KEY not in _raw(client)
    [row] = _source_rows(_page(client))
    assert "Holt bei jedem Lauf alle Chats von https://chat.example.org" in row.text
    assert "API-Key gesetzt" in [chip.text for chip in row.all("[data-chip]")]
    # Its form holds the URL to change, never the key.
    sent = fields(form(row, "/settings/sources/0/fetch"))
    assert sent == {"path": "knowledge/home", "url": "https://chat.example.org", "api_key": ""}


def test_the_name_archive_is_reserved(client, inst):
    # Its folder knowledge/archive is the raw-file archive's (sources.ARCHIVE_FOLDER).
    before = inst.config_path.read_bytes()
    response = _add(client, "openwebui", name="archive")
    assert response.status_code == 422
    page = _parsed(response)
    assert _warns(_card(page, "sources")) == [
        "Den Namen archive hat das Archiv von „Rohdaten archivieren“: Sein Ordner ist "
        "knowledge/archive. Gib dieser Quelle einen anderen Namen."]
    assert _name_field(page)["aria-invalid"] == "true"
    assert inst.config_path.read_bytes() == before
    assert not (inst.home / "knowledge").exists()


def test_a_key_that_cannot_be_written_is_said_at_the_new_sources_row(client, inst,
                                                                      monkeypatch):
    # spine.toml took the new source; its key could not be written: the refusal stands at the
    # new source's row (whose form takes the key), not at the form that adds one.
    from spine_app.web.settings import sources

    def no_secret(instance, name, value):
        raise OSError(28, "No space left on device")

    assert _add(client, "chatgpt").status_code == 303
    monkeypatch.setattr(sources, "write_secret", no_secret)
    response = _add(client, "openwebui", name="home", url="https://chat.example.org",
                    api_key=KEY)
    assert response.status_code == 422
    page = _parsed(response)
    rows = _source_rows(page)
    assert _warns(rows[1]) == [
        "Der Schlüssel lässt sich nicht speichern: No space left on device. Der eingegebene "
        "Schlüssel ist nicht gespeichert; gib ihn beim nächsten Speichern noch einmal ein."]
    assert _warns(_add_form(page)) == []
    assert fields(_add_form(page))["name"] == ""          # the add form is a new one again
    assert KEY not in response.get_data(as_text=True)
    assert [e.name for e in load_config(inst.config_path).sources] == ["chatgpt", "home"]


def test_a_key_file_already_there_is_named_on_adding(client, inst):
    # A key file under the new source's name (left by a removed source, say) counts as its key:
    # the confirmation names it, so it is never sent to a new host unnoticed.
    inst.secrets_dir.mkdir(exist_ok=True)
    (inst.secrets_dir / "source-home-api-key").write_text("made-up\n", encoding="utf-8")
    response = _add(client, "openwebui", name="home", url="https://chat.example.org")
    assert response.status_code == 303
    assert _ok(_card(_followed(client, response), "sources")) == [
        "Gespeichert. Die Quelle nimmt den Schlüssel aus secrets/source-home-api-key, der schon "
        "da war; gehört er zu einer anderen Instanz, gib hier den richtigen ein."]
    # A key typed in, or no URL: the plain confirmation.
    for name, more in (("work", dict(url="https://chat.example.org", api_key=KEY)),
                       ("old", {})):
        response = _add(client, "openwebui", name=name, **more)
        assert _ok(_card(_followed(client, response), "sources")) == ["Gespeichert."]
    # An address that names no such source says only that it saved.
    page = _page(client, "?key_kept=sources&item=nope")
    assert _ok(_card(page, "sources")) == ["Gespeichert."]


def test_openwebui_fields_show_for_openwebui_only(client, inst):
    # CSS, no JavaScript (app.css): shown while OpenWebUI is chosen, or while the URL holds text.
    page = _page(client)
    url = _add_form(page).one("input[name=url]")
    key = _add_form(page).one("input[name=api_key]")
    box = url.closest(".fetch-fields")
    assert key.closest(".fetch-fields") is box and key["type"] == "password"
    assert url["placeholder"]                            # :placeholder-shown needs one
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert ".fetch-fields{display:none}" in css
    assert 'form:has(option[value="openwebui"]:checked) .fetch-fields' in css


def test_openwebui_url_without_key_refused(client, inst):
    before = inst.config_path.read_bytes()
    response = _add(client, "openwebui", name="home", url="https://chat.example.org")
    assert response.status_code == 422
    page = _parsed(response)
    assert _warns(_card(page, "sources")) == [
        "Mit einer URL braucht die Quelle ihren API-Key."]
    assert _add_form(page).one("input[name=api_key]")["aria-invalid"] == "true"
    assert fields(_add_form(page))["url"] == "https://chat.example.org"       # kept
    assert inst.config_path.read_bytes() == before
    assert not (inst.home / "knowledge").exists()
    # A key file placed by hand where the form would write it counts as set.
    inst.secrets_dir.mkdir(exist_ok=True)
    (inst.secrets_dir / "source-home-api-key").write_text("made-up\n", encoding="utf-8")
    assert _add(client, "openwebui", name="home",
                url="https://chat.example.org").status_code == 303
    assert _raw_sources(inst)[0]["api_key_file"] == "secrets/source-home-api-key"


def test_key_without_url_refused(client, inst):
    before = inst.config_path.read_bytes()
    response = _add(client, "openwebui", name="home", api_key=KEY)
    assert response.status_code == 422
    page = _parsed(response)
    assert _warns(_card(page, "sources")) == [
        "Ein API-Key gehört zu einer URL: Ohne URL holt die Quelle nichts ab. Der eingegebene "
        "Schlüssel ist nicht gespeichert; gib ihn beim nächsten Speichern noch einmal ein."]
    assert _add_form(page).one("input[name=url]")["aria-invalid"] == "true"
    assert KEY not in response.get_data(as_text=True)
    assert inst.config_path.read_bytes() == before
    assert not (inst.secrets_dir / "source-home-api-key").exists()
    # A format without a fetch takes neither (a field hidden by CSS still sends its text).
    for given in (dict(url="https://chat.example.org"), dict(api_key=KEY)):
        response = _add(client, "chatgpt", **given)
        assert response.status_code == 422
        [warning] = _warns(_card(_parsed(response), "sources"))
        assert warning.startswith("URL und API-Key gibt es nur bei OpenWebUI.")
        assert KEY not in response.get_data(as_text=True)
    assert inst.config_path.read_bytes() == before


def test_openwebui_without_url_is_an_upload_source(client, inst):
    assert _add(client, "openwebui").status_code == 303
    assert _raw_sources(inst) == [{"path": "knowledge/openwebui", "format": "openwebui",
                                   "name": "openwebui"}]
    [row] = _source_rows(_page(client))
    assert "Ohne URL: nur hochgeladene Exporte" in row.text
    upload = form(row, "/settings/sources/0/upload")
    assert "chat-export-*.json" in upload.text
    response = _upload(client, 0, "chat-export-1795507957387.json", b"[]",
                       path="knowledge/openwebui")
    assert response.status_code == 303
    assert (inst.home / "knowledge" / "openwebui" / "chat-export-1795507957387.json").is_file()
    # A source with a URL takes uploads too.
    assert _save_fetch(client, 0, "knowledge/openwebui", "https://chat.example.org",
                       KEY).status_code == 303
    assert _upload(client, 0, "chat-export-2.json", b"[]",
                   path="knowledge/openwebui").status_code == 303


def test_save_fetch_changes_url_keeps_key_when_empty(client, inst):
    assert _add(client, "openwebui", name="home", url="https://old.example.org",
                api_key=KEY).status_code == 303
    key_file = inst.secrets_dir / "source-home-api-key"
    response = _save_fetch(client, 0, "knowledge/home", " https://new.example.org ")
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sources?saved=sources#sources"
    [entry] = _raw_sources(inst)
    assert entry["url"] == "https://new.example.org"
    assert entry["api_key_file"] == "secrets/source-home-api-key"
    assert key_file.read_text(encoding="utf-8") == f"{KEY}\n"              # kept
    # A key typed in replaces the file, and a key from the environment written by hand.
    inst.config_path.write_text(inst.config_path.read_text(encoding="utf-8").replace(
        'api_key_file = "secrets/source-home-api-key"', 'api_key_env = "OWUI_KEY"'),
        encoding="utf-8")
    assert "gesetzt (Umgebungsvariable OWUI_KEY)" in _source_rows(_page(client))[0].text
    response = _save_fetch(client, 0, "knowledge/home", "https://new.example.org", "sk-other")
    assert response.status_code == 303
    assert key_file.read_text(encoding="utf-8") == "sk-other\n"
    [entry] = _raw_sources(inst)
    assert "api_key_env" not in entry
    assert entry["api_key_file"] == "secrets/source-home-api-key"
    # A URL needs a key: none set, the save is refused.
    key_file.unlink()
    before = inst.config_path.read_bytes()
    response = _save_fetch(client, 0, "knowledge/home", "https://third.example.org")
    assert response.status_code == 422
    row = _source_rows(_parsed(response))[0]
    assert _warns(row) == ["Mit einer URL braucht die Quelle ihren API-Key."]
    assert form(row, "/settings/sources/0/fetch").one(
        "input[name=api_key]")["aria-invalid"] == "true"
    assert inst.config_path.read_bytes() == before
    # A list changed meanwhile.
    response = _save_fetch(client, 0, "knowledge/other", "https://new.example.org", KEY)
    assert response.status_code == 422
    assert "inzwischen geändert" in _text(response)
    assert KEY not in response.get_data(as_text=True)
    assert inst.config_path.read_bytes() == before


def test_save_fetch_removes_url_and_key_file_entry(client, inst):
    assert _add(client, "openwebui", name="home", url="https://chat.example.org",
                api_key=KEY).status_code == 303
    inst.config_path.write_text(inst.config_path.read_text(encoding="utf-8")
                                + "timeout = 60\n", encoding="utf-8")
    assert load_config(inst.config_path).sources[0].timeout == 60
    # A key without a URL is refused: it would fetch nothing.
    before = inst.config_path.read_bytes()
    response = _save_fetch(client, 0, "knowledge/home", "", KEY)
    assert response.status_code == 422
    assert _warns(_source_rows(_parsed(response))[0])[0].startswith(
        "Ein API-Key gehört zu einer URL")
    assert inst.config_path.read_bytes() == before
    # An empty URL: an upload source again; the key file stays where it is.
    assert _save_fetch(client, 0, "knowledge/home").status_code == 303
    assert _raw_sources(inst) == [{"path": "knowledge/home", "format": "openwebui",
                                   "name": "home"}]
    assert (inst.secrets_dir / "source-home-api-key").read_text(encoding="utf-8") == f"{KEY}\n"
    # Removing the source leaves the key file too, as a sink's removal leaves its secret.
    client.post(f"{BASE}/settings/sources/0/remove", data={"path": "knowledge/home"},
                headers=OWN)
    assert load_config(inst.config_path).sources == []
    assert (inst.secrets_dir / "source-home-api-key").is_file()


def test_save_fetch_of_a_source_without_a_fetch_is_refused(client, inst):
    assert _add(client, "chatgpt").status_code == 303
    before = inst.config_path.read_bytes()
    response = _save_fetch(client, 0, "knowledge/chatgpt", "https://chat.example.org", KEY)
    assert response.status_code == 422
    assert _warns(_source_rows(_parsed(response))[0])[0].startswith(
        "URL und API-Key gibt es nur bei OpenWebUI.")
    assert inst.config_path.read_bytes() == before
    assert _source_rows(_page(client))[0].first('form[action^="/settings/sources/0/fetch"]') is None


def test_two_openwebui_sources_two_rows(client, inst):
    for name in ("home", "firma"):
        assert _add(client, "openwebui", name=name).status_code == 303
    assert _add(client, "chatgpt").status_code == 303            # the default name
    page = _page(client)
    assert _states(page)["sources"] == "home · OpenWebUI, firma · OpenWebUI, ChatGPT"
    rows = _source_rows(page)
    titles = ["home · OpenWebUI", "firma · OpenWebUI", "ChatGPT"]
    assert [row.one(".t").text.startswith(title) for row, title in zip(rows, titles)] == [
        True, True, True]
    assert "openwebui" not in _card(page, "sources").one("[data-state]").text
    # Each row's forms post to its own place.
    assert [row["data-source"] for row in rows] == ["knowledge/home", "knowledge/firma",
                                                    "knowledge/chatgpt"]


def test_unknown_format_is_refused(client, inst):
    before = inst.config_path.read_bytes()
    response = _add(client, "nope")
    assert response.status_code == 422
    assert _warns(_card(_parsed(response), "sources")) == ["Bitte eine Quelle wählen."]
    assert inst.config_path.read_bytes() == before


def test_other_folder_field_has_no_value(client, inst, tmp_path, monkeypatch):
    # A value would be sent with every format, while the field is hidden: only the placeholder
    # shows Claude Code's default, and the field folds under "Anderer Ordner…".
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cc"))
    page = _page(client)
    field = _path_field(page)
    assert not field.has("value") and fields(_add_form(page))["path"] == ""
    assert field["placeholder"] == str(tmp_path / "cc" / "projects")
    fold = field.closest("details")
    assert fold.one("summary").text == "Anderer Ordner…" and not is_open(fold)
    # After a refusal it shows what was sent, unfolded.
    response = _add(client, "chatgpt", path="some/where")
    assert response.status_code == 422
    field = _path_field(_parsed(response))
    assert field["value"] == "some/where" and is_open(field.closest("details"))


def test_help_names_the_ways_in_order(client):
    card = _card(_page(client), "sources")
    help_, more = _help(card).text, _more(card).text
    first = help_[:help_.index(more)]                   # what stands above "Mehr dazu"
    assert ("Jede Quelle außer Claude Code bekommt ihre Dateien über „Datei hinzufügen“; der "
            "nächste Lauf liest sie ein und löscht sie danach. Die Verläufe von Claude Code liest "
            "Spine dort, wo Claude Code sie ablegt.") in first
    # Each way's paragraph starts with its name, in this order.
    heads = ["claude.ai – offizieller Export: Den Export",
             "claude.ai – Konsole (mit Anhängen), der zweite Weg", "Claude Code: Spine liest",
             "Ältere Formate (fallen"]
    places = [more.index(head) for head in heads]
    assert places == sorted(places)
    assert "Settings › Privacy › Your data: Export data" in more
    assert "Anhänge enthält dieser Export nicht." in more
    assert "Beide Wege lassen sich mischen, ohne dass Chats doppelt entstehen." in more
    assert "gib den Ordner unter „Anderer Ordner…“ an" in more
    for text in ("ChatGPT", "conversations.json", "Perplexity", "Hermes",
                 "session_export*.jsonl", "ohne Zeitstempel gilt der Zeitpunkt des Einlesens"):
        assert text in more[places[-1]:], text


def test_add_and_remove_source_round_trip(client, inst, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    response = _add(client, "claude-chat")              # empty path: the instance's own folder
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sources?saved=sources#sources"
    page = _followed(client, response)
    assert _ok(_card(page, "sources")) == ["Gespeichert."]       # the save is confirmed
    assert (inst.home / "knowledge" / "claude-chat").is_dir()
    response = _add(client, "claude-code", "~/.claude/projects")
    assert response.status_code == 303
    projects = "~/.claude/projects"                     # saved as given: the core expands the ~
    [chat, code] = load_config(inst.config_path).sources
    assert [(e.format, e.path) for e in (chat, code)] == [
        ("claude-chat", "knowledge/claude-chat"), ("claude-code", projects)]
    assert code.resolved == str(tmp_path / "home" / ".claude" / "projects")
    rows = _source_rows(_page(client))
    assert [row["data-source"] for row in rows] == ["knowledge/claude-chat", projects]
    assert "claude.ai – Konsole (mit Anhängen)" in rows[0].text and projects in rows[1].text
    response = client.post(f"{BASE}/settings/sources/0/remove",
                           data={"path": "knowledge/claude-chat"}, headers=OWN)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sources?removed=sources#sources"
    entries = [(e.format, e.path) for e in load_config(inst.config_path).sources]
    assert entries == [("claude-code", projects)]
    assert (inst.home / "knowledge" / "claude-chat").is_dir()     # the folder stays
    client.post(f"{BASE}/settings/sources/0/remove", data={"path": projects}, headers=OWN)
    assert load_config(inst.config_path).sources == []
    assert "sources" not in inst.config_path.read_text(encoding="utf-8")
    assert client.get(f"{BASE}/").headers["Location"] == "/settings"


def test_claude_code_without_a_path_takes_the_suggestion(client, inst, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    assert _add(client, "claude-code").status_code == 303
    [entry] = load_config(inst.config_path).sources
    assert entry.path == "~/.claude/projects"               # as suggested: the core expands it
    assert entry.resolved == str(tmp_path / "home" / ".claude" / "projects")
    page = _page(client).text
    assert "Spine liest ~/.claude/projects" in page
    assert "cleanupPeriodDays" in page and "~/.claude/settings.json" in page
    assert "ist CLAUDE_CONFIG_DIR gesetzt, dessen Ordner" in page
    # Read on "Jetzt aktualisieren" only, never in the background (not "while the app is open").
    assert ("Spine liest sie nur bei „Jetzt aktualisieren“, nie im Hintergrund: Wer seltener "
            "als alle cleanupPeriodDays Tage aktualisiert, verliert Chats.") in page
    assert "solange sie offen ist" not in page


@pytest.mark.parametrize("value", ["", None])
def test_an_empty_or_missing_claude_config_dir_keeps_the_default(client, inst, tmp_path,
                                                                 monkeypatch, value):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    if value is None:
        monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    else:
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", value)
    assert "Spine liest ~/.claude/projects" in _page(client).text
    assert _add(client, "claude-code").status_code == 303
    assert load_config(inst.config_path).sources[0].resolved == str(
        tmp_path / "home" / ".claude" / "projects")


def test_claude_config_dir_moves_the_suggestion(client, inst, tmp_path, monkeypatch):
    # Set after the app was made: the suggestion is read on each render and save, not at import.
    config_dir = tmp_path / "claude-config"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config_dir))
    page = _page(client)
    card = _card(page, "sources")
    assert f"Spine liest {config_dir / 'projects'} (der Ordner projects in CLAUDE_CONFIG_DIR)" \
        in card.text
    assert f"(Vorgabe 30, in {config_dir / 'settings.json'})" in card.text
    assert "~/.claude" not in card.text
    assert _path_field(page)["placeholder"] == str(config_dir / "projects")
    assert _add(client, "claude-code").status_code == 303
    assert load_config(inst.config_path).sources[0].path == str(config_dir / "projects")
    assert f'path = "{config_dir / "projects"}"' in inst.config_path.read_text(encoding="utf-8")


def test_rejected_source_keeps_the_input_and_the_file(client, inst):
    before = inst.config_path.read_bytes()
    response = _add(client, "hermes-legacy", "some/where")
    assert response.status_code == 422
    page = _parsed(response)
    [refusal] = _warns(_card(page, "sources"))
    assert refusal.startswith("Einen anderen Ordner gibt es nur bei Claude Code")
    sent = fields(_add_form(page))                                # the input is kept
    assert (sent["format"], sent["path"]) == ("hermes-legacy", "some/where")
    assert inst.config_path.read_bytes() == before
    assert not (inst.home / "spine.toml.new").exists()
    assert _add(client, "hermes-legacy", "  ").status_code == 303  # blank: its own folder
    assert load_config(inst.config_path).sources[0].path == "knowledge/hermes-legacy"


def test_remove_of_a_changed_list_is_refused(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    before = inst.config_path.read_bytes()
    for index, path in ((0, "other"), (3, "chats")):
        response = client.post(f"{BASE}/settings/sources/{index}/remove", data={"path": path},
                               headers=OWN)
        assert response.status_code == 422
        assert "inzwischen geändert" in _text(response)
    assert inst.config_path.read_bytes() == before


# --- uploads ----------------------------------------------------------------------------------

@pytest.fixture
def chat_folder(client, inst):
    assert _add(client, "claude-chat").status_code == 303
    return inst.home / "knowledge" / "claude-chat"


def test_upload_lands_in_the_source_folder(client, chat_folder):
    response = _upload(client, 0, "claude-export-2026-11-15.json", b'[{"x": 1}]')
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sources?uploaded=sources#sources"
    assert (chat_folder / "claude-export-2026-11-15.json").read_bytes() == b'[{"x": 1}]'
    [row] = _source_rows(_page(client))
    assert row.chips == ["1 Datei"]


def test_upload_name_must_match_the_pattern(client, chat_folder):
    response = _upload(client, 0, "notes.txt")
    assert response.status_code == 422
    [refusal] = _warns(_card(_parsed(response), "sources"))
    assert "claude-export*.json" in refusal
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
    assert "liegt schon" in _text(response)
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
    assert "zu groß" in parse(page).text and "Request Entity Too Large" not in page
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
    assert "Die Datei lässt sich nicht speichern" in _text(response)


def _upload_many(client, index, files, path):
    """POST several (name, content) `files` as one upload of the source `index`."""
    return client.post(f"{BASE}/settings/sources/{index}/upload",
                       data={"path": path,
                             "file": [(io.BytesIO(content), name) for name, content in files]},
                       content_type="multipart/form-data", headers=OWN)


def test_upload_of_the_fetchs_file_name_is_refused(client, inst):
    # The fetch writes chat-export-api.json and replaces one that is there.
    assert _add(client, "openwebui").status_code == 303
    response = _upload(client, 0, "chat-export-api.json", path="knowledge/openwebui")
    assert response.status_code == 422
    assert _warns(_source_rows(_parsed(response))[0]) == [
        "Den Namen chat-export-api.json bekommt die Datei, die jeder Lauf von der Instanz holt: "
        "Sie würde diese überschreiben. Benenne sie um, etwa in chat-export-1.json."]
    assert list((inst.home / "knowledge" / "openwebui").iterdir()) == []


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
    assert "conversations-*.zip" in _text(response)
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


def _hrefs(page: Node) -> list[str]:
    return [link["href"] for link in page.all("a[href]")]


def test_export_source_suggests_its_own_folder(client, inst, export_folder):
    assert [(e.format, e.path) for e in load_config(inst.config_path).sources] == [
        ("claude-chat-export", EXPORT)]
    assert export_folder.is_dir()                   # created on saving, as claude-chat's
    card = _card(_page(client), "sources")
    manifest = form(card, "/settings/sources/0/manifest")
    assert manifest.one("button[type=submit]").text == "Manifest hochladen"
    assert manifest.one("input[type=file]")["name"] == "manifest"
    assert "conversations-*.zip" in card.text                      # the zips' pattern
    assert form(card, "/settings/sources/0/upload").one("input[name=file]").has("multiple")


def test_only_an_export_source_offers_the_manifest(client, chat_folder):
    card = _card(_page(client), "sources")
    assert card.all('form[action*="/manifest"]') == []
    assert card.all("button", text="Manifest hochladen") == []


def test_the_help_names_the_export_format_and_that_both_chat_formats_delete(client):
    help_ = _help(_card(_page(client), "sources")).text
    assert "claude.ai – offizieller Export: Den Export" in help_
    # Said once for every source but Claude Code, both claude.ai ways among them.
    assert help_.count("der nächste Lauf liest sie ein und löscht sie danach") == 1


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
    raw = response.get_data(as_text=True)
    page = parse(raw)
    card = _card(page, "sources")
    assert [h for h in _hrefs(page) if h.startswith("https://claude.ai/export/")] == [chats]
    link = card.one(f'a[href="{chats}"]')
    assert link.text == "conversations-000.zip"
    assert (link["target"], link["rel"]) == ("_blank", "noopener noreferrer")
    assert LINK_HINT in card.text
    assert "nicht angezeigt" not in page.text
    for other in ("light_metadata.zip", "projects-000.zip", "memories.zip", "frames-000.zip"):
        assert other not in raw
    # The links stand above the upload of the zips, in the source's open card.
    assert link.pos < form(card, "/settings/sources/0/upload").pos
    assert is_open(_fold(card))


def test_manifest_drops_foreign_links(client, export_folder):
    manifest = _manifest_file(
        _entry("conversations", "conversations-000.zip", "javascript:alert(1)"),
        _entry("conversations", "conversations-001.zip", "https://evil.example/export/x", 1))
    response = _send_manifest(client, 0, manifest)
    assert response.status_code == 200
    raw = response.get_data(as_text=True)
    assert "javascript:" not in raw and "evil.example" not in raw
    assert not any(h.startswith(("javascript", "https://evil")) for h in _hrefs(parse(raw)))
    assert ("2 Einträge des Manifests wurden nicht angezeigt (kein Link von claude.ai)."
            in _card(parse(raw), "sources").text)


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
    page = _parsed(response)
    assert [h for h in _hrefs(page) if "export" in h] == [_export_url(9)]
    assert "1 Eintrag des Manifests wurde nicht angezeigt" in page.text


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
    assert _warns(_card(_parsed(response), "sources")) == [NO_MANIFEST]


@pytest.mark.parametrize("entries", [
    [], [_entry("projects", "projects-000.zip", _export_url(1))], ["conversations"],
])
def test_manifest_without_conversations(client, export_folder, entries):
    response = _send_manifest(client, 0, _manifest_file(*entries))
    assert response.status_code == 422
    assert _warns(_card(_parsed(response), "sources")) == [NO_CHAT_FILES]


def test_manifest_too_large(client, export_folder):
    entry = _entry("conversations", "conversations-000.zip", _export_url(1))
    manifest = _manifest_file(entry)
    big = manifest[:-1] + b", " + b" " * (64 * 1024 - len(manifest)) + b'"pad": 1}'
    assert len(big) > 64 * 1024 and json.loads(big)       # valid, just too large
    response = _send_manifest(client, 0, big)
    assert response.status_code == 422
    assert _warns(_card(_parsed(response), "sources")) == ["Die Manifest-Datei ist zu groß."]
    exact = manifest + b" " * (64 * 1024 - len(manifest))           # at the limit: taken
    assert _send_manifest(client, 0, exact).status_code == 200


def test_manifest_for_other_format_is_refused(client, chat_folder):
    entry = _entry("conversations", "conversations-000.zip", _export_url(1))
    response = _send_manifest(client, 0, _manifest_file(entry), path="knowledge/claude-chat")
    assert response.status_code == 422
    assert ("Ein Manifest gehört zu einer Quelle im Format claude-chat-export."
            in _text(response))


def test_manifest_of_a_changed_list_is_refused(client, export_folder):
    entry = _entry("conversations", "conversations-000.zip", _export_url(1))
    for index, path in ((0, "other"), (3, EXPORT)):
        response = _send_manifest(client, index, _manifest_file(entry), path=path)
        assert response.status_code == 422
        assert "inzwischen geändert" in _text(response)


def test_manifest_without_a_file_is_refused(client, export_folder):
    response = client.post(f"{BASE}/settings/sources/0/manifest", data={"path": EXPORT},
                           content_type="multipart/form-data", headers=OWN)
    assert response.status_code == 422
    assert "Bitte eine Datei wählen." in _text(response)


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


# --- Prüfen -----------------------------------------------------------------------------------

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
    inst.config_path.write_text('author = "A"\n' + SOURCE, encoding="utf-8")
    response = _bank(client, name="team", bank="team", approval="manual")
    assert response.status_code == 303
    response = _bank(client, name="mine", bank="team", approval="manual")
    assert response.status_code == 422
    assert ("[sinks.mine]: same provider and bank as 'team'; a sink with approval = "
            "\"manual\" needs a bank of its own") in " ".join(_warns(english_page(response, 422)))


NO_USER = "~nosuchuser-spine-test/x"       # its ~ cannot be expanded (Path.expanduser fails)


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


# --- Sprachmodell, Tags, [app] ----------------------------------------------------------

KEY = "sk-test-123"          # made up
TAGS = "homelab: servers, network\nai\n"
# The name of the text field of the tags for a screen reader (its visible label in the name).
TAGS_LABEL = "Tags: ein Tag je Zeile, in tags.txt der Instanz"


def _tags_field(page: Node) -> Node:
    return form(_card(page, "tags"), "/settings/tags").one("textarea[name=tags]")


def _enrich_form(page: Node) -> Node:
    return form(_card(page, "enrich"), "/settings/enrich")


def _blank_secret(field: Node) -> bool:
    """Whether a secret's field is a password field that shows nothing (never the value)."""
    return (field["type"], field.get("value"), field.get("autocomplete")) == (
        "password", None, "new-password")


def _tags(client, text):
    return client.post(f"{BASE}/settings/tags", data={"tags": text}, headers=OWN)


def _enrich(client, **fields):
    data = {"base_url": "http://llm:4000/v1", "model": "m", "language": "", "api_key": "",
            "enrich_batch": "25"}
    return client.post(f"{BASE}/settings/enrich", data=data | fields, headers=OWN)


def _no_key_anywhere(inst, *texts):
    for text in texts:
        assert KEY not in text
    for path in (inst.home / "logs").rglob("*"):
        if path.is_file():
            assert KEY.encode() not in path.read_bytes(), path
    assert KEY not in inst.config_path.read_text(encoding="utf-8")


def test_tags_round_trip_and_invalid_tag_is_refused(client, inst):
    page = _page(client)
    # Help with the format and the example of tags.txt.example; no list filled in.
    example = (Path(__file__).parent.parent / "tags.txt.example").read_text(encoding="utf-8")
    tags = [line for line in example.splitlines() if line and not line.startswith("#")]
    assert len(tags) >= 3 and _help(_card(page, "tags")).one("pre").raw_text == "\n".join(tags)
    field = _tags_field(page)
    assert field.raw_text == "" and field["aria-label"] == TAGS_LABEL    # an accessible name
    response = _tags(client, "homelab: Server\r\nai\r\n")
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/processing?saved=tags#tags"
    tags = inst.home / "tags.txt"
    assert tags.read_bytes() == b"homelab: Server\nai\n"
    assert "[enrich]" not in inst.config_path.read_text(encoding="utf-8")
    assert _tags_field(_page(client)).raw_text == "homelab: Server\nai\n"    # edited from here
    for text, message in (("Homelab: Server\n", "Zeile 1: tag 'Homelab' is not"),
                          ("ai\nai\n", "Zeile 2: duplicate tag 'ai'"),
                          ("# only a comment\n", "no tags"), ("", "no tags")):
        response = _tags(client, text)
        assert response.status_code == 422, text
        raw = response.get_data(as_text=True)
        page = parse(raw)
        assert message in " ".join(_warns(_card(page, "tags")))
        assert _tags_field(page).raw_text == text                         # kept
        assert ".tags" not in raw                                     # no temporary path
    assert tags.read_bytes() == b"homelab: Server\nai\n"
    assert sorted(p.name for p in inst.home.iterdir() if p.name.startswith(".")) == []


def test_tags_named_elsewhere_by_hand_are_said(client, inst):
    (inst.home / "mine.txt").write_text("only-mine\n", encoding="utf-8")
    inst.config_path.write_text(
        SOURCE + '[enrich]\nbase_url = "http://llm:4000"\nmodel = "m"\ntags = "mine.txt"\n',
        encoding="utf-8")
    raw = _raw(client)
    [note] = _infos(_card(parse(raw), "tags"))
    assert "mine.txt" in note and "only-mine" not in raw
    assert "sobald es mit „Tags aus tags.txt nehmen“ gespeichert ist" in note


def test_enrich_saves_with_key_file_and_never_echoes_the_key(client, inst, caplog):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    response = _enrich(client, api_key=KEY)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/processing?checking=enrich#enrich"
    enrich = load_config(inst.config_path).enrich
    assert enrich.base_url == "http://llm:4000/v1" and enrich.model == "m"
    assert enrich.language == "de"                                  # the default
    assert enrich.tags == str(inst.home / "tags.txt")
    assert enrich.api_key_file == str(inst.home / "secrets" / "llm-api-key")
    assert 'api_key_file = "secrets/llm-api-key"' in inst.config_path.read_text(encoding="utf-8")
    secret_file = inst.secrets_dir / "llm-api-key"
    assert secret_file.read_text(encoding="utf-8") == KEY + "\n"
    if sys.platform != "win32":
        assert secret_file.stat().st_mode & 0o777 == 0o600
    raw = _raw(client)
    page = parse(raw)
    assert "Schlüssel gesetzt" in _card(page, "enrich").chips
    assert fields(_enrich_form(page))["model"] == "m"
    assert _blank_secret(_enrich_form(page).one("input[name=api_key]"))
    _no_key_anywhere(inst, response.get_data(as_text=True), raw, caplog.text)


def test_enrich_rejected_writes_no_secret_and_shows_no_url(client, inst, caplog):
    # The core refuses a base_url with a user or password; neither it nor the key comes back,
    # and the key is not written (B3-R3: spine.toml first).
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    before = inst.config_path.read_bytes()
    response = _enrich(client, base_url="http://user:pw@llm:4000", model="mine", api_key=KEY)
    assert response.status_code == 422
    raw = response.get_data(as_text=True)
    page = parse(raw)
    assert "base_url must not hold a user or password" in " ".join(_warns(_card(page, "enrich")))
    assert "pw@" not in raw and fields(_enrich_form(page))["model"] == "mine"  # inputs kept
    assert inst.config_path.read_bytes() == before
    assert not (inst.secrets_dir / "llm-api-key").exists()
    _no_key_anywhere(inst, raw, caplog.text)


def test_enrich_without_tags_is_refused_unchanged(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    before = inst.config_path.read_bytes()
    response = _enrich(client, model="mine", api_key=KEY)
    assert response.status_code == 422
    page = _parsed(response)
    [refusal] = _warns(_card(page, "enrich"))
    assert "„Tags“" in refusal and fields(_enrich_form(page))["model"] == "mine"
    assert "Der eingegebene Schlüssel ist nicht gespeichert" in refusal
    assert inst.config_path.read_bytes() == before
    assert not (inst.secrets_dir / "llm-api-key").exists()
    (inst.home / "tags.txt").write_text("Not A Slug\n", encoding="utf-8")    # invalid by hand
    response = _enrich(client, api_key=KEY)
    assert response.status_code == 422
    assert "„Tags“" in " ".join(_warns(_card(_parsed(response), "enrich")))
    assert inst.config_path.read_bytes() == before


def test_enrich_blank_key_keeps_the_old_one(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    assert _enrich(client, api_key=KEY).status_code == 303
    assert _enrich(client, model="other").status_code == 303
    enrich = load_config(inst.config_path).enrich
    assert enrich.model == "other"
    assert enrich.api_key_file == str(inst.home / "secrets" / "llm-api-key")
    assert (inst.secrets_dir / "llm-api-key").read_text(encoding="utf-8") == KEY + "\n"
    # A new key replaces the old one.
    assert _enrich(client, api_key="sk-test-456").status_code == 303
    assert (inst.secrets_dir / "llm-api-key").read_text(encoding="utf-8") == "sk-test-456\n"


def test_enrich_takes_a_key_file_placed_by_hand(client, inst):
    # Without a key in spine.toml, a blank field and secrets/llm-api-key placed by hand: the
    # form names that file, so the key never has to be typed into a browser.
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(
        SOURCE + '[enrich]\nbase_url = "http://llm:4000"\nmodel = "m"\ntags = "tags.txt"\n',
        encoding="utf-8")
    assert _enrich(client).status_code == 303
    assert load_config(inst.config_path).enrich.api_key_file is None      # none there: none named
    (inst.secrets_dir / "llm-api-key").write_text(KEY + "\n", encoding="utf-8")
    assert "Schlüssel gesetzt" in _card(_page(client), "enrich").chips
    assert _enrich(client).status_code == 303
    assert load_config(inst.config_path).enrich.api_key_file == str(
        inst.secrets_dir / "llm-api-key")
    assert (inst.secrets_dir / "llm-api-key").read_text(encoding="utf-8") == KEY + "\n"


def test_enrich_keeps_hand_made_keys_and_a_new_key_replaces_the_env(client, inst):
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(
        SOURCE + '\n# my model\n[enrich]\nbase_url = "http://old:1"\nmodel = "m"  # fast\n'
                 'tags = "tags.txt"\napi_key_env = "MY_LLM_KEY"\ntimeout = 60\n'
                 'extra_body = { think = false }\n', encoding="utf-8")
    assert "Schlüssel gesetzt (Umgebungsvariable MY_LLM_KEY)" in _card(_page(client),
                                                                      "enrich").chips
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
    assert _tags(client, TAGS).status_code == 303
    assert _enrich(client, api_key=KEY).status_code == 303
    response = client.post(f"{BASE}/settings/enrich/remove", headers=OWN)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/processing?removed=enrich#enrich"
    assert load_config(inst.config_path).enrich is None
    assert "[enrich]" not in inst.config_path.read_text(encoding="utf-8")
    assert (inst.secrets_dir / "llm-api-key").read_text(encoding="utf-8") == KEY + "\n"
    assert (inst.home / "tags.txt").exists()
    assert "Nicht eingerichtet: Die Chats werden eingelesen und weitergegeben, aber nicht " \
        "zusammengefasst." in _card(_page(client), "enrich").text


def _batch_only(client, value: str):
    """The form of the language model with the batch size alone (no model yet)."""
    return client.post(f"{BASE}/settings/enrich", headers=OWN, data={
        "base_url": "", "model": "", "language": "", "api_key": "", "enrich_batch": value})


def test_enrich_batch_saved(client, inst):
    # "Chats je Aktualisierung" is a field of the language model's form; without a model
    # (address, model and key empty) the form saves it alone, [enrich] stays away.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    response = _batch_only(client, " 7 ")
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/processing?saved=enrich#enrich"
    assert read_app_settings(inst.config_path).enrich_batch == 7
    assert load_config(inst.config_path).enrich is None
    assert fields(form(_page(client), "/settings/enrich"))["enrich_batch"] == "7"
    before = inst.config_path.read_bytes()
    for value in ("0", "-1", "x", "", "2.5", "10001", "99999999999999999999"):
        response = _batch_only(client, value)
        assert response.status_code == 422, value
        card = _card(_parsed(response), "enrich")
        assert "ganze Zahl von 1 bis 10000" in " ".join(_warns(card))
        assert fields(form(card, "/settings/enrich"))["enrich_batch"] == value
        assert card.one("input[name=enrich_batch]")["aria-invalid"] == "true"
    assert inst.config_path.read_bytes() == before
    response = _batch_only(client, "10000")
    assert response.status_code == 303
    assert read_app_settings(inst.config_path).enrich_batch == 10000


def test_the_language_model_and_the_batch_size_save_together(client, inst):
    # One form, one change of spine.toml; the default adds no [app].
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _enrich(client).status_code == 303
    assert "[app]" not in inst.config_path.read_text(encoding="utf-8")
    assert _enrich(client, enrich_batch="9").status_code == 303
    assert read_app_settings(inst.config_path).enrich_batch == 9
    assert load_config(inst.config_path).enrich.model == "m"
    # A refused batch size saves nothing else either.
    before = inst.config_path.read_bytes()
    assert _enrich(client, model="other", enrich_batch="0").status_code == 422
    assert inst.config_path.read_bytes() == before


def _shown(client) -> dict:
    """What the language model's form sends as the page shows it."""
    return fields(form(_card(_page(client, part="processing"), "enrich"), "/settings/enrich"))


@pytest.mark.parametrize("enrich", [
    '[enrich]\nbase_url = "http://llm/v1"\nmodel = "m"\ntags = "tags.txt"\n'
    'language = "en"\ntimeout = 99\n',
    '[enrich]\nbase_url = "http://llm/v1"\nmodel = "m"\ntags = "other.txt"\n',
])
def test_the_batch_size_alone_leaves_the_language_model_as_written(client, inst, enrich):
    # The model's fields as the page shows them (a tag file written by hand stays): a save of
    # another batch size changes [app] only.
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    (inst.home / "other.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(SOURCE + enrich, encoding="utf-8")
    before = load_config(inst.config_path).enrich
    sent = _shown(client) | {"enrich_batch": "7"}
    response = client.post(f"{BASE}/settings/enrich", data=sent, headers=OWN)
    assert response.status_code == 303, _warns(_parsed(response))
    assert read_app_settings(inst.config_path).enrich_batch == 7
    assert load_config(inst.config_path).enrich == before
    assert inst.config_path.read_text(encoding="utf-8").count("language") \
        == enrich.count("language")


def test_the_box_takes_the_own_tag_file(client, inst):
    # A tag file written by hand stays when the model changes; the box switches to tags.txt.
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    (inst.home / "other.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(SOURCE + '[enrich]\nbase_url = "http://llm/v1"\nmodel = "m"\n'
                                'tags = "other.txt"\n', encoding="utf-8")
    card = _card(_page(client, part="processing"), "enrich")
    box = card.one("input[name=own_tags]")
    assert box.closest("label").text == "Tags aus tags.txt nehmen" and not box.has("checked")
    sent = _shown(client)
    assert client.post(f"{BASE}/settings/enrich", data=sent | {"model": "n"},
                       headers=OWN).status_code == 303
    assert load_config(inst.config_path).enrich.tags.endswith("other.txt")
    assert client.post(f"{BASE}/settings/enrich", data=sent | {"own_tags": "on"},
                       headers=OWN).status_code == 303
    assert load_config(inst.config_path).enrich.tags.endswith("tags.txt")
    assert _page(client, part="processing").all("input[name=own_tags]") == []


def test_the_batch_size_alone_needs_no_tag_file(client, inst):
    inst.config_path.write_text(SOURCE + '[enrich]\nbase_url = "http://llm/v1"\nmodel = "m"\n'
                                'tags = "other.txt"\n', encoding="utf-8")
    (inst.home / "other.txt").write_text(TAGS, encoding="utf-8")
    sent = _shown(client) | {"enrich_batch": "8"}
    assert client.post(f"{BASE}/settings/enrich", data=sent, headers=OWN).status_code == 303
    assert read_app_settings(inst.config_path).enrich_batch == 8


def test_an_unchanged_save_takes_a_key_file_placed_by_hand(client, inst):
    # "Leer gelassen …: wer den Wert nicht in den Browser tippen will, legt die Datei selbst an
    # und speichert mit leerem Feld" holds for an unchanged form as well.
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(SOURCE + '[enrich]\nbase_url = "http://llm/v1"\nmodel = "m"\n'
                                'tags = "tags.txt"\n', encoding="utf-8")
    inst.secrets_dir.mkdir(exist_ok=True)
    (inst.secrets_dir / "llm-api-key").write_text("made-up\n", encoding="utf-8")
    assert client.post(f"{BASE}/settings/enrich", data=_shown(client),
                       headers=OWN).status_code == 303
    assert 'api_key_file = "secrets/llm-api-key"' in inst.config_path.read_text(encoding="utf-8")


def test_the_language_model_s_form_has_no_language(client, inst):
    # The language of the summaries is chosen at the home wiki: the form of the language model
    # neither shows it nor writes it, and its card no longer names it.
    _enrich_toml(inst, "m", 'language = "en"\n')
    page = _page(client, part="processing")
    card = _card(page, "enrich")
    assert _enrich_form(page).first("select[name=language]") is None
    # Only its pointer to the home wiki names the language.
    assert "Sprache" not in card.text.replace(LANGUAGE_AT_HOME, "")
    assert "language" not in _shown(client)


LANGUAGE_AT_HOME = "Die Sprache der Zusammenfassungen wählst du am Home-Wiki (Ziele)."


def test_the_language_model_points_at_the_home_wiki_for_the_language(client, inst):
    assert LANGUAGE_AT_HOME in _help(_card(_page(client, part="processing"), "enrich")).text


@pytest.mark.parametrize("sent", [{}, {"model": "other"}, {"enrich_batch": "7"}])
def test_a_language_by_hand_outside_the_packs_refuses_the_language_model(client, inst, sent):
    # The form leaves the language as written; the core refuses it all the same, and nothing is
    # written (it is repaired at the home wiki).
    _enrich_toml(inst, "m", 'language = "German"\n')
    before = inst.config_path.read_bytes()
    response = client.post(f"{BASE}/settings/enrich", data=_shown(client) | sent, headers=OWN)
    assert response.status_code == 422
    assert "Sprache 'German' ist kein Sprachpaket" in " ".join(
        _warns(_card(_parsed(response), "enrich")))
    assert inst.config_path.read_bytes() == before


@pytest.mark.parametrize("sent", [{}, {"model": "other"}, {"language": "de"}])
def test_saving_the_language_model_leaves_the_language_as_written(client, inst, sent):
    # Also a page from before the move that still sends a language: it is not written.
    _enrich_toml(inst, "m", 'language = "en"\n')
    response = client.post(f"{BASE}/settings/enrich", data=_shown(client) | sent, headers=OWN)
    assert response.status_code == 303, _warns(_parsed(response))
    assert load_config(inst.config_path).enrich.language == "en"
    assert inst.config_path.read_text(encoding="utf-8").count("language") == 1


def test_a_new_language_model_writes_no_language(client, inst):
    # A first [enrich]: no language key, the default (de) applies.
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _enrich(client, language="en").status_code == 303
    assert load_config(inst.config_path).enrich.language == "de"
    assert "language" not in inst.config_path.read_text(encoding="utf-8")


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


def _home_toml(inst, enrich: str = "", home: str = "", *, pages: bool = False) -> None:
    """spine.toml with a source, [enrich] (`enrich` lines) and the home wiki (`home` lines), as
    the app sets it up (without pages) or with `pages` (maintain_pages = true, by hand)."""
    _enrich_toml(inst, "m", enrich)
    home_wiki = HOME_WIKI.replace("maintain_pages = false", "maintain_pages = true") if pages \
        else HOME_WIKI
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write(home_wiki + home)


def _summary_form(node: Node) -> Node | None:
    """The home wiki's form of the language of the summaries in `node` (a page, the card Wiki),
    None when there is none."""
    found = node.all('form[action^="/settings/summary-language"]')
    assert len(found) <= 1
    return found[0] if found else None


def _language_select(client) -> Node:
    return _summary_form(_page(client, part="sinks")).one("select[name=language]")


def _summary_language(client, language: str):
    return client.post(f"{BASE}/settings/summary-language", data={"language": language},
                       headers=OWN)


def _own_packs(inst) -> Path:
    """The folder of the instance's own language packs, next to its spine.toml."""
    return inst.config_path.parent / "languages"


def test_the_summary_language_is_chosen_at_the_home_wiki_s_row(client, inst):
    _home_toml(inst)
    card = _card(_page(client, part="sinks"), "wiki")
    form_ = _summary_form(card)
    assert form_.closest(".sink-item")["id"] == "sink-home"         # the home wiki's place
    assert form_.one("select[name=language]").closest("label").text.startswith(SUMMARY_LANGUAGE)
    assert form_["action"] == "/settings/summary-language#summary-language"
    assert form_.one("button[type=submit]").text == "Speichern"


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
    assert response.headers["Location"] == "/settings/sinks?saved=wiki#wiki"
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


def _summary_hint(client) -> Node:
    """The hint of the summaries' language: right after the field, which points at it."""
    form_ = _summary_form(_page(client, part="sinks"))
    select = form_.one("select[name=language]")
    hint = form_.one(f'#{select["aria-describedby"]}')
    fields_ = [child for child in select.closest("fieldset").children if isinstance(child, Node)]
    assert fields_[fields_.index(select.closest("label")) + 1] is hint
    return hint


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
              'repo_url = "https://forgejo.example/me/home.git"\n'
              'forge = "forgejo"\n[sinks.home]\nprovider = "wiki"\n'
              'repo = "wikis/home"\nhome = true\nwiki = "home"\nlanguage = "en"\n')
TEAM = ('[wikis.team]\nweb_url = "https://forgejo.example/me/team"\n'
        'repo_url = "https://forgejo.example/me/team.git"\n'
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
    assert ("bleibt von Hand unter [enrich]: ein höheres max_output_tokens und dafür ein "
            "kleineres max_input_tokens") in help_
    assert "in extra_body oder in einer eigenen Liste der Wege (thinking_off)" in help_
    assert "Abgeschnittene Antworten:" not in help_          # the paragraph it replaces


# --- the language model's check by itself, and a change of the model --------------------------

CHECKING = "Gespeichert. Das Sprachmodell wird jetzt geprüft."
UNCHECKED = ("Gespeichert. Das Prüfen läuft nicht von selbst, weil gerade ein Lauf oder eine "
             "andere Aktion läuft; drück später auf Prüfen.")
OFF = ('thinking-setting: {"model":"m","way":"chat_template_kwargs.enable_thinking",'
       '"extra_body":{"chat_template_kwargs":{"enable_thinking":false}}}')


def _enrich_toml(inst, model: str = "old", extra: str = "") -> None:
    """spine.toml with a source and [enrich] (the form's base_url, `model`, `extra` lines)."""
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(
        SOURCE + f'[enrich]\nbase_url = "http://llm:4000/v1"\nmodel = "{model}"\n'
                 f'tags = "tags.txt"\n{extra}', encoding="utf-8")


def test_a_new_model_starts_the_check(client, inst, runner):
    # The first save of [enrich] starts "Prüfen" of the language model, the job of the button:
    # it writes the way the check found.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    (inst.home / "fake.json").write_text(json.dumps([{"lines": [OFF]}]), encoding="utf-8")
    response = _enrich(client, api_key=KEY)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/processing?checking=enrich#enrich"
    job = runner.current()
    assert job is not None and job.title == "Prüfen: Sprachmodell" and job.wait(TIMEOUT)
    argv = ["check", "--enrich", "--config", str(inst.config_path.resolve())]
    assert "argv " + json.dumps(argv) in job.tail(100)
    assert job.tail(1) == ["spine-app: wrote [enrich] extra_body to spine.toml"]
    assert load_config(inst.config_path).enrich.extra_body == {
        "chat_template_kwargs": {"enable_thinking": False}}
    assert _ok(_card(_page(client, "?checking=enrich"), "enrich")) == [CHECKING]


def test_a_language_change_starts_no_check(client, inst, runner):
    # Only a new [enrich], base_url or model starts it: not the same model again, nor a new key,
    # nor the language of the summaries (chosen at the home wiki).
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    assert _enrich(client).headers["Location"] == "/settings/processing?checking=enrich#enrich"
    job = runner.current()
    assert job.wait(TIMEOUT)
    for sent in ({}, {"api_key": KEY}):
        response = _enrich(client, **sent)
        assert response.status_code == 303
        assert response.headers["Location"] == "/settings/processing?saved=enrich#enrich", sent
        assert runner.current() is job
    assert _summary_language(client, "en").status_code == 303
    assert runner.current() is job
    assert load_config(inst.config_path).enrich.language == "en"


def test_a_busy_runner_says_unchecked(client, inst, runner):
    # A job runs already: the form saves, starts no check and says to press "Prüfen" later.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    (inst.home / "fake.json").write_text('[{"wait_for": "go"}]', encoding="utf-8")
    assert client.post(f"{BASE}/settings/check/sources", headers=OWN).status_code == 303
    job = runner.current()
    wait_until(lambda: "waiting" in job.tail(100))
    response = _enrich(client)
    assert response.status_code == 303
    # The home wiki is not set up beside the job either (HOME_LATER).
    assert response.headers["Location"] \
        == "/settings/processing?unchecked=enrich&error=homelater#enrich"
    assert load_config(inst.config_path).enrich.model == "m"
    assert runner.current() is job
    page = _page(client, "?unchecked=enrich&error=homelater")
    assert notes(_card(page, "enrich")) == [("ok", UNCHECKED), ("warn", HOME_LATER)]
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)


def test_a_held_runner_says_unchecked(client, inst, runner):
    # Another tab's short action (a backup, say) holds the runner: as with a running job.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    with runner.hold("backup"):
        response = _enrich(client)
    assert response.headers["Location"] \
        == "/settings/processing?unchecked=enrich&error=homelater#enrich"
    assert load_config(inst.config_path).enrich.model == "m"
    assert runner.current() is None


def test_a_check_whose_log_cannot_be_created_says_so_after_saving(client, inst, runner,
                                                                    monkeypatch):
    # The form saved; the check did not start: both are said, no bare 500.
    def no_log(title, plan, **kwargs):
        raise OSError("no space left")

    monkeypatch.setattr(runner, "start", no_log)
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    response = _enrich(client)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/processing?saved=enrich&error=log#enrich"
    assert load_config(inst.config_path).enrich.model == "m"
    page = _page(client, "?saved=enrich&error=log")
    assert _ok(_card(page, "enrich")) == ["Gespeichert."]
    assert "Der Lauf ist nicht gestartet: Die Logdatei unter logs/ lässt sich nicht anlegen." \
        in _warns(page)


def test_model_change_strips_only_ways(client, inst, runner):
    # A way set for the old model can trouble the new one: a change of model or base_url takes
    # every leaf a way of the list sets, with exactly the way's value, out of extra_body. Other
    # keys stay, so does a leaf with another value, and the comments; an extra_body left empty
    # goes.
    _enrich_toml(inst, extra='extra_body = { chat_template_kwargs = { enable_thinking = false, '
                             'a = 1 }, top_k = 5 }  # by hand\n')
    response = _enrich(client, model="new")
    assert response.headers["Location"] == "/settings/processing?checking=enrich#enrich"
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
    assert f"[enrich] thinking_off: {inst.home / 'missing.json'}: cannot read" in " ".join(
        _warns(_card(_parsed(response), "enrich")))
    assert inst.config_path.read_bytes() == before and runner.current() is job
    # One whose ~ cannot be expanded: the core's coded reason, in the page's language.
    _enrich_toml(inst, extra=f'thinking_off = "{NO_USER}"\n{body}')
    response = _enrich(client, model="new")
    assert response.status_code == 422
    assert (f"Pfad '{NO_USER}': Das ~ lässt sich nicht auflösen (kein solcher Benutzer oder kein "
            f"Home-Ordner)") in " ".join(_warns(_card(_parsed(response), "enrich")))
    assert runner.current() is job


def test_same_model_keeps_the_way(client, inst, runner):
    _enrich_toml(inst, model="m",
                 extra="extra_body = { chat_template_kwargs = { enable_thinking = false } }\n")
    response = _enrich(client, api_key=KEY)
    assert response.headers["Location"] == "/settings/processing?saved=enrich#enrich"
    enrich = load_config(inst.config_path).enrich
    assert enrich.extra_body == {"chat_template_kwargs": {"enable_thinking": False}}
    assert runner.current() is None


@pytest.mark.parametrize("url, data, hand_written, message", [
    ("/settings/enrich", {"model": "m", "base_url": "http://llm:1"}, "enrich = 3\n",
     "[enrich] muss eine Tabelle sein"),
    ("/settings/enrich", {"base_url": "", "model": "", "enrich_batch": "5"}, "app = 3\n",
     "[app] muss eine Tabelle sein"),
    ("/settings/thalamus", {}, "app = 3\n", "[app] muss eine Tabelle sein"),
    ("/settings/hindsight", {"name": "own", "url": "http://h:1", "bank": "b"}, "sinks = 3\n",
     "sinks muss je Name eine Tabelle enthalten ([sinks.NAME])"),
    ("/settings/wiki", {"name": "wiki", "web_url": "https://f.example/me/wiki",
                        "repo_url": "https://f.example/me/wiki.git"}, 'sinks = "x"\n',
     "sinks muss je Name eine Tabelle enthalten ([sinks.NAME])"),
    ("/settings/hindsight", {"name": "own", "url": "http://h:1", "bank": "b"}, "hindsight = 3\n",
     "hindsight muss je Name eine Tabelle enthalten ([hindsight.NAME])"),
    ("/settings/wiki", {"name": "wiki", "web_url": "https://f.example/me/wiki",
                        "repo_url": "https://f.example/me/wiki.git"},
     'wikis = ["x"]\n', "wikis muss je Name eine Tabelle enthalten ([wikis.NAME])")])
def test_a_table_of_another_type_is_refused(client, inst, url, data, hand_written, message):
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(hand_written + SOURCE, encoding="utf-8")
    before = inst.config_path.read_bytes()
    response = client.post(f"{BASE}{url}", data=data, headers=OWN)
    assert response.status_code == 422
    assert message in _text(response)
    assert inst.config_path.read_bytes() == before


@pytest.mark.parametrize("module, url, data", [
    (processing, "/settings/enrich", {"base_url": "", "model": "", "enrich_batch": "5"}),
    (data_part, "/settings/thalamus", {})], ids=["enrich_batch", "thalamus"])
def test_app_is_read_through_one_helper(client, inst, monkeypatch, module, url, data):
    # Both forms that write [app] read (or start) it through config_edit.app_table.
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text("app = 3\n" + SOURCE, encoding="utf-8")
    calls = []

    def spy(doc, **kwargs):
        calls.append(kwargs)
        return config_edit.app_table(doc, **kwargs)

    monkeypatch.setattr(module, "app_table", spy)
    response = client.post(f"{BASE}{url}", data=data, headers=OWN)
    assert response.status_code == 422
    assert "[app] muss eine Tabelle sein" in _text(response)
    assert len(calls) == 1


# --- Wiki (Forgejo) and Hindsight -------------------------------------------------------------

TOKEN = "forgejo-test-token-789"     # made up
HKEY = "hs-test-key-321"             # made up
WEB = "https://forgejo.example/me/wiki"
REPO_URL = WEB + ".git"
NEXT_INIT = ("Als Nächstes: „Arbeitskopie anlegen“ klont das Repository; erst dann schreibt "
             "„Jetzt aktualisieren“ in dieses Wiki. Bis dahin fehlen auch die Tags, die es "
             "mitbringt.")
NEXT_LOCAL = ("Als Nächstes: „Arbeitskopie anlegen“ legt die Arbeitskopie als git-Repository "
              "an; erst dann schreibt „Jetzt aktualisieren“ in dieses Wiki. Bis dahin fehlen auch "
              "die Tags, die es mitbringt.")


def _wiki(client, **fields):
    """Post the wiki form, named "wiki" unless given; a field given as None is not sent (an
    unticked box). As the page sends it with the tag boxes unlocked (tags_editable);
    tags_editable=None as it sends it with them locked."""
    data = {"name": "wiki", "original_name": "", "web_url": WEB, "repo_url": REPO_URL,
            "branch": "", "language": "",
            "token": "", "maintain_pages": "on", "tags_editable": "1"}
    data = {key: value for key, value in (data | fields).items() if value is not None}
    return client.post(f"{BASE}/settings/wiki", data=data, headers=OWN)


def _bank(client, **fields):
    """Post the bank form, like _wiki."""
    data = {"name": "own", "original_name": "", "url": "http://hindsight:8888",
            "bank": "own", "content": "chat", "approval": "auto", "api_key": "",
            "tags_editable": "1"}
    data = {key: value for key, value in (data | fields).items() if value is not None}
    return client.post(f"{BASE}/settings/hindsight", data=data, headers=OWN)


def test_wiki_saved_with_forge_and_token_file(client, inst):
    inst.config_path.write_text("# mine\n" + SOURCE, encoding="utf-8")
    card = _card(_page(client), "wiki")
    assert "Kein Home-Wiki" in card.text and "leeres Repository" in _more(card).text
    response = _wiki(client, token=TOKEN)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sinks?saved=wiki&item=wiki#wiki"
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
    # A name of the wrong form, or one another sink has, is refused at the form.
    assert _bank(client).status_code == 303
    before = inst.config_path.read_bytes()
    for name, message in (("Mein Wiki", "Kleinbuchstaben"), ("own", "schon vergeben")):
        response = _wiki(client, original_name="wiki", name=name)
        assert response.status_code == 422, name
        card = _card(_parsed(response), "wiki")
        assert message in " ".join(_warns(card)) and fields(_form_of(card, "wiki"))["name"] == name
    assert inst.config_path.read_bytes() == before
    # A rename keeps the working copy and the token file it has.
    assert _wiki(client, original_name="wiki", name="mine").status_code == 303
    sinks = load_config(inst.config_path).sinks
    assert "wiki" not in sinks and sinks["mine"].repo == str(inst.home / "wikis" / "wiki")
    assert sinks["mine"].token_file == str(token_file)


def test_wiki_init_button_runs_wiki_init(client, inst, runner):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert NEXT_INIT not in _page(client).text                      # no wiki yet
    response = client.post(f"{BASE}/settings/wiki/team_wiki/init", headers=OWN)
    assert response.status_code == 422
    assert "inzwischen geändert" in _text(response)
    assert runner.current() is None
    assert _wiki(client, name="team_wiki").status_code == 303
    card = _card(_page(client), "wiki")
    row = _row(card, "team_wiki")
    init = form(row, "/settings/wiki/team_wiki/init").one("button")
    assert init.text == "Arbeitskopie anlegen" and not disabled(init)
    assert "ohne Arbeitskopie" in row.chips
    # Without a working copy, cloning is the next step: a line says so.
    assert _infos(card) == [NEXT_INIT]
    form(row, "/settings/check/sink-team_wiki")                       # "Prüfen" of the wiki
    response = client.post(f"{BASE}/settings/wiki/team_wiki/init", headers=OWN)
    assert response.status_code == 303 and response.headers["Location"] == "/settings/sinks"
    job = runner.current()
    assert job is not None and job.title == "Arbeitskopie anlegen"
    assert job.wait(TIMEOUT)
    argv = ["wiki", "init", "--sink", "team_wiki", "--config", str(inst.config_path.resolve())]
    assert "argv " + json.dumps(argv) in job.tail(100)
    (inst.home / "wikis" / "team_wiki").mkdir(parents=True)
    page = _page(client)
    assert "Arbeitskopie vorhanden" in _row(_card(page, "wiki"), "team_wiki").chips
    assert page.all('form[action*="/init"]') == []
    assert NEXT_INIT not in page.text
    assert _run(page).one("h3").text == "Arbeitskopie anlegen"     # the job in the run panel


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
        fh.write(HOME_WIKI + f'[wikis.wiki]\nweb_url = "{WEB}"\nrepo_url = "{WEB}.git"\n'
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
                                         f'repo_url = "{WEB}.git"\nforge = "forgejo"\n'
                                         '[sinks.wiki]\nprovider = "wiki"\nrepo = "wikis/wiki"\n'
                                         'wiki = "wiki"\nlanguage = "English"\n',
                                encoding="utf-8")
    assert options(_wiki_language(client))[1:] == [
        ("de", "Deutsch", False), ("en", "English", False),
        ("English", "English (unbekannt)", True)]


def test_a_wiki_without_pages_shows_no_language_and_keeps_it(client, inst):
    inst.config_path.write_text(SOURCE + f'[wikis.wiki]\nweb_url = "{WEB}"\n'
                                         f'repo_url = "{WEB}.git"\nforge = "forgejo"\n'
                                         '[sinks.wiki]\nprovider = "wiki"\nrepo = "wikis/wiki"\n'
                                         'wiki = "wiki"\nmaintain_pages = false\n'
                                         'language = "en"\n', encoding="utf-8")
    form_ = _form_of(_card(_page(client), "wiki"), "wiki")
    assert form_.first("select[name=language]") is None
    sent = fields(form_)                                    # what the page sends: no language
    assert "language" not in sent
    response = client.post(f"{BASE}/settings/wiki", data=sent, headers=OWN)
    assert response.status_code == 303
    assert load_config(inst.config_path).sinks["wiki"].language == "en"
    # A refused form without the field shows the language as it is stored, once it has pages.
    response = client.post(f"{BASE}/settings/wiki", headers=OWN,
                           data=sent | {"name": "Mein Wiki", "maintain_pages": "on"})
    assert response.status_code == 422
    refused = _form_of(_card(_parsed(response), "wiki"), "wiki")
    assert refused.one("select[name=language] option[selected]")["value"] == "en"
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
    named = banks.all('[aria-describedby="bank-name-help"]')       # "Ändern" and the new one
    assert [n.closest("form") for n in named] == [_form_of(banks, "own"), _form_of(banks)]
    assert all(n["name"] == "name" for n in named)
    # and the language of the new wiki (no language model: no language of the summaries), and
    # the author's name and e-mail (their hint)
    assert len(page.all("[aria-describedby]")) == 6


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
    # A wiki's name is never filled in for the one left blank: the form is refused with the name
    # rule, as a bank's is, and shows the name as typed. `original` "": the form that adds a
    # wiki (none yet); "wiki": the form of the wiki "wiki".
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    if original:
        assert _wiki(client, name=original).status_code == 303
    before = inst.config_path.read_bytes()
    response = _wiki(client, name=typed, original_name=original)
    assert response.status_code == 422
    card = _card(_parsed(response), "wiki")
    assert _warns(card) == [NAME_RULE]
    assert fields(_form_of(card, original))["name"] == typed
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
    inst.config_path.write_text(SOURCE, encoding="utf-8")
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
    # A rename keeps the key file the sink names.
    assert _bank(client, original_name="own", name="mine").status_code == 303
    sinks = load_config(inst.config_path).sinks
    assert "own" not in sinks and sinks["mine"].api_key_file == str(key_file)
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
    for name in ("team", "mine"):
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


def test_rename_of_a_manual_sink_is_refused(client, inst):
    # Approvals are kept per sink name: a renamed manual sink would see every chat open again.
    inst.config_path.write_text('author = "Ada Example"\n' + SOURCE, encoding="utf-8")
    assert _bank(client, name="team", bank="team", approval="manual").status_code == 303
    before = inst.config_path.read_bytes()
    response = _bank(client, original_name="team", name="team2", bank="team", approval="manual")
    assert response.status_code == 422
    card = _card(_parsed(response), "hindsight")
    assert "Freigaben hängen am Namen" in " ".join(_warns(card))
    assert fields(_form_of(card, "team"))["name"] == "team2"
    assert inst.config_path.read_bytes() == before
    # Unrenamed it saves; an auto sink renames.
    response = _bank(client, original_name="team", name="team", bank="team", approval="manual",
                     url="http://other:1")
    assert response.status_code == 303
    assert _bank(client).status_code == 303
    assert _bank(client, original_name="own", name="mine").status_code == 303
    assert set(load_config(inst.config_path).sinks) == {"team", "mine"}


# --- a sink and its connection ([sinks.<name>], [wikis.<name>], [hindsight.<name>]) -----------

def _toml(inst) -> dict:
    return tomllib.loads(inst.config_path.read_text(encoding="utf-8"))


def test_new_wiki_writes_connection_and_sink(client, inst):
    # The app names a sink's connection like the sink: the wiki's remote goes into
    # [wikis.<name>], the sink names it with `wiki`; the clone URL is a field of its own.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _wiki(client, name="team", token=TOKEN).status_code == 303
    data = _toml(inst)
    assert data["wikis"]["team"] == {"web_url": WEB, "repo_url": REPO_URL, "forge": "forgejo",
                                     "branch": "main",
                                     "token_file": "secrets/wiki-team-token"}
    assert data["sinks"]["team"] == {"provider": "wiki", "wiki": "team", "repo": "wikis/team",
                                     "approval": "auto"}
    assert "sink" not in data
    sink = load_config(inst.config_path).sinks["team"]
    assert (sink.web_url, sink.repo_url, sink.forge) == (WEB, REPO_URL, "forgejo")
    form = fields(_form_of(_card(_page(client), "wiki"), "team"))
    assert (form["web_url"], form["repo_url"]) == (WEB, REPO_URL)
    # The clone URL is required, as the web address is: nothing derives it.
    before = inst.config_path.read_bytes()
    response = _wiki(client, name="other", web_url="https://forgejo.example/me/other",
                     repo_url="")
    assert response.status_code == 422
    assert "repo_url" in " ".join(_warns(_card(_parsed(response), "wiki")))
    assert inst.config_path.read_bytes() == before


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


def test_a_new_sink_never_takes_over_a_connection_of_that_name(client, inst):
    # A connection written by hand (for the knowledge-proxy, say) is no sink's: a new sink of its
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


def test_rename_moves_sink_and_its_connection(client, inst):
    # A connection of the old name that no other sink names goes along; the reference follows.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _wiki(client, name="team", token=TOKEN).status_code == 303
    assert _wiki(client, original_name="team", name="crew").status_code == 303
    data = _toml(inst)
    assert set(data["sinks"]) == {"crew"} and set(data["wikis"]) == {"crew"}
    assert data["sinks"]["crew"]["wiki"] == "crew"
    assert data["sinks"]["crew"]["repo"] == "wikis/team"                     # kept
    assert data["wikis"]["crew"]["token_file"] == "secrets/wiki-team-token"  # kept
    sink = load_config(inst.config_path).sinks["crew"]
    assert sink.web_url == WEB and sink.token_file == str(inst.secrets_dir / "wiki-team-token")
    # A bank, too.
    assert _bank(client).status_code == 303
    assert _bank(client, original_name="own", name="mine").status_code == 303
    data = _toml(inst)
    assert set(data["hindsight"]) == {"mine"} and data["sinks"]["mine"]["hindsight"] == "mine"


def test_rename_leaves_a_shared_connection_where_it_is(client, inst):
    inst.config_path.write_text(SOURCE + SHARED, encoding="utf-8")
    assert _bank(client, original_name="own", name="mine", url="http://mini:30007").status_code \
        == 303
    data = _toml(inst)
    assert set(data["sinks"]) == {"mine", "team"} and set(data["hindsight"]) == {"mini"}
    assert data["sinks"]["mine"]["hindsight"] == "mini"


def test_rename_never_takes_over_a_connection_of_the_new_name(client, inst):
    inst.config_path.write_text(SOURCE + '[hindsight.mine]\nurl = "http://mini:1"\n',
                                encoding="utf-8")
    assert _bank(client).status_code == 303
    before = inst.config_path.read_bytes()
    response = _bank(client, original_name="own", name="mine")
    assert response.status_code == 422
    assert "[hindsight.mine]" in " ".join(_warns(_card(_parsed(response), "hindsight")))
    assert inst.config_path.read_bytes() == before


SSH_REPO_URL = "git@forgejo.example:me/wiki.git"


def test_the_clone_url_is_shown_as_written_and_kept(client, inst):
    # The core refuses credentials in repo_url, so the form shows it as written, an ssh URL too,
    # and a save that changes something else sends it back unchanged.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _wiki(client, repo_url=SSH_REPO_URL).status_code == 303
    form = fields(_form_of(_card(_page(client), "wiki"), "wiki"))
    assert form["repo_url"] == SSH_REPO_URL
    form = {key: value for key, value in form.items() if isinstance(value, str)}
    assert _wiki(client, **(form | {"approval": "manual"})).status_code == 303
    data = _toml(inst)
    assert data["wikis"]["wiki"]["repo_url"] == SSH_REPO_URL
    assert data["sinks"]["wiki"]["approval"] == "manual"
    # A refused form gives the typed clone URL back, but never one with credentials.
    response = _wiki(client, original_name="wiki", repo_url="ssh://git@forgejo.example/me/w.git",
                     branch="a b")
    assert response.status_code == 422
    assert fields(_form_of(_card(_parsed(response), "wiki"), "wiki"))["repo_url"] == (
        "ssh://git@forgejo.example/me/w.git")
    response = _wiki(client, original_name="wiki", repo_url="https://u:pw@forgejo.example/me/w")
    assert response.status_code == 422
    assert "repo_url darf kein Passwort enthalten" in " ".join(
        _warns(_card(_parsed(response), "wiki")))
    assert "u:pw@" not in response.get_data(as_text=True)


def test_a_clone_url_that_may_hold_a_password_is_never_shown(client, inst):
    # A hand-written repo_url with credentials: the core refuses spine.toml, the page still
    # shows the forms, but never the token. A refused form with a password in a clone URL
    # refused for its form does not echo it either.
    conn = ('[wikis.wiki]\nweb_url = "' + WEB + '"\n'
            'repo_url = "https://oauth2:SECRETTOK@forgejo.example/me/wiki.git"\n'
            'forge = "forgejo"\n[sinks.wiki]\nprovider = "wiki"\nwiki = "wiki"\n'
            'repo = "wikis/wiki"\n')
    inst.config_path.write_text(SOURCE + conn, encoding="utf-8")
    view = read_settings(inst)
    assert view.config_error is not None
    assert [w.repo_url for w in (view.wiki, *view.other_wikis)] == [""]
    assert "SECRETTOK" not in _raw(client)
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _wiki(client).status_code == 303
    for typed in ("ftp://u:pw@forgejo.example/me/r", "u:pw@forgejo.example:me/r",
                  "https://u:pw@/me/r"):
        response = _wiki(client, original_name="wiki", repo_url=typed)
        assert response.status_code == 422, typed
        assert "u:pw@" not in response.get_data(as_text=True), typed


INTERLEAVED = ('[wikis.a]\nweb_url = "' + WEB + '"\nrepo_url = "' + REPO_URL + '"\n'
               'forge = "forgejo"\n[sinks.a]\nprovider = "wiki"\nwiki = "a"\nrepo = "wikis/a"\n'
               '[hindsight.srv]\nurl = "http://mini:1"\n'
               '[sinks.bank]\nprovider = "hindsight"\nhindsight = "srv"\nbank = "bank"\n')


def test_rename_in_a_file_with_interleaved_tables(client, inst):
    # Whether another sink names the connection is asked before the sink moves: with the
    # tables of [sinks] apart in the file, the connection goes along all the same.
    inst.config_path.write_text(SOURCE + INTERLEAVED, encoding="utf-8")
    assert _wiki(client, original_name="a", name="b").status_code == 303
    data = _toml(inst)
    assert set(data["wikis"]) == {"b"} and set(data["sinks"]) == {"b", "bank"}
    assert data["sinks"]["b"]["wiki"] == "b"
    assert load_config(inst.config_path).sinks["b"].web_url == WEB
    # A bank, too: [hindsight.own] / [sinks.own] / [wikis.a] / [sinks.a].
    own = ('[hindsight.own]\nurl = "http://mini:1"\n'
           '[sinks.own]\nprovider = "hindsight"\nhindsight = "own"\nbank = "own"\n')
    inst.config_path.write_text(SOURCE + own + INTERLEAVED.split("[hindsight.srv]")[0],
                                encoding="utf-8")
    assert _bank(client, original_name="own", name="mine", url="http://mini:1").status_code \
        == 303
    data = _toml(inst)
    assert set(data["hindsight"]) == {"mine"} and set(data["sinks"]) == {"mine", "a"}
    assert data["sinks"]["mine"]["hindsight"] == "mine"


# --- the final review's fixes -----------------------------------------------------------------

def test_upload_is_never_visible_half_written(client, chat_folder, monkeypatch):
    # A run in progress reads every claude-export*.json of the folder: while the upload is being
    # written, no file of the source's pattern may be there, and a failed write leaves nothing.
    from fnmatch import fnmatchcase
    from spine_app.web.settings import sources
    seen = []
    real_copy = sources.shutil.copyfileobj

    def copy(source, target, length=0):
        seen.append(sorted(p.name for p in chat_folder.iterdir()))
        real_copy(source, target, length)

    monkeypatch.setattr(sources.shutil, "copyfileobj", copy)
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

    monkeypatch.setattr(sources.shutil, "copyfileobj", broken)
    response = _upload(client, 0, "claude-export.json", b"[3]")
    assert response.status_code == 422
    assert "No space left on device" in _text(response)
    assert sorted(p.name for p in chat_folder.iterdir()) == ["claude-export-1.json",
                                                              "claude-export.json"]


def test_upload_without_hard_links_falls_back_to_rename(client, chat_folder, monkeypatch):
    from spine_app.web.settings import sources

    def no_link(source, target):
        raise OSError(1, "Operation not permitted")

    monkeypatch.setattr(sources.os, "link", no_link)
    for content in (b"[1]", b"[2]"):
        assert _upload(client, 0, "claude-export.json", content).status_code == 303
    assert (chat_folder / "claude-export.json").read_bytes() == b"[1]"
    assert (chat_folder / "claude-export-1.json").read_bytes() == b"[2]"
    assert sorted(p.name for p in chat_folder.iterdir()) == ["claude-export-1.json",
                                                              "claude-export.json"]


def test_the_tags_come_before_the_language_model(client):
    page = _page(client)
    assert _card(page, "sources").pos < _card(page, "tags").pos < _card(page, "enrich").pos


def test_an_app_table_the_app_cannot_use_is_said(client, inst):
    inst.config_path.write_text(SOURCE + "[app]\nfoo = 1\n", encoding="utf-8")
    [warning] = _warns(_page(client))
    assert warning.startswith("Der Abschnitt [app] der spine.toml lässt sich nicht verwenden")
    assert ("[app]: unbekannte Schlüssel: foo; gültig: enrich_batch, port, summary_versions, "
            "thalamus"
            in warning)
    assert "lehnen die Formulare jede Änderung ab" in warning
    assert read_settings(inst).app_error \
        == "[app]: unknown key(s): foo; valid: enrich_batch, port, summary_versions, thalamus"
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert read_settings(inst).app_error is None
    assert "lehnen die Formulare jede Änderung ab" not in _page(client).text


@pytest.mark.parametrize("app_table, german, english", [
    ("[app]\nfoo = 1\n",
     "[app]: unbekannte Schlüssel: foo; gültig: enrich_batch, port, summary_versions, "
     "thalamus",
     "[app]: unknown key(s): foo; valid: enrich_batch, port, summary_versions, thalamus"),
    ("[app]\nport = 80\n", "[app] port muss eine ganze Zahl von 1024 bis 65535 sein",
     "[app] port must be an integer from 1024 to 65535"),
    ("[app]\nenrich_batch = 0\n", "[app] enrich_batch muss eine positive ganze Zahl bis 10000 sein",
     "[app] enrich_batch must be a positive integer up to 10000"),
    ("[app]\nsummary_versions = 0\n",
     "[app] summary_versions muss eine ganze Zahl von 1 bis 100 sein",
     "[app] summary_versions must be an integer from 1 to 100"),
    ("[app]\nthalamus = 1\n", "[app] thalamus muss true oder false sein",
     "[app] thalamus must be true or false")])
def test_the_app_table_s_error_shows_in_the_page_language(client, inst, app_table, german,
                                                          english):
    inst.config_path.write_text(SOURCE + app_table, encoding="utf-8")
    assert german in " ".join(_warns(_page(client)))
    page = english_page(in_english(client).get(f"{BASE}/settings/sources"))
    assert english in " ".join(_warns(page))


def test_source_count_stops_at_the_limit(client, inst, chat_folder, monkeypatch):
    from spine_app.queries import settings as settings_query
    monkeypatch.setattr(settings_query, "COUNT_LIMIT", 3, raising=False)
    for i in range(3):
        (chat_folder / f"claude-export-{i}.json").write_bytes(b"[]")
    (chat_folder / "notes.txt").write_bytes(b"x")
    assert read_settings(inst).sources[0].files == 3
    assert _source_rows(_page(client))[0].chips == ["3 Dateien"]
    (chat_folder / "claude-export-3.json").write_bytes(b"[]")
    source = read_settings(inst).sources[0]
    assert (source.files, source.files_more) == (3, True)
    assert _source_rows(_page(client))[0].chips == ["mehr als 3 Dateien"]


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
    [row] = _source_rows(_page(client))
    assert str(projects) in row.text and row.chips == []           # no count, no chip


def test_claude_chat_help_says_where_the_export_comes_from(client):
    # The script is in the app, not only in a repository a colleague has not got.
    help_text = _help(_card(_page(client), "sources")).text
    assert ("Das Skript steht in der Zeile der Quelle unter „Skript zum Kopieren“, sobald die "
            "Quelle eingetragen ist.") in help_text
    assert "Repository" not in help_text and "tools/" not in help_text


# --- collapsible cards ------------------------------------------------------------------------

CARDS = ["sources", "archive", "tags", "enrich", "author", "wiki", "hindsight", "backup",
         "thalamus"]
CHAT = "claude.ai – Konsole (mit Anhängen)"           # claude-chat by its name
BACKUP_STATE = "Datenbank, Home-Wiki und Konfiguration"        # the card "Sicherung" has no setup
HOME = "testpipelineinstall"
COMPLETE = f"""db = "spine.db"
[[sources]]
path = "chats"
format = "claude-chat"
[enrich]
base_url = "http://llm:1"
model = "ExampleLLM"
tags = "tags.txt"
api_key_file = "secrets/llm-api-key"
[wikis.{HOME}]
web_url = "https://forgejo.example/me/wiki"
repo_url = "https://forgejo.example/me/wiki.git"
forge = "forgejo"
token_file = "secrets/wiki-{HOME}-token"
[sinks.{HOME}]
provider = "wiki"
repo = "wikis/{HOME}"
wiki = "{HOME}"
[hindsight.own]
url = "http://hindsight:8888"
token_file = "secrets/hindsight-own-key"
[sinks.own]
provider = "hindsight"
hindsight = "own"
bank = "own"
"""


@pytest.fixture
def complete(inst):
    """An instance with every card set up, nothing missing: every card starts closed."""
    inst.config_path.write_text(COMPLETE, encoding="utf-8")
    (inst.home / "chats").mkdir()
    (inst.home / "chats" / "claude-export-1.json").write_text("[]", encoding="utf-8")
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")           # two tags
    for name in ("llm-api-key", f"wiki-{HOME}-token", "hindsight-own-key"):
        (inst.secrets_dir / name).write_text("made-up\n", encoding="utf-8")
    (inst.home / "wikis" / HOME).mkdir(parents=True)
    assert read_settings(inst).config_error is None
    return inst


def _opened(page: Node) -> set[str]:
    """The cards the page shows open (of those it has: one page of the settings, or all)."""
    return {card for card in CARDS
            if page.first(f"[data-card={card}]") and is_open(_fold(_card(page, card)))}


def _states(page: Node) -> dict[str, str]:
    """{card: the state line of its head}, of the cards the page has (one page, or all)."""
    return {card: _card(page, card).one("[data-state]").text for card in CARDS
            if page.first(f"[data-card={card}]")}


def _page_help(page: Node, part: str) -> Node:
    """The help of the page `part` of the settings, above its cards."""
    return page.one(f"[data-part={part}] > [data-help]")


def _forms(card: Node) -> list[tuple[str, bool]]:
    """(the label, open) of the forms that fold in `card` ("Ändern", "… hinzufügen")."""
    return [(summary.text, is_open(summary.closest("details"))) for summary in card.all("summary")
            if summary.text == "Ändern" or summary.text.endswith(" hinzufügen")]


def _edit(inst, old: str, new: str) -> None:
    text = inst.config_path.read_text(encoding="utf-8")
    assert old in text
    inst.config_path.write_text(text.replace(old, new), encoding="utf-8")


def test_a_fresh_instance_opens_the_sources_only(client):
    page = _page(client)
    # the cards that fold, on their pages in order; "Instanz" only shows paths
    assert [card["data-card"] for card in page.all("[data-card]")] == CARDS + ["instance"]
    assert _opened(page) == {"sources"}
    assert "Zuerst eine Quelle eintragen" in page.text
    assert _states(page) == {"sources": "keine", "archive": "aus", "tags": "keine",
                             "enrich": "nicht eingerichtet", "author": "kein Autor",
                             "wiki": "keine", "hindsight": "keine",
                             "backup": BACKUP_STATE, "thalamus": "nicht installiert"}
    # The head of each card, which shows while it is closed: its title and its state.
    assert [_fold(_card(page, card)).one("summary h3").text for card in CARDS] == [
        "Quellen", "Rohdaten archivieren", "Tags", "Sprachmodell", "Autor", "Wiki", "Hindsight",
        "Sicherung", "Thalamus"]


def test_a_complete_instance_shows_every_card_closed_with_its_state(client, complete):
    page = _page(client)
    assert _opened(page) == set()
    assert _states(page) == {"sources": CHAT, "archive": "aus", "tags": "2",
                             "enrich": "ExampleLLM", "author": "kein Autor",
                             "wiki": f"{HOME} (Arbeitskopie vorhanden) · veröffentlicht direkt in main",
                             "hindsight": "1 Bank", "backup": BACKUP_STATE,
                             "thalamus": "nicht installiert"}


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
    # "Ändern" and "… hinzufügen" (wiki, bank); "Anderer Ordner…" and the console source's
    # "Skript zum Kopieren" (sources); "Mehr dazu" in every help but the author's, the
    # archive's, the backup's and Thalamus'; what the sink forms share in the help of the page
    # "Ziele"; the folded card "Alles neu zusammenfassen" (no card of CARDS).
    assert len(summaries) == len(CARDS) + 4 + 2 + len(CARDS) - 4 + 1 + 1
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
        assert tabs.one("[data-chip]")["title"] == "Hier fehlt noch etwas"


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
        "author": "kein Autor",
        "wiki": f"{HOME} (Arbeitskopie vorhanden) · veröffentlicht direkt in main · Token nicht gesetzt",
        "hindsight": "1 Bank · Schlüssel nicht gesetzt", "backup": BACKUP_STATE,
        "thalamus": "nicht installiert"}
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
    assert message["role"] == "alert" and message.text.startswith("Der Name darf nur")
    name = _form_of(place, HOME).one("input[name=name]")
    assert name["aria-invalid"] == "true"
    assert name["aria-describedby"].split() == [message["id"], "wiki-name-help"]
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


# --- what the sinks do ------------------------------------------------------------------------

def _row(card: Node, name: str) -> Node:
    """The row of the sink `name` in `card`: its facts, chips and buttons (not its form)."""
    return card.one(f'[data-sink="{name}"]')


def _form_of(card: Node, name: str = "") -> Node:
    """The form in `card` that edits the sink `name` (the name it sends back), or with "" the
    one that adds a sink."""
    return card.one(f'input[name=original_name][value="{name}"]').closest("form")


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
    # By hand: the home wiki as pull requests into its branch, with tags and the author; a
    # further wiki without a forge, approved by me; a bank with tags and the author.
    _edit(inst, 'provider = "wiki"\n',
          'provider = "wiki"\nhome = true\nmode = "pr_only"\n'
          'tags = ["ai", "homelab"]\ninclude_untagged = true\nwith_author = true\n')
    _edit(inst, 'forge = "forgejo"\n', 'forge = "forgejo"\nbranch = "dev"\n')
    _edit(inst, 'bank = "own"\n', 'bank = "own"\ntags = ["homelab"]\nwith_author = true\n'
                                  'content = "summary"\n')
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('[sinks.teamwiki]\nprovider = "wiki"\nrepo = "wikis/teamwiki"\n'
                 'approval = "manual"\ntags = ["ai"]\n')
    inst.config_path.write_text('author = "Ada Example"\n'
                                + inst.config_path.read_text(encoding="utf-8"), encoding="utf-8")
    (inst.home / "wikis" / "teamwiki").mkdir()
    assert read_settings(inst).config_error is None
    page = _page(client)
    card = _card(page, "wiki")
    wiki = _row(card, HOME).chips
    assert "veröffentlicht per Pull-Request" in wiki and "direkt" not in _chips(card, HOME)
    assert "Tags: ai, homelab + ohne Tag" in wiki and "nennt den Autor" in wiki
    assert "alle Chats" not in _chips(card, HOME)   # auto with a filter: the tags say what goes in
    team = _row(card, "teamwiki")
    # No forge: it publishes nowhere. No SSOT yet: nothing open.
    assert "Pull-Request" not in _chips(card, "teamwiki")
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
    assert _states(page)["wiki"] == f"{HOME} (Arbeitskopie vorhanden) · veröffentlicht per Pull-Request · 1 weiteres"


def test_the_settings_read_what_the_sinks_do_as_written(inst):
    # As written, a value of the wrong type as absent; a mode the core does not know shows none.
    inst.config_path.write_text(
        SOURCE + '[wikis.wiki]\nweb_url = "https://forgejo.example/me/wiki"\n'
                 'repo_url = "https://forgejo.example/me/wiki.git"\n'
                 'forge = "forgejo"\nbranch = "dev"\n[sinks.wiki]\n'
                 'provider = "wiki"\nrepo = "wiki"\nhome = true\nwiki = "wiki"\n'
                 'mode = "pr_only"\napproval = "manual"\ntags = ["ai"]\n'
                 'include_untagged = true\nwith_author = true\n'
                 'maintain_pages = false\n'
                 '[wikis.odd]\nforge = "forgejo"\n[sinks.odd]\nprovider = "wiki"\n'
                 'repo = "odd"\nwiki = "odd"\nmode = "sometimes"\ntags = "ai"\n'
                 'include_untagged = "yes"\nwith_author = 1\nmaintain_pages = "no"\n'
                 '[sinks.local]\nprovider = "wiki"\nrepo = "local"\n'
                 '[sinks.own]\nprovider = "hindsight"\ntags = ["ai", 3]\n'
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
        SOURCE + '[wikis.wiki]\nweb_url = "https://forgejo.example/me/wiki"\n'
                 'repo_url = "https://forgejo.example/me/wiki.git"\n'
                 'forge = "forgejo"\n[sinks.wiki]\nprovider = "wiki"\n'
                 'repo = "wiki"\nwiki = "wiki"\n',
        encoding="utf-8")
    wiki = read_settings(inst).wiki
    assert (wiki.mode, wiki.publish_branch, wiki.branch) == ("direct_write", "main", "")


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
    assert card.all('form[action^="/settings/author/remove"]') == []   # nothing to remove
    assert len(page.all("[name=author]")) == 1
    assert fields(form(card, "/settings/author")) == {"author": "", "author_email": ""}
    response = _author(client, " Ada Example ")
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sinks?saved=author#author"
    assert load_config(inst.config_path).author == "Ada Example"
    page = _followed(client, response)
    card = _card(page, "author")
    assert _ok(card) == ["Gespeichert."] and "author" in _opened(page)
    assert fields(form(card, "/settings/author")) == {"author": "Ada Example", "author_email": ""}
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
    assert fields(form(card, "/settings/author")) == {"author": "  ", "author_email": ""}
    assert "author" in _opened(page)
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
    name, email = row.all("input[type=text]")
    assert (name["name"], email["name"]) == ("author", "author_email")
    assert [label["class"] for label in row.all("label")] == ["field", "field"]
    [hint] = row.all(".hint")
    assert hint["class"] == "hint wide"
    assert [node.tag for node in row.children if not isinstance(node, str)] == [
        "label", "label", "button", "span"]                    # the hint under the row
    assert name["aria-describedby"] == email["aria-describedby"] == hint["id"]
    assert "jedem Commit" in hint.text and "selbst angegeben" in hint.text
    response = _author_with(client, author="Ada Example", author_email=" ada@example.org ")
    assert response.status_code == 303
    cfg = load_config(inst.config_path)
    assert (cfg.author, cfg.author_email) == ("Ada Example", "ada@example.org")
    card = _card(_followed(client, response), "author")
    assert fields(form(card, "/settings/author")) == {"author": "Ada Example",
                                                      "author_email": "ada@example.org"}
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
                                                      "author_email": "<bo@example.org>"}
    assert inst.config_path.read_bytes() == before
    # "Entfernen" removes both.
    assert _author_with(client, author="Bo", author_email="bo@example.org").status_code == 303
    assert client.post(f"{BASE}/settings/author/remove", headers=OWN).status_code == 303
    cfg = load_config(inst.config_path)
    assert (cfg.author, cfg.author_email) == (None, None)


def test_with_author_points_at_the_author_card(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _wiki(client).status_code == 303 and _bank(client).status_code == 303
    page = _page(client)
    hint = "braucht einen Autor (Abschnitt Autor)"
    for card in ("wiki", "hindsight"):              # "Ändern" and "… hinzufügen" each
        sinks = _card(page, card)
        for each in (_form_of(sinks, "wiki" if card == "wiki" else "own"), _form_of(sinks)):
            assert each.text.count(hint) == 1
            assert each.one('a[href="/settings/sinks?open=author#author"]').text == "Autor"
    before = inst.config_path.read_bytes()
    response = _wiki(client, original_name="wiki", with_author="on")
    assert response.status_code == 422
    wiki = _card(_parsed(response), "wiki")
    assert "braucht ein author = \"...\" auf oberster Ebene" in " ".join(_warns(wiki))
    assert fields(_form_of(wiki, "wiki"))["with_author"] == "on"       # kept ticked
    assert inst.config_path.read_bytes() == before
    assert _author(client, "Ada Example").status_code == 303
    assert "braucht einen Autor" not in _page(client).text
    assert _wiki(client, original_name="wiki", with_author="on").status_code == 303
    assert load_config(inst.config_path).sinks["wiki"].with_author
    assert fields(_form_of(_card(_page(client), "wiki"), "wiki"))["with_author"] == "on"
    assert _wiki(client, original_name="wiki").status_code == 303        # unticked
    assert not load_config(inst.config_path).sinks["wiki"].with_author
    assert _lines(inst, "with_author") == []


def test_the_wiki_publishes_directly_or_as_pull_requests(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    add = _form_of(_card(_page(client), "wiki"))
    assert options(add.one("select[name=mode]")) == [
        ("direct_write", "direkt in den Zweig", True), ("pr_only", "als Pull-Request", False)]
    # A pull request needs a token: the core says so, the file stays, the choice is kept.
    before = inst.config_path.read_bytes()
    response = _wiki(client, mode="pr_only")
    assert response.status_code == 422
    wiki = _card(_parsed(response), "wiki")
    assert "braucht eine Wiki-Verbindung mit Token" in " ".join(_warns(wiki))
    assert fields(_form_of(wiki))["mode"] == "pr_only"
    assert inst.config_path.read_bytes() == before
    assert _wiki(client, mode="pr_only", token=TOKEN).status_code == 303
    assert load_config(inst.config_path).sinks["wiki"].mode == "pr_only"
    assert fields(_form_of(_card(_page(client), "wiki"), "wiki"))["mode"] == "pr_only"
    # Directly is the default: the key goes, also a direct_write written by hand.
    assert _wiki(client, original_name="wiki", mode="direct_write").status_code == 303
    assert _lines(inst, "mode") == []
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('mode = "direct_write"\n')
    assert _wiki(client, original_name="wiki", mode="direct_write").status_code == 303
    assert _lines(inst, "mode") == []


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
    # Its approvals hang on its name: no rename while manual.
    before = inst.config_path.read_bytes()
    response = post(client, original_name=name, name="renamed", approval="manual")
    assert response.status_code == 422
    sinks = _card(_parsed(response), card)
    assert "Freigaben hängen am Namen" in " ".join(_warns(sinks))
    assert fields(_form_of(sinks, name))["name"] == "renamed"
    assert inst.config_path.read_bytes() == before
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
    assert "den du oder dein Team in der Forge mergt" in wiki
    # What both sink forms share is said once, in the help of the page "Ziele", folded.
    shared = _page_help(page, "sinks")
    more = shared.one("summary", text="Was beide Formulare gemeinsam haben").closest("details")
    assert not is_open(more)
    for text in ("die du unter „Freigaben“ freigibst",
                 "die Seite steht in der Navigation, sobald es ein solches Ziel gibt",
                 "Schon Übertragenes bleibt", "von wem ein Chat stammt"):
        assert text in more.text
        assert text not in wiki and text not in banks
    assert "Wiki wie Bank" in author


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

TEAM_WEB = "https://forgejo.example/team/wiki"
# The home wiki as the app sets it up (spine_app.home_wiki.HOME_SINK).
HOME_WIKI = ('[sinks.home]\nprovider = "wiki"\nrepo = "wikis/home"\n'
             'home = true\nmaintain_pages = false\n')
# With a language model the home wiki stays (the app would set it up again); without, it can go.
LLM = '[enrich]\nbase_url = "http://llm:1"\nmodel = "m"\ntags = "tags.txt"\n'
HOME_LINE = "Heimat deiner Zusammenfassungen, bleibt auf diesem Rechner"
NO_HOME_REMOVAL = ("Das Home-Wiki bleibt: Es ist die Heimat deiner Zusammenfassungen, die "
                   "weiteren Wikis und die Banken kopieren aus ihm. Nimmt man es von Hand aus "
                   "der spine.toml, legt die App es beim nächsten Start wieder an.")
FORGE_ONLY = "Wikis mit einer Forge (Forgejo oder GitLab) ein"


def _remove_wiki(client, name):
    return client.post(f"{BASE}/settings/wiki/{name}/remove", headers=OWN)


def test_several_wikis_add_change_remove(client, inst):
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(SOURCE + LLM + HOME_WIKI, encoding="utf-8")
    assert _wiki(client).status_code == 303                       # a further wiki, "wiki"
    response = _wiki(client, name="team", web_url=TEAM_WEB, token=TOKEN)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sinks?saved=wiki&item=team#wiki"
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
    page = _followed(client, response)
    card = _card(page, "wiki")
    assert _forms(card) == [("Ändern", False), ("Ändern", True), ("Wiki hinzufügen", False)]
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
    assert _wiki(client, name="team", web_url=TEAM_WEB).status_code == 303
    (inst.home / "wikis" / "wiki").mkdir()
    card = _card(_page(client), "wiki")
    assert _row(card, "wiki").all('form[action*="/init"]') == []
    assert _infos(card) == [NEXT_INIT]                                     # team has none yet
    form(_row(card, "team"), "/settings/wiki/team/init")
    # Only a wiki of spine.toml: a bank, or a name it does not have, starts nothing.
    for name in ("own", "gone"):
        response = client.post(f"{BASE}/settings/wiki/{name}/init", headers=OWN)
        assert response.status_code == 422, name
        assert "inzwischen geändert" in _text(response)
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
        fh.write('[sinks.local]\nprovider = "wiki"\nrepo = "wikis/local"\n')
    (inst.home / "wikis" / "local").mkdir()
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

HOME_FAILED = ("Das Home-Wiki lässt sich nicht anlegen; der Grund steht in logs/app.log. "
               "Die App versucht es beim nächsten Start wieder.")


def test_saving_the_language_model_sets_up_the_home_wiki(client, inst, runner):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    response = _enrich(client)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/processing?checking=enrich#enrich"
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
    from spine_app.web.settings import processing

    message = "cannot set up the home wiki: a sink is already named 'home'"
    monkeypatch.setattr(processing, "ensure_home_wiki", lambda config_path: message)
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    response = _enrich(client)
    assert response.status_code == 303
    assert response.headers["Location"] \
        == "/settings/processing?checking=enrich&error=home#enrich"
    assert load_config(inst.config_path).enrich.model == "m"           # saved all the same
    assert message in caplog.text
    page = _page(client, "?checking=enrich&error=home")
    assert notes(_card(page, "enrich")) == [("ok", CHECKING), ("warn", HOME_FAILED)]
    assert page.text.count(HOME_FAILED) == 1             # not at the top of the page as well
    assert runner.current().wait(TIMEOUT)


HOME_LATER = ("Das Home-Wiki ist noch nicht angelegt, weil gerade ein Lauf oder eine andere "
              "Aktion läuft. Die App legt es beim nächsten Start an, oder später hier noch "
              "einmal speichern.")


def test_the_home_wiki_is_set_up_under_a_hold(client, inst, runner, monkeypatch):
    """Its set-up (`spine wiki init`) holds the runner: a job started meanwhile (from another
    tab) is refused, and it does not run beside another short action, which leaves it to a
    later save or the next start."""
    from spine_app.web.settings import processing
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    with runner.hold("backup"):
        response = _enrich(client)
    assert response.headers["Location"] \
        == "/settings/processing?unchecked=enrich&error=homelater#enrich"
    assert load_config(inst.config_path).enrich.model == "m"            # saved all the same
    assert "home" not in load_config(inst.config_path).sinks
    assert not (inst.home / "wikis").exists()
    page = _page(client, "?unchecked=enrich&error=homelater")
    assert notes(_card(page, "enrich")) == [("ok", UNCHECKED), ("warn", HOME_LATER)]
    assert page.text.count(HOME_LATER) == 1
    # Saved again: set up now, and "Jetzt aktualisieren" pressed meanwhile is refused.
    real, pressed = processing.ensure_home_wiki, []

    def ensure(config_path):
        pressed.append(client.post(f"{BASE}/update", headers=OWN))
        return real(config_path)

    monkeypatch.setattr(processing, "ensure_home_wiki", ensure)
    assert _enrich(client).headers["Location"] == "/settings/processing?saved=enrich#enrich"
    [response] = pressed
    assert response.headers["Location"] == "/?error=held"
    assert runner.current() is None
    assert load_config(inst.config_path).sinks["home"].home is True
    assert (inst.home / "wikis" / "home" / ".git").is_dir()


def test_a_home_wiki_set_up_that_raises_is_said_at_the_language_model(
        client, inst, runner, monkeypatch, caplog):
    # An error the set-up did not foresee: logged with its traceback, the card says so, no 500.
    from spine_app.web.settings import processing

    def ensure(config_path):
        raise RuntimeError("boom")

    monkeypatch.setattr(processing, "ensure_home_wiki", ensure)
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    response = _enrich(client)
    assert response.status_code == 303
    assert response.headers["Location"] \
        == "/settings/processing?checking=enrich&error=home#enrich"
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
    inst.config_path.write_text(SOURCE + f'[wikis.wiki]\nweb_url = "{WEB}"\n'
                                f'repo_url = "{WEB}.git"\n'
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
    argv = ["wiki", "init", "--sink", "home", "--config", str(inst.config_path.resolve())]
    assert "argv " + json.dumps(argv) in job.tail(100)


def test_the_hindsight_help_names_no_condition_of_a_wiki(client, complete):
    banks = _card(_page(client), "hindsight").text
    assert "wenn ein Wiki eingerichtet ist" not in banks
    assert "gibt es, sobald das Sprachmodell eingerichtet ist" in banks


def _pages_box(wiki_form: Node) -> bool:
    """Whether the box "Seitenpflege" of a wiki's form is ticked."""
    box = wiki_form.one("input[type=checkbox][name=maintain_pages]")
    assert box.closest("label").text == "Seitenpflege"
    return box.has("checked")


def test_seitenpflege_of_a_wiki(client, inst):
    # Ticked (the default) removes maintain_pages, unticked writes maintain_pages = false.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    add = _form_of(_card(_page(client), "wiki"))
    assert _pages_box(add) is True
    assert _wiki(client, maintain_pages=None).status_code == 303
    assert load_config(inst.config_path).sinks["wiki"].maintain_pages is False
    assert _lines(inst, "maintain_pages") == ["maintain_pages = false"]
    card = _card(_page(client), "wiki")
    assert _pages_box(_form_of(card, "wiki")) is False and _pages_box(_form_of(card)) is True
    # A refused form keeps the box as it was sent.
    response = _wiki(client, original_name="wiki", name="Bad Name")
    assert response.status_code == 422
    assert _pages_box(_form_of(_card(_parsed(response), "wiki"), "wiki")) is True
    assert _wiki(client, original_name="wiki").status_code == 303
    assert _lines(inst, "maintain_pages") == []
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write("maintain_pages = true\n")
    assert _wiki(client, original_name="wiki").status_code == 303
    assert _lines(inst, "maintain_pages") == []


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
    assert len(targets) == 11           # 3 wiki forms with their language, 2 bank forms, the
                                        # summaries' language at the home wiki, the author's
                                        # name and e-mail
    for target in targets:
        assert all(part in ids for part in target.split()), target


# --- wikis on GitLab --------------------------------------------------------------------------

GITLAB_WEB = "https://gitlab.com/g/s/p"         # in a subgroup: no Forgejo address
GITLAB_WIKI = (f'[wikis.wiki]\nweb_url = "{GITLAB_WEB}"\n'
               f'repo_url = "{GITLAB_WEB}.git"\nforge = "gitlab"\n[sinks.wiki]\n'
               'provider = "wiki"\nrepo = "wikis/wiki"\nwiki = "wiki"\n')


def _forge_options(wiki_form: Node) -> list[tuple[str, bool]]:
    """(value, selected) of the options of the form's forge field."""
    return [(value, chosen) for value, _, chosen in options(wiki_form.one("select[name=forge]"))]


def _refusal(card: Node) -> str:
    """The message a refused form shows at its card."""
    [message] = _warns(card)
    return message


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
                                                      ("gitlab", "GitLab", False)]
    url = add.one("input[name=web_url]")
    assert url.closest("label").text == "Adresse des Repositorys (web_url)"
    assert url["placeholder"] == "https://gitlab.com/gruppe/projekt"
    clone = add.one("input[name=repo_url]")
    assert clone.closest("label").text == "Klon-URL (repo_url)"
    assert clone["placeholder"] == "https://gitlab.com/gruppe/projekt.git"
    inst.config_path.write_text(SOURCE + GITLAB_WIKI, encoding="utf-8")
    card = _card(_page(client), "wiki")
    assert _forge_options(_form_of(card, "wiki")) == [("forgejo", False), ("gitlab", True)]
    assert _forge_options(_form_of(card)) == [("forgejo", True), ("gitlab", False)]
    # A refused form keeps the forge it sent, not the wiki's (GitLab) nor a new one's (Forgejo).
    response = _wiki(client, original_name="wiki", name="Bad Name", web_url=GITLAB_WEB,
                     forge="forgejo")
    assert response.status_code == 422
    edit = _form_of(_card(_parsed(response), "wiki"), "wiki")
    assert _forge_options(edit) == [("forgejo", True), ("gitlab", False)]
    response = _wiki(client, name="Bad Name", web_url=GITLAB_WEB, forge="gitlab")
    assert response.status_code == 422
    add = _form_of(_card(_parsed(response), "wiki"))
    assert _forge_options(add) == [("forgejo", False), ("gitlab", True)]


def test_an_unknown_forge_stays_in_the_form(client, inst):
    # A forge written by hand that the core does not know ("GitLab" for "gitlab") is shown as
    # it is, selected: saving the form unchanged is refused, never switched to Forgejo.
    inst.config_path.write_text(SOURCE + GITLAB_WIKI.replace('"gitlab"', '"GitLab"'),
                                encoding="utf-8")
    before = inst.config_path.read_bytes()
    card = _card(_page(client), "wiki")
    edit = _form_of(card, "wiki")
    assert options(edit.one("select[name=forge]")) == [
        ("forgejo", "Forgejo", False), ("gitlab", "GitLab", False),
        ("GitLab", "GitLab (unbekannt)", True)]
    assert _forge_options(_form_of(card)) == [("forgejo", True), ("gitlab", False)]
    response = _wiki(client, original_name="wiki", name="wiki", web_url=GITLAB_WEB,
                     forge="GitLab")
    assert response.status_code == 422
    card = _card(_parsed(response), "wiki")
    assert "Unbekannte Forge" in _refusal(card)
    assert _forge_options(_form_of(card, "wiki")) == [
        ("forgejo", False), ("gitlab", False), ("GitLab", True)]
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
    for forge in ("github", ""):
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
    assert "mit den Scopes api und write_repository (read_api reicht nicht)" in help
    assert "Der erste Push in ein leeres Projekt braucht einen Maintainer" in help
    assert "Merge-Request" in help


# --- Rohdaten archivieren: the raw-file archive ([archive]) ---------------------------------------

ARCHIVE_HELP = ("Für die Weiterentwicklung: Spine archiviert jede eingelesene Datei gepackt, damit "
                "sich Chats nach einer Verbesserung des Einlesens aus dem Original neu einlesen "
                "lassen. Das Archiv wächst mit jedem Einlesen und wird nie aufgeräumt, auch nicht, "
                "wenn du einen Chat löschst. Im Normalfall nicht nötig, dann bleibt der Haken aus.")
ARCHIVE_OFF = ("Solange der Haken aus ist, kommen eingelesene Uploads nicht ins Archiv; sie sind "
               "danach gelöscht.")


def _archive(client, keep: bool):
    return client.post(f"{BASE}/settings/archive", data={"keep": "on"} if keep else {},
                       headers=OWN)


def _keep(card: Node) -> bool:
    """Whether the box "Jede eingelesene Datei archivieren" is ticked (the form sends `keep`)."""
    box = form(card, "/settings/archive").one("input[type=checkbox][name=keep]")
    assert box.closest("label").text == "Jede eingelesene Datei archivieren"
    return fields(form(card, "/settings/archive")).get("keep") == "on"


def test_archive_card_switches_the_table(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    page = _page(client)
    card = _card(page, "archive")
    assert _states(page)["archive"] == "aus" and "archive" not in _opened(page)
    assert _keep(card) is False
    assert _help(card).text == f"{ARCHIVE_HELP} {ARCHIVE_OFF}"
    response = _archive(client, keep=True)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sources?saved=archive#archive"
    folder = inst.config_path.parent / "knowledge" / "archive"
    assert load_config(inst.config_path).archive.path == str(folder)
    assert _lines(inst, "path")[-1] == 'path = "knowledge/archive"'
    assert folder.is_dir()
    page = _followed(client, response)
    card = _card(page, "archive")
    assert _states(page)["archive"] == "an" and "archive" in _opened(page)
    assert _ok(card) == ["Gespeichert."]
    assert _keep(card) is True
    assert _help(card).text == ARCHIVE_HELP
    assert "knowledge/archive · unter 1 MB" in card.text                # empty so far
    # Without the box the table goes; the archive on disk stays.
    (folder / "x.xz").write_bytes(b"kept")
    response = _archive(client, keep=False)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sources?saved=archive#archive"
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
    assert "/x/arc · unter 1 MB" in _card(page, "archive").text            # no folder there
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
    assert "knowledge/archive · unter 1 MB" in _card(_page(client), "archive").text
    (folder / "claude-chat").mkdir()
    (folder / "claude-chat" / "a.json.xz").write_bytes(b"x" * 1_000_001)
    big = inst.home / "big"
    big.write_bytes(b"x" * 5_000_000)
    (folder / "link.xz").symlink_to(big)
    assert read_settings(inst).archive_size == 2_000_000
    assert "knowledge/archive · 2 MB" in _card(_page(client), "archive").text


def test_archive_view_without_the_table(inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    view = read_settings(inst)
    assert view.archive_path is None and view.archive_size is None
    inst.config_path.write_text("not toml [", encoding="utf-8")
    view = read_settings(inst)                               # locked: the defaults
    assert view.archive_path is None and view.archive_size is None


# --- Thalamus ---------------------------------------------------------------------------------

THALAMUS_TEXT = ("Thalamus lässt Claude Desktop und Claude Code deine Wikis und Banken lesen. Ist "
                 "der Schalter an, startet er mit Spine; die Karte auf der Übersicht und "
                 "„Thalamus ↗“ in der Seitenleiste öffnen ihn.")
NOT_INSTALLED = "Thalamus ist nicht installiert; installiere Spine mit Dr.Thimble neu."


def _thalamus_at(monkeypatch, exe: Path) -> None:
    """Thalamus is installed as `exe` (a fake_thalamus)."""
    monkeypatch.setattr(thalamus, "find_thalamus", lambda argv0=None: exe)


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
    url = running_url(fake_thalamus)
    assert url is not None
    starts = (fake_thalamus.parent / "starts.log").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in starts] == [
        ["app", "--include", str(inst.config_path), "--no-browser"]]
    assert "started" in (inst.logs_dir / LOG_NAME).read_text(encoding="utf-8")
    page = _followed(client, response)
    card = _card(page, "thalamus")
    assert _states(page)["thalamus"] == "an" and "thalamus" in _opened(page)
    assert _ok(card) == ["Gespeichert. Thalamus läuft."]
    assert _thalamus_box(card).has("checked")
    # Saved once more while it runs: the include goes to the running one, no second start.
    assert _switch(client, True).status_code == 303
    assert running_url(fake_thalamus) == url
    assert len((fake_thalamus.parent / "starts.log").read_text(encoding="utf-8").splitlines()) == 1
    handovers = (fake_thalamus.parent / "handovers.log").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in handovers] == [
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
    thalamus.start(fake_thalamus, inst.config_path, inst.logs_dir)
    page = _page(client, part="data")
    assert _states(page)["thalamus"] == "an"
    assert _thalamus_box(_card(page, "thalamus")).has("checked")
    response = _switch(client, False)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/data?stopped=thalamus#thalamus"
    assert inst.config_path.read_text(encoding="utf-8") == SOURCE + app_after
    assert running_url(fake_thalamus) is None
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
        raise thalamus.ThalamusError("")

    monkeypatch.setattr(thalamus, "ensure_running", fails)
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
    thalamus_scenario(fake_thalamus, fail_start=True)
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
    thalamus_scenario(fake_thalamus)
    thalamus.start(fake_thalamus, inst.config_path, inst.logs_dir)
    thalamus_scenario(fake_thalamus, fail_quit=True)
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
    assert tabs.one("[data-chip]")["title"] == "Something is still missing here"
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


def test_sources_renders_in_english(client, inst, monkeypatch):
    # A fresh instance: no source, no archive; the cards' forms and their help.
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    client = in_english(client)
    page = english_page(client.get(f"{BASE}/settings/sources"))
    assert page.all("[data-help]")[0].text == (
        "Where your chats come from: each source is a way they come in, and “Update now” on the "
        "overview imports them. “Archive raw data” is for further development and normally stays "
        "off.")
    card = _card(page, "sources")
    assert card.one("h3").text == "Sources" and card.one("[data-state]").text == "none"
    adds = form(card, "/settings/sources/add")
    assert adds.all("label")[0].text.startswith("Source claude.ai")
    assert adds.one("optgroup")["label"] == "Older formats"
    assert adds.one("details summary").text == "Other folder…"
    assert "Claude Code folder" in adds.one("details").text
    assert adds.one("button[type=submit]").text == "Add source"
    help_ = _help(card)
    assert help_.text.startswith(
        "Every source except Claude Code gets its files through “Add files”; the next run "
        "imports them and then deletes them.")
    more = help_.one("summary", text="More").closest("details").text
    for text in ("claude.ai – official export: Request the export on claude.ai, under Settings ›",
                 "claude.ai – console (with attachments), the second way: fetches the same",
                 "downloads claude-export-<date>.json;",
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
    assert "Names must match conversations-*.zip" in upload.text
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
        "The file does not fit this source: its name must match conversations-*.zip."]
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
            "upload the zips below." in card.text)
    assert "1 manifest entry was not shown (no claude.ai link)." in card.text
    page = english_page(_send_manifest(client, 0, _manifest_file(bad, bad)))
    assert "2 manifest entries were not shown (no claude.ai link)." in page.text
    for content, message in (
            (b"[]", "This is not a claude.ai export manifest."),
            (_manifest_file(_entry("projects", "projects-000.zip", _export_url(2))),
             "The manifest names no chat files (conversations)."),
            (b" " * (64 * 1024 + 1), "The manifest file is too large.")):
        assert refused(_send_manifest(client, 0, content)) == [message]
    assert refused(_send_manifest(client, 1, _manifest_file(good), path="knowledge/claude-chat")) \
        == ["Only a source in the claude-chat-export format takes a manifest."]
    # A name that is taken after the first file of an upload was saved (chatgpt reads exactly
    # conversations.json), a write that fails, and a file too large.
    assert _add(client, "chatgpt").status_code == 303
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
            'repo_url = "https://gitlab.com/g/team.git"\nforge = "gitlab"\n'
            '[sinks.team]\nprovider = "wiki"\nrepo = "wikis/team"\n'
            'wiki = "team"\nmode = "pr_only"\nlanguage = "en"\n'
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
                 "With author (with_author) adds the name from Author to every chat",
                 "Tokens and keys are kept in the instance's secrets/ (a wiki's token in "
                 "secrets/wiki-<name>-token"):
        assert text in shared, text
    # The author.
    card = _card(page, "author")
    assert card.one("h3").text == "Author" and card.one("[data-state]").text == "no author"
    author = form(card, "/settings/author")
    name, email = author.all("label")
    assert name.text == "Name" and name.one("input")["placeholder"] == "Jane Doe"
    assert email.text == "E-mail (optional)"
    assert email.one("input")["placeholder"] == "jane@example.org"
    assert author.one(".hint").text.startswith(
        "Shown as the author of every commit Spine makes in a wiki, self-declared and not "
        "checked")
    assert _help(card).text.startswith("The name every sink with “with author” adds, wiki or "
                                       "bank (author at the top of spine.toml)")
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
        "Next: “Create working copy” clones the repository; only then does “Update now” write "
        "to this wiki. Until then, the tags it brings are missing too.")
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
    for label in ("Name", "Forge", "Repository address (web_url)", "Clone URL (repo_url)",
                  "Branch", "Language of the wiki",
                  "Token", "Publish", "Maintain pages", "Approval", "with author"):
        assert any(text.startswith(label) for text in labels), label
    assert [option.text for option in wiki_form.one("select[name=mode]").all("option")] == [
        "directly to the branch", "as a merge request"]
    assert options(wiki_form.one("select[name=language]")) == [
        ("", "as the summaries (Deutsch)", False), ("de", "Deutsch", False),
        ("en", "English", True)]
    assert ("After a change of language, README.md, INDEX.md, the year lists and the page "
            "headings are in the new language with the next run. The text of a page follows when "
            "the page is next rebuilt, all pages at once with spine wiki regen --all."
            ) in wiki_form.text
    assert wiki_form.one("button[type=submit]").text == "Save"
    adds = card.one("#wiki-new")
    assert adds.one("summary").text == "Add wiki"
    assert form(adds, "/settings/wiki").one("button[type=submit]").text == "Add wiki"
    assert form(adds, "/settings/wiki").one("input[name=web_url]")["placeholder"] == (
        "https://gitlab.com/group/project")
    help_ = _help(card)
    assert help_.text.startswith("The app creates the home wiki once the language model is set "
                                 "up: the instance's wikis/home")
    assert help_.one("#wiki-name-help").text.startswith("Name: the sink's name in Spine")
    more = help_.one("summary", text="More").closest("details").text
    for text in ("Setup: an additional wiki lives on a forge, Forgejo or GitLab",
                 "Token: on Forgejo, an access token with write access",
                 "GitLab: the first push to an empty project needs a Maintainer",
                 "Publish: “directly to the branch” writes every change straight into it;",
                 "Maintain pages (maintain_pages): the wiki uses the language model",
                 "Language of the wiki: that of the topic pages, the README.md, the INDEX.md and "
                 "the year lists. The chat files stay in the language of their summary.",
                 "Several wikis: every additional wiki copies its chat files from the home wiki",
                 "Remove only takes the entry out of spine.toml;",
                 "By hand in spine.toml: other keys of the sink's [sinks.<name>] (such as "
                 "push_attempts or page_template) or of its connection; the form leaves them as "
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
                 "(such as timeout or async_sources)"):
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
        "sink has “with author”)."]
    rule = ("The name may only contain lowercase letters, digits and underscores, must start "
            "with a letter, and can be at most 40 characters long.")
    not_kept = ("The token you entered has not been saved; enter it again the next time you "
                "save.")
    assert refused(_wiki(client, name="My Wiki", token=TOKEN), "wiki") == [
        f"{rule} For example: “my_wiki”. {not_kept}"]
    assert refused(_bank(client, name="___"), "hindsight") == [rule]
    assert refused(_wiki(client, forge="gitea"), "wiki") == [
        "Unknown forge: the app sets up wikis with Forgejo or GitLab."]
    assert refused(_wiki(client, tags="ai"), "wiki") == [
        "A tag filter needs a valid tag list: save the tags first (in the Tags section)."]
    assert _tags(client, TAGS).status_code == 303
    assert refused(_bank(client, tags="nope"), "hindsight") == [
        "These tags are not in the tag list: nope. Add them in the Tags section first."]
    assert _bank(client, approval="manual").status_code == 303
    assert refused(_bank(client, original_name="own", name="renamed"), "hindsight") == [
        "Approvals are tied to the name: a sink with “Approval: by me” cannot be renamed, since "
        "under a new name all its chats would be open again. For a new name, add a new sink and "
        "approve its chats again."]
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
        "This wiki has no connection: the form sets up wikis with a forge (Forgejo or GitLab); "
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


# --- "Alles neu zusammenfassen": a folded card under Processing, a confirmation page, one job ---

REDO_COUNT = ("2 Chats werden neu zusammengefasst: je Chat ein Aufruf des Sprachmodells, ein "
              "sehr langer Chat einer je Teil und einer zum Zusammenführen.")
REDO_CANCEL = ("Abbrechen verliert nichts: Chat-Dateien, die schon neu geschrieben sind, bleiben "
               "neu, die übrigen wie vorher; jede alte Fassung bleibt unter „Frühere Fassungen“ "
               "zurückholbar. Ein erneuter Klick beginnt von vorn.")


def _redo_instance(inst, chats: int = 3, deleted: int = 1, config: str = "") -> None:
    """The instance with [enrich], the home wiki and a Hindsight bank (or `config`), and
    `chats` chats in its SSOT, the first `deleted` of them on the delete list."""
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(config or SOURCE + LLM + HOME_WIKI + HINDSIGHT_BANK,
                                encoding="utf-8")
    log = EventLog(inst.home / "spine.db")
    try:
        for i in range(chats):
            log.append([make_event(f"perplexity:chat-{i}", f"Chat {i}")])
        for i in range(deleted):
            log.mark_deleted(f"perplexity:chat-{i}", [f"perplexity:chat-{i}"],
                             "2026-11-24T00:00:00+00:00")
    finally:
        log.close()


HINDSIGHT_BANK = ('[hindsight.bank]\nurl = "http://h:1"\n[sinks.bank]\n'
                  'provider = "hindsight"\nhindsight = "bank"\nbank = "b"\n')


def _redo(client, **form):
    return client.post(f"{BASE}/settings/redo", data=form, headers=OWN)


def test_redo_card_is_folded_and_links_the_page(client, inst):
    # Without a language model there is nothing to summarize anew: no card.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _page(client, part="processing").all("[data-card=redo]") == []
    _redo_instance(inst)
    card = _card(_page(client, part="processing"), "redo")
    assert card["id"] == "redo"
    assert not is_open(card.one("details"))
    assert card.one("summary").text == "Alles neu zusammenfassen"
    assert ("Fasst jeden Chat neu zusammen und schreibt seine Chat-Datei neu, etwa wenn ein "
            "deutlich besseres Sprachmodell da ist. Vorher siehst du, was es kostet.") in card.text
    assert card.one("a", text="Weiter zur Bestätigung")["href"] == "/settings/redo"
    # A link to the card (the page's way back) never opens it: it is no card of PARTS.
    assert not is_open(_card(_page(client, "?open=redo", part="processing"), "redo")
                       .one("details"))


def test_redo_page_counts(client, inst):
    _redo_instance(inst)
    page = _parsed(client.get(f"{BASE}/settings/redo"))
    assert page.one("h2").text == "Alles neu zusammenfassen"
    assert page.one(".eyebrow a")["href"] == "/settings/processing#redo"
    text = page.text
    assert REDO_COUNT in text                                   # the deleted chat not counted
    assert ("Danach werden die Chat-Dateien im Home-Wiki aus den neuen Zusammenfassungen neu "
            "geschrieben. Angehakte Fakten und ihre Notizen bleiben, solange Thema, Schlüssel "
            "und Wert gleich bleiben.") in text
    assert "Zum Schluss ein Abgleich" not in text       # the bank takes transcripts
    assert ("Jede bisherige Fassung bleibt auf der Seite des Chats unter Frühere Fassungen "
            "zurückholbar.") in text
    assert "Themenseiten" not in text                   # no wiki maintains pages
    assert REDO_CANCEL in text
    start = form(page, "/settings/redo")
    assert fields(start) == {"basis": "previous"}               # preselected
    radios = {radio["value"]: radio.closest("label").text for radio in start.all("input")}
    assert radios == {"previous": "Mit der bisherigen Zusammenfassung als Grundlage",
                      "fresh": "Frisch aus dem Chat"}
    assert ("Das Modell nimmt deine Korrekturen und Formulierungen als Grundlage und übernimmt sie "
            "meist, aber ohne Garantie – gut nach einer Änderung an Prompt oder Vorlage.") in start.text
    assert "deine Korrekturen stehen dann nur noch unter „Frühere Fassungen“." in start.text
    assert start.one("button").text == "Jetzt alles neu zusammenfassen"
    english = english_page(in_english(client).get(f"{BASE}/settings/redo"))
    assert ("2 chats are summarized anew: one call of the language model per chat; a very long "
            "chat takes one per part and one to merge them.") in english.text
    assert "under Earlier versions" in english.text


def test_redo_page_names_only_what_the_instance_has(client, inst):
    # One chat; no home wiki, a bank alone; a wiki that maintains pages names its topic pages.
    _redo_instance(inst, chats=1, deleted=0, config=SOURCE + LLM + HINDSIGHT_BANK)
    text = _text(client.get(f"{BASE}/settings/redo"))
    assert ("1 Chat wird neu zusammengefasst: ein Aufruf des Sprachmodells, bei einem sehr "
            "langen Chat einer je Teil und einer zum Zusammenführen.") in text
    assert "Chat-Dateien im Home-Wiki" not in text and "Jede bisherige Fassung" not in text
    assert "Zum Schluss ein Abgleich" not in text
    pages = HOME_WIKI.replace("maintain_pages = false", "maintain_pages = true")
    inst.config_path.write_text(SOURCE + LLM + pages, encoding="utf-8")
    text = _text(client.get(f"{BASE}/settings/redo"))
    assert "Themenseiten, deren Chats sich ändern, schreibt das Sprachmodell neu." in text


REDO_SYNC = ("Zum Schluss ein Abgleich: andere Wikis und Ziele mit Zusammenfassungen übernehmen "
             "die neuen Texte.")


@pytest.mark.parametrize("follower", [
    HINDSIGHT_BANK + 'content = "summary"\n',                          # a bank of summaries
    '[sinks.team]\nprovider = "wiki"\nrepo = "wikis/team"\n',   # another wiki
], ids=["summary-bank", "wiki"])
def test_redo_page_names_the_sync_only_with_a_sink_that_takes_summaries(client, inst, follower):
    # The home wiki alone, or with a bank of transcripts: nothing takes the new texts over.
    for config in (SOURCE + LLM + HOME_WIKI, SOURCE + LLM + HOME_WIKI + HINDSIGHT_BANK):
        _redo_instance(inst, chats=1, deleted=0, config=config)
        assert "Zum Schluss ein Abgleich" not in _text(client.get(f"{BASE}/settings/redo"))
    inst.config_path.write_text(SOURCE + LLM + HOME_WIKI + follower, encoding="utf-8")
    assert REDO_SYNC in _text(client.get(f"{BASE}/settings/redo"))


def test_redo_page_without_chats_or_language_model_has_no_button(client, inst):
    _redo_instance(inst, chats=1, deleted=1)
    page = _parsed(client.get(f"{BASE}/settings/redo"))
    assert "Noch keine Chats: Es gibt nichts neu zusammenzufassen." in _infos(page)
    assert page.all('form[action="/settings/redo"]') == []
    assert _redo(client, basis="previous").status_code == 422
    inst.config_path.write_text(SOURCE + HOME_WIKI, encoding="utf-8")
    page = _parsed(client.get(f"{BASE}/settings/redo"))
    assert ("Ohne Sprachmodell gibt es nichts neu zusammenzufassen: Richte es zuerst unter "
            "„Sprachmodell“ ein.") in _infos(page)
    assert page.all('form[action="/settings/redo"]') == []
    response = _redo(client, basis="previous")
    assert response.status_code == 422
    assert _parsed(response).all('form[action="/settings/redo"]') == []
    inst.config_path.write_text("db = [broken\n", encoding="utf-8")
    page = _parsed(client.get(f"{BASE}/settings/redo"))
    assert page.all('form[action="/settings/redo"]') == []
    assert _warns(page)
    assert _redo(client, basis="previous").status_code == 422


@pytest.mark.parametrize("basis, first", [("previous", ("enrich", "--all")),
                                          ("fresh", ("enrich", "--all", "--fresh"))])
def test_start_redo_starts_one_job(client, inst, runner, basis, first):
    from datetime import datetime, timezone
    _redo_instance(inst)
    before = datetime.now(timezone.utc)
    response = _redo(client, basis=basis)
    after = datetime.now(timezone.utc)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/processing#run"
    job = runner.current()
    assert job.title == "Alles neu zusammenfassen" and job.wait(TIMEOUT)
    (enrich, rewrite, sync) = [step.argv for step in job.steps]
    assert enrich == first and sync == ("sync",)
    assert rewrite[:3] == ("wiki", "rewrite", "--since")
    since = datetime.fromisoformat(rewrite[3])                  # the click's time, with its zone
    assert since.tzinfo is not None and before <= since <= after


def test_start_redo_refuses_an_unknown_basis(client, inst, runner):
    _redo_instance(inst)
    for form_data in ({"basis": "both"}, {}):
        response = _redo(client, **form_data)
        assert response.status_code == 422
        page = _parsed(response)
        assert "Bitte wähle, worauf die neuen Zusammenfassungen aufbauen." in _warns(page)
        assert fields(form(page, "/settings/redo")) == {"basis": "previous"}
    assert runner.current() is None


def test_start_while_a_job_runs_is_refused(client, inst, runner):
    # A double click, or a job of another tab: the second start is refused, no second job.
    _redo_instance(inst)
    (inst.home / "fake.json").write_text('[{"wait_for": "go"}]', encoding="utf-8")
    assert _redo(client, basis="previous").status_code == 303
    job = runner.current()
    wait_until(lambda: "waiting" in job.tail(100))
    response = _redo(client, basis="previous")
    assert response.status_code == 422
    assert "Es läuft schon ein Lauf." in _warns(_parsed(response))
    assert disabled(form(_parsed(response), "/settings/redo").one("button"))     # locked
    assert runner.current() is job
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    assert len(job.steps) == 3
