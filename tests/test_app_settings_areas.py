"""The areas the wikis bring along (their _meta/areas.txt, merged with the instance's areas.txt by
the core's read_effective_areas) on the settings page: what spine_app.queries.settings knows of
them (the effective list, each wiki's areas, hints that differ, per sink the areas its filter lacks
or names in no list), how the page shows that, and its buttons "Aufnehmen" and "Entfernen"."""

import pytest

flask = pytest.importorskip("flask")
pytest.importorskip("tomlkit")

from spine.config import load_config                            # noqa: E402
from spine.messages import Message                              # noqa: E402
from spine_app.instance import open_instance                    # noqa: E402
from spine_app.queries.settings import area_names, read_settings  # noqa: E402
from spine_app.web.settings import ziele                        # noqa: E402
from spine_app.web.settings.verarbeitung import area_message    # noqa: E402
from tests.app_helpers import (BASE, OWN, app, client, in_request, runner,  # noqa: E402,F401
                               secret, settings_page, settings_raw)
from tests.app_html import Node, fields, form, notes, parse      # noqa: E402

SOURCE = 'db = "spine.db"\n[[knowledge]]\npath = "chats"\nformat = "claude-chat"\n'
HOME = ('[[sink]]\nname = "home"\nprovider = "wiki"\nrepo = "wikis/home"\nhome = true\n'
        'maintain_pages = false\n')
TEAM = '[[sink]]\nname = "team"\nprovider = "wiki"\nrepo = "wikis/team"\n'
BANK = '[[sink]]\nname = "bank"\nprovider = "hindsight"\nbase_url = "http://h:1"\nbank = "b"\n'


@pytest.fixture
def inst(tmp_path):
    return open_instance(None, home=tmp_path / "inst")


def _setup(inst, config: str, own: str | None = "homelab: servers, network\nai\n",
           **wikis: str | None) -> None:
    """Write spine.toml (`config`), the instance's areas.txt (`own`; None: none) and, per wiki
    name, its working copy (wikis/<name>) with `_meta/areas.txt` holding the text given (None:
    a working copy without the file)."""
    inst.config_path.write_text(config, encoding="utf-8")
    if own is not None:
        (inst.home / "areas.txt").write_text(own, encoding="utf-8")
    for name, text in wikis.items():
        meta = inst.home / "wikis" / name / "_meta"
        meta.mkdir(parents=True)
        if text is not None:
            (meta / "areas.txt").write_text(text, encoding="utf-8")


def _form(view, name: str):
    """The wiki form of the sink `name` (the home wiki's or another's)."""
    return next(w for w in (view.wiki, *view.other_wikis) if w is not None and w.name == name)


def test_settings_lists_the_areas_of_each_wiki(inst):
    _setup(inst, SOURCE + HOME + TEAM, home="garden\n", team="kunden\nai\n")
    view = read_settings(inst)
    assert view.wiki_areas == (("home", ("garden",)), ("team", ("kunden", "ai")))
    # The effective list: the own one first, then each wiki in the order of spine.toml.
    assert view.area_names == ("homelab", "ai", "garden", "kunden")
    assert view.area_count == 4
    assert view.area_warnings == () and view.hint_conflicts == ()
    # A wiki whose working copy has no _meta/areas.txt brings nothing along, and is no warning.
    (inst.home / "wikis" / "team" / "_meta" / "areas.txt").unlink()
    view = read_settings(inst)
    assert view.wiki_areas == (("home", ("garden",)),) and view.area_warnings == ()
    assert view.area_names == ("homelab", "ai", "garden")


def test_settings_names_differing_hints(inst):
    _setup(inst, SOURCE + HOME + TEAM, own="homelab: servers, network\nai: models\n",
           home="homelab\n", team="homelab: company servers, VPN\nai:  models \nkunden\n")
    view = read_settings(inst)
    # homelab: two hints (home's area without a hint counts for none); ai: one, written twice.
    assert view.hint_conflicts == (
        ("homelab", ((None, "servers, network"), ("team", "company servers, VPN"))),)


def test_settings_wiki_row_lists_missing_areas(inst):
    _setup(inst, SOURCE + HOME + TEAM + 'tags = ["ai"]\n', home="homelab\n",
           team="ai\nkunden\n")
    view = read_settings(inst)
    assert _form(view, "team").missing_areas == ("kunden",)
    assert _form(view, "home").missing_areas == ()           # no filter: it takes every area


def test_settings_home_wiki_row_never_lists_missing_or_stale_areas(inst):
    # Its filter exists only by hand: the app never edits it (it would offer the buttons).
    _setup(inst, SOURCE + HOME + 'tags = ["ai", "alt"]\n', home="ai\ngarden\n")
    home = read_settings(inst).wiki
    assert home.tags == ("ai", "alt")
    assert home.missing_areas == () and home.stale_areas == ()


def test_settings_marks_stale_tags_of_any_sink(inst):
    config = (SOURCE + HOME + TEAM + 'tags = ["kunden", "alt"]\n' + BANK
              + 'tags = ["alt", "homelab"]\n')
    _setup(inst, config, team="kunden\n")
    view = read_settings(inst)
    assert view.hindsight[0].stale_areas == ("alt",)
    assert _form(view, "team").stale_areas == ("alt",)       # kunden: in the team's list
    assert _form(view, "home").stale_areas == ()
    # Without a valid effective list nothing is known to be stale.
    (inst.home / "areas.txt").unlink()
    view = read_settings(inst)
    assert view.area_names is None and view.area_count is None
    assert view.hindsight[0].stale_areas == () and _form(view, "team").stale_areas == ()


def test_settings_without_working_copy_shows_no_wiki_areas(inst):
    _setup(inst, SOURCE + HOME + TEAM + 'tags = ["ai"]\n', home=None)     # no wikis/team
    view = read_settings(inst)
    assert view.wiki_areas == () and _form(view, "team").missing_areas == ()
    assert view.area_names == ("homelab", "ai")
    assert view.area_warnings == (Message("areas.sink.no_copy", {"name": "team"}),)


def test_settings_an_invalid_list_of_the_home_wiki_is_the_core_s_error(inst):
    # Another wiki's invalid list is left out with a warning; the home wiki's leaves no list.
    _setup(inst, SOURCE + HOME + TEAM, home="garden\n", team="Not A Slug\n")
    view = read_settings(inst)
    assert view.area_names == ("homelab", "ai", "garden") and len(view.area_warnings) == 1
    assert (view.area_warnings[0].code, view.area_warnings[0].params["name"]) == (
        "areas.sink.invalid", "team")
    assert view.area_error is None
    (inst.home / "wikis" / "home" / "_meta" / "areas.txt").write_text("Not A Slug\n",
                                                                       encoding="utf-8")
    view = read_settings(inst)
    assert view.area_names is None and view.area_count is None and view.wiki_areas == ()
    assert (view.area_error.code, view.area_error.params["name"]) == ("areas.sink.invalid",
                                                                      "home")


def test_settings_wiki_without_filter_has_no_missing(inst):
    _setup(inst, SOURCE + HOME + TEAM, home=None, team="ai\nkunden\n")
    assert _form(read_settings(inst), "team").missing_areas == ()


def test_area_names_reads_the_wikis_of_spine_toml(inst):
    _setup(inst, SOURCE + HOME + TEAM, home=None, team="kunden\n")
    assert area_names(inst.config_path) == ("homelab", "ai", "kunden")
    # A spine.toml that is no TOML names no wiki: the own list alone.
    inst.config_path.write_text(SOURCE + HOME + TEAM + "[[\n", encoding="utf-8")
    assert area_names(inst.config_path) == ("homelab", "ai")
    (inst.home / "areas.txt").unlink()
    assert area_names(inst.config_path) is None


def test_sink_form_accepts_a_team_area(client, inst):
    _setup(inst, SOURCE + HOME + TEAM, home=None, team="kunden\n")
    response = client.post(f"{BASE}/settings/hindsight", headers=OWN, data={
        "name": "bank", "original_name": "", "base_url": "http://hindsight:8888", "bank": "b",
        "content": "chat", "approval": "auto", "api_key": "", "areas_editable": "1",
        "tags": ["kunden"]})
    assert response.status_code == 303
    assert load_config(inst.config_path).sinks["bank"].tags == ("kunden",)


def test_wiki_form_accepts_a_team_area(client, inst):
    _setup(inst, SOURCE + HOME + TEAM, home=None, team="kunden\n")
    response = client.post(f"{BASE}/settings/wiki", headers=OWN, data={
        "name": "extra", "original_name": "", "forge": "forgejo",
        "web_url": "https://forge.example/me/extra", "branch": "", "language": "", "token": "",
        "maintain_pages": "on", "approval": "auto", "areas_editable": "1", "tags": ["kunden"]})
    assert response.status_code == 303
    assert load_config(inst.config_path).sinks["extra"].tags == ("kunden",)


def _post(client, name: str, action: str, areas: list[str]):
    """Post the button "Aufnehmen" (`action` "take-in") or "Entfernen" ("remove") of the sink
    `name`, sending `areas` as the page does."""
    return client.post(f"{BASE}/settings/sinks/{name}/areas/{action}", headers=OWN,
                       data={"areas": areas})


# The pages of the settings with the areas: the card "Bereiche" and the sinks' rows.
PARTS = ("verarbeitung", "ziele")


def _raw(client) -> str:
    return settings_raw(client, parts=PARTS)


def _page(client, query: str = "") -> Node:
    return settings_page(client, query, PARTS)


def _warnings(node: Node) -> list[str]:
    return [text for kind, text in notes(node) if kind == "warn"]


STALE_SINKS = ("Die Wikis und Banken in der spine.toml haben sich inzwischen geändert. "
               "Bitte die Seite neu laden und es noch einmal versuchen.")


def test_take_in_adds_the_areas_to_the_filter(client, inst):
    _setup(inst, SOURCE + HOME + TEAM + 'tags = ["ai"]  # mine\n', home=None,
           team="ai\nkunden\nnetz\n")
    response = _post(client, "team", "take-in", ["kunden", "netz"])
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/ziele?saved=wiki#wiki"
    assert load_config(inst.config_path).sinks["team"].tags == ("ai", "kunden", "netz")
    # Only there: the home wiki's table is as it was; the comment stays.
    text = inst.config_path.read_text(encoding="utf-8")
    assert text == (SOURCE + HOME + TEAM + 'tags = ["ai", "kunden", "netz"]  # mine\n')
    page = _page(client, "?saved=wiki")
    assert ("ok", "Gespeichert.") in notes(page.one("[data-card=wiki]"))
    assert "Die Wiki führt Bereiche" not in page.text


def test_take_in_shows_the_coverage_refusal(client, inst):
    # The home wiki filtered by hand: the team's areas must lie within its own.
    config = SOURCE + HOME + 'tags = ["ai"]\n' + TEAM + 'tags = ["ai"]\n'
    _setup(inst, config, home=None, team="ai\nkunden\n")
    response = _post(client, "team", "take-in", ["kunden"])
    assert response.status_code == 422
    [refusal] = _warnings(parse(response.get_data(as_text=True)).one("[data-card=wiki]"))
    assert refusal.startswith("[[sink]] 'team': areas kunden not in the")
    assert inst.config_path.read_text(encoding="utf-8") == config


@pytest.mark.parametrize("name, areas", [
    ("team", ["kunden"]),             # taken in already (another tab)
    ("team", ["ai"]),                 # not what the page would show
    ("team", []),
    ("home", ["garden"]),             # the home wiki has no button
    ("bank", ["kunden"]),             # a bank brings no areas
    ("gone", ["kunden"]),
])
def test_take_in_refuses_a_stale_page(client, inst, name, areas):
    config = (SOURCE + HOME + 'tags = ["ai", "kunden"]\n' + TEAM + 'tags = ["ai", "kunden"]\n'
              + BANK + 'tags = ["ai"]\n')
    _setup(inst, config, home="ai\nkunden\ngarden\n", team="ai\nkunden\n")
    response = _post(client, name, "take-in", areas)
    assert response.status_code == 422
    assert STALE_SINKS in response.get_data(as_text=True)
    assert inst.config_path.read_text(encoding="utf-8") == config


@pytest.mark.parametrize("action, areas", [("take-in", ["kunden"]), ("remove", ["alt"])])
def test_buttons_refuse_a_filter_changed_meantime(client, inst, monkeypatch, action, areas):
    # The file changes between computing the areas and writing (another tab saved the form).
    config = SOURCE + HOME + TEAM + 'tags = ["ai", "alt"]\n'
    _setup(inst, config, home=None, team="ai\nkunden\n")
    changed = config.replace('["ai", "alt"]', '["alt", "ai"]')

    def read_then_change(instance):
        view = read_settings(instance)
        inst.config_path.write_text(changed, encoding="utf-8")
        return view

    monkeypatch.setattr(ziele, "read_settings", read_then_change)
    response = _post(client, "team", action, areas)
    assert response.status_code == 422
    assert STALE_SINKS in response.get_data(as_text=True)
    assert inst.config_path.read_text(encoding="utf-8") == changed


def test_remove_drops_stale_areas(client, inst):
    config = (SOURCE + HOME + TEAM + 'tags = ["alt", "kunden", "old"]\ninclude_untagged = true\n'
              + BANK + 'tags = ["alt", "homelab"]\n')
    _setup(inst, config, home=None, team="kunden\n")
    response = _post(client, "bank", "remove", ["alt"])
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/ziele?areas_removed=hindsight#hindsight"
    sinks = load_config(inst.config_path).sinks
    assert sinks["bank"].tags == ("homelab",)
    response = _post(client, "team", "remove", ["alt", "old"])
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/ziele?areas_removed=wiki#wiki"
    sinks = load_config(inst.config_path).sinks
    assert sinks["team"].tags == ("kunden",) and sinks["team"].include_untagged


@pytest.mark.parametrize("name, areas", [
    ("bank", ["alt", "homelab"]),     # homelab is in the list
    ("bank", ["homelab"]),
    ("bank", []),
    ("home", ["alt"]),                # the app never edits the home wiki's filter
    ("gone", ["alt"]),
])
def test_remove_refuses_a_stale_page(client, inst, name, areas):
    config = (SOURCE + HOME + 'tags = ["alt", "homelab"]\n' + BANK + 'tags = ["alt", "homelab"]\n')
    _setup(inst, config, home=None)
    response = _post(client, name, "remove", areas)
    assert response.status_code == 422
    assert STALE_SINKS in response.get_data(as_text=True)
    assert inst.config_path.read_text(encoding="utf-8") == config


def test_remove_last_area_drops_the_filter(client, inst):
    config = SOURCE + HOME + BANK + 'tags = ["alt"]\ninclude_untagged = true\nwith_author = false\n'
    _setup(inst, config, home=None)
    assert _post(client, "bank", "remove", ["alt"]).status_code == 303
    text = inst.config_path.read_text(encoding="utf-8")
    assert "tags" not in text and "include_untagged" not in text and "with_author" in text
    assert load_config(inst.config_path).sinks["bank"].tags == ()


def test_page_shows_wiki_areas_conflicts_and_buttons(client, inst):
    other = '[[sink]]\nname = "other"\nprovider = "wiki"\nrepo = "wikis/other"\n'
    config = (SOURCE + HOME + TEAM + 'tags = ["ai", "alt"]\n' + other + BANK + 'tags = ["alt"]\n')
    _setup(inst, config, home="garden\n", team="homelab: company servers, VPN\nkunden\nai\n")
    page = _page(client)
    areas = page.one("[data-card=areas]")
    assert "aus Wiki home: garden" in areas.text
    assert "aus Wiki team: homelab, kunden, ai" in areas.text
    assert ("info", "„homelab“ ist verschieden beschrieben: eigene Liste: servers, network · "
                    "Wiki team: company servers, VPN") in notes(areas)
    # wikis/other has no working copy: its own row says what to do and that its areas are
    # missing until then, not the card "Bereiche".
    assert _warnings(areas) == []
    assert "Bis dahin fehlen auch die Bereiche, die sie mitbringt." in page.one("#sink-other").text
    # The team's row: the gap with "Aufnehmen", the stale area with "Entfernen".
    wiki = page.one("[data-card=wiki]")
    assert "Die Wiki führt Bereiche, die dein Filter nicht enthält: homelab, kunden" in wiki.text
    take_in = form(wiki, "/settings/sinks/team/areas/take-in")
    assert fields(take_in) == {"areas": ["homelab", "kunden"]}
    assert take_in.one("button").text == "Aufnehmen"
    remove = form(wiki, "/settings/sinks/team/areas/remove")
    assert fields(remove) == {"areas": "alt"} and remove.one("button").text == "Entfernen"
    assert "Nicht mehr in der Liste: alt" in wiki.text
    # The bank keeps no area: the button says that its filter goes, and the note says so before
    # it.
    bank = form(page.one("[data-card=hindsight]"), "/settings/sinks/bank/areas/remove")
    assert fields(bank) == {"areas": "alt"}
    assert bank.one("button").text == "Entfernen (Filter fällt weg)"
    [goes] = [note for note in page.all("[data-note]")
              if "Danach nimmt das Ziel alle Bereiche." in note.text]
    assert bank.closest("[data-note]") is goes
    assert goes.text.index("Danach nimmt das Ziel alle Bereiche.") < goes.text.index("Entfernen")
    assert len(page.all("button", text="Entfernen (Filter fällt weg)")) == 1
    assert len(page.all("button", text="Aufnehmen")) == 1          # none at the home wiki
    # The filter boxes offer every area of the effective list.
    edit = page.one('[data-card=hindsight] input[name=original_name][value="bank"]').closest("form")
    boxes = [box["value"] for box in edit.all("input[type=checkbox][name=tags]")]
    assert {"homelab", "ai", "garden", "kunden"} <= set(boxes)


def _areas_state(page: Node) -> str:
    """The state line of the card "Bereiche"."""
    return page.one("[data-card=areas] [data-state]").text


def test_page_shows_the_error_of_the_effective_list(client, inst):
    # The own list is valid; the home wiki's makes the effective list invalid.
    _setup(inst, SOURCE + HOME, home="Not A Slug\n")
    page = _page(client)
    assert _areas_state(page) == "Liste einer Wiki ungültig"
    # The core's message in German, its reason as the core gives it.
    [error] = _warnings(page.one("[data-card=areas]"))
    assert error.startswith("Die Bereichsliste der Wiki „home“ (_meta/areas.txt) ist ungültig: ")
    assert "'Not A Slug' is not a lowercase slug" in error
    # The own list invalid: that is the list of the card itself.
    (inst.home / "areas.txt").write_text("Not A Slug\n", encoding="utf-8")
    assert _areas_state(_page(client)) == "Liste ungültig"


def _sink(code: str, name: str, why: str, left_out: str) -> Message:
    """The core's message on a wiki's area list (read_effective_areas)."""
    return Message(code, {"name": name, "file": "_meta/areas.txt", "why": why,
                          "left_out": left_out})


# The core's messages on the area lists, as read_effective_areas makes them.
SIDE_UNREADABLE = _sink("areas.sink.unreadable", "team", "No such file", "1")
SIDE_INVALID = _sink("areas.sink.invalid", "team", "x:1: duplicate area 'a'", "1")
HOME_UNREADABLE = _sink("areas.sink.unreadable", "team", "No such file", "")
HOME_INVALID = _sink("areas.sink.invalid", "home", "x:2: duplicate area 'b'", "")
NO_COPY = Message("areas.sink.no_copy", {"name": "team"})
OWN_INVALID = Message("areas.own.invalid", {"why": "x:1: no areas"})
OWN_UNREADABLE = Message("areas.own.unreadable", {"file": "/i/areas.txt",
                                                  "why": "Permission denied"})


@pytest.mark.parametrize("core, shown", [
    (SIDE_UNREADABLE, "Die Bereichsliste der Wiki „team“ (_meta/areas.txt) lässt sich nicht "
                      "lesen (No such file); ihre Bereiche fehlen in der Liste."),
    (SIDE_INVALID, "Die Bereichsliste der Wiki „team“ (_meta/areas.txt) ist ungültig: x:1: "
                   "duplicate area 'a'; ihre Bereiche fehlen in der Liste."),
    (HOME_UNREADABLE, "Die Bereichsliste der Wiki „team“ (_meta/areas.txt) lässt sich nicht "
                      "lesen (No such file)."),
    (HOME_INVALID, "Die Bereichsliste der Wiki „home“ (_meta/areas.txt) ist ungültig: x:2: "
                   "duplicate area 'b'."),
    (NO_COPY, None),
    (OWN_INVALID, "Die eigene Bereichsliste ist ungültig: x:1: no areas."),
    (OWN_UNREADABLE, "Die eigene Bereichsliste ('/i/areas.txt') lässt sich nicht lesen "
                     "(Permission denied)."),
    (None, None)])
def test_the_core_s_area_messages_in_german(app, core, shown):
    # The card "Bereiche" says the core's messages in German by their codes, the core's reason
    # (`why`) as it is, in English.
    with in_request(app, "de"):
        assert area_message(core) == shown


@pytest.mark.parametrize("core, shown", [
    (SIDE_UNREADABLE, "The area list of the wiki “team” (_meta/areas.txt) cannot be read (No "
                      "such file); its areas are left out of the list."),
    (SIDE_INVALID, "The area list of the wiki “team” (_meta/areas.txt) is invalid: x:1: "
                   "duplicate area 'a'; its areas are left out of the list."),
    (HOME_UNREADABLE, "The area list of the wiki “team” (_meta/areas.txt) cannot be read (No "
                      "such file)."),
    (HOME_INVALID, "The area list of the wiki “home” (_meta/areas.txt) is invalid: x:2: "
                   "duplicate area 'b'."),
    (NO_COPY, None),
    (OWN_INVALID, "Your area list is invalid: x:1: no areas."),
    (OWN_UNREADABLE, "Your area list ('/i/areas.txt') cannot be read (Permission denied)."),
    (None, None)])
def test_the_core_s_area_messages_in_english(app, core, shown):
    # The Areas card says the core's messages in English too, by their codes.
    with in_request(app, "en"):
        assert area_message(core) == shown


def test_the_card_knows_a_message_by_its_code_not_its_text(app, monkeypatch):
    # The core's English wording may change: the card's text follows the code alone.
    from spine import messages
    monkeypatch.setitem(messages.CODES, "areas.own.invalid", "reworded: {why}")
    with in_request(app, "de"):
        assert area_message(OWN_INVALID) == "Die eigene Bereichsliste ist ungültig: x:1: no areas."


def test_page_hides_the_content_of_a_symlinked_wiki_list(client, inst):
    # A colleague commits _meta/areas.txt -> a token file outside the working copy.
    token = inst.home / "wiki-token-team"
    token.write_text("c0ffee0123456789abcdef\nSecret Passphrase\n", encoding="utf-8")
    _setup(inst, SOURCE + HOME + TEAM + 'tags = ["ai"]\n', home="garden\n", team=None)
    (inst.home / "wikis" / "team" / "_meta" / "areas.txt").symlink_to(token)
    view = read_settings(inst)
    assert view.area_names == ("homelab", "ai", "garden")
    assert len(view.area_warnings) == 1 and "symbolic link" in view.area_warnings[0].text
    page = _raw(client)                         # nowhere in the markup, not just not shown
    assert "c0ffee0123456789abcdef" not in page and "Passphrase" not in page


def test_differing_hints_mark_the_own_list_by_position(client, inst):
    # A wiki sink may be named "own": only the first source is the instance's own list.
    own_wiki = '[[sink]]\nname = "own"\nprovider = "wiki"\nrepo = "wikis/own"\n'
    inst.config_path.write_text(SOURCE + HOME + own_wiki, encoding="utf-8")
    (inst.home / "areas.txt").write_text("homelab: servers, network\nai\n", encoding="utf-8")
    for name, text in (("home", "garden\n"), ("own", "homelab: company servers\n")):
        meta = inst.home / "wikis" / name / "_meta"
        meta.mkdir(parents=True)
        (meta / "areas.txt").write_text(text, encoding="utf-8")
    view = read_settings(inst)
    assert view.hint_conflicts == (
        ("homelab", ((None, "servers, network"), ("own", "company servers"))),)
    assert ("info", "„homelab“ ist verschieden beschrieben: eigene Liste: servers, network · "
                    "Wiki own: company servers") in notes(_page(client).one("[data-card=areas]"))
