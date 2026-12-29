"""spine_app.web.settings.sources: the page Eingang. Its forms add, change and remove
sources ([[sources]]) and the raw-file archive ([archive]) through the core's check (config_edit),
uploads land in the source's folder only, and the official claude.ai export is fetched by its
manifest. Helpers: tests/app_settings_helpers.py."""
import io
import json
import os
import shutil
import sys
import tomllib
from contextlib import closing
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")
pytest.importorskip("tomlkit")

from spine.config import load_config                            # noqa: E402
from spine.log import EventLog                                  # noqa: E402
from spine.normalizer import NORMALIZERS                        # noqa: E402
from spine_app.queries.settings import (CLAUDE_FORMATS, FORMAT_NAMES, MAIN_FORMATS,  # noqa: E402
                                        OLDER_FORMATS, read_settings)
from tests.app_helpers import BASE, OWN, app, client, runner, secret  # noqa: E402,F401
from tests.app_html import Node, fields, form, is_open, options, parse  # noqa: E402
from tests.app_settings_helpers import (EXPORT, KEY, SOURCE, _add, _add_form,  # noqa: E402,F401
                                        _card, _entry, _export_url, _fold, _followed, _help, inst,
                                        _lines, _manifest_file, _more, _no_companion, _ok, _opened,
                                        _page, _parsed, _path_field, _raw, _send_manifest,
                                        _source_rows, _states, _text, _upload, _warns)


REPO = Path(__file__).parent.parent
STATIC = REPO / "spine_app" / "web" / "static"


def _save_fetch(client, index, path, url="", api_key=""):
    """Post the URL and key form of the source `index` (its folder `path`, as the page shows it)."""
    return client.post(f"{BASE}/settings/sources/{index}/fetch",
                       data={"path": path, "url": url, "api_key": api_key}, headers=OWN)


# --- sources ----------------------------------------------------------------------------------

def _select(page: Node) -> Node:
    """The add-source form's "Quelle" select."""
    return _add_form(page).one("select[name=format]")


def _offered_formats(page: Node) -> list[str]:
    """The options of the add-source form's "Quelle" select, in their order."""
    return [value for value, _, _ in options(_select(page))]


def test_every_core_format_has_a_name():
    # A new normalizer without a name fails here, rather than missing from the form.
    assert set(FORMAT_NAMES) == set(NORMALIZERS)
    assert {*MAIN_FORMATS, *OLDER_FORMATS, *CLAUDE_FORMATS} == set(NORMALIZERS)
    assert not set(MAIN_FORMATS) & set(OLDER_FORMATS)


def _unlock(inst, *options: str) -> None:
    """Name `options` in [app] unlock of the instance's spine.toml."""
    with inst.config_path.open("a", encoding="utf-8") as config:
        config.write("\n[app]\nunlock = [" + ", ".join(f'"{o}"' for o in options) + "]\n")


def test_the_add_source_form_offers_every_format(client, inst):
    # Regression: the card's line of state once set the template's `formats` to the configured
    # sources' formats, so a fresh instance offered only "claude-chat" and one with a claude-chat
    # source nothing else either.
    _unlock(inst, "unsupported")
    page = _page(client)
    assert _offered_formats(page) == [*MAIN_FORMATS, *OLDER_FORMATS]
    assert _add(client, "claude-chat").status_code == 303
    page = _page(client)
    assert _offered_formats(page) == [*MAIN_FORMATS, *OLDER_FORMATS]
    select = _select(page)
    # Claude first and chosen; the older formats in a group of their own.
    assert [value for value, _, chosen in options(select) if chosen] == ["claude-chat"]
    older = select.one('optgroup[label="Ältere Formate"]')
    assert [value for value, _, _ in options(older)] == list(OLDER_FORMATS)
    assert [(value, text) for value, text, _ in options(select)] == [
        ("claude-chat", "Claude"), ("claude-code", "Claude Code"),
        ("hermes", "Hermes"), ("openwebui", "OpenWebUI"), ("chatgpt", "ChatGPT"),
        ("perplexity", "Perplexity"), ("hermes-legacy", "Hermes – altes Format")]
    assert select.closest("label").text.startswith("Quelle ")         # the field's name
    help_ = _help(_card(page, "sources")).text
    assert "Ein Skript holt die Chats samt ihren Text-Anhängen" in help_
    assert "im alten Format, aus der Zeit vor dem offiziellen Export" in help_


def test_unsupported_formats_are_hidden_unless_unlocked(client, inst):
    # Without [app] unlock the form leaves out the formats of "unsupported", its help them and
    # the console script.
    page = _page(client)
    assert _offered_formats(page) == ["claude-chat", "claude-code", "hermes", "openwebui",
                                      "chatgpt", "perplexity"]
    help_ = _help(_card(page, "sources")).text
    assert "Konsole" not in help_ and "altes Format" not in help_
    assert "Perplexity: je Chat eine .md-Datei" in help_
    # "experimental" alone unlocks nothing of "unsupported".
    _unlock(inst, "experimental")
    assert "hermes-legacy" not in _offered_formats(_page(client))


def test_a_source_of_a_hidden_format_keeps_its_row(client, inst):
    # Hidden is not locked: a source of one (added before, or by hand) keeps its row.
    assert _add(client, "hermes-legacy").status_code == 303
    page = _page(client)
    assert "hermes-legacy" not in _offered_formats(page)
    assert [row["data-source"] for row in _source_rows(page)] == ["knowledge/hermes-legacy"]


def test_the_exports_old_name_is_not_offered_but_works(client, inst):
    # One format reads every file of claude.ai; a spine.toml of 2.1.0 has it by the old name.
    assert "claude-chat-export" not in _offered_formats(_page(client))
    assert _add(client, "claude-chat-export").status_code == 303
    [row] = _source_rows(_page(client))
    assert "Claude (offizieller Export)" in row.text
    for name in ("conversations.json", "conversations 2.json", "claude-export-2026-12-25.json"):
        assert _upload(client, 0, name, path=EXPORT).status_code == 303, name


def test_the_add_source_form_folds_like_a_sinks(client, inst):
    # Under "Quelle hinzufügen", sent with "Speichern": open while there is no source, closed
    # once there is one, open again for a refused form.
    fold = _page(client).one("#source-new")
    assert fold.all("summary")[0].text == "Quelle hinzufügen" and fold.has("open")
    assert fold.one("button[type=submit]").text == "Speichern"
    assert _add(client, "claude-chat").status_code == 303
    assert not _page(client).one("#source-new").has("open")
    response = _add(client, "claude-chat", path="relative/folder")
    assert response.status_code == 422
    assert parse(response.get_data(as_text=True)).one("#source-new").has("open")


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
    assert "ChatGPT" in row.text and folder.as_posix() in row.text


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
    _unlock(inst, "unsupported")
    assert _add(client, "claude-chat").status_code == 303
    [row] = _source_rows(_page(client))
    [fold] = _script_fold(row)
    field = fold.one("textarea")
    assert field.has("readonly")
    shipped = (STATIC / "claude_chat_export.js").read_text(encoding="utf-8")
    assert field.raw_text == shipped                       # nothing fetched yet
    copy = fold.one("button", text="Kopieren")              # copies the field (app.js)
    assert copy["type"] == "button" and copy["data-copy"] == field["id"]


def _shown_script(client) -> str:
    [row] = _source_rows(_page(client))
    [fold] = _script_fold(row)
    return fold.one("textarea").raw_text


def test_the_script_knows_the_chats_spine_has(client, inst):
    # Whatever source they came by: two sources of the format show the same script.
    _unlock(inst, "unsupported")
    for name in ("work", "home"):
        assert _add(client, "claude-chat", name=name).status_code == 303
    known = {"b": "2026-12-02T00:00:00Z", 'a"</textarea>\u2028': 'x";alert(1)//'}
    with closing(EventLog(load_config(inst.config_path).db)) as log:
        log.note_fetched("claude-chat", known)
        log.note_fetched("openwebui", {"c": "1"})
    first, second = (row.one("textarea").raw_text for row in _source_rows(_page(client)))
    assert first == second
    [line] = [x for x in first.split("\n") if x.startswith("  const KNOWN = ")]
    assert json.loads(line.removeprefix("  const KNOWN = ").removesuffix(";")) == known
    shipped = (STATIC / "claude_chat_export.js").read_text(encoding="utf-8")
    assert first.replace(line, "  const KNOWN = {};") == shipped


def test_a_broken_database_leaves_the_script_fetching_all(client, inst):
    _unlock(inst, "unsupported")
    assert _add(client, "claude-chat").status_code == 303
    Path(load_config(inst.config_path).db).write_bytes(b"no database" * 100)
    assert "\n  const KNOWN = {};\n" in _shown_script(client)


@pytest.mark.parametrize("fmt, unlocked", [("claude-chat", False), ("claude-code", True)])
def test_only_an_unlocked_claude_source_offers_the_script(client, inst, tmp_path, fmt, unlocked):
    _unlock(inst, *["unsupported"] * unlocked)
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
        "Dateien per „Dateien hinzufügen“.")]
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


def test_help_names_the_ways_in_order(client, inst):
    _unlock(inst, "unsupported")                        # with the console way, the old Hermes
    card = _card(_page(client), "sources")
    help_, more = _help(card).text, _more(card).text
    first = help_[:help_.index(more)]                   # what stands above "Mehr dazu"
    assert ("Jede Quelle außer Claude Code bekommt ihre Dateien über „Dateien hinzufügen“; der "
            "nächste Lauf liest sie ein und löscht sie danach. Die Verläufe von Claude Code liest "
            "Spine dort, wo Claude Code sie ablegt.") in first
    # Each way's paragraph starts with its name, in this order.
    heads = ["Claude: Den Export",
             "Claude, der zweite Weg", "Claude Code: Spine liest",
             "Ältere Formate (fallen"]
    places = [more.index(head) for head in heads]
    assert places == sorted(places)
    assert "Settings › Privacy › Your data: Export data" in more
    assert ("Bei älteren Chats können im Export die Texte angehängter Dateien fehlen."
            in more)
    assert "Beide Wege lassen sich mischen, ohne dass Chats doppelt entstehen." in more
    assert "gib den Ordner unter „Anderer Ordner…“ an" in more
    for text in ("ChatGPT", "conversations.json", "Perplexity", "Hermes",
                 "session_export*.jsonl", "ohne Zeitstempel gilt der Zeitpunkt des Einlesens"):
        assert text in more[places[-1]:], text


def test_add_and_remove_source_round_trip(client, inst, tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):             # the second is Windows' name for it
        monkeypatch.setenv(name, str(tmp_path / "home"))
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
    assert "Claude" in rows[0].text and projects in rows[1].text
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
    for name in ("HOME", "USERPROFILE"):             # the second is Windows' name for it
        monkeypatch.setenv(name, str(tmp_path / "home"))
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
    for name in ("HOME", "USERPROFILE"):             # the second is Windows' name for it
        monkeypatch.setenv(name, str(tmp_path / "home"))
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
    assert [p.name for p in inst.home.glob("*spine.toml*")] == ["spine.toml"]
    assert _add(client, "hermes-legacy", "  ").status_code == 303  # blank: its own folder
    assert load_config(inst.config_path).sources[0].path == "knowledge/hermes-legacy"


@pytest.mark.parametrize("index", [0, 1])
def test_remove_leaves_the_comment_of_the_next_section(client, inst, index):
    second = '\n# The old chats.\n[[sources]]\npath = "old"\nformat = "claude-chat"\nname = "old"\n'
    behind = "\n# --- The language model ---\n# [enrich]\n"
    inst.config_path.write_text(SOURCE + second + behind, encoding="utf-8")
    path = tomllib.loads(inst.config_path.read_text(encoding="utf-8"))["sources"][index]["path"]
    response = client.post(f"{BASE}/settings/sources/{index}/remove", data={"path": path}, headers=OWN)
    assert response.status_code == 303
    text = inst.config_path.read_text(encoding="utf-8")
    assert "# The old chats.\n" in text and text.endswith(behind)
    [left] = load_config(inst.config_path).sources
    assert left.path != path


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


@pytest.mark.parametrize("name", ["notes.txt", "Conversations.json"])
def test_upload_name_must_match_the_pattern(client, chat_folder, name):
    # Upper and lower case count too: a run on Linux would not find the second.
    response = _upload(client, 0, name)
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
    assert "conversations*.zip" in _text(response)
    assert list(export_folder.iterdir()) == []


# --- the official claude.ai export: its manifest ----------------------------------------------

NO_MANIFEST = "Das ist keine Manifest-Datei des claude.ai-Exports."
NO_CHAT_FILES = "Das Manifest nennt keine Chat-Dateien (conversations)."
LINK_HINT = ("Bei claude.ai angemeldet sein. Die Links gelten 24 Stunden und oft nur einmal: "
             "Download vollständig durchlaufen lassen; bricht er ab, einen neuen Export "
             "anfordern. Danach die Dateien unten hinzufügen.")


@pytest.fixture
def export_folder(client, inst):
    assert _add(client, "claude-chat-export").status_code == 303
    return inst.home / "knowledge" / "claude-chat-export"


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
    assert "conversations*.zip, conversations*.json" in card.text  # the zip, or what is in it
    assert form(card, "/settings/sources/0/upload").one("input[name=file]").has("multiple")


def test_both_upload_rows_of_claude_say_what_goes_in(client, chat_folder):
    card = _card(_page(client), "sources")
    assert form(card, "/settings/sources/0/manifest").one(".hint").text == (
        "Manifest des offiziellen Exports (manifest-….json): zeigt dir die Links zu den Chats")
    assert form(card, "/settings/sources/0/upload").one(".hint").text == (
        "Die heruntergeladenen Chats: claude-export*.json, conversations*.zip, conversations*.json")


def test_only_a_claude_source_offers_the_manifest(client, inst):
    assert _add(client, "chatgpt").status_code == 303
    card = _card(_page(client), "sources")
    assert card.all('form[action*="/manifest"]') == []
    assert card.all("button", text="Manifest hochladen") == []


def test_the_help_names_the_export_format_and_that_both_chat_formats_delete(client):
    help_ = _help(_card(_page(client), "sources")).text
    assert "Claude: Den Export" in help_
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


def test_manifest_for_other_format_is_refused(client, inst):
    assert _add(client, "chatgpt").status_code == 303
    entry = _entry("conversations", "conversations-000.zip", _export_url(1))
    response = _send_manifest(client, 0, _manifest_file(entry), path="knowledge/chatgpt")
    assert response.status_code == 422
    assert "Ein Manifest gehört zu einer Quelle „Claude“." in _text(response)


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


def test_claude_chat_help_says_where_the_export_comes_from(client, inst):
    # The script is in the app, not only in a repository a new user has not got.
    _unlock(inst, "unsupported")
    help_text = _help(_card(_page(client), "sources")).text
    assert "Es steht in der Zeile der Quelle unter „Skript zum Kopieren“" in help_text
    assert "Ein Skript reicht für alle deine Konten" in help_text
    assert "Repository" not in help_text and "tools/" not in help_text


# --- Rohdaten archivieren: the raw-file archive ([archive]) ---------------------------------------

ARCHIVE_HELP = ("Für die Weiterentwicklung: Spine archiviert jede eingelesene Datei gepackt, damit "
                "sich Chats nach einer Verbesserung des Einlesens aus dem Original neu einlesen "
                "lassen. Das Archiv wächst mit jedem Einlesen und wird nie aufgeräumt, auch nicht, "
                "wenn du einen Chat löschst. Im Normalfall nicht nötig, dann bleibt der Haken aus.")
ARCHIVE_OFF = ("Solange der Haken aus ist, kommen eingelesene Uploads nicht ins Archiv; sie sind "
               "danach gelöscht.")
IGNORE_HELP = ("Dateien und Ordner mit diesen Namen archiviert Spine nie, wenn es einen Ordner "
               "direkt liest (Claude Code); die Schreibung zählt nicht, ein passender Ordner fällt "
               "ganz weg. Eingetragen ist der übliche Müll von macOS, Windows und Linux "
               "(.DS_Store, Thumbs.db …). Was schon im Archiv liegt, bleibt. Ist das Feld leer, "
               "wird nichts ausgelassen.")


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
    assert _help(card).text == f"{ARCHIVE_HELP} {IGNORE_HELP}"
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


# The names the archive card writes into a new [archive] (sources.ARCHIVE_IGNORE), the same as
# spine.toml.example's: the usual junk of macOS, Windows and Linux.
JUNK = (".DS_Store", "._*", ".AppleDouble", ".Spotlight-V100", ".Trashes", ".fseventsd",
        ".TemporaryItems", ".DocumentRevisions-V100", "__MACOSX",
        "Thumbs.db", "ehthumbs.db", "desktop.ini", "$RECYCLE.BIN",
        ".directory", ".Trash-*", "*~", ".nfs*")
IGNORE_LABEL = "Nie archivieren (ein Name pro Zeile, * und ? als Platzhalter)"


def _ignore_field(card: Node) -> Node:
    field = form(card, "/settings/archive").one("textarea[name=ignore]")
    assert field.closest("label").text.startswith(IGNORE_LABEL)
    return field


def _save_ignore(client, text: str):
    return client.post(f"{BASE}/settings/archive", data={"keep": "on", "ignore": text},
                       headers=OWN)


def test_archive_card_writes_the_junk_list_when_switched_on(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert form(_card(_page(client), "archive"), "/settings/archive").all(
        "textarea[name=ignore]") == []                                  # off: no list to edit
    assert _archive(client, keep=True).status_code == 303
    assert load_config(inst.config_path).archive.ignore == JUNK
    assert _lines(inst, "ignore") == ["ignore = ["]                     # one name per line
    card = _card(_page(client), "archive")
    assert fields(form(card, "/settings/archive"))["ignore"] == "\n".join(JUNK)
    _ignore_field(card)


def test_archive_card_edits_the_ignore_line(client, inst):
    # The field is the whole list: names added or taken out there are what spine.toml says;
    # blank lines and spaces around a name go. The rest of the table stays as written.
    text = SOURCE + '[archive]\npath = "/x/arc"  # elsewhere\nlevel = 9\nignore = [".DS_Store"]\n'
    inst.config_path.write_text(text, encoding="utf-8")
    assert fields(form(_card(_page(client), "archive"), "/settings/archive"))["ignore"] == (
        ".DS_Store")
    response = _save_ignore(client, " *.tmp \r\n\r\n.DS_Store\r\n")
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/sources?saved=archive#archive"
    cfg = load_config(inst.config_path)
    assert cfg.archive.ignore == ("*.tmp", ".DS_Store")
    assert (cfg.archive.path, cfg.archive.level) == ("/x/arc", 9)
    assert _lines(inst, "path")[-1] == 'path = "/x/arc"  # elsewhere'
    # Emptied, the key goes: nothing is ignored.
    assert _save_ignore(client, "\r\n").status_code == 303
    assert load_config(inst.config_path).archive.ignore == ()
    assert _lines(inst, "ignore") == []
    assert fields(form(_card(_page(client), "archive"), "/settings/archive"))["ignore"] == ""


def test_archive_card_refuses_a_path_in_the_ignore_list(client, inst):
    inst.config_path.write_text(SOURCE + '[archive]\npath = "/x/arc"\n', encoding="utf-8")
    before = inst.config_path.read_bytes()
    response = _save_ignore(client, "*.tmp\nsub/x")
    assert response.status_code == 422
    card = _card(_parsed(response), "archive")
    assert _warns(card) == ["[archive] ignore: 'sub/x' ist kein Datei- oder Ordnername "
                            "(leer, oder mit / oder \\)"]
    assert fields(form(card, "/settings/archive"))["ignore"] == "*.tmp\nsub/x"   # kept
    assert _ignore_field(card)["aria-invalid"] == "true"
    assert inst.config_path.read_bytes() == before
