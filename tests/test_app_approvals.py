"""spine_app: the page "Freigaben" (plan E2). It lists, per sink with approval = "manual", the
chats that wait for a decision (spine.approval_view, the SSOT read-only); a chat's page shows its
state for each of them and what one would get. It decides only by running `spine approve|reject …
--sink NAME` as a job (tests/app_fake_spine.py in place of `python -m spine`); the navigation
counts the open chats."""
import dataclasses
import json
import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

flask = pytest.importorskip("flask")

from spine import approval_view                                 # noqa: E402
from spine.approvals import ApprovalGate, ApprovalStore         # noqa: E402
from spine.cli import main                                      # noqa: E402
from spine.config import load_config                            # noqa: E402
from spine.log import EventLog                                  # noqa: E402
from spine.runlog import RunLog                                 # noqa: E402
from spine_app.i18n import catalog                              # noqa: E402
from spine_app.instance import open_instance                    # noqa: E402
from spine_app.queries import approvals as approvals_query      # noqa: E402
from spine_app.queries.approvals import read_approvals          # noqa: E402
from spine_app.web import approvals as approvals_web, chats as chats_web, summary_edit  # noqa: E402,E501
from spine_app.web.filters import local_time                    # noqa: E402
from spine_app.web.settings.sinks import NO_MANUAL_RENAME       # noqa: E402
from tests.enrich_helpers import put_enrichment                 # noqa: E402
from tests.helpers import ingest_copy, make_event, needs_git    # noqa: E402
from tests.wiki_helpers import init_repo                        # noqa: E402
from tests.app_helpers import (BASE, OWN, TIMEOUT, app, client,  # noqa: E402,F401
                               in_english, in_request, runner, secret, wait_until)
from tests.app_html import (UMLAUT, Node, disabled, english_page, fields, form,  # noqa: E402
                            is_open, notes, parse)

FIX = Path(__file__).parent / "fixtures" / "perplexity"
ING = "2026-06-06T00:00:00+00:00"
BASE_ID = "perplexity:bfaa551494dd34aa5b7b9c4364d8f952"   # "Wie kann ich aus Perplexity …"
LORA_ID = "perplexity:f5d5ca46716c5213da2bded301e96a09"   # "How Creating a LoRA …"
BASE_TITLE = "Wie kann ich aus Perplexity meine Chats exportieren?"
LORA_TITLE = "How Creating a LoRA for Image Generating AI Works"
REJECT_HINT = "Ablehnen: entfernt den Chat aus diesem Ziel; ändert er sich, wird er wieder gefragt"
# A radar sink cannot delete (`spine reject`: "a delivered copy stays").
RADAR_REJECT_HINT = ("Ablehnen: Radar kann nicht löschen, eine schon übertragene Kopie bleibt; "
                     "ändert sich der Chat, wird er wieder gefragt")

SOURCE = 'db = "spine.db"\n[[sources]]\npath = "chats"\nformat = "claude-chat"\n'
AUTO = ('\n[hindsight.main]\nurl = "http://h:1"\n'
        '[sinks.main]\nprovider = "hindsight"\nhindsight = "main"\nbank = "main"\n')
TEAM = ('\n[hindsight.team]\nurl = "http://h:1"\n[sinks.team]\n'
        'provider = "hindsight"\nhindsight = "team"\nbank = "team"\n'
        'approval = "manual"\n')
RADAR = ('\n[sinks.radar]\nprovider = "radar"\nbase_url = "http://r:1"\n'
         'bank = "r"\napproval = "manual"\n')
# The sinks of summaries (`wiki`fixture): the home wiki, a manual wiki copying it, a manual bank
# of summaries; [enrich] (a chat file is made from the enrichment).
HOME = ('\n[sinks.home]\nprovider = "wiki"\nrepo = "wikis/home"\n'
        'home = true\nmaintain_pages = false\n')
WIKI = '\n[sinks.wiki]\nprovider = "wiki"\nrepo = "wikis/team"\napproval = "manual"\n'
SUMMARY = ('\n[hindsight.summary]\nurl = "http://h:1"\n[sinks.summary]\n'
           'provider = "hindsight"\nhindsight = "summary"\nbank = "summary"\n'
           'content = "summary"\napproval = "manual"\n')
ENRICH = '\n[enrich]\nbase_url = "http://x"\nmodel = "m"\ntags = "tags.txt"\n'
SAVED = "Gespeichert. Ziele, die den Chat schon haben, bekommen den Text mit dem nächsten Lauf."
EDIT_HINT = "Gilt für jedes Ziel, das diesen Chat bekommt"
KEYED = ('\n[hindsight.keyed]\nurl = "http://h:1"\n'
         'token_file = "no-such-key"\n[sinks.keyed]\n'
         'provider = "hindsight"\nhindsight = "keyed"\nbank = "keyed"\n'
         'approval = "manual"\n')


@pytest.fixture
def inst(tmp_path):
    """An instance whose spine.toml has a source, an auto sink and the manual sink "team", and
    whose SSOT holds two chats (BASE_ID, LORA_ID), both open for "team"."""
    inst = open_instance(None, home=tmp_path / "inst")
    inst.config_path.write_text(SOURCE + AUTO + TEAM, encoding="utf-8")
    log = EventLog(inst.home / "spine.db")
    for name in ("Wie kann ich aus Perplexity meine Chats exportiere.md",
                 "How Creating a LoRA for Image Generating AI Works.md"):
        ingest_copy(FIX / name, source="perplexity", log=log, now=ING)
    log.close()
    return inst


def _config(inst, *sinks: str) -> None:
    inst.config_path.write_text(SOURCE + "".join(sinks), encoding="utf-8")


def _get(client, path="/approvals", **query) -> str:
    """The page as served (for the tests of escaping and scripts, which are about the markup)."""
    response = client.get(f"{BASE}{path}", query_string=query)
    assert response.status_code == 200, response.status_code
    return response.get_data(as_text=True)


def _page(client, path="/approvals", **query) -> Node:
    return parse(_get(client, path, **query))


def _card(page: Node, name: str) -> Node:
    """The card of the sink `name` on the approvals page."""
    return page.one(f"[data-sink={name}]")


def _nav(page: Node) -> Node:
    return page.one("nav")


def _item(page: Node) -> Node:
    """The navigation's item "Freigaben"."""
    return _nav(page).one('a[href="/approvals"]')


def _ids(card: Node) -> list[str]:
    """The chats a card lists, in their order."""
    return [row["data-chat"] for row in card.all("[data-chat]")]


def _row(card: Node, document_id: str) -> Node:
    return card.one(f'[data-chat="{document_id}"]')


def _states(card: Node) -> list[str]:
    """The status of each chat a card lists, in their order."""
    return [row.one("[data-state]").text for row in card.all("[data-chat]")]


def _note(node: Node, part: str) -> tuple[str, str]:
    """The one message in `node` whose text holds `part`: (kind, text)."""
    [found] = [(kind, text) for kind, text in notes(node) if part in text]
    return found


def _decide(inst, document_id, decision, sink="team"):
    db = inst.home / "spine.db"
    log, store = EventLog(db), ApprovalStore(db)
    try:
        ApprovalGate(log, store, sink).decide(document_id, decision, "2026-11-15T00:00:00+00:00")
    finally:
        store.close()
        log.close()


def _dump(db) -> list[str]:
    con = sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        return list(con.iterdump())
    finally:
        con.close()


def _scenario(inst, *entries) -> None:
    (inst.home / "fake.json").write_text(json.dumps(list(entries)), encoding="utf-8")


# --- the navigation ---------------------------------------------------------------------------

def test_the_navigation_counts_the_open_chats_of_the_manual_sinks(client, inst):
    for path in ("/", "/settings/sinks", "/approvals"):
        item = _item(_page(client, path))
        assert "Freigaben" in item.text and item.chips == ["2"]
        assert item.one("[data-chip]")["title"] == "2 Freigaben offen"
        # the approvals page marks its own item, the others do not
        assert (item.get("aria-current") == "page") == (path == "/approvals"), path
    _decide(inst, BASE_ID, "approved")
    assert _item(_page(client, "/")).chips == ["1"]
    _decide(inst, LORA_ID, "rejected")
    assert _item(_page(client, "/")).chips == []            # nothing open: no number


def test_the_navigation_sums_the_counts_and_leaves_out_a_sink_that_cannot_be_counted(client,
                                                                                     inst):
    # radar has both chats open, keyed cannot be built (its key file is missing): its message
    # stands on the page, not in the navigation.
    _config(inst, TEAM, RADAR, KEYED)
    _decide(inst, BASE_ID, "approved")                  # for team only
    page = _page(client)
    assert _item(page).chips == ["3"]
    card = _card(page, "keyed")
    message = (f"sink 'keyed': the token file {str(inst.home / 'no-such-key')!r} cannot be read "
               f"(No such file or directory)")
    assert notes(card) == [("warn", message)]
    assert card.all("input[type=checkbox]") == [] and "Ausgewählte freigeben" not in card.text
    assert "keyed" not in _nav(page).text


def test_a_sink_s_coded_error_shows_in_the_page_language(client, inst):
    # A manual wiki without its working copy: the core's coded message (wiki.no_working_copy,
    # after `sink 'wiki': `) in the page's language; the card names the sink.
    (inst.home / "tags.txt").write_text("ai\n", encoding="utf-8")
    (inst.home / "wikis" / "home").mkdir(parents=True)
    _config(inst, HOME, WIKI, ENRICH)
    repo = inst.home / "wikis" / "team"
    [(kind, text)] = notes(_card(_page(client), "wiki"))
    assert (kind, text) == ("warn", f"Die Arbeitskopie des Wikis unter {repo} fehlt (spine wiki "
                                    f"init ausführen)")
    # The chat's page: the sink's state and its preview say the same.
    german = f"Die Arbeitskopie des Wikis unter {repo} fehlt (spine wiki init ausführen)"
    chat = _page(client, "/chats/chat", id=BASE_ID, sink="wiki")
    assert chat.text.count(german) == 2
    # The preview of a deletion names the sink that cannot be reached, and why.
    response = client.post(f"{BASE}/chats/delete", data={"id": [BASE_ID]}, headers=OWN)
    assert german in parse(response.get_data(as_text=True)).text
    page = english_page(in_english(client).get(f"{BASE}/approvals"))
    assert notes(_card(page, "wiki")) == [
        ("warn", f"wiki repo {repo} does not exist (run spine wiki init)")]


def test_a_summary_sink_names_the_home_wiki_it_lacks(client, inst):
    # The home wiki of a summary sink has no working copy: the card says it is the home wiki
    # this sink copies from (sink.home.no_working_copy), in German and in English.
    (inst.home / "tags.txt").write_text("ai\n", encoding="utf-8")
    _config(inst, HOME, SUMMARY, ENRICH)
    repo = inst.home / "wikis" / "home"
    german = (f"Das Home-Wiki „home“, von dem dieses Ziel kopiert, hat keine Arbeitskopie "
              f"unter {repo} (spine wiki init ausführen)")
    english = (f"the home wiki 'home' this sink copies from has no working copy at {repo} (run "
               f"spine wiki init)")
    assert notes(_card(_page(client), "summary")) == [("warn", german)]
    # A deletion never reads the home wiki for another sink (wiring.sink_for): the delete page
    # has the summary sink reachable, and only the home wiki itself (its own repo) not, in
    # German.
    response = client.post(f"{BASE}/chats/delete", data={"id": [BASE_ID]}, headers=OWN)
    targets = parse(response.get_data(as_text=True)).one("[data-card=targets]").text
    assert "summary löscht den Chat" in targets
    assert (f"home nicht erreichbar: Die Arbeitskopie des Wikis unter {repo} fehlt (spine wiki "
            f"init ausführen)") in targets
    page = english_page(in_english(client).get(f"{BASE}/approvals"))
    assert notes(_card(page, "summary")) == [("warn", english)]
    # Another reason of the core's check (no git work tree): its words, after the home wiki's
    # (the client is English now).
    repo.mkdir(parents=True)
    [(kind, text)] = notes(_card(_page(client), "summary"))
    assert kind == "warn" and text == (
        f"the home wiki 'home' this sink copies from cannot be used: wiki repo {repo} is not a "
        f"git work tree (git init or clone it first)")


def test_without_a_manual_sink_or_a_valid_config_there_is_no_navigation_item(client, inst):
    _config(inst, AUTO)
    for path in ("/", "/settings/sinks"):
        assert _page(client, path).all('a[href^="/approvals"]') == [], path
    page = _page(client)                                # the page itself says why it is empty
    kind, text = _note(page, "Kein Ziel hat „Freigabe: durch mich“")
    assert kind == "info"
    assert "Ein Wiki oder eine Bank mit „Freigabe: durch mich (nur freigegebene)“" in text
    note = page.one("[data-note=info]")
    assert [a["href"] for a in note.all("a")] == [                  # each opens its card
        "/settings/sinks?open=wiki#wiki", "/settings/sinks?open=hindsight#hindsight"]
    inst.config_path.write_text(SOURCE + TEAM + "aproval = 1\n", encoding="utf-8")   # rejected
    assert _page(client, "/settings/sinks").all('a[href^="/approvals"]') == []


def test_the_setting_is_named_in_the_words_of_the_form(client, inst):
    # One voice: where a text names the setting, it says it as the form does, „Freigabe: durch
    # mich“; never "Freigabe durch mich" or "Freigabe durch dich".
    pages = {"approvals": _get(client), "settings": _get(client, "/settings/sinks"),
             "rename": catalog("de").t(NO_MANUAL_RENAME)}
    _config(inst, AUTO)
    pages["empty"] = _get(client)
    for name, text in pages.items():
        assert "Freigabe durch" not in text and "Freigabe: durch mich" in text, name


def test_the_setting_is_named_in_the_words_of_the_form_in_english(client, inst):
    # The same in English: “Approval: by me”, the form's label and the start of its option.
    client = in_english(client)
    settings = _get(client, "/settings/sinks")
    pages = {"approvals": _get(client), "settings": settings, "chats": _get(client, "/chats"),
             "rename": catalog("en").t(NO_MANUAL_RENAME)}
    _config(inst, AUTO)
    pages["empty"] = _get(client)
    for name, text in pages.items():
        assert "Approval: by me" in text, name
    # The empty page quotes the whole option, as the form shows it.
    select = form(parse(settings), "/settings/wiki").one("select[name=approval]")
    assert select.closest("label").text.startswith("Approval ")
    assert select.one("option[value=manual]").text == "by me (approved chats only)"
    assert "“Approval: by me (approved chats only)”" in parse(pages["empty"]).text


def test_counts_that_fail_hide_the_item_and_break_no_page(client, inst, monkeypatch, caplog):
    # An error the counts do not expect (a bug, say) is logged; the item is hidden, and the
    # overview and the settings, which show the counts in the navigation and the chips, load.
    def broken(*args, **kwargs):
        raise RuntimeError("counting broke")
    monkeypatch.setattr(approvals_web, "read_approvals", broken)
    for path in ("/", "/settings/sinks"):
        assert _nav(_page(client, path)).all('a[href="/approvals"]') == [], path
    assert "counting broke" in caplog.text


def test_the_navigation_reads_the_counts_once_per_page_load(client, inst, monkeypatch):
    calls = []
    real = approval_view.open_counts
    monkeypatch.setattr(approvals_query, "open_counts",
                        lambda *a, **kw: calls.append(1) or real(*a, **kw))
    for path in ("/", "/settings/sinks", "/approvals"):
        calls.clear()
        _get(client, path)
        assert len(calls) == 1, path
    calls.clear()
    assert client.get(f"{BASE}/run").status_code == 200    # the run panel's poll: no count
    assert calls == []


def _sink_row(page: Node, name: str) -> Node:
    """The row of the sink `name` (its name and chips) on the overview or the settings page."""
    return page.one(f"[data-card=sinks] [data-sink={name}], [data-card=wiki] [data-sink={name}], "
                    f"[data-card=hindsight] [data-sink={name}]")


def _approvals_chip(row: Node) -> Node:
    """The chip of a manual sink's row that links to the approvals page."""
    return row.one('a[data-chip][href^="/approvals"]')


def test_the_sinks_show_their_open_approvals_where_they_are_listed(client, inst):
    # The overview's targets and the settings' banks: an auto sink takes every chat, a manual
    # one the approved ones, with the chats open now (not the last run's), a link to the page.
    for path in ("/", "/settings/sinks"):
        page = _page(client, path)
        assert "alle Chats" in _sink_row(page, "main").chips
        team = _sink_row(page, "team")
        assert _approvals_chip(team).text == "nur freigegebene · 2 Freigaben offen"
        assert _approvals_chip(team)["href"] == "/approvals#sink-team"     # at its card
        assert "alle Chats" not in team.chips
    _decide(inst, BASE_ID, "approved")
    team = _sink_row(_page(client, "/"), "team")
    assert _approvals_chip(team).text == "nur freigegebene · 1 Freigabe offen"


def test_a_sink_whose_approvals_cannot_be_counted_says_why_in_its_chip(client, inst):
    _config(inst, TEAM, KEYED)
    message = (f"sink 'keyed': the token file {str(inst.home / 'no-such-key')!r} cannot be read "
               f"(No such file or directory)")
    for path in ("/", "/settings/sinks"):
        chip = _approvals_chip(_sink_row(_page(client, path), "keyed"))
        assert (chip.text, chip["title"]) == ("nur freigegebene", message), path
    # The database cannot be read: its message, for every manual sink.
    (inst.home / "spine.db").write_bytes(b"no database " * 100)
    chip = _approvals_chip(_sink_row(_page(client, "/"), "team"))
    assert (chip.text, chip["title"]) == ("nur freigegebene", "file is not a database")


def test_without_counts_the_chip_has_no_number_and_no_link(client, inst):
    # The settings show a spine.toml the core rejects: the approvals cannot be counted then, and
    # their page would send back to the settings.
    inst.config_path.write_text(SOURCE + TEAM + "aproval = 1\n", encoding="utf-8")
    team = _sink_row(_page(client, "/settings/sinks"), "team")
    assert "nur freigegebene" in team.chips and team.all('[href^="/approvals"]') == []


def test_open_of_gives_the_count_or_why_not(inst):
    _config(inst, AUTO, TEAM, KEYED)
    view = read_approvals(inst.config_path, with_chats=False)
    assert view.open_of("team") == 2
    assert view.open_of("keyed").startswith("sink 'keyed': the token file")
    assert view.open_of("main") is None and view.open_of("gone") is None    # no manual sink
    (inst.home / "spine.db").write_bytes(b"no database " * 100)
    view = read_approvals(inst.config_path, with_chats=False)
    assert view.open_of("team") == "file is not a database"
    (inst.home / "spine.db").unlink()
    assert read_approvals(inst.config_path, with_chats=False).open_of("team") == 0


# --- the list -----------------------------------------------------------------------------------

def test_the_page_lists_the_open_chats_of_each_manual_sink(client, inst):
    _config(inst, AUTO, TEAM, RADAR)
    _decide(inst, LORA_ID, "approved", sink="radar")
    page = _page(client)
    assert page.one("h2").text == "Freigaben"
    # an auto sink takes no approvals; the cards stand in spine.toml's order
    assert [card["data-sink"] for card in page.all("[data-sink]")] == ["team", "radar"]
    team = _card(page, "team")
    assert _head(team).one("h3").text == "team"
    assert _head(team).chips == ["Hindsight", "2 Freigaben offen"]
    # newest activity first (equal times: by document_id), as `spine approvals` lists them
    assert _ids(team) == [BASE_ID, LORA_ID]
    box = _row(team, BASE_ID).one("input[type=checkbox]")
    assert (box["name"], box["value"]) == ("id", BASE_ID)
    for document_id, title in ((BASE_ID, BASE_TITLE), (LORA_ID, LORA_TITLE)):
        row = _row(team, document_id)
        assert title in row.text and "Perplexity" in row.text and local_time(ING, "de") in row.text
    assert _states(team) == ["neu", "neu"]
    link = _row(team, BASE_ID).one("a", text="Ansehen")
    assert link["href"] == f"/chats/chat?id={BASE_ID}&sink=team"
    # The title opens the chat as well: on a narrow window "Ansehen" may lie off screen.
    assert _row(team, BASE_ID).one("td.title a", text=BASE_TITLE)["href"] == link["href"]
    radar = _card(page, "radar")
    assert _head(radar).chips == ["Radar", "1 Freigabe offen"]
    assert _ids(radar) == [BASE_ID]


def _enrich_titles(inst, **titles) -> None:
    """Store an enrichment of each chat of `titles` ({document_id: title}); the sinks take no
    [enrich], so the chats stay listed."""
    db = inst.home / "spine.db"
    log = EventLog(db)
    try:
        for document_id, title in titles.items():
            put_enrichment(db, log, document_id, title=title)
    finally:
        log.close()


def _top(page: Node) -> list[str]:
    """The titles that head a chat's page, in their order: its own (the h2), its enrichment's."""
    return [title.text for title in page.all("h2, [data-sub]")]


def test_list_and_chat_show_the_own_title_and_the_enrichment_title(client, inst):
    # The own title (the one claude.ai or Claude Code show) first, the enrichment's below it;
    # an enrichment title equal to the own one is not shown twice.
    _enrich_titles(inst, **{BASE_ID: "Perplexity-Export einrichten", LORA_ID: LORA_TITLE})
    team = _card(_page(client), "team")
    base = _row(team, BASE_ID)
    assert base.one("[data-sub]").text == "Perplexity-Export einrichten"
    assert base.text.index(BASE_TITLE) < base.text.index("Perplexity-Export einrichten")
    lora = _row(team, LORA_ID)
    assert lora.text.count(LORA_TITLE) == 1 and lora.all("[data-sub]") == []
    assert base.one("input[type=checkbox]")["aria-label"] == f"Auswählen: {BASE_TITLE}"
    chat = _page(client, "/chats/chat", id=BASE_ID, sink="team")
    assert _top(chat) == [BASE_TITLE, "Perplexity-Export einrichten"]
    assert _top(_page(client, "/chats/chat", id=LORA_ID, sink="team")) == [LORA_TITLE]


def test_without_an_enrichment_a_chat_shows_its_own_title_alone(client, inst):
    assert _card(_page(client), "team").all("[data-sub]") == []
    assert _top(_page(client, "/chats/chat", id=BASE_ID, sink="team")) == [BASE_TITLE]


def test_a_changed_chat_is_named(client, inst):
    _decide(inst, BASE_ID, "approved")
    log = EventLog(inst.home / "spine.db")
    ingest_copy(FIX / "Wie kann ich aus Perplexity meine Chats exportiere-2.md",
                source="perplexity", log=log, now=ING)                  # BASE_ID grew
    log.close()
    assert sorted(_states(_card(_page(client), "team"))) == ["geändert", "neu"]


def test_the_filter_and_the_decided_chats(client, inst):
    _decide(inst, BASE_ID, "approved")
    team = _card(_page(client), "team")
    assert _ids(team) == [LORA_ID] and "1 Freigabe offen" in _head(team).chips
    team = _card(_page(client, all="1"), "team")
    assert BASE_ID in _ids(team) and _row(team, BASE_ID).one("[data-state]").text == "freigegeben"
    assert "1 Freigabe offen" in _head(team).chips          # the count stays the open ones
    team = _card(_page(client, match="lora", all="1"), "team")
    assert _ids(team) == [LORA_ID]
    page = _page(client, match="nichts davon")
    assert "Kein Chat passt zu diesem Filter." in _card(page, "team").text
    # the form keeps what was asked
    raw = _get(client, match="lo<ra", all="1")
    assert fields(form(parse(raw), "/approvals")) == {"match": "lo<ra", "all": "1"}
    assert 'value="lo&lt;ra"' in raw                                    # escaped


def test_without_open_chats_the_card_says_so(client, inst):
    _decide(inst, BASE_ID, "approved")
    _decide(inst, LORA_ID, "rejected")
    team = _card(_page(client), "team")
    assert "Keine offenen Chats." in team.text and team.all("input[type=checkbox]") == []


def test_a_card_lists_at_most_max_rows_and_points_to_the_filter(client, inst, monkeypatch):
    monkeypatch.setattr(approvals_query, "MAX_ROWS", 1)
    team = _card(_page(client), "team")
    assert len(team.all("input[type=checkbox]")) == 1 and _ids(team) == [BASE_ID]
    assert notes(team) == [
        ("info", "2 Chats: Die Tabelle zeigt die neuesten 1. Der Filter grenzt sie ein.")]
    assert "2 Freigaben offen" in _head(team).chips
    team = _card(_page(client, match="lora"), "team")
    assert "Die Tabelle zeigt" not in team.text


def test_max_rows_is_200():
    assert approvals_query.MAX_ROWS == 200


def test_the_help_says_what_an_approval_binds(client, inst):
    help_ = _page(client).one("[data-help]")
    for part in ("für seine Inhalte", "Wächst der Chat", "wird er wieder gefragt",
                 "korrigierte Zusammenfassung", "ohne neue Freigabe", "nächste Lauf",
                 "Korrigieren geht auf „Ansehen“, vor oder nach der Freigabe"):
        assert part in help_.text
    # One paragraph shows (what an approval does); how it binds folds below it, closed.
    more = help_.one("details")
    assert more.one("summary").text == "Wie Freigaben funktionieren" and not is_open(more)
    assert "nur die Chats, die du hier freigibst" not in more.text
    assert "Wächst der Chat" in more.text
    assert (help_.text.index("nur die Chats, die du hier freigibst")
            < help_.text.index("Wie Freigaben funktionieren"))


def _read_everything(client) -> None:
    """Every page that reads approvals; each must show what it read, not an error of the SSOT."""
    page = _page(client)
    assert BASE_ID in _ids(_card(page, "team")) and "lässt sich nicht lesen" not in page.text
    assert LORA_ID in _ids(_card(_page(client, all="1", match="lora"), "team"))
    _page(client, "/chats/chat", id=BASE_ID, sink="team").one("pre#preview")
    assert _item(_page(client, "/")).chips == ["2"]


def test_the_page_reads_the_ssot_read_only(client, inst):
    # The SSOT of the fixture has the events tables only: a store that is not read-only would
    # create its table (approvals, enrichments).
    db = inst.home / "spine.db"
    before = _dump(db)
    _read_everything(client)
    assert _dump(db) == before
    writer = sqlite3.connect(db)
    writer.execute("BEGIN IMMEDIATE")                   # a CLI run writing meanwhile
    try:
        _read_everything(client)
    finally:
        writer.rollback()
        writer.close()
    assert _dump(db) == before


def test_a_config_the_core_rejects_sends_to_the_settings(client, inst):
    inst.config_path.write_text(SOURCE + TEAM + "aproval = 1\n", encoding="utf-8")
    for path in ("/approvals", f"/chats/chat?id={BASE_ID}&sink=team"):
        response = client.get(f"{BASE}{path}")
        assert response.status_code == 303 and response.headers["Location"] == "/settings"


def test_without_a_database_the_page_says_so(client, inst):
    (inst.home / "spine.db").unlink()
    page = _page(client)
    assert _note(page, "Noch keine Daten eingelesen")[0] == "info"
    assert "0 Freigaben offen" in _head(_card(page, "team")).chips
    assert _item(page).chips == []
    assert not (inst.home / "spine.db").exists()        # reading never creates it


def test_a_database_without_chats_counts_none(client, inst):
    (inst.home / "spine.db").unlink()
    RunLog(inst.home / "spine.db").close()              # a first run that failed early
    page = _page(client)
    assert "0 Freigaben offen" in _head(_card(page, "team")).chips
    assert "Keine offenen Chats." in page.text and "lässt sich nicht lesen" not in page.text
    assert _card(_page(client, all="1"), "team").one(".d").text == "Keine Chats."


def test_a_database_that_cannot_be_read_is_shown(client, inst):
    (inst.home / "spine.db").write_bytes(b"no database " * 100)
    page = _page(client)
    kind, text = _note(page, "Die Datenbank lässt sich nicht lesen")
    assert kind == "warn" and "file is not a database" in text
    assert _item(page).chips == []                      # the item stays, without a number
    _item(_page(client, "/settings/sinks"))                   # every other page still loads


def test_read_approvals_gives_the_manual_sinks_with_their_chats(inst):
    _config(inst, AUTO, TEAM, KEYED)
    view = read_approvals(inst.config_path)
    assert [s.name for s in view.sinks] == ["team", "keyed"]
    team, keyed = view.sinks
    assert team.open == 2 and [c.document_id for c in team.chats] == [BASE_ID, LORA_ID]
    assert team.listed == 2 and team.error is None
    assert keyed.open is None and keyed.error.startswith("sink 'keyed': the token file")
    assert view.total == 2
    counted = read_approvals(inst.config_path, with_chats=False)
    assert [s.open for s in counted.sinks] == [2, None] and counted.sinks[0].chats == ()


# --- folding ---------------------------------------------------------------------------------

def _fold(card: Node) -> Node:
    """The card's fold (its <details>)."""
    return card.one("details")


def _head(card: Node) -> Node:
    """The card's head: its <summary>, the part a folded card still shows."""
    return card.one("summary")


def test_a_card_with_open_chats_is_open(client, inst):
    team = _card(_page(client), "team")
    assert is_open(_fold(team))
    head = _head(team)
    assert head.one("h3").text == "team" and "2 Freigaben offen" in head.chips


def test_a_card_without_open_chats_is_folded_and_its_head_says_so(client, inst):
    _decide(inst, BASE_ID, "approved")
    _decide(inst, LORA_ID, "rejected")
    team = _card(_page(client), "team")
    assert not is_open(_fold(team))
    head = _head(team)
    assert head.one("h3").text == "team" and head.chips == ["Hindsight", "0 Freigaben offen"]
    # a summary holds a heading and phrasing content only
    assert head.all("div, p, section, table, form, ul") == []


def test_a_card_that_cannot_be_built_is_open(client, inst):
    _config(inst, TEAM, KEYED)
    keyed = _card(_page(client), "keyed")
    assert is_open(_fold(keyed))
    assert _note(keyed, "the token file")[0] == "warn"


def test_a_filter_opens_every_card(client, inst):
    # With a filter (or "auch entschiedene zeigen") the answer stands in every card, also "Kein
    # Chat passt zu diesem Filter." in a card whose chats are all decided.
    _decide(inst, BASE_ID, "approved")
    _decide(inst, LORA_ID, "rejected")
    assert is_open(_fold(_card(_page(client, all="1"), "team")))
    team = _card(_page(client, match="nichts davon"), "team")
    assert is_open(_fold(team))
    assert "Kein Chat passt zu diesem Filter." in team.text


# --- one chat's page: its state for each manual sink, what one would get --------------------------

def _decide_form(page: Node, sink: str = "team") -> Node:
    """The form of a chat's page that decides it for the sink `sink` (its buttons post to
    approve or reject)."""
    return form(_target(page, sink), "/approvals/approve")


def _target(page: Node, sink: str) -> Node:
    """The row of the manual sink `sink` in a chat's box "Freigaben"."""
    return page.one("[data-card=targets]").one(f"[data-sink={sink}]")


def test_a_chat_shows_exactly_what_the_sink_would_get(client, inst):
    texts = approval_view.preview(load_config(inst.config_path), "team", inst.home / "spine.db",
                                  BASE_ID)
    page = _page(client, "/chats/chat", id=BASE_ID, sink="team")
    assert page.one("pre#preview").raw_text == "\n".join(texts)
    preview = page.one("[data-card=preview]")
    assert preview.one("h3").text == "Das bekäme team"
    copy = preview.one("button", text="Kopieren")
    assert (copy["type"], copy["data-copy"]) == ("button", "preview")
    assert _top(page) == [BASE_TITLE]
    assert _target(page, "team").one("[data-state]").text == "neu"
    decide = _decide_form(page)
    assert fields(decide) == {"sink": "team", "id": BASE_ID, "back": "chat"}
    assert decide.one("button", text="Freigeben")["formaction"] == "/approvals/approve"
    assert decide.one("button", text="Ablehnen")["formaction"] == "/approvals/reject"
    assert REJECT_HINT in page.text
    # back to the sink's card on the list, or to the chats
    page.one('a[href="/approvals#sink-team"]', text="Zurück zu den Freigaben")
    page.one('a[href="/chats"]', text="Zurück zu den Chats")


def test_a_chats_page_shows_its_state_for_every_manual_sink(client, inst):
    # Each manual sink in spine.toml's order, with "Vorschau" (the one shown marked); an auto
    # sink takes no approvals. Without ?sink= there is no preview.
    _config(inst, AUTO, TEAM, RADAR)
    _decide(inst, BASE_ID, "approved", sink="radar")
    page = _page(client, "/chats/chat", id=BASE_ID)
    targets = page.one("[data-card=targets]")
    assert [row["data-sink"] for row in targets.all("[data-sink]")] == ["team", "radar"]
    assert _target(page, "radar").one("[data-state]").text == "freigegeben"
    assert _target(page, "radar").chips == ["Radar"]
    link = _target(page, "team").one("a", text="Vorschau")
    assert link["href"] == f"/chats/chat?id={BASE_ID}&sink=team#preview-card"
    assert not link.has("aria-current")
    assert page.all("[data-card=preview]") == []
    page = _page(client, "/chats/chat", id=BASE_ID, sink="radar")
    assert _target(page, "radar").one("a", text="Vorschau")["aria-current"] == "true"
    assert page.one("[data-card=preview]").one("h3").text == "Das bekäme radar"
    # without a manual sink, no box
    _config(inst, AUTO)
    assert _page(client, "/chats/chat", id=BASE_ID).all("[data-card=targets]") == []


def test_titles_and_texts_of_chats_are_escaped(client, inst):
    # A chat's title and text are the chat's: shown as text on the list and the chat's page.
    # So is the title of its enrichment.
    title, text = "<script>alert(1)</script> Q&A", "<script>alert(2)</script> Tom & Jerry"
    log = EventLog(inst.home / "spine.db")
    try:
        log.append([make_event("perplexity:evil", text, meta={"title": title})])
    finally:
        log.close()
    _enrich_titles(inst, **{"perplexity:evil": "<script>alert(3)</script> R&D"})
    listed = _get(client)
    chat = _get(client, "/chats/chat", id="perplexity:evil", sink="team")
    for page in (listed, chat):
        assert "&lt;script&gt;alert(1)&lt;/script&gt; Q&amp;A" in page
        assert "&lt;script&gt;alert(3)&lt;/script&gt; R&amp;D" in page
        assert "<script>alert" not in page and "Q&A" not in page and "R&D" not in page
    assert "&lt;script&gt;alert(2)&lt;/script&gt; Tom &amp; Jerry" in chat
    assert "Tom & Jerry" not in chat
    # and the user reads them as they were written
    row = _row(_card(parse(listed), "team"), "perplexity:evil")
    assert title in row.text and "<script>alert(3)</script> R&D" in row.text
    assert text in parse(chat).one("pre#preview").raw_text


def test_a_preview_of_an_unknown_sink_or_of_an_unknown_chat_is_not_shown(client, inst):
    # The chat's page stands; where the preview would be, the core's message says why not.
    for sink in ("main", "nope"):
        page = _page(client, "/chats/chat", id=BASE_ID, sink=sink)
        assert _note(page, "Diesen Chat gibt es für dieses Ziel nicht")[0] == "warn", sink
        assert page.all("pre#preview") == [] and _top(page) == [BASE_TITLE]
    for query in ({"sink": "team", "id": "perplexity:nope"}, {"sink": "team"}, {}):
        response = client.get(f"{BASE}/chats/chat", query_string=query)
        assert response.status_code == 404, query
        page = parse(response.get_data(as_text=True))
        assert _note(page, "Diesen Chat gibt es nicht")[0] == "warn", query


def test_a_chat_of_a_sink_that_cannot_be_built_shows_why(client, inst):
    _config(inst, KEYED)
    page = _page(client, "/chats/chat", id=BASE_ID, sink="keyed")
    kind, text = _note(page, "Was das Ziel bekäme, lässt sich nicht zeigen")
    assert kind == "warn" and "sink 'keyed': the token file" in text
    assert page.all("pre#preview") == [] and page.all("[formaction]") == []
    keyed = _target(page, "keyed")                      # its row says why as well
    assert keyed.one("[data-state]").text == "lässt sich nicht lesen"
    assert _note(keyed, "the token file")[0] == "warn"


def test_a_chat_that_is_not_listed_has_no_buttons(client, inst):
    # With [enrich] and no enrichment the chat waits: it is shown, but not offered to decide.
    (inst.home / "tags.txt").write_text("ai\n", encoding="utf-8")
    inst.config_path.write_text(SOURCE + TEAM + '\n[enrich]\nbase_url = "http://x"\n'
                                'model = "m"\ntags = "tags.txt"\n', encoding="utf-8")
    page = _page(client, "/chats/chat", id=BASE_ID, sink="team")
    assert "(not summarized yet)" in page.one("pre#preview").raw_text
    assert page.all("[formaction]") == []
    assert _target(page, "team").one("[data-state]").text == "steht nicht zur Freigabe an"
    assert _note(page, "Das Ziel hält den Chat noch zurück (noch ohne Zusammenfassung")[0] == "info"


# --- deciding: a job of `spine approve|reject` ---------------------------------------------------

def test_approve_runs_spine_approve_as_a_job(client, inst, runner):
    response = client.post(f"{BASE}/approvals/approve", headers=OWN,
                           data={"sink": "team", "id": [LORA_ID, BASE_ID, LORA_ID]})
    assert response.status_code == 303 and response.headers["Location"] == "/approvals"
    job = runner.current()
    assert job is not None and job.title == "Freigeben: team"
    assert job.wait(TIMEOUT)
    argv = ("approve", LORA_ID, BASE_ID, "--sink", "team")
    assert [step.argv for step in job.steps] == [argv]
    # The real CLI takes that argv (the app adds --config): it approves both chats.
    assert main([*argv, "--config", str(inst.config_path)]) == 0
    team = _card(_page(client, all="1"), "team")
    assert _states(team) == ["freigegeben", "freigegeben"]
    assert "0 Freigaben offen" in _head(team).chips


def test_reject_runs_spine_reject_as_a_job(client, inst, runner, capsys):
    _config(inst, RADAR)
    response = client.post(f"{BASE}/approvals/reject", headers=OWN,
                           data={"sink": "radar", "id": BASE_ID})
    assert response.status_code == 303 and response.headers["Location"] == "/approvals"
    job = runner.current()
    assert job.title == "Ablehnen: radar" and job.wait(TIMEOUT)
    argv = ("reject", BASE_ID, "--sink", "radar")
    assert [step.argv for step in job.steps] == [argv]
    assert main([*argv, "--config", str(inst.config_path)]) == 0
    assert "radar cannot delete" in capsys.readouterr().out
    radar = _card(_page(client, all="1"), "radar")
    assert _row(radar, BASE_ID).one("[data-state]").text == "abgelehnt"
    assert "1 Freigabe offen" in _head(radar).chips


def test_the_page_shows_the_job_and_returns_to_itself(client, inst, runner):
    _scenario(inst, {"lines": ["approved x"], "wait_for": "go"})
    client.post(f"{BASE}/approvals/approve", headers=OWN, data={"sink": "team", "id": BASE_ID})
    job = runner.current()
    wait_until(lambda: "waiting" in job.tail(100))
    page = _page(client)
    run = page.one("#run")
    assert run["hx-get"] == "/run?back=approvals" and "approved x" in run.text
    team = _card(page, "team")
    # locked while a job runs, like "Prüfen"
    approve = team.one("button", text="Ausgewählte freigeben")
    reject = team.one("button", text="Ausgewählte ablehnen")
    assert approve["formaction"] == "/approvals/approve" and disabled(approve)
    assert reject["formaction"] == "/approvals/reject" and disabled(reject)
    chat = _page(client, "/chats/chat", id=BASE_ID, sink="team")
    assert disabled(_decide_form(chat).one("button", text="Freigeben"))
    # The chat's page shows the panel as well, and it returns to that chat with its preview.
    back = f"/chats/chat?id={BASE_ID}&sink=team"
    assert chat.one("#run")["hx-get"] == f"/run?back=chat&id={BASE_ID}&sink=team"
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    response = client.get(f"{BASE}/run", query_string={"back": "approvals"})
    assert response.headers["HX-Redirect"] == "/approvals"
    response = client.get(f"{BASE}/run", query_string={"back": "chat", "id": BASE_ID,
                                                       "sink": "team"})
    assert response.headers["HX-Redirect"] == back
    response = client.post(f"{BASE}/run/cancel", data={"back": "approvals"}, headers=OWN)
    assert response.headers["Location"] == "/approvals"
    team = _card(_page(client), "team")
    assert not disabled(team.one("button", text="Ausgewählte freigeben"))
    assert not disabled(team.one("button", text="Ausgewählte ablehnen"))


@pytest.mark.parametrize("data, code", [
    ({"sink": "team"}, "none"),
    ({"sink": "team", "id": ["perplexity:nope"]}, "stale"),
    ({"sink": "team", "id": [BASE_ID, "--all"]}, "stale"),
    ({"sink": "main", "id": [BASE_ID]}, "stale"),
    ({"sink": "nope", "id": [BASE_ID]}, "stale"),
    ({"id": [BASE_ID]}, "stale"),
])
def test_only_chats_the_sink_lists_are_decided(client, inst, runner, data, code):
    before = _dump(inst.home / "spine.db")
    for path in ("/approvals/approve", "/approvals/reject"):
        response = client.post(f"{BASE}{path}", headers=OWN, data=data)
        assert response.status_code == 303
        assert response.headers["Location"] == f"/approvals?error={code}"
    assert runner.current() is None
    assert _dump(inst.home / "spine.db") == before      # checking the ids reads read-only


def test_deciding_on_a_chats_page_returns_there(client, inst, runner):
    page = _page(client, "/chats/chat", id=BASE_ID, sink="team")
    response = client.post(f"{BASE}/approvals/reject", headers=OWN,
                           data=fields(_decide_form(page)))
    assert response.status_code == 303
    assert response.headers["Location"] == f"/chats/chat?id={BASE_ID}&sink=team"
    job = runner.current()
    assert job.title == "Ablehnen: team" and job.wait(TIMEOUT)
    assert [step.argv for step in job.steps] == [("reject", BASE_ID, "--sink", "team")]
    # why nothing started stands on the chat's page
    response = client.post(f"{BASE}/approvals/approve", headers=OWN,
                           data={"sink": "nope", "id": BASE_ID, "back": "chat"})
    assert response.headers["Location"] == f"/chats/chat?id={BASE_ID}&sink=nope&error=stale"
    page = _page(client, "/chats/chat", id=BASE_ID, sink="team", error="stale")
    assert _note(page, "Die Freigaben haben sich inzwischen geändert")[0] == "warn"


def test_a_decided_chat_can_be_decided_again(client, inst, runner):
    _decide(inst, BASE_ID, "approved")                  # listed with "auch entschiedene zeigen"
    response = client.post(f"{BASE}/approvals/reject", headers=OWN,
                           data={"sink": "team", "id": BASE_ID})
    assert response.headers["Location"] == "/approvals"
    assert runner.current().wait(TIMEOUT)


def test_at_most_200_chats_per_job(client, inst, runner):
    ids = [BASE_ID] + [f"perplexity:{i}" for i in range(200)]
    response = client.post(f"{BASE}/approvals/approve", headers=OWN,
                           data={"sink": "team", "id": ids})
    assert response.headers["Location"] == "/approvals?error=toomany"
    assert runner.current() is None
    assert notes(_page(client, error="toomany")) == [("warn", "Höchstens 200 Chats auf einmal.")]


def test_deciding_while_a_job_runs_shows_busy(client, inst, runner):
    _scenario(inst, {"wait_for": "go"})
    client.post(f"{BASE}/approvals/approve", headers=OWN, data={"sink": "team", "id": BASE_ID})
    job = runner.current()
    wait_until(lambda: "waiting" in job.tail(100))
    response = client.post(f"{BASE}/approvals/reject", headers=OWN,
                           data={"sink": "team", "id": LORA_ID})
    assert response.headers["Location"] == "/approvals?error=busy"
    assert runner.current() is job
    assert _note(_page(client, error="busy"), "Es läuft schon ein Lauf.")[0] == "warn"
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)


def test_deciding_needs_the_own_origin(client, inst, runner):
    for headers in ({}, {"Origin": "http://evil.example"}):
        for path in ("/approvals/approve", "/approvals/reject"):
            response = client.post(f"{BASE}{path}", headers=headers,
                                   data={"sink": "team", "id": BASE_ID})
            assert response.status_code == 403
    assert runner.current() is None


def test_deciding_with_a_rejected_config_goes_to_the_settings(client, inst, runner):
    inst.config_path.write_text(SOURCE + TEAM + "aproval = 1\n", encoding="utf-8")
    response = client.post(f"{BASE}/approvals/approve", headers=OWN,
                           data={"sink": "team", "id": BASE_ID})
    assert response.headers["Location"] == "/settings?error=config"
    assert runner.current() is None


def test_deciding_on_an_unreadable_sink_is_refused(client, inst, runner):
    _config(inst, KEYED)
    response = client.post(f"{BASE}/approvals/approve", headers=OWN,
                           data={"sink": "keyed", "id": BASE_ID})
    assert response.headers["Location"] == "/approvals?error=unavailable"
    assert runner.current() is None
    assert _note(_page(client, error="unavailable"), "es wurde nichts entschieden")[0] == "warn"


def test_an_unknown_error_code_shows_nothing(client, inst):
    page = _get(client, error="<b>frei</b>")
    assert "frei</b>" not in page and "&lt;b&gt;" not in page
    assert notes(parse(page)) == []


def test_reject_says_what_it_does_at_the_button(client, inst):
    _config(inst, TEAM, RADAR)
    page = _page(client)
    team, radar = _card(page, "team").text, _card(page, "radar").text
    assert team.index(REJECT_HINT) > team.index("Ausgewählte ablehnen")
    assert RADAR_REJECT_HINT not in team
    # A radar sink cannot delete: its hint says that a delivered copy stays, here and on a chat.
    assert radar.index(RADAR_REJECT_HINT) > radar.index("Ausgewählte ablehnen")
    assert REJECT_HINT not in radar
    chat = _page(client, "/chats/chat", id=BASE_ID)
    radar, team = _target(chat, "radar").text, _target(chat, "team").text
    assert RADAR_REJECT_HINT in radar and REJECT_HINT not in radar
    assert REJECT_HINT in team and RADAR_REJECT_HINT not in team


def test_the_pages_have_no_inline_script(client, inst):
    page = _get(client)
    assert '<script src="/static/app.js" defer></script>' in page
    assert all(" src=" in tag for tag in re.findall(r"<script[^>]*>", page))
    assert not re.search(r"\son[a-z]+=", page)
    chat = _get(client, "/chats/chat", id=BASE_ID, sink="team")
    assert all(" src=" in tag for tag in re.findall(r"<script[^>]*>", chat))
    assert not re.search(r"\son[a-z]+=", chat)


# --- in English -------------------------------------------------------------------------------

def test_approvals_renders_in_english(client, inst):
    _config(inst, TEAM, RADAR, KEYED)
    _decide(inst, BASE_ID, "approved")                  # for team only
    client = in_english(client)
    page = english_page(client.get(f"{BASE}/approvals", query_string={"all": "1"}))
    assert page.one("title").text == "Approvals · Spine"
    assert page.one("h2").text == "Approvals"
    assert "Sinks with “Approval: by me”" in page.text
    help_ = page.one("[data-help]")
    assert help_.text.startswith("A sink with “Approval: by me” only gets the chats you approve "
                                 "here; the next run (“Update now” on the overview) sends them.")
    assert help_.one("details summary").text == "How approvals work"
    assert "it comes up for approval again (“changed”)" in help_.text
    assert ("The same in a terminal: spine approvals --sink <name>, spine approve <id> --sink "
            "<name> and spine reject <id> --sink <name>.") in help_.text
    filter_ = page.one("form.filter")
    assert "Filter: title or ID contains" in filter_.text
    assert "also show decided chats" in filter_.text
    assert filter_.one("a", text="Open chats only, no filter")
    team = _card(page, "team")
    assert _head(team).chips == ["Hindsight", "1 approval open"]
    assert [th.text for th in team.all("th")] == ["Select", "Title", "Source", "Date", "Status",
                                                  "Preview"]
    assert dict(zip(_ids(team), _states(team))) == {BASE_ID: "approved", LORA_ID: "new"}
    row = _row(team, LORA_ID)
    assert row.one("input[type=checkbox]")["aria-label"] == f"Select: {LORA_TITLE}"
    assert row.one("a", text="View")
    assert [button.text for button in team.all("button")] == ["Approve selected",
                                                              "Reject selected"]
    assert ("Reject: removes the chat from this sink; if it changes, it comes up for approval "
            "again") in team.text
    assert ("Reject: Radar cannot delete, so a copy already sent is kept; if the chat changes, "
            "it comes up for approval again") in _card(page, "radar").text
    assert notes(_card(page, "keyed"))[0][1].startswith("sink 'keyed': the token file")
    # The refusals, and the cards without a chat to list.
    for code, text in (("none", "No chat is selected."),
                       ("toomany", "At most 200 chats at a time."),
                       ("stale", "The approvals have changed in the meantime. Please reload the "
                                 "page and try again."),
                       ("unavailable", "This sink's approvals cannot be read right now (the "
                                       "reason is below); nothing was decided."),
                       ("busy", "A run is already in progress.")):
        page = english_page(client.get(f"{BASE}/approvals", query_string={"error": code}))
        assert ("warn", text) in notes(page), code
    page = english_page(client.get(f"{BASE}/approvals", query_string={"match": "nothing"}))
    assert _card(page, "team").one(".d").text == "No chat matches this filter."
    _decide(inst, LORA_ID, "rejected")
    page = english_page(client.get(f"{BASE}/approvals"))
    assert _card(page, "team").one(".d").text == "No open chats."
    _config(inst, AUTO)
    page = english_page(client.get(f"{BASE}/approvals"))
    [(kind, text)] = notes(page)
    assert kind == "info" and text.startswith(
        "No sink has “Approval: by me” A wiki or bank with “Approval: by me (approved chats "
        "only)” (in the settings under Wiki or Hindsight), or a sink ([sinks.<name>]) with "
        "approval = \"manual\" in spine.toml, only gets the chats you approve here.")
    _config(inst, TEAM)                                 # no chats at all, the decided included
    (inst.home / "spine.db").unlink()
    page = english_page(client.get(f"{BASE}/approvals", query_string={"all": "1"}))
    assert _card(page, "team").one(".d").text == "No chats."


def test_deciding_in_english_names_the_job_in_english(client, inst, runner):
    client = in_english(client)
    client.post(f"{BASE}/approvals/approve", headers=OWN, data={"sink": "team", "id": BASE_ID})
    job = runner.current()
    assert job.title == "Approve: team" and job.wait(TIMEOUT)
    client.post(f"{BASE}/approvals/reject", headers=OWN, data={"sink": "team", "id": BASE_ID})
    job = runner.current()
    assert job.title == "Reject: team" and job.wait(TIMEOUT)


def test_the_sink_chips_render_in_english(client, app, inst):
    # Every chip of _sink_chips.html, and on the overview the counts of the approvals.
    _config(inst, AUTO, TEAM, KEYED)
    def sink(name, **fields):
        return SimpleNamespace(**{"name": name, "mode": None, "publish_branch": "main",
                                  "forge": "gitlab", "content": "full", "approval": "auto",
                                  "tags": (), "include_untagged": False, "with_author": False,
                                  **fields})
    rows = [("wiki", sink("w", mode="direct", with_author=True)),
            ("wiki", sink("pr", mode="pr_only")),
            ("hindsight", sink("team", content="summary", approval="manual")),
            ("hindsight", sink("keyed", approval="manual")),
            ("hindsight", sink("gone", approval="manual")),
            ("hindsight", sink("tagged", tags=("ai", "work"), include_untagged=True))]
    template = ('{% from "_sink_chips.html" import sink_chips with context %}'
                '{% for provider, sink in rows %}<p id="{{ sink.name }}">'
                '{{ sink_chips(sink, provider) }}</p>{% endfor %}')
    with in_request(app, "en"):
        raw = flask.render_template_string(template, rows=rows)
    assert not UMLAUT.search(raw), UMLAUT.search(raw)
    chips = {p["id"]: p.chips for p in parse(raw).all("p")}
    assert chips == {"w": ["publishes directly to main", "all chats", "names the author"],
                     "pr": ["publishes as a merge request", "all chats"],
                     "team": ["gets summaries", "approved only · 2 approvals open"],
                     "keyed": ["gets whole chats", "approved only"],
                     "gone": ["gets whole chats", "approved only"],
                     "tagged": ["gets whole chats", "Tags: ai, work + no tag"]}
    overview = english_page(in_english(client).get(f"{BASE}/"))
    assert _sink_row(overview, "main").chips == ["Hindsight", "gets whole chats", "all chats"]
    assert _approvals_chip(_sink_row(overview, "team")).text == "approved only · 2 approvals open"


# --- editing a summary on the chat's page: `spine wiki edit` ------------------------------------

@pytest.fixture
def wiki(inst):
    """`inst` with the sinks HOME, WIKI, SUMMARY, TEAM (whole chats) and RADAR and [enrich]:
    BASE_ID enriched and its chat file written into the home wiki (`spine sync --sink home`),
    LORA_ID not enriched (it waits). The path of BASE_ID's home file."""
    db = inst.home / "spine.db"
    log = EventLog(db)
    try:
        put_enrichment(db, log, BASE_ID, topics=("ai/topic-layer",))
    finally:
        log.close()
    for repo in ("home", "team"):
        init_repo(inst.home / "wikis" / repo)
    (inst.home / "tags.txt").write_text("ai\n", encoding="utf-8")
    _config(inst, HOME, WIKI, SUMMARY, TEAM, RADAR, ENRICH)
    assert main(["sync", "--sink", "home", "--config", str(inst.config_path)]) == 0
    [path] = (inst.home / "wikis" / "home" / "chats").rglob("*.md")
    return path


@pytest.fixture
def edits(monkeypatch):
    """run_spine of the routes replaced: the calls (config_path, argv, stdin) it got; each gives
    edits.answer, (0, "wiki edit: … written") unless a test sets another, with no message."""
    class Edits(list):
        answer = (0, "wiki edit: chats/x.md written\n")

    calls = Edits()

    def run_spine(config_path, argv, *, stdin=""):
        calls.append((config_path, tuple(argv), stdin))
        return (*calls.answer, [])

    monkeypatch.setattr(summary_edit, "run_spine", run_spine)
    return calls


def _pre(page: Node) -> str:
    """The text of the page's preview, as it stands."""
    return page.one("pre#preview").raw_text


def _field(page: Node) -> str:
    """The text of the page's field `body`, as it stands."""
    return page.one("textarea[name=body]").raw_text


def _edit_form(page: Node) -> Node:
    return form(page, "/chats/edit")


def _edit(client, document_id=BASE_ID, sink="wiki", fingerprint="fp", body="Text.\n",
          headers=OWN):
    return client.post(f"{BASE}/chats/edit", headers=headers,
                       data={"id": document_id, "sink": sink, "fingerprint": fingerprint,
                             "body": body})


def _home_summary(cfg, db, document_id) -> SimpleNamespace:
    """The body (chat_file_body) and content fingerprint of the home wiki's chat file of the chat
    as it is now; the fingerprint is the one of its events."""
    from spine.config import home_wiki
    from spine.log import content_fingerprint
    from spine.wiki.chatfile import chat_file_body, home_chat_file, read_front_matter
    log = EventLog(db)
    try:
        events = log.events_for_document(document_id)
    finally:
        log.close()
    text, _ = home_chat_file(Path(home_wiki(cfg).repo), document_id, events)
    fingerprint = read_front_matter(text)["content_fingerprint"]
    assert fingerprint == content_fingerprint([event.id for event in events])
    return SimpleNamespace(body=chat_file_body(text), fingerprint=fingerprint)


@needs_git
def test_a_sink_of_summaries_shows_the_summary_the_field_corrects(client, inst, wiki):
    # Another wiki and a bank of summaries get the home wiki's chat file: the preview shows it
    # whole, the field below holds its body, the summary every such sink gets.
    cfg, db = load_config(inst.config_path), inst.home / "spine.db"
    editable = _home_summary(cfg, db, BASE_ID)
    assert "## Zusammenfassung" in editable.body
    for name in ("wiki", "summary"):
        page = _page(client, "/chats/chat", id=BASE_ID, sink=name)
        [text] = approval_view.preview(cfg, name, db, BASE_ID)
        assert _field(page) == editable.body
        assert _pre(page) == text and editable.body.strip() in _pre(page).replace("\r\n", "\n")
        assert page.one("[data-card=preview]").pos < page.one("[data-card=summary]").pos
        edit = _edit_form(page)
        assert fields(edit) == {"id": BASE_ID, "sink": name,
                                "fingerprint": editable.fingerprint, "body": editable.body}
        save = edit.one("button", text="Speichern")
        assert save["type"] == "submit" and not disabled(save)
        assert EDIT_HINT in edit.text
        assert edit.one("textarea[name=body]")["spellcheck"] == "true" and SAVED not in page.text
        # Each card's "Kopieren" copies its own text: the preview, the summary in the field.
        assert page.one("[data-card=preview]").one("button", text="Kopieren")["data-copy"] \
            == "preview"
        assert page.one("[data-card=summary]").one("button", text="Kopieren")["data-copy"] \
            == "body"
    assert "content_fingerprint:" in _pre(_page(client, "/chats/chat", id=BASE_ID, sink="wiki"))


@needs_git
def test_the_field_is_the_chats_whatever_the_sink(client, inst, wiki):
    # The summary is the chat's, not a sink's: a chat with a summary has the field also beside a
    # sink of whole chats; a chat without one (LORA_ID waits for its enrichment) has none.
    for name in ("team", "radar", "wiki", "summary"):
        page = _page(client, "/chats/chat", id=LORA_ID, sink=name)
        page.one("pre#preview")
        assert page.all("textarea") == [], name
        assert "Speichern" not in page.text and EDIT_HINT not in page.text
    page = _page(client, "/chats/chat", id=BASE_ID, sink="team")
    assert "## Zusammenfassung" not in _pre(page)          # the chat's turns, no summary
    assert "## Zusammenfassung" in _field(page)


@needs_git
def test_the_preview_of_a_chat_that_waits_says_why_in_the_page_language(client, inst, wiki):
    # LORA_ID waits for its enrichment: the core's line, and its reason, in the page's language.
    page = _page(client, "/chats/chat", id=LORA_ID, sink="summary")
    assert _pre(page) == f"(noch nicht zusammengefasst: {LORA_ID}: Noch keine Zusammenfassung)\n"
    page = english_page(in_english(client).get(
        f"{BASE}/chats/chat", query_string={"id": LORA_ID, "sink": "summary"}))
    assert _pre(page) == f"(not summarized yet: {LORA_ID}: no enrichment to write)\n"


@needs_git
def test_a_sink_whose_filter_keeps_the_chat_away_offers_no_decision(client, inst, wiki):
    # "medical" is a bank of summaries whose tags filter keeps BASE_ID (tag ai) away: it does
    # not list the chat, so its row has no buttons; the field stays (the chat's summary).
    (inst.home / "tags.txt").write_text("ai\nmedical\n", encoding="utf-8")
    # It shares the connection of "summary".
    medical = ('\n[sinks.medical]\nprovider = "hindsight"\nhindsight = "summary"\n'
               'bank = "medical"\ncontent = "summary"\napproval = "manual"\ntags = ["medical"]\n')
    _config(inst, HOME, WIKI, SUMMARY, TEAM, medical, ENRICH)
    page = _page(client, "/chats/chat", id=BASE_ID, sink="medical")
    row = _target(page, "medical")
    assert row.one("[data-state]").text == "steht nicht zur Freigabe an"
    assert row.all("[formaction]") == [] and _target(page, "wiki").all("[formaction]")
    assert _note(page, "Tag-Filter des Ziels")[0] == "info"
    page.one("textarea[name=body]")


@needs_git
def test_saving_runs_spine_wiki_edit_and_shows_the_chat_again(client, inst, wiki, edits):
    body = "# T\r\n\r\nKorrigiert: Grüße & <Tags>.\r\n"
    response = _edit(client, fingerprint="abc", body=body)
    assert response.status_code == 303
    location = urlsplit(response.headers["Location"])
    assert location.path == "/chats/chat"
    assert parse_qs(location.query) == {"id": [BASE_ID], "sink": ["wiki"], "saved": ["1"]}
    # The text as the form sent it, CRLF included: run_spine makes it LF (test_app_actions).
    assert edits == [(inst.config_path,
                      ("wiki", "edit", BASE_ID, "--fingerprint", "abc", "--file", "-"), body)]
    page = _page(client, location.path, **{k: v[0] for k, v in parse_qs(location.query).items()})
    assert notes(page) == [("ok", SAVED)]
    assert SAVED not in _page(client, "/chats/chat", id=BASE_ID, sink="wiki").text


@needs_git
def test_a_save_the_core_refuses_shows_its_message_and_keeps_the_text(client, inst, wiki, edits):
    message = (f"wiki edit: {BASE_ID}: the chat changed since; its summary was written anew, "
               f"reload it\n")
    edits.answer = (2, message)
    typed = "\nMein <b>Text</b> & mehr\n"
    response = _edit(client, fingerprint="posted", body=typed)
    assert response.status_code == 422
    raw = response.get_data(as_text=True)
    page = parse(raw)
    [note] = page.all("[data-note=warn]")
    assert note.text == f"Nicht gespeichert {message.strip()}"
    assert note.pos < page.one("textarea[name=body]").pos      # the message above the text
    assert _field(page) == typed
    # The fingerprint the text was written against: saving again is refused until the page is
    # loaded anew, so the text never lands on a summary written since. The preview stays.
    assert fields(_edit_form(page))["fingerprint"] == "posted"
    assert page.one("[data-card=preview]").one("h3").text == "Das bekäme wiki"
    assert SAVED not in page.text and "<b>Text" not in raw


@needs_git
def test_a_refusal_keeps_the_text_when_the_chat_is_no_longer_one_to_correct(client, inst, wiki,
                                                                           edits, monkeypatch):
    # The chat grew while the text was being written: the core refuses, and the page read
    # afresh has no summary to correct and the sink lists it no more (it waits for its
    # enrichment). The message and the text stay.
    edits.answer = (2, "wiki edit: the chat changed since\n")
    read_chat_page = chats_web.read_chat_page
    monkeypatch.setattr(chats_web, "read_chat_page", lambda *args, **kwargs: dataclasses.replace(
        read_chat_page(*args, **kwargs), editable=None, targets=tuple(
            dataclasses.replace(t, chat=None) for t in read_chat_page(*args, **kwargs).targets)))
    response = _edit(client, fingerprint="posted", body="Mein Text.\n")
    assert response.status_code == 422
    page = parse(response.get_data(as_text=True))
    assert "steht nicht zur Freigabe an" in page.text and page.all("[formaction]") == []
    assert _note(page, "wiki edit: the chat changed since")[0] == "warn"
    assert fields(_edit_form(page)) == {"id": BASE_ID, "sink": "wiki", "fingerprint": "posted",
                                        "body": "Mein Text.\n"}


@needs_git
def test_saving_while_a_job_runs_is_refused(client, inst, wiki, runner, edits):
    _scenario(inst, {"wait_for": "go"})
    client.post(f"{BASE}/approvals/approve", headers=OWN, data={"sink": "team", "id": BASE_ID})
    job = runner.current()
    wait_until(lambda: "waiting" in job.tail(100))
    page = _page(client, "/chats/chat", id=BASE_ID, sink="wiki")
    assert disabled(_edit_form(page).one("button", text="Speichern"))
    assert _note(page, "Freigeben, Ablehnen, Speichern und Löschen gehen erst danach")[0] \
        == "info"
    response = _edit(client, body="Mein Text.\n")
    assert response.status_code == 422
    page = parse(response.get_data(as_text=True))
    assert _note(page, "Es läuft schon ein Lauf.")[0] == "warn" and _field(page) == "Mein Text.\n"
    assert edits == []
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)


@needs_git
def test_the_sink_of_a_save_only_names_the_preview_to_come_back_to(client, inst, wiki, edits):
    # The summary is the chat's: a save does not depend on the sink the page showed, which the
    # page shows again (a sink that is no manual one says so at the preview).
    response = _edit(client, sink="nope")
    assert response.status_code == 303
    assert response.headers["Location"] == f"/chats/chat?id={BASE_ID}&sink=nope&saved=1"
    assert len(edits) == 1
    response = _edit(client, sink="")
    assert response.headers["Location"] == f"/chats/chat?id={BASE_ID}&saved=1"


@needs_git
def test_saving_needs_the_own_origin(client, inst, wiki, edits):
    for headers in ({}, {"Origin": "http://evil.example"}):
        assert _edit(client, headers=headers).status_code == 403
    assert edits == []


@needs_git
def test_saving_writes_the_home_wiki_through_the_core(client, inst, wiki):
    # The real CLI, `python -m spine wiki edit … --file -`: the home file gets the new body, the
    # front matter stays; every sink of summaries shows it. A stale fingerprint writes nothing.
    page = _page(client, "/chats/chat", id=BASE_ID, sink="wiki")
    fingerprint = fields(_edit_form(page))["fingerprint"]
    head = _pre(page)[:_pre(page).index("\n---\n")]          # the front matter
    before = wiki.read_bytes()
    body = "# T\r\n\r\n## Zusammenfassung\r\n\r\nVon Hand korrigiert: Grüße.\r\n"
    response = _edit(client, fingerprint=fingerprint, body=body)
    assert response.status_code == 303, response.get_data(as_text=True)
    assert response.headers["Location"].endswith("&saved=1")
    for name in ("wiki", "summary"):
        page = _page(client, "/chats/chat", id=BASE_ID, sink=name, saved="1")
        assert _field(page) == "# T\n\n## Zusammenfassung\n\nVon Hand korrigiert: Grüße.\n"
        assert "Von Hand korrigiert: Grüße." in _pre(page)
        assert notes(page) == [("ok", SAVED)]
    assert _pre(_page(client, "/chats/chat", id=BASE_ID, sink="wiki")).startswith(head)
    after = wiki.read_bytes()
    assert after != before
    assert after[:after.index(b"\n---")] == before[:before.index(b"\n---")]
    response = _edit(client, fingerprint="0" * 64, body="Anders.\n")
    assert response.status_code == 422
    page = parse(response.get_data(as_text=True))
    assert _note(page, "Der Chat hat sich inzwischen geändert; seine Zusammenfassung wurde neu "
                       "geschrieben, bitte neu laden")[0] == "warn"
    assert wiki.read_bytes() == after
    response = _edit(in_english(client), fingerprint="0" * 64, body="Anders.\n")
    assert response.status_code == 422
    # (The page holds the summary's "Grüße": no english_page.)
    assert _note(parse(response.get_data(as_text=True)),
                 "the chat changed since; its summary was written anew, reload it")[0] == "warn"
