"""Helpers and fixtures of the settings tests (test_app_settings_*.py): the instance, the pages
as a user sees them, the forms as a browser posts them. A test module takes the fixtures by
importing them (as with tests/app_helpers.py)."""
import io
import json
from pathlib import Path

import pytest

from spine_app.companions import COMPANIONS
from spine_app.instance import open_instance
from spine_app.queries.settings import read_settings
from tests.app_helpers import BASE, OWN, SETTINGS_PARTS, settings_page, settings_raw
from tests.app_html import Node, form, is_open, notes, parse
from tests.helpers import AUTHOR, AUTHOR_LINE
from tests.wiki_helpers import write_wiki_settings


# A source, and the author a wiki needs (config.author_missing; the app's home wiki waits for it).
SOURCE = ('db = "spine.db"\n' + AUTHOR_LINE
          + '[[sources]]\npath = "chats"\nformat = "claude-chat"\n')
# The source alone, for what the author card does without one.
SOURCE_WITHOUT_AUTHOR = SOURCE.replace(AUTHOR_LINE, "")


@pytest.fixture
def inst(tmp_path):
    return open_instance(None, home=tmp_path / "inst")       # fresh: no source yet


@pytest.fixture(autouse=True)
def _no_companion(monkeypatch):
    """No companion app is installed (whatever this computer has), unless a test puts a fake in
    its place."""
    for app in COMPANIONS:
        monkeypatch.setattr(app, "find", lambda argv0=None: None)


# The pages of the settings, in the order of their tab bar.
PARTS = SETTINGS_PARTS


def _raw(client, query: str = "", part: str | None = None) -> str:
    """The page `part` of the settings as sent; without `part` the four, one after the other (for
    what must not be in any of them: secrets, escaping)."""
    return settings_raw(client, query, (part,) if part else PARTS)


def _page(client, query: str = "", part: str | None = None) -> Node:
    """The page `part` of the settings (`query` e.g. "?saved=wiki"), as the user sees it;
    without `part` the settings as a whole (settings_page)."""
    return settings_page(client, query, (part,) if part else PARTS)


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


def _add_form(page: Node) -> Node:
    """The form that adds a source."""
    return form(_card(page, "sources"), "/settings/sources/add")


def _source_rows(page: Node) -> list[Node]:
    """The rows of the card "Quellen", one per source (a hidden path a form sends back is no
    folder the row shows: it is no text)."""
    return _card(page, "sources").all("[data-source]")


def _path_field(page: Node) -> Node:
    """The add-source form's path field."""
    return _add_form(page).one("input[name=path]")


KEY = "sk-test-123"          # made up: an API key typed into a form, never shown again


EXPORT = "knowledge/claude-chat-export"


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
                             "manifest": (io.BytesIO(content), "manifest-1.json")},
                       content_type="multipart/form-data", headers=OWN)


NO_USER = "~nosuchuser-spine-test/x"       # its ~ cannot be expanded (Path.expanduser fails)


TAGS = "homelab: servers, network\nai\n"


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


def _batch_only(client, value: str):
    """The form of the language model with the batch size alone (no model yet)."""
    return client.post(f"{BASE}/settings/enrich", headers=OWN, data={
        "base_url": "", "model": "", "language": "", "api_key": "", "enrich_batch": value})


def _home_toml(inst, enrich: str = "", home: str = "", *, pages: bool = False) -> None:
    """spine.toml with a source, [enrich] (`enrich` lines) and the home wiki (`home` lines), as
    the app sets it up (without pages) or with `pages` (its _meta/wiki.toml with pages = true
    and the author as its maintainer, by hand)."""
    _enrich_toml(inst, "m", enrich)
    if pages:
        write_wiki_settings(inst.home / "wikis" / "home")
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write(HOME_WIKI + home)


def _summary_form(node: Node) -> Node | None:
    """The home wiki's form of the language of the summaries in `node` (a page, the card Wiki),
    None when there is none."""
    found = node.all('form[action^="/settings/summary-language"]')
    assert len(found) <= 1
    return found[0] if found else None


def _summary_language(client, language: str):
    return client.post(f"{BASE}/settings/summary-language", data={"language": language},
                       headers=OWN)


def _own_packs(inst) -> Path:
    """The folder of the instance's own language packs, next to its spine.toml."""
    return inst.config_path.parent / "languages"


def _summary_hint(client) -> Node:
    """The hint of the summaries' language: right after the field, which points at it."""
    form_ = _summary_form(_page(client, part="sinks"))
    select = form_.one("select[name=language]")
    hint = form_.one(f'#{select["aria-describedby"]}')
    fields_ = [child for child in select.closest("fieldset").children if isinstance(child, Node)]
    assert fields_[fields_.index(select.closest("label")) + 1] is hint
    return hint


def _enrich_toml(inst, model: str = "old", extra: str = "") -> None:
    """spine.toml with a source and [enrich] (the form's base_url, `model`, `extra` lines)."""
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(
        SOURCE + f'[enrich]\nbase_url = "http://llm:4000/v1"\nmodel = "{model}"\n'
                 f'tags = "tags.txt"\n{extra}', encoding="utf-8")


TOKEN = "forgejo-test-token-789"     # made up
HKEY = "hs-test-key-321"             # made up
WEB = "https://forgejo.example/me/wiki"


NEXT_LOCAL = ("Als Nächstes: „Arbeitskopie anlegen“ legt die Arbeitskopie als git-Repository "
              "an; erst dann schreibt „Jetzt aktualisieren“ in dieses Wiki. Bis dahin fehlen auch "
              "die Tags, die es mitbringt.")


def _wiki(client, **fields):
    """Post the wiki form, named "wiki" unless given; a field given as None is not sent (an
    unticked box). As the page sends it with the tag boxes unlocked (tags_editable) and the box
    of the topic pages of a wiki without working copy ticked (init_pages); tags_editable=None as
    it sends it with them locked."""
    data = {"name": "wiki", "original_name": "", "web_url": WEB, "branch": "", "language": "",
            "token": "", "tags_editable": "1", "init_pages": "on"}
    data = {key: value for key, value in (data | fields).items() if value is not None}
    return client.post(f"{BASE}/settings/wiki", data=data, headers=OWN)


def _bank(client, **fields):
    """Post the bank form, like _wiki."""
    data = {"name": "own", "original_name": "", "url": "http://hindsight:8888",
            "bank": "own", "content": "chat", "approval": "auto", "api_key": "",
            "tags_editable": "1"}
    data = {key: value for key, value in (data | fields).items() if value is not None}
    return client.post(f"{BASE}/settings/hindsight", data=data, headers=OWN)


CARDS = ["sources", "archive", "tags", "enrich", "author", "wiki", "hindsight", "backup",
         "thalamus", "colliculus"]
# Shown only for a Spine installed from a published Dr.Thimble.
VERSIONS_CARD = "versions"


HOME = "testpipelineinstall"
COMPLETE = f"""db = "spine.db"
author = "{AUTHOR}"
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
    return {card for card in (*CARDS, VERSIONS_CARD)
            if page.first(f"[data-card={card}]") and is_open(_fold(_card(page, card)))}


def _states(page: Node) -> dict[str, str]:
    """{card: the state line of its head}, of the cards the page has (one page, or all)."""
    return {card: _card(page, card).one("[data-state]").text
            for card in (*CARDS, VERSIONS_CARD)
            if page.first(f"[data-card={card}]")}


def _forms(card: Node) -> list[tuple[str, bool]]:
    """(the label, open) of the forms that fold in `card` ("Ändern", "… hinzufügen")."""
    return [(summary.text, is_open(summary.closest("details"))) for summary in card.all("summary")
            if summary.text == "Ändern" or summary.text.endswith(" hinzufügen")]


def _edit(inst, old: str, new: str) -> None:
    text = inst.config_path.read_text(encoding="utf-8")
    assert old in text
    inst.config_path.write_text(text.replace(old, new), encoding="utf-8")


def _row(card: Node, name: str) -> Node:
    """The row of the sink `name` in `card`: its facts, chips and buttons (not its form)."""
    return card.one(f'[data-sink="{name}"]')


def _form_of(card: Node, name: str = "") -> Node:
    """The form in `card` that edits the sink `name` (the name it sends back), or with "" the
    one that adds a sink."""
    return card.one(f'input[name=original_name][value="{name}"]').closest("form")


def _lines(inst, key: str) -> list[str]:
    """The lines of spine.toml that set `key`."""
    text = inst.config_path.read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line.split("=")[0].strip() == key]


TEAM_WEB = "https://forgejo.example/team/wiki"
# The home wiki as the app sets it up (spine_app.home_wiki.HOME_SINK).
HOME_WIKI = ('[sinks.home]\nprovider = "wiki"\nrepo = "wikis/home"\n'
             'home = true\n')
# With a language model the home wiki stays (the app would set it up again); without, it can go.
LLM = '[enrich]\nbase_url = "http://llm:1"\nmodel = "m"\ntags = "tags.txt"\n'


def _refusal(card: Node) -> str:
    """The message a refused form shows at its card."""
    [message] = _warns(card)
    return message


NOT_INSTALLED = "Thalamus ist nicht installiert; installiere Spine mit Dr.Thimble neu."
COLLICULUS_NOT_INSTALLED = NOT_INSTALLED.replace("Thalamus", "Colliculus")
# The wiki card's note without an author (and its refusal of a wiki form).
NEEDS_AUTHOR = ("Ein Wiki braucht einen Autor: Er steht in seinen Chat-Dateien und Commits und "
                "ist der Maintainer eines neuen Wikis. Trag ihn zuerst im Abschnitt Autor ein.")
