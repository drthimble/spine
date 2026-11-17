"""spine_app: the page "Freigaben" (plan E2). It lists, per sink with approval = "manual", the
chats that wait for a decision (spine.approval_view, the SSOT read-only), shows what the sink would
get for one chat, and decides only by running `spine approve|reject … --sink NAME` as a job
(tests/app_fake_spine.py in place of `python -m spine`); the navigation counts the open chats."""
import dataclasses
import html
import json
import re
import sqlite3
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

flask = pytest.importorskip("flask")

from markupsafe import escape                                   # noqa: E402

from spine import approval_view                                 # noqa: E402
from spine.approvals import ApprovalGate, ApprovalStore         # noqa: E402
from spine.cli import main                                      # noqa: E402
from spine.config import load_config                            # noqa: E402
from spine.log import EventLog                                  # noqa: E402
from spine.runlog import RunLog                                 # noqa: E402
from spine_app.actions import Runner                            # noqa: E402
from spine_app.instance import load_or_create_secret, open_instance  # noqa: E402
from spine_app.queries import approvals as approvals_query      # noqa: E402
from spine_app.queries.approvals import read_approvals          # noqa: E402
from spine_app.web import create_app                            # noqa: E402
from spine_app.web import approvals_routes                      # noqa: E402
from spine_app.web.routes import german_time                    # noqa: E402
from spine_app.web.settings_routes import NO_MANUAL_RENAME      # noqa: E402
from tests.enrich_helpers import put_enrichment                 # noqa: E402
from tests.helpers import ingest_copy, make_event, needs_git    # noqa: E402
from tests.wiki_helpers import init_repo                        # noqa: E402

FAKE = Path(__file__).parent / "app_fake_spine.py"
FIX = Path(__file__).parent / "fixtures" / "perplexity"
APP_CSS = Path(__file__).parent.parent / "spine_app" / "web" / "static" / "app.css"
TIMEOUT = 20.0
PORT = 47117
BASE = f"http://127.0.0.1:{PORT}"
OWN = {"Origin": BASE}
ING = "2026-06-06T00:00:00+00:00"
BASE_ID = "perplexity:bfaa551494dd34aa5b7b9c4364d8f952"   # "Wie kann ich aus Perplexity …"
LORA_ID = "perplexity:f5d5ca46716c5213da2bded301e96a09"   # "How Creating a LoRA …"
BASE_TITLE = "Wie kann ich aus Perplexity meine Chats exportieren?"
LORA_TITLE = "How Creating a LoRA for Image Generating AI Works"
REJECT_HINT = "Ablehnen: entfernt den Chat aus diesem Ziel; ändert er sich, wird er wieder gefragt"
# A radar sink cannot delete (`spine reject`: "a delivered copy stays").
RADAR_REJECT_HINT = ("Ablehnen: Radar kann nicht löschen, eine schon übertragene Kopie bleibt; "
                     "ändert sich der Chat, wird er wieder gefragt")

SOURCE = 'db = "spine.db"\n[[knowledge]]\npath = "chats"\nformat = "claude-chat"\n'
AUTO = '\n[[sink]]\nname = "main"\nprovider = "hindsight"\nbase_url = "http://h:1"\nbank = "main"\n'
TEAM = ('\n[[sink]]\nname = "team"\nprovider = "hindsight"\nbase_url = "http://h:1"\n'
        'bank = "team"\napproval = "manual"\n')
RADAR = ('\n[[sink]]\nname = "radar"\nprovider = "radar"\nbase_url = "http://r:1"\nbank = "r"\n'
         'approval = "manual"\n')
# The sinks of summaries (`wiki`fixture): the home wiki, a manual wiki copying it, a manual bank
# of summaries; [enrich] (a chat file is made from the enrichment).
HOME = ('\n[[sink]]\nname = "home"\nprovider = "wiki"\nrepo = "wikis/home"\nhome = true\n'
        'maintain_pages = false\n')
WIKI = '\n[[sink]]\nname = "wiki"\nprovider = "wiki"\nrepo = "wikis/team"\napproval = "manual"\n'
SUMMARY = ('\n[[sink]]\nname = "summary"\nprovider = "hindsight"\nbase_url = "http://h:1"\n'
           'bank = "summary"\ncontent = "summary"\napproval = "manual"\n')
ENRICH = '\n[enrich]\nbase_url = "http://x"\nmodel = "m"\nareas = "areas.txt"\n'
SAVED = "Gespeichert. Ziele, die den Chat schon haben, bekommen den Text mit dem nächsten Lauf."
EDIT_HINT = "Gilt für jedes Ziel, das diesen Chat bekommt"
KEYED = ('\n[[sink]]\nname = "keyed"\nprovider = "hindsight"\nbase_url = "http://h:1"\n'
         'bank = "keyed"\napproval = "manual"\napi_key_file = "no-such-key"\n')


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
    assert client.get(f"{BASE}/start", query_string={"key": secret}).status_code == 303
    return client


def _config(inst, *sinks: str) -> None:
    inst.config_path.write_text(SOURCE + "".join(sinks), encoding="utf-8")


def _get(client, path="/approvals", **query) -> str:
    response = client.get(f"{BASE}{path}", query_string=query)
    assert response.status_code == 200, response.status_code
    return response.get_data(as_text=True)


def _card(page: str, name: str) -> str:
    """The card of the sink `name` on the approvals page."""
    start = page.index(f'<section class="card" id="sink-{name}">')
    return page[start:page.index("</section>", start)]


def _nav(page: str) -> str:
    start = page.index('<nav class="nav">')
    return page[start:page.index("</nav>", start)]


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


def _wait_until(condition, timeout: float = TIMEOUT) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached in time")
        time.sleep(0.01)


def _scenario(inst, *entries) -> None:
    (inst.home / "fake.json").write_text(json.dumps(list(entries)), encoding="utf-8")


# --- the navigation ---------------------------------------------------------------------------

def test_the_navigation_counts_the_open_chats_of_the_manual_sinks(client, inst):
    for path in ("/", "/settings", "/approvals"):
        nav = _nav(_get(client, path))
        assert '<a href="/approvals"' in nav or '<a class="on" href="/approvals"' in nav
        assert "Freigaben" in nav
        assert '<span class="badge" title="offene Freigaben">2</span>' in nav
    assert '<a class="on" href="/approvals">' in _nav(_get(client))
    _decide(inst, BASE_ID, "approved")
    assert '<span class="badge" title="offene Freigaben">1</span>' in _nav(_get(client, "/"))
    _decide(inst, LORA_ID, "rejected")
    nav = _nav(_get(client, "/"))
    assert 'href="/approvals"' in nav and "badge" not in nav       # nothing open: no number


def test_the_navigation_sums_the_counts_and_leaves_out_a_sink_that_cannot_be_counted(client,
                                                                                     inst):
    # radar has both chats open, keyed cannot be built (its key file is missing): its message
    # stands on the page, in red, not in the navigation.
    _config(inst, TEAM, RADAR, KEYED)
    _decide(inst, BASE_ID, "approved")                  # for team only
    page = _get(client)
    assert '<span class="badge" title="offene Freigaben">3</span>' in _nav(page)
    card = _card(page, "keyed")
    message = (f"sink 'keyed': the api_key file {str(inst.home / 'no-such-key')!r} cannot be read "
               f"(No such file or directory)")
    assert f'<div class="note warn inset"><p>{escape(message)}</p></div>' in card
    assert 'type="checkbox"' not in card and "Ausgewählte freigeben" not in card
    assert "keyed" not in _nav(page)


def test_without_a_manual_sink_or_a_valid_config_there_is_no_navigation_item(client, inst):
    _config(inst, AUTO)
    for path in ("/", "/settings"):
        assert "/approvals" not in _get(client, path)
    page = _get(client)                                 # the page itself says why it is empty
    assert "Kein Ziel hat „Freigabe: durch mich“" in page
    assert "Eine Wiki oder Bank mit „Freigabe: durch mich (nur freigegebene)“" in page
    assert 'href="/settings?open=wiki#wiki"' in page                # each opens its card
    assert 'href="/settings?open=hindsight#hindsight"' in page
    inst.config_path.write_text(SOURCE + TEAM + "aproval = 1\n", encoding="utf-8")   # rejected
    assert "/approvals" not in _get(client, "/settings")


def test_the_setting_is_named_in_the_words_of_the_form(client, inst):
    # One voice: where a text names the setting, it says it as the form does, „Freigabe: durch
    # mich“; never "Freigabe durch mich" or "Freigabe durch dich".
    pages = {"approvals": _get(client), "settings": _get(client, "/settings"),
             "rename": NO_MANUAL_RENAME}
    _config(inst, AUTO)
    pages["empty"] = _get(client)
    for name, text in pages.items():
        assert "Freigabe durch" not in text and "Freigabe: durch mich" in text, name


def test_counts_that_fail_hide_the_item_and_break_no_page(client, inst, monkeypatch, caplog):
    # An error the counts do not expect (a bug, say) is logged; the item is hidden, and the
    # overview and the settings, which show the counts in the navigation and the chips, load.
    def broken(*args, **kwargs):
        raise RuntimeError("counting broke")
    monkeypatch.setattr(approvals_routes, "read_approvals", broken)
    for path in ("/", "/settings"):
        assert "/approvals" not in _nav(_get(client, path)), path
    assert "counting broke" in caplog.text


def test_the_navigation_reads_the_counts_once_per_page_load(client, inst, monkeypatch):
    calls = []
    real = approval_view.open_counts
    monkeypatch.setattr(approvals_query, "open_counts",
                        lambda *a, **kw: calls.append(1) or real(*a, **kw))
    for path in ("/", "/settings", "/approvals"):
        calls.clear()
        _get(client, path)
        assert len(calls) == 1, path
    calls.clear()
    assert client.get(f"{BASE}/run").status_code == 200    # the run panel's poll: no count
    assert calls == []


def _sink_row(page: str, name: str) -> str:
    """The head of the row of the sink `name` (its name and chips) on the overview or the
    settings page."""
    start = page.index(f'<div class="t">{name}<')
    return page[start:page.index("</div>", start)]


def test_the_sinks_show_their_open_approvals_where_they_are_listed(client, inst):
    # The overview's targets and the settings' banks: an auto sink takes every chat, a manual
    # one the approved ones, with the chats open now (not the last run's), a link to the page.
    for path in ("/", "/settings"):
        page = _get(client, path)
        assert '<span class="chip">alle Chats</span>' in _sink_row(page, "main")
        team = _sink_row(page, "team")
        assert '<a class="chip" href="/approvals">nur freigegebene · 2 offen</a>' in team
        assert "alle Chats" not in team
    _decide(inst, BASE_ID, "approved")
    team = _sink_row(_get(client, "/"), "team")
    assert '<a class="chip" href="/approvals">nur freigegebene · 1 offen</a>' in team


def test_a_sink_whose_approvals_cannot_be_counted_says_why_in_its_chip(client, inst):
    _config(inst, TEAM, KEYED)
    message = (f"sink 'keyed': the api_key file {str(inst.home / 'no-such-key')!r} cannot be read "
               f"(No such file or directory)")
    for path in ("/", "/settings"):
        keyed = _sink_row(_get(client, path), "keyed")
        assert (f'<a class="chip" href="/approvals" title="{escape(message)}">nur freigegebene</a>'
                in keyed)
    # The database cannot be read: its message, for every manual sink.
    (inst.home / "spine.db").write_bytes(b"no database " * 100)
    team = _sink_row(_get(client, "/"), "team")
    assert ('<a class="chip" href="/approvals" title="file is not a database">nur freigegebene</a>'
            in team)


def test_without_counts_the_chip_has_no_number_and_no_link(client, inst):
    # The settings show a spine.toml the core rejects: the approvals cannot be counted then, and
    # their page would send back to the settings.
    inst.config_path.write_text(SOURCE + TEAM + "aproval = 1\n", encoding="utf-8")
    team = _sink_row(_get(client, "/settings"), "team")
    assert '<span class="chip">nur freigegebene</span>' in team and "/approvals" not in team


def test_open_of_gives_the_count_or_why_not(inst):
    _config(inst, AUTO, TEAM, KEYED)
    view = read_approvals(inst.config_path, with_chats=False)
    assert view.open_of("team") == 2
    assert view.open_of("keyed").startswith("sink 'keyed': the api_key file")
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
    page = _get(client)
    assert "<h2>Freigaben</h2>" in page
    assert 'id="sink-main"' not in page                 # an auto sink takes no approvals
    team = _card(page, "team")
    assert "<h3>team</h3>" in team and '<span class="chip">Hindsight</span>' in team
    assert '<span class="chip">2 offen</span>' in team
    # newest activity first (equal times: by document_id), as `spine approvals` lists them
    assert team.index(BASE_ID) < team.index(LORA_ID)
    assert f'<input type="checkbox" name="id" value="{BASE_ID}"' in team
    assert BASE_TITLE in team and LORA_TITLE in team
    assert f"<td>{german_time(ING)}</td>" in team and "<td>perplexity</td>" in team
    assert team.count("<td>neu</td>") == 2
    assert f'href="/approvals/chat?sink=team&amp;id={BASE_ID}">Ansehen</a>' in team
    radar = _card(page, "radar")
    assert '<span class="chip">Radar</span>' in radar
    assert '<span class="chip">1 offen</span>' in radar
    assert BASE_ID in radar and LORA_ID not in radar
    assert page.index('id="sink-team"') < page.index('id="sink-radar"')     # spine.toml's order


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


def _title_cell(card: str, document_id: str) -> str:
    """The title cell of the chat's row in a card."""
    start = card.index(f'<td class="title" title="{document_id}">')
    return card[start:card.index("</td>", start)]


def _top(page: str) -> str:
    """The head of a page: the eyebrow and the title below it."""
    start = page.index('<div class="top">')
    return page[start:page.index('</div>\n</div>', start)]


def test_list_and_chat_show_the_own_title_and_the_enrichment_title(client, inst):
    # The own title (the one claude.ai or Claude Code show) first, the enrichment's below it;
    # an enrichment title equal to the own one is not shown twice.
    _enrich_titles(inst, **{BASE_ID: "Perplexity-Export einrichten", LORA_ID: LORA_TITLE})
    team = _card(_get(client), "team")
    base = _title_cell(team, BASE_ID)
    assert base.index(BASE_TITLE) < base.index(
        '<span class="sub">Perplexity-Export einrichten</span>')
    lora = _title_cell(team, LORA_ID)
    assert lora.count(LORA_TITLE) == 1 and 'class="sub"' not in lora
    assert f'aria-label="Auswählen: {BASE_TITLE}"' in team
    top = _top(_get(client, "/approvals/chat", sink="team", id=BASE_ID))
    assert top.index(f"<h2>{BASE_TITLE}</h2>") < top.index(
        '<div class="sub">Perplexity-Export einrichten</div>')
    top = _top(_get(client, "/approvals/chat", sink="team", id=LORA_ID))
    assert top.count(LORA_TITLE) == 1 and 'class="sub"' not in top


def test_without_an_enrichment_a_chat_shows_its_own_title_alone(client, inst):
    assert 'class="sub"' not in _card(_get(client), "team")
    assert 'class="sub"' not in _top(_get(client, "/approvals/chat", sink="team", id=BASE_ID))


def test_a_changed_chat_is_named(client, inst):
    _decide(inst, BASE_ID, "approved")
    log = EventLog(inst.home / "spine.db")
    ingest_copy(FIX / "Wie kann ich aus Perplexity meine Chats exportiere-2.md",
                source="perplexity", log=log, now=ING)                  # BASE_ID grew
    log.close()
    team = _card(_get(client), "team")
    assert "<td>geändert</td>" in team and "<td>neu</td>" in team


def test_the_filter_and_the_decided_chats(client, inst):
    _decide(inst, BASE_ID, "approved")
    team = _card(_get(client), "team")
    assert BASE_ID not in team and LORA_ID in team and '<span class="chip">1 offen</span>' in team
    team = _card(_get(client, all="1"), "team")
    assert BASE_ID in team and "<td>freigegeben</td>" in team
    assert '<span class="chip">1 offen</span>' in team            # the count stays the open ones
    team = _card(_get(client, match="lora", all="1"), "team")
    assert LORA_ID in team and BASE_ID not in team
    page = _get(client, match="nichts davon")
    assert "Kein Chat passt zu diesem Filter." in _card(page, "team")
    # the form keeps what was asked
    page = _get(client, match="lo<ra", all="1")
    assert 'name="match" value="lo&lt;ra"' in page
    assert 'name="all" value="1" checked' in page


def test_without_open_chats_the_card_says_so(client, inst):
    _decide(inst, BASE_ID, "approved")
    _decide(inst, LORA_ID, "rejected")
    team = _card(_get(client), "team")
    assert "Keine offenen Chats." in team and 'type="checkbox"' not in team


def test_a_card_lists_at_most_max_rows_and_points_to_the_filter(client, inst, monkeypatch):
    monkeypatch.setattr(approvals_query, "MAX_ROWS", 1)
    team = _card(_get(client), "team")
    assert team.count('type="checkbox"') == 1 and BASE_ID in team and LORA_ID not in team
    assert "2 Chats: Die Tabelle zeigt die neuesten 1. Der Filter grenzt sie ein." in team
    assert '<span class="chip">2 offen</span>' in team
    team = _card(_get(client, match="lora"), "team")
    assert "Die Tabelle zeigt" not in team


def test_max_rows_is_200():
    assert approvals_query.MAX_ROWS == 200


def test_the_help_says_what_an_approval_binds(client, inst):
    page = _get(client)
    help_ = page[page.index('<div class="help plain">'):page.index('id="sink-team"')]
    for part in ("für seine Inhalte", "Wächst der Chat", "wird er wieder gefragt",
                 "korrigierte Zusammenfassung", "ohne neue Freigabe", "nächste Lauf",
                 "Korrigieren geht auf „Ansehen“, vor oder nach der Freigabe"):
        assert part in help_
    # One paragraph shows (what an approval does); how it binds folds below it, closed.
    fold = help_.index('<details class="more"><summary>Wie Freigaben funktionieren</summary>')
    assert help_.index("nur die Chats, die du hier freigibst") < fold
    assert fold < help_.index("Wächst der Chat")


def _read_everything(client) -> None:
    """Every page that reads approvals; each must show what it read, not an error of the SSOT."""
    page = _get(client)
    assert BASE_ID in _card(page, "team") and "lässt sich nicht lesen" not in page
    assert LORA_ID in _card(_get(client, all="1", match="lora"), "team")
    assert '<pre id="preview">' in _get(client, "/approvals/chat", sink="team", id=BASE_ID)
    assert '<span class="badge" title="offene Freigaben">2</span>' in _get(client, "/")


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
    for path in ("/approvals", f"/approvals/chat?sink=team&id={BASE_ID}"):
        response = client.get(f"{BASE}{path}")
        assert response.status_code == 303 and response.headers["Location"] == "/settings"


def test_without_a_database_the_page_says_so(client, inst):
    (inst.home / "spine.db").unlink()
    page = _get(client)
    assert "Noch keine Daten eingelesen" in page
    assert '<span class="chip">0 offen</span>' in _card(page, "team")
    assert "badge" not in _nav(page)
    assert not (inst.home / "spine.db").exists()        # reading never creates it


def test_a_database_without_chats_counts_none(client, inst):
    (inst.home / "spine.db").unlink()
    RunLog(inst.home / "spine.db").close()              # a first run that failed early
    page = _get(client)
    assert '<span class="chip">0 offen</span>' in _card(page, "team")
    assert "Keine offenen Chats." in page and "lässt sich nicht lesen" not in page


def test_a_database_that_cannot_be_read_is_shown(client, inst):
    (inst.home / "spine.db").write_bytes(b"no database " * 100)
    page = _get(client)
    assert "Die Datenbank lässt sich nicht lesen" in page
    assert "file is not a database" in page
    assert "badge" not in _nav(page) and 'href="/approvals"' in _nav(page)
    assert "/approvals" in _get(client, "/settings")     # every other page still loads


def test_read_approvals_gives_the_manual_sinks_with_their_chats(inst):
    _config(inst, AUTO, TEAM, KEYED)
    view = read_approvals(inst.config_path)
    assert [s.name for s in view.sinks] == ["team", "keyed"]
    team, keyed = view.sinks
    assert team.open == 2 and [c.document_id for c in team.chats] == [BASE_ID, LORA_ID]
    assert team.listed == 2 and team.error is None
    assert keyed.open is None and keyed.error.startswith("sink 'keyed': the api_key file")
    assert view.total == 2
    counted = read_approvals(inst.config_path, with_chats=False)
    assert [s.open for s in counted.sinks] == [2, None] and counted.sinks[0].chats == ()


# --- folding ---------------------------------------------------------------------------------

def _fold(card: str) -> str:
    """The opening tag of the card's fold (<details class="fold" …>)."""
    start = card.index('<details class="fold"')
    return card[start:card.index(">", start) + 1]


def _head(card: str) -> str:
    """The card's head: its <summary>, the part a folded card still shows."""
    return card[card.index("<summary"):card.index("</summary>")]


def test_a_card_with_open_chats_is_open(client, inst):
    team = _card(_get(client), "team")
    assert _fold(team) == '<details class="fold" open>'
    head = _head(team)
    assert "<h3>team</h3>" in head and '<span class="chip">2 offen</span>' in head


def test_a_card_without_open_chats_is_folded_and_its_head_says_so(client, inst):
    _decide(inst, BASE_ID, "approved")
    _decide(inst, LORA_ID, "rejected")
    team = _card(_get(client), "team")
    assert _fold(team) == '<details class="fold">'
    head = _head(team)
    assert "<h3>team</h3>" in head and '<span class="chip">Hindsight</span>' in head
    assert '<span class="chip">0 offen</span>' in head
    assert "<div" not in head          # a summary holds a heading and phrasing content only


def test_a_card_that_cannot_be_built_is_open(client, inst):
    _config(inst, TEAM, KEYED)
    keyed = _card(_get(client), "keyed")
    assert _fold(keyed) == '<details class="fold" open>'
    assert "the api_key file" in keyed


def test_a_filter_opens_every_card(client, inst):
    # With a filter (or "auch entschiedene zeigen") the answer stands in every card, also "Kein
    # Chat passt zu diesem Filter." in a card whose chats are all decided.
    _decide(inst, BASE_ID, "approved")
    _decide(inst, LORA_ID, "rejected")
    assert _fold(_card(_get(client, all="1"), "team")) == '<details class="fold" open>'
    team = _card(_get(client, match="nichts davon"), "team")
    assert _fold(team) == '<details class="fold" open>'
    assert "Kein Chat passt zu diesem Filter." in team


# --- one chat: what the sink would get -------------------------------------------------------

def test_a_chat_shows_exactly_what_the_sink_would_get(client, inst):
    texts = approval_view.preview(load_config(inst.config_path), "team", inst.home / "spine.db",
                                  BASE_ID)
    page = _get(client, "/approvals/chat", sink="team", id=BASE_ID)
    shown = page[page.index('<pre id="preview">') + len('<pre id="preview">'):
                 page.index("</pre>", page.index('<pre id="preview">'))]
    assert html.unescape(shown) == "\n".join(texts)
    assert '<button class="btn plain small" type="button" data-copy="preview">Kopieren</button>' \
        in page
    assert BASE_TITLE in page and "team" in page and "neu" in page
    assert f'<input type="hidden" name="id" value="{BASE_ID}">' in page
    assert '<input type="hidden" name="sink" value="team">' in page
    assert 'formaction="/approvals/approve"' in page and ">Freigeben</button>" in page
    assert 'formaction="/approvals/reject"' in page and ">Ablehnen</button>" in page
    assert REJECT_HINT in page
    assert 'href="/approvals"' in page                  # back to the list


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
    card = _card(_get(client), "team")
    chat = _get(client, "/approvals/chat", sink="team", id="perplexity:evil")
    for page in (card, chat):
        assert "&lt;script&gt;alert(1)&lt;/script&gt; Q&amp;A" in page
        assert "&lt;script&gt;alert(3)&lt;/script&gt; R&amp;D" in page
        assert "<script>alert" not in page and "Q&A" not in page and "R&D" not in page
    assert "&lt;script&gt;alert(2)&lt;/script&gt; Tom &amp; Jerry" in chat
    assert "Tom & Jerry" not in chat


def test_a_chat_of_an_unknown_sink_or_an_unknown_chat_is_not_found(client, inst):
    for query in ({"sink": "main", "id": BASE_ID}, {"sink": "nope", "id": BASE_ID},
                  {"sink": "team", "id": "perplexity:nope"}, {"sink": "team"}, {}):
        response = client.get(f"{BASE}/approvals/chat", query_string=query)
        assert response.status_code == 404, query
        assert "Diesen Chat gibt es für dieses Ziel nicht" in response.get_data(as_text=True)


def test_a_chat_of_a_sink_that_cannot_be_built_shows_why(client, inst):
    _config(inst, KEYED)
    page = _get(client, "/approvals/chat", sink="keyed", id=BASE_ID)
    assert "sink &#39;keyed&#39;: the api_key file" in page and '<pre id="preview">' not in page
    assert "formaction" not in page


def test_a_chat_that_is_not_listed_has_no_buttons(client, inst):
    # With [enrich] and no enrichment the chat waits: it is shown, but not offered to decide.
    (inst.home / "areas.txt").write_text("ai\n", encoding="utf-8")
    inst.config_path.write_text(SOURCE + TEAM + '\n[enrich]\nbase_url = "http://x"\n'
                                'model = "m"\nareas = "areas.txt"\n', encoding="utf-8")
    page = _get(client, "/approvals/chat", sink="team", id=BASE_ID)
    assert '<pre id="preview">' in page and "(waiting for the enrichment)" in page
    assert "formaction" not in page
    assert "steht nicht zur Freigabe an" in page


def _css_rules() -> list[tuple[set[str], str]]:
    """The rules of app.css, comments left out: (the rule's selectors, its declarations)."""
    css = re.sub(r"/\*.*?\*/", "", APP_CSS.read_text(encoding="utf-8"), flags=re.S)
    return [({selector.strip() for selector in selectors.split(",")}, declarations)
            for selectors, declarations in re.findall(r"([^{}]+)\{([^{}]*)\}", css)]


def test_chat_page_head_wraps_its_buttons_below_the_facts(client, inst):
    # Finding 27: the head did not wrap, so in a narrow window the buttons with the reject hint
    # took the width and ran over the state ("neu"). Like a sink's row it wraps: the facts first,
    # the buttons with the hint below them as one group, to the right.
    page = _get(client, "/approvals/chat", sink="team", id=BASE_ID)
    assert '<div class="row chat-head">' in page
    start = page.index('<div class="row chat-head">')
    head = page[start:page.index("</form>", start)]
    assert head.index('<div class="t">neu</div>') < head.index('class="decide-one"')
    rules = _css_rules()
    assert any(".row.chat-head" in selectors and "flex-wrap:wrap" in declarations
               for selectors, declarations in rules)
    assert any(".row.chat-head .grow" in selectors and "flex-basis:300px" in declarations
               for selectors, declarations in rules)
    assert any("form.decide-one" in selectors and "margin-left:auto" in declarations
               for selectors, declarations in rules)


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
    team = _card(_get(client, all="1"), "team")
    assert team.count("<td>freigegeben</td>") == 2 and '<span class="chip">0 offen</span>' in team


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
    radar = _card(_get(client, all="1"), "radar")
    assert "<td>abgelehnt</td>" in radar and '<span class="chip">1 offen</span>' in radar


def test_the_page_shows_the_job_and_returns_to_itself(client, inst, runner):
    _scenario(inst, {"lines": ["approved x"], "wait_for": "go"})
    client.post(f"{BASE}/approvals/approve", headers=OWN, data={"sink": "team", "id": BASE_ID})
    job = runner.current()
    _wait_until(lambda: "waiting" in job.tail(100))
    page = _get(client)
    assert 'hx-get="/run?back=approvals"' in page and "approved x" in page
    team = _card(page, "team")
    # locked while a job runs, like "Prüfen"
    assert re.search(r'<button class="btn primary" type="submit" formaction="/approvals/approve"'
                     r' disabled>Ausgewählte freigeben</button>', team)
    assert re.search(r'formaction="/approvals/reject" disabled>Ausgewählte ablehnen</button>',
                     team)
    chat = _get(client, "/approvals/chat", sink="team", id=BASE_ID)
    assert 'formaction="/approvals/approve" disabled>' in chat
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    response = client.get(f"{BASE}/run", query_string={"back": "approvals"})
    assert response.headers["HX-Redirect"] == "/approvals"
    for path in ("/run/stop", "/run/cancel"):
        response = client.post(f"{BASE}{path}", data={"back": "approvals"}, headers=OWN)
        assert response.headers["Location"] == "/approvals"
    team = _card(_get(client), "team")
    assert 'formaction="/approvals/approve">Ausgewählte freigeben</button>' in team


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
    assert "Höchstens 200 Chats auf einmal." in _get(client, error="toomany")


def test_deciding_while_a_job_runs_shows_busy(client, inst, runner):
    _scenario(inst, {"wait_for": "go"})
    client.post(f"{BASE}/approvals/approve", headers=OWN, data={"sink": "team", "id": BASE_ID})
    job = runner.current()
    _wait_until(lambda: "waiting" in job.tail(100))
    response = client.post(f"{BASE}/approvals/reject", headers=OWN,
                           data={"sink": "team", "id": LORA_ID})
    assert response.headers["Location"] == "/approvals?error=busy"
    assert runner.current() is job
    assert "Es läuft schon ein Lauf." in _get(client, error="busy")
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
    assert "es wurde nichts entschieden" in _get(client, error="unavailable")


def test_an_unknown_error_code_shows_nothing(client, inst):
    page = _get(client, error="<b>frei</b>")
    assert "frei</b>" not in page and "&lt;b&gt;" not in page


def test_reject_says_what_it_does_at_the_button(client, inst):
    _config(inst, TEAM, RADAR)
    page = _get(client)
    team, radar = _card(page, "team"), _card(page, "radar")
    button = team.index(">Ausgewählte ablehnen</button>")
    assert team.index(REJECT_HINT) > button and RADAR_REJECT_HINT not in team
    # A radar sink cannot delete: its hint says that a delivered copy stays, here and on a chat.
    button = radar.index(">Ausgewählte ablehnen</button>")
    assert radar.index(RADAR_REJECT_HINT) > button and REJECT_HINT not in radar
    chat = _get(client, "/approvals/chat", sink="radar", id=BASE_ID)
    assert RADAR_REJECT_HINT in chat and REJECT_HINT not in chat
    chat = _get(client, "/approvals/chat", sink="team", id=BASE_ID)
    assert REJECT_HINT in chat and RADAR_REJECT_HINT not in chat


def test_the_pages_have_no_inline_script(client, inst):
    page = _get(client)
    assert '<script src="/static/app.js" defer></script>' in page
    assert all(" src=" in tag for tag in re.findall(r"<script[^>]*>", page))
    assert not re.search(r"\son[a-z]+=", page)
    chat = _get(client, "/approvals/chat", sink="team", id=BASE_ID)
    assert all(" src=" in tag for tag in re.findall(r"<script[^>]*>", chat))
    assert not re.search(r"\son[a-z]+=", chat)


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
    (inst.home / "areas.txt").write_text("ai\n", encoding="utf-8")
    _config(inst, HOME, WIKI, SUMMARY, TEAM, RADAR, ENRICH)
    assert main(["sync", "--sink", "home", "--config", str(inst.config_path)]) == 0
    [path] = (inst.home / "wikis" / "home" / "chats").rglob("*.md")
    return path


@pytest.fixture
def edits(monkeypatch):
    """run_spine of the routes replaced: the calls (config_path, argv, stdin) it got; each gives
    edits.answer, (0, "wiki edit: … written") unless a test sets another."""
    class Edits(list):
        answer = (0, "wiki edit: chats/x.md written\n")

    calls = Edits()

    def run_spine(config_path, argv, *, stdin=""):
        calls.append((config_path, tuple(argv), stdin))
        return calls.answer

    monkeypatch.setattr(approvals_routes, "run_spine", run_spine)
    return calls


def _pre(page: str) -> str:
    """The text of the page's <pre id="preview">, unescaped."""
    start = page.index('<pre id="preview">') + len('<pre id="preview">')
    return html.unescape(page[start:page.index("</pre>", start)])


def _field(page: str) -> str:
    """The text of the page's field `body`, unescaped (the parser drops the one newline after
    the opening tag)."""
    start = page.index(">", page.index('<textarea id="body" name="body"')) + 1
    return html.unescape(page[start:page.index("</textarea>", start)]).removeprefix("\n")


def _edit(client, document_id=BASE_ID, sink="wiki", fingerprint="fp", body="Text.\n",
          headers=OWN):
    return client.post(f"{BASE}/approvals/edit", headers=headers,
                       data={"sink": sink, "id": document_id, "fingerprint": fingerprint,
                             "body": body})


@needs_git
def test_a_sink_of_summaries_shows_the_body_in_a_field_under_its_head(client, inst, wiki):
    # Another wiki and a bank of summaries get the home wiki's chat file: its body is in the
    # field, the rest of what the sink would get (the front matter, a document's head lines)
    # stays in the <pre> above it.
    cfg, db = load_config(inst.config_path), inst.home / "spine.db"
    for name in ("wiki", "summary"):
        page = _get(client, "/approvals/chat", sink=name, id=BASE_ID)
        editable = approval_view.editable(cfg, name, db, BASE_ID)
        [text] = approval_view.preview(cfg, name, db, BASE_ID)
        assert editable is not None and "## Zusammenfassung" in editable.body
        assert _field(page) == editable.body
        assert _pre(page) + "\n" + editable.body == text.replace("\r\n", "\n")
        assert "## Zusammenfassung" not in _pre(page)
        assert f'<input type="hidden" name="fingerprint" value="{editable.fingerprint}">' in page
        assert f'<input type="hidden" name="id" value="{BASE_ID}">' in page
        assert re.search(r'<button class="btn primary" type="submit">Speichern</button>', page)
        assert EDIT_HINT in page and 'action="/approvals/edit"' in page
        assert 'spellcheck="true"' in page and SAVED not in page
        # Kopieren copies the summary in the field.
        assert 'data-copy="body">Kopieren</button>' in page
    assert "content_fingerprint:" in _pre(_get(client, "/approvals/chat", sink="wiki",
                                                id=BASE_ID))


@needs_git
def test_whole_chats_and_a_chat_not_listed_have_no_field(client, inst, wiki):
    for name, document_id in (("team", BASE_ID), ("radar", BASE_ID), ("wiki", LORA_ID),
                              ("summary", LORA_ID)):
        page = _get(client, "/approvals/chat", sink=name, id=document_id)
        assert '<pre id="preview">' in page, name
        assert "<textarea" not in page and "Speichern" not in page and EDIT_HINT not in page
    page = _get(client, "/approvals/chat", sink="team", id=BASE_ID)
    assert "## Zusammenfassung" not in _pre(page)          # the chat's turns, no summary


@needs_git
def test_chat_view_is_editable_only_for_a_listed_chat_of_a_sink_of_summaries(client, inst, wiki):
    # "medical" is a bank of summaries whose tags filter keeps BASE_ID (area ai) away: the home
    # file is there, but the sink does not list the chat, so there is nothing to correct.
    (inst.home / "areas.txt").write_text("ai\nmedical\n", encoding="utf-8")
    medical = (SUMMARY.replace('name = "summary"', 'name = "medical"')
               .replace('bank = "summary"', 'bank = "medical"') + 'tags = ["medical"]\n')
    _config(inst, HOME, WIKI, SUMMARY, TEAM, medical, ENRICH)
    cfg, db = load_config(inst.config_path), inst.home / "spine.db"
    assert approval_view.editable(cfg, "medical", db, BASE_ID) is not None
    assert approvals_query.read_chat(inst.config_path, "wiki", BASE_ID).editable is not None
    for name, document_id in (("team", BASE_ID), ("wiki", LORA_ID), ("medical", BASE_ID)):
        chat_view = approvals_query.read_chat(inst.config_path, name, document_id)
        assert chat_view.editable is None and chat_view.head is None
    page = _get(client, "/approvals/chat", sink="medical", id=BASE_ID)
    assert "steht nicht zur Freigabe an" in page and "<textarea" not in page


@needs_git
def test_saving_runs_spine_wiki_edit_and_shows_the_chat_again(client, inst, wiki, edits):
    body = "# T\r\n\r\nKorrigiert: Grüße & <Tags>.\r\n"
    response = _edit(client, fingerprint="abc", body=body)
    assert response.status_code == 303
    location = urlsplit(response.headers["Location"])
    assert location.path == "/approvals/chat"
    assert parse_qs(location.query) == {"sink": ["wiki"], "id": [BASE_ID], "saved": ["1"]}
    # The text as the form sent it, CRLF included: run_spine makes it LF (test_app_actions).
    assert edits == [(inst.config_path,
                      ("wiki", "edit", BASE_ID, "--fingerprint", "abc", "--file", "-"), body)]
    page = _get(client, location.path, **{k: v[0] for k, v in parse_qs(location.query).items()})
    assert SAVED in page
    assert SAVED not in _get(client, "/approvals/chat", sink="wiki", id=BASE_ID)


@needs_git
def test_a_save_the_core_refuses_shows_its_message_and_keeps_the_text(client, inst, wiki, edits):
    message = (f"wiki edit: {BASE_ID}: the chat changed since; its summary was written anew, "
               f"reload it\n")
    edits.answer = (2, message)
    typed = "\nMein <b>Text</b> & mehr\n"
    response = _edit(client, fingerprint="posted", body=typed)
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert str(escape(message.strip())) in page
    assert page.index(str(escape(message.strip()))) < page.index("<textarea")
    assert _field(page) == typed
    # The fingerprint the text was written against: saving again is refused until the page is
    # loaded anew, so the text never lands on a summary written since.
    assert '<input type="hidden" name="fingerprint" value="posted">' in page
    assert SAVED not in page and "<b>Text" not in page


@needs_git
def test_a_refusal_keeps_the_text_when_the_chat_is_no_longer_one_to_correct(client, inst, wiki,
                                                                           edits, monkeypatch):
    # The chat grew while the text was being written: the core refuses, and the page read
    # afresh lists it no more (it waits for its enrichment). The message and the text stay.
    edits.answer = (2, "wiki edit: the chat changed since\n")
    read_chat = approvals_query.read_chat
    monkeypatch.setattr(approvals_routes, "read_chat", lambda *args: dataclasses.replace(
        read_chat(*args), chat=None, editable=None))
    response = _edit(client, fingerprint="posted", body="Mein Text.\n")
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert "steht nicht zur Freigabe an" in page and "formaction" not in page
    assert "wiki edit: the chat changed since" in page and _field(page) == "Mein Text.\n"
    assert '<input type="hidden" name="fingerprint" value="posted">' in page
    assert f'<input type="hidden" name="id" value="{BASE_ID}">' in page


@needs_git
def test_saving_while_a_job_runs_is_refused(client, inst, wiki, runner, edits):
    _scenario(inst, {"wait_for": "go"})
    client.post(f"{BASE}/approvals/approve", headers=OWN, data={"sink": "team", "id": BASE_ID})
    job = runner.current()
    _wait_until(lambda: "waiting" in job.tail(100))
    page = _get(client, "/approvals/chat", sink="wiki", id=BASE_ID)
    assert '<button class="btn primary" type="submit" disabled>Speichern</button>' in page
    assert "Freigeben, Ablehnen und Speichern gehen erst danach" in page
    response = _edit(client, body="Mein Text.\n")
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert "Es läuft schon ein Lauf." in page and _field(page) == "Mein Text.\n"
    assert edits == []
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)


@needs_git
@pytest.mark.parametrize("sink, document_id", [
    ("wiki", LORA_ID),                  # it waits for its enrichment: not listed
    ("wiki", "perplexity:nope"),
    ("wiki", "--all"),
    ("home", BASE_ID),                  # no manual sink
    ("nope", BASE_ID),
    ("", BASE_ID),
])
def test_saving_a_chat_the_sink_does_not_list_is_refused(client, inst, wiki, edits, sink,
                                                         document_id):
    response = _edit(client, document_id=document_id, sink=sink)
    assert response.status_code == 303
    assert response.headers["Location"] == "/approvals?error=stale"
    assert edits == []


@needs_git
def test_saving_needs_the_own_origin(client, inst, wiki, edits):
    for headers in ({}, {"Origin": "http://evil.example"}):
        assert _edit(client, headers=headers).status_code == 403
    assert edits == []


@needs_git
def test_saving_writes_the_home_wiki_through_the_core(client, inst, wiki):
    # The real CLI, `python -m spine wiki edit … --file -`: the home file gets the new body, the
    # front matter stays; every sink of summaries shows it. A stale fingerprint writes nothing.
    page = _get(client, "/approvals/chat", sink="wiki", id=BASE_ID)
    fingerprint = re.search(r'name="fingerprint" value="([0-9a-f]+)"', page)[1]
    head = _pre(page)
    before = wiki.read_bytes()
    body = "# T\r\n\r\n## Zusammenfassung\r\n\r\nVon Hand korrigiert: Grüße.\r\n"
    response = _edit(client, fingerprint=fingerprint, body=body)
    assert response.status_code == 303, response.get_data(as_text=True)
    assert response.headers["Location"].endswith("&saved=1")
    for name in ("wiki", "summary"):
        page = _get(client, "/approvals/chat", sink=name, id=BASE_ID, saved="1")
        assert _field(page) == "# T\n\n## Zusammenfassung\n\nVon Hand korrigiert: Grüße.\n"
        assert SAVED in page
    assert _pre(_get(client, "/approvals/chat", sink="wiki", id=BASE_ID)) == head
    after = wiki.read_bytes()
    assert after != before
    assert after[:after.index(b"\n---")] == before[:before.index(b"\n---")]
    response = _edit(client, fingerprint="0" * 64, body="Anders.\n")
    assert response.status_code == 422
    assert ("the chat changed since; its summary was written anew, reload it"
            in response.get_data(as_text=True))
    assert wiki.read_bytes() == after
