"""spine_app: the page "Unbestätigte Fakten". It lists, per wiki sink whose facts this instance
decides (`facts` in its accepts, its maintainer this instance's author), the open proposals (exact
edits of a page of the wiki) with a diff (changed lines, 5 lines of context behind "More
context"), read from the SSOT
(read-only) and the pages in the sink's clone; it decides only by running `spine facts
confirm|reject|release IDs --sink NAME` as a job (tests/app_fake_spine.py in place of
`python -m spine`); the navigation counts the open proposals."""
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

flask = pytest.importorskip("flask")

from spine.facts.store import Fact, FactStore                   # noqa: E402
from spine.log import EventLog                                  # noqa: E402
from spine_app.instance import open_instance                    # noqa: E402
from spine_app.queries.facts import read_facts                  # noqa: E402
from tests.app_helpers import (BASE, OWN, TIMEOUT, app, client, in_english,  # noqa: E402,F401
                               runner, secret, wait_until)
from tests.app_html import Node, english_page, parse           # noqa: E402
from tests.helpers import AUTHOR, AUTHOR_LINE, ingest_copy      # noqa: E402
from tests.wiki_helpers import write_wiki_settings             # noqa: E402

FIX = Path(__file__).parent / "fixtures" / "perplexity"
# A source, and the author a wiki needs.
SOURCE = ('db = "spine.db"\n' + AUTHOR_LINE
          + '[[sources]]\npath = "chats"\nformat = "claude-chat"\n')
FACTS = ('\n[wikis.facts]\nweb_url = "https://forge.invalid/o/facts"\nforge = "forgejo"\n'
         'token_env = "SPINE_TEST_TOKEN"\n[sinks.facts]\nprovider = "wiki"\nwiki = "facts"\n'
         'repo = "facts"\n[enrich]\nbase_url = "http://x"\nmodel = "m"\ntags = "tags.txt"\n')
PORTS = "homelab/ports.md"
HOSTS = "homelab/hosts.md"
PORTS_TEXT = ("---\ntype: reference\n---\n# Ports\n\n| Port | Service |\n|------|---------|\n"
              "| 3000 | Grafana |\n| 9090 | Prometheus |\n")
HOSTS_TEXT = "# Hosts\n\n| Host | IP |\n|------|----|\n| mini | 10.0.0.2 |\n"
CHAT = "perplexity:bfaa551494dd34aa5b7b9c4364d8f952"
ING = "2026-06-06T00:00:00+00:00"


def fact(key, value, *, date="2026-11-30T10:00:00+00:00", origin="observed", doc=CHAT,
         user=AUTHOR, title="", chat_path=None):
    return Fact(doc, date, "homelab", "port", key, value, "mini", "confirmed", origin,
                user=user, title=title, chat_path=chat_path)


# The facts of the three proposals of `inst`, as the instances' files give them to the basket.
TAKEN = (fact("Grafana port", "3001", date="2026-11-20T10:00:00+00:00"),
         fact("Prometheus port", "9091", origin="user"),
         fact("mini ip", "10.0.0.3"))


@pytest.fixture
def inst(tmp_path):
    """An instance with a wiki sink "facts" whose facts it decides (its settings: accepts facts,
    the maintainer AUTHOR) whose clone holds PORTS and HOSTS, and a SSOT with one chat (CHAT)
    and three open proposals of the own user's facts: two for PORTS (newest chat first:
    Prometheus), one for HOSTS; pages by name."""
    inst = open_instance(None, home=tmp_path / "inst")
    inst.config_path.write_text(SOURCE + FACTS, encoding="utf-8")
    (inst.home / "tags.txt").write_text("ai\n", encoding="utf-8")
    clone = inst.home / "facts" / "homelab"
    clone.mkdir(parents=True)
    (inst.home / "facts" / PORTS).write_text(PORTS_TEXT, encoding="utf-8")
    (inst.home / "facts" / HOSTS).write_text(HOSTS_TEXT, encoding="utf-8")
    write_wiki_settings(inst.home / "facts", accepts=["facts"])
    db = inst.home / "spine.db"
    with closing(EventLog(db)) as log:
        ingest_copy(FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md",
                    source="perplexity", log=log, now=ING)
    with closing(FactStore(db)) as store:
        store.take("facts", TAKEN)
        by_key = {e.fact.key: e.id for e in store.unassigned("facts")}
        store.add_proposal("facts", PORTS, "| 3000 | Grafana |", "| 3001 | Grafana |",
                           "Another port.", [by_key["Grafana port"]], when="2026-12-01T00:00:00")
        store.add_proposal("facts", PORTS, "| 9090 | Prometheus |",
                           "| 9091 | Prometheus |", "Newer.", [by_key["Prometheus port"]],
                           when="2026-12-01T00:00:00")
        store.add_proposal("facts", HOSTS, "| mini | 10.0.0.2 |", "| mini | 10.0.0.3 |",
                           "New address.", [by_key["mini ip"]], when="2026-12-01T00:00:00")
    return inst


def _page(client, path="/facts") -> Node:
    response = client.get(f"{BASE}{path}")
    assert response.status_code == 200, response.status_code
    return parse(response.get_data(as_text=True))


def _where(address: str) -> tuple[str, dict[str, list[str]], str]:
    """(path, query, fragment) of an address the app sends the browser to."""
    parts = urlsplit(address)
    return parts.path, parse_qs(parts.query), unquote(parts.fragment)


def _ids(inst) -> dict[str, int]:
    with closing(FactStore(inst.home / "spine.db", readonly=True)) as store:
        return {p.new: p.id for p in store.open("facts")}


def test_page_lists_open_grouped_by_page(client, inst):
    page = _page(client)
    assert [p["data-page"] for p in page.all("[data-page]")] == [HOSTS, PORTS]
    ports = page.one(f'[data-page="{PORTS}"]')
    rows = ports.all("[data-proposal]")
    for row in rows:                    # each diff names its file, linked to its forge page
        link = row.one("[data-file] a")
        assert link.text == PORTS
        assert link["href"] == f"https://forge.invalid/o/facts/src/branch/main/{PORTS}"
    assert [r.one("[data-fact]").text for r in rows] == [      # newest chat first
        "homelab Prometheus port = 9091", "homelab Grafana port = 3001"]
    first = rows[0]
    assert "von dir gesagt" in first.one("[data-origin]").text
    assert "gesehen" in rows[1].one("[data-origin]").text
    assert first.one("a[href^='/chats/chat']")["href"].startswith(f"/chats/chat?id={CHAT}")
    assert "2026-11-30" in first.text and "Newer." in first.text
    lines = [(l["data-kind"], l.text) for l in first.all("[data-diff] [data-kind]")]
    assert ("-", "| 9090 | Prometheus |") in lines and ("+", "| 9091 | Prometheus |") in lines
    assert (" ", "| 3000 | Grafana |") in lines                  # context
    assert first.one("input[name=id]")["value"] == str(_ids(inst)["| 9091 | Prometheus |"])


def _buttons(node: Node) -> dict[str, str]:
    """The text of each button of `node` -> the command its form action runs."""
    return {b.text.strip(): b["formaction"].rsplit("/", 1)[-1] for b in node.all("button")}


def test_changed_place_shown_without_yes_button(client, inst):
    """No "Ja" without a diff, but "Neu abgleichen": release, which writes nothing and puts the
    facts back for the next run to match against the page as it is; "Nein" rejects."""
    (inst.home / "facts" / HOSTS).write_text("# Hosts\n\nnothing here\n", encoding="utf-8")
    page = _page(client)
    hosts = page.one(f'[data-page="{HOSTS}"]')
    assert "Stelle geändert" in hosts.text and "Neu abgleichen" in hosts.text
    assert hosts.all("[data-diff]") == []
    assert hosts.one("[data-file] a").text == HOSTS        # the file stays named without a diff
    assert _buttons(hosts) == {"Neu abgleichen": "release", "Nein": "reject"}
    ports = page.one(f'[data-page="{PORTS}"]').all("[data-proposal]")
    assert [_buttons(row) for row in ports] == [{"Ja": "confirm", "Nein": "reject"}] * 2


def test_unreadable_page_offers_match_again_and_is_logged(client, inst, caplog):
    (inst.home / "facts" / HOSTS).write_bytes(b"# Hosts\n\xff\xfe\n")       # not UTF-8
    with caplog.at_level("WARNING", logger="spine_app.queries.facts"):
        hosts = _page(client).one(f'[data-page="{HOSTS}"]')
    assert _buttons(hosts) == {"Neu abgleichen": "release", "Nein": "reject"}
    assert "Stelle geändert" in hosts.text
    (record,) = [r for r in caplog.records if r.name == "spine_app.queries.facts"]
    assert HOSTS in record.getMessage() and "cannot be read" in record.getMessage()


def test_confirm_starts_job_with_ids_and_sink(client, inst, runner):
    ids = _ids(inst)
    a, b = ids["| 3001 | Grafana |"], ids["| 9091 | Prometheus |"]
    response = client.post(f"{BASE}/facts/confirm", headers=OWN,
                           data={"sink": "facts", "id": [str(a), str(b), str(a)]})
    assert response.status_code == 303 and response.headers["Location"] == "/facts"
    job = runner.current()
    assert job is not None and job.wait(TIMEOUT)
    assert job.title == "Bestätigen: facts"
    assert [s.argv for s in job.steps] == [("facts", "confirm", str(a), str(b), "--sink",
                                            "facts")]


def test_reject_starts_job(client, inst, runner):
    pid = _ids(inst)["| 3001 | Grafana |"]
    response = client.post(f"{BASE}/facts/reject", headers=OWN,
                           data={"sink": "facts", "id": str(pid)})
    assert response.status_code == 303
    job = runner.current()
    assert job.title == "Ablehnen: facts" and job.wait(TIMEOUT)
    assert [s.argv for s in job.steps] == [("facts", "reject", str(pid), "--sink", "facts")]


def test_the_page_shows_the_job_and_returns_to_itself(client, inst, runner):
    """While a decision runs, the page's run panel polls for the facts page, and once the job
    ended the browser is sent back there, not to the overview."""
    (inst.home / "fake.json").write_text(json.dumps([{"lines": ["rejected x"],
                                                      "wait_for": "go"}]), encoding="utf-8")
    pid = _ids(inst)["| 3001 | Grafana |"]
    client.post(f"{BASE}/facts/reject", headers=OWN, data={"sink": "facts", "id": str(pid)})
    job = runner.current()
    wait_until(lambda: "waiting" in job.tail(100))
    assert _page(client).one("#run")["hx-get"] == "/run?back=facts"
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    response = client.get(f"{BASE}/run", query_string={"back": "facts"})
    assert response.headers["HX-Redirect"] == "/facts"
    response = client.post(f"{BASE}/run/cancel", data={"back": "facts"}, headers=OWN)
    assert response.headers["Location"] == "/facts"


def test_once_the_job_ended_the_page_stands_where_it_was_decided(client, inst, runner):
    """A decision names the page of the wiki it is about (`page`): the browser comes back at that
    page's proposals, and the run panel, which loads the page anew once the job ended, takes the
    place along (`at`) and returns there too, not to the top."""
    (inst.home / "fake.json").write_text(json.dumps([{"lines": ["rejected x"],
                                                      "wait_for": "go"}]), encoding="utf-8")
    pid, place = _ids(inst)["| mini | 10.0.0.3 |"], f"facts-facts-{HOSTS}"
    response = client.post(f"{BASE}/facts/reject", headers=OWN,
                           data={"sink": "facts", "id": str(pid), "page": HOSTS})
    assert _where(response.headers["Location"]) == ("/facts", {"at": [place]}, place)
    job = runner.current()
    wait_until(lambda: "waiting" in job.tail(100))
    poll = _page(client, response.headers["Location"]).one("#run")["hx-get"]
    assert _where(poll) == ("/run", {"back": ["facts"], "at": [place]}, "")
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    done = client.get(f"{BASE}{poll}")
    assert _where(done.headers["HX-Redirect"]) == ("/facts", {}, place)   # the address stays plain
    response = client.post(f"{BASE}/run/cancel", data={"back": "facts", "at": place}, headers=OWN)
    assert _where(response.headers["Location"]) == ("/facts", {}, place)


def test_match_again_starts_release_job(client, inst, runner):
    pid = _ids(inst)["| mini | 10.0.0.3 |"]
    response = client.post(f"{BASE}/facts/release", headers=OWN,
                           data={"sink": "facts", "id": str(pid)})
    assert response.status_code == 303
    job = runner.current()
    assert job.title == "Neu abgleichen: facts" and job.wait(TIMEOUT)
    assert [s.argv for s in job.steps] == [("facts", "release", str(pid), "--sink", "facts")]


def test_refuses_unknown_ids_empty_and_other_commands(client, inst, runner):
    def post(command, **data):
        return client.post(f"{BASE}/facts/{command}", headers=OWN, data=data)
    assert post("confirm", sink="facts", id="99999").headers["Location"] == "/facts?error=stale"
    assert post("confirm", sink="facts").headers["Location"] == "/facts?error=none"
    assert post("confirm", sink="nope", id="1").headers["Location"] == "/facts?error=stale"
    assert post("delete", sink="facts", id="1").status_code == 404
    many = [str(i) for i in range(201)]
    assert post("confirm", sink="facts", id=many).headers["Location"] == "/facts?error=toomany"
    assert runner.current() is None


def test_a_decision_on_an_unusable_config_or_ssot_starts_no_job(client, inst, runner,
                                                                monkeypatch):
    """A spine.toml the core rejects sends the decision to the settings; an SSOT that cannot be
    read, or a job that cannot start, comes back with its error; no job runs."""
    from spine_app.queries.facts import open_ids
    from spine_app.queries.ssot import DB_ERRORS, ConfigUnusable
    pid = str(_ids(inst)["| 3001 | Grafana |"])

    def post():
        return client.post(f"{BASE}/facts/confirm", headers=OWN, data={"sink": "facts", "id": pid})
    monkeypatch.setattr("spine_app.web.facts.start_job", lambda title, steps: "busy")
    assert post().headers["Location"] == "/facts?error=busy"
    good = inst.config_path.read_text(encoding="utf-8")
    inst.config_path.write_text(good + "aproval = 1\n", encoding="utf-8")     # rejected
    with pytest.raises(ConfigUnusable):
        open_ids(inst.config_path, "facts")
    assert "error=config" in post().headers["Location"]
    inst.config_path.write_text(good, encoding="utf-8")
    (inst.home / "spine.db").write_bytes(b"not a database, just bytes" * 10)
    with pytest.raises(DB_ERRORS):
        open_ids(inst.config_path, "facts")
    assert post().headers["Location"] == "/facts?error=unavailable"
    assert runner.current() is None


def test_nav_shows_count(client, inst):
    item = _page(client, "/").one("nav").one('a[href="/facts"]')
    assert "Unbestätigte Fakten" in item.text and item.chips == ["3"]
    assert item.one("[data-chip]")["title"] == "3 Fakten offen"
    page = _page(client)
    assert page.one("nav").one('a[href="/facts"]').get("aria-current") == "page"
    with closing(FactStore(inst.home / "spine.db")) as store:
        for p in store.open("facts"):
            store.resolve("facts", p.id, "rejected")
    assert _page(client, "/").one("nav").one('a[href="/facts"]').chips == []


def test_the_overview_links_the_open_facts_like_the_navigation(client, inst):
    # The tile's line and the navigation's badge say the same; with none open there is neither.
    tile = _page(client, "/").one("[data-card=chats]")
    assert tile.one("a", text="3 Fakten offen")["href"] == "/facts"
    with closing(FactStore(inst.home / "spine.db")) as store:
        first, *rest = store.open("facts")
        for p in rest:
            store.resolve("facts", p.id, "rejected")
        assert _page(client, "/").one("[data-card=chats]").one("a", text="1 Fakt offen")
        store.resolve("facts", first.id, "rejected")
    assert _page(client, "/").one("[data-card=chats]").all('a[href="/facts"]') == []


def test_no_wiki_whose_facts_are_decided_here_no_nav_entry(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _page(client, "/").one("[data-card=chats]").all('a[href="/facts"]') == []
    assert _page(client, "/").one("nav").all('a[href="/facts"]') == []
    inst.config_path.write_text(SOURCE + "aproval = 1\n", encoding="utf-8")      # rejected
    assert _page(client, "/settings/sinks").one("nav").all('a[href="/facts"]') == []


def test_missing_db_is_empty(client, inst):
    (inst.home / "spine.db").unlink()
    view = read_facts(inst.config_path)
    assert view.total == 0 and view.db_error is None
    page = _page(client)
    assert page.all("[data-proposal]") == []
    assert not (inst.home / "spine.db").exists()           # reading never creates it


def test_page_reads_ssot_read_only(client, inst):
    db = inst.home / "spine.db"

    def dump():
        con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            return list(con.iterdump())
        finally:
            con.close()
    before = dump()
    _page(client)
    assert dump() == before


def test_read_facts_view(inst):
    view = read_facts(inst.config_path)
    assert view.total == 3 and view.config_error is None
    [sink] = view.sinks
    assert [p.page for p in sink.pages] == [HOSTS, PORTS]
    assert all(pv.diff for pf in sink.pages for pv in pf.proposals)


def test_page_in_english(client, inst):
    (inst.home / "facts" / HOSTS).write_text("# Hosts\n\nnothing here\n", encoding="utf-8")
    page = english_page(in_english(client).get(f"{BASE}/facts"))
    assert "said by you" in page.text and "seen" in page.text
    assert _buttons(page.one(f'[data-page="{HOSTS}"]')) == {"Match again": "release",
                                                           "No": "reject"}
    assert page.one("nav").one('a[href="/facts"]').one("[data-chip]")["title"] == "3 facts open"


LONG_HOSTS = ("\n".join(f"line {i}" for i in range(1, 8)) + "\n| mini | 10.0.0.2 |\n"
              + "\n".join(f"after {i}" for i in range(1, 8)) + "\n")


def test_diff_marks_rows_beyond_one_line_of_context_as_far(client, inst):
    (inst.home / "facts" / HOSTS).write_text(LONG_HOSTS, encoding="utf-8")
    item = _page(client).one(f'[data-page="{HOSTS}"]').one("[data-proposal]")
    far = [r.text for r in item.all("[data-diff] .far")]
    near = [r.text for r in item.all("[data-diff] [data-kind]") if "far" not in r["class"].split()]
    assert far == ["line 3", "line 4", "line 5", "line 6", "after 2", "after 3", "after 4",
                   "after 5"]
    assert near == ["line 7", "| mini | 10.0.0.2 |", "| mini | 10.0.0.3 |", "after 1"]
    toggle = item.one("details.more")                    # a toggle before the diff, closed
    assert not toggle.has("open") and "Mehr Kontext" in toggle.text


def test_more_context_names_the_diff_it_opens(client, inst):
    (inst.home / "facts" / HOSTS).write_text(LONG_HOSTS, encoding="utf-8")
    item = _page(client).one(f'[data-page="{HOSTS}"]').one("[data-proposal]")
    controls = item.one("details.more summary")["aria-controls"]
    assert item.one("[data-diff]")["id"] == controls and controls.startswith("diff-facts-")


def test_the_gap_between_two_places_is_never_folded():
    from spine_app.queries.facts import _far
    diff = [(" ", "a"), (" ", "b"), ("-", "c"), ("+", "C"), (" ", "d"), (" ", "e"),
            ("@", "…"), (" ", "f"), (" ", "g"), ("-", "h"), ("+", "H"), (" ", "i")]
    assert sorted(_far(diff)) == [0, 5, 7]


def test_no_more_context_toggle_without_far_rows(client, inst):
    (inst.home / "facts" / HOSTS).write_text("a\n| mini | 10.0.0.2 |\nb\n", encoding="utf-8")
    item = _page(client).one(f'[data-page="{HOSTS}"]').one("[data-proposal]")
    assert item.all("details.more") == [] and item.all("[data-diff] .far") == []


def test_more_context_texts_in_both_languages():
    import tomllib
    root = Path(__file__).parent.parent / "spine_app" / "i18n"
    en, de = (tomllib.loads((root / f"{n}.toml").read_text(encoding="utf-8"))["facts"]
              for n in ("en", "de"))
    assert en["more_context"] == "More context" and de["more_context"] == "Mehr Kontext"


def test_diff_has_no_text_between_its_rows(client, inst):
    """Each row is a block of its own: a line break between rows would show in the <pre> as an
    empty line, and a hidden far row would leave its break behind."""
    (inst.home / "facts" / HOSTS).write_text(LONG_HOSTS, encoding="utf-8")
    html = client.get(f"{BASE}/facts").get_data(as_text=True)
    diffs = re.findall(r"<pre class=\"diff\"[^>]*>(.*?)</pre>", html, re.DOTALL)
    assert diffs
    for diff in diffs:
        assert re.sub(r"<span [^>]*>.*?</span>", "", diff, flags=re.DOTALL) == ""


def test_no_per_fact_with_more_than_one_fact(client, inst, runner):
    """A proposal of several facts has a box (x) beside each fact that marks it, nothing sent;
    "Reject marked" rejects the marked ones only, as `spine facts reject ID --fact N…`, and the
    page comes back at the page of the facts wiki; while one is marked (CSS) Yes is greyed out
    beside a hint. One with one fact has no box (its No does the same)."""
    with closing(FactStore(inst.home / "spine.db")) as store:
        open_ = store.open("facts")
        two = next(p for p in open_ if p.page == HOSTS)
        store.take("facts", (*TAKEN, fact("mini ssh", "22"), fact("mini user", "ann")))
        extra = [e.id for e in store.unassigned("facts") if e.fact.key in ("mini ssh", "mini user")]
        store.release("facts", two.id)
        ids = [e.id for e in two.entries] + extra
        pid = store.add_proposal("facts", HOSTS, two.old, two.new, "two", ids,
                                 when="2026-12-01T00:00:00+00:00")
    page = _page(client)
    item = page.one(f'[data-proposal="{pid}"]')
    boxes = item.all("[data-fact-no]")
    assert [b["value"] for b in boxes] == [str(i) for i in ids]
    assert all(b["type"] == "checkbox" and b["name"] == "fact" for b in boxes)
    assert all(r.all("[data-fact-no]") == [] for r in page.all("[data-proposal]")
               if r["data-proposal"] != str(pid))
    assert _buttons(item) == {"Ja": "confirm", "Nein": "reject", "Markierte ablehnen": "reject"}
    assert "nächsten Lauf" in item.one("[data-marked-hint]").text
    group = page.one(f'[data-page="{HOSTS}"]')
    assert group["id"] == f"facts-facts-{HOSTS}" and item.one('input[name="page"]')["value"] == HOSTS
    response = client.post(f"{BASE}/facts/reject", headers=OWN, data={
        "sink": "facts", "id": str(pid), "fact": [str(ids[1]), str(ids[2])], "page": HOSTS})
    assert response.status_code == 303
    assert _where(response.headers["Location"])[2] == f"facts-facts-{HOSTS}"
    job = runner.current()
    assert job.wait(TIMEOUT)
    assert [s.argv for s in job.steps] == [
        ("facts", "reject", str(pid), "--fact", str(ids[1]), "--fact", str(ids[2]),
         "--sink", "facts")]


def test_no_per_fact_refuses_a_bad_fact(client, inst, runner):
    pid = _ids(inst)["| mini | 10.0.0.3 |"]
    def post(**data):
        return client.post(f"{BASE}/facts/reject", headers=OWN, data={"sink": "facts", **data})
    assert post(id=str(pid), fact="x").headers["Location"] == "/facts?error=stale"
    assert post(id=str(pid), fact=["1", "²"]).headers["Location"] == "/facts?error=stale"
    assert post(id=[str(pid), str(pid + 1)], fact="1").headers["Location"] == "/facts?error=stale"
    # Yes is only greyed out while a fact is marked: sent anyway (a key), it says why not.
    response = client.post(f"{BASE}/facts/confirm", headers=OWN, data={
        "sink": "facts", "id": str(pid), "fact": "1"})
    assert response.headers["Location"] == "/facts?error=marked"
    assert "kein Ja" in _page(client, "/facts?error=marked").text


def test_two_wikis_whose_facts_are_decided_here_each_have_their_card(client, inst, runner):
    """Two wikis whose facts this instance decides, side by side: a card each, with its own
    proposals; the same page in both has an anchor per sink; deciding names the sink of the
    card."""
    with inst.config_path.open("a", encoding="utf-8") as f:
        f.write('\n[wikis.home]\nweb_url = "https://forge.invalid/o/home"\nforge = "forgejo"\n'
                'token_env = "SPINE_TEST_TOKEN"\n[sinks.home]\nprovider = "wiki"\n'
                'wiki = "home"\nrepo = "home"\nhome = true\n')
    (inst.home / "home" / "homelab").mkdir(parents=True)
    (inst.home / "home" / HOSTS).write_text(HOSTS_TEXT, encoding="utf-8")
    write_wiki_settings(inst.home / "home", accepts=["chats", "facts"])
    with closing(FactStore(inst.home / "spine.db")) as store:
        store.take("home", [fact("mini ip", "10.0.0.4")])
        (entry,) = store.unassigned("home")
        pid = store.add_proposal("home", HOSTS, "| mini | 10.0.0.2 |",
                                 "| mini | 10.0.0.4 |", "Home.", [entry.id],
                                 when="2026-12-01T00:00:00")
    page = _page(client)
    facts_card, home_card = page.one("#sink-facts"), page.one("#sink-home")
    assert [p["data-proposal"] for p in home_card.all("[data-proposal]")] == [str(pid)]
    assert str(pid) not in [p["data-proposal"] for p in facts_card.all("[data-proposal]")]
    assert home_card.one(f'[data-page="{HOSTS}"]')["id"] == f"facts-home-{HOSTS}"
    assert facts_card.one(f'[data-page="{HOSTS}"]')["id"] == f"facts-facts-{HOSTS}"
    assert home_card.one('input[name="sink"]')["value"] == "home"
    # An id of the one sink is no id of the other.
    stale = client.post(f"{BASE}/facts/reject", headers=OWN, data={"sink": "facts", "id": str(pid)})
    assert stale.headers["Location"] == "/facts?error=stale"
    response = client.post(f"{BASE}/facts/reject", headers=OWN,
                           data={"sink": "home", "id": str(pid), "page": HOSTS})
    assert _where(response.headers["Location"])[2] == f"facts-home-{HOSTS}"
    job = runner.current()
    assert job.wait(TIMEOUT)
    assert [s.argv for s in job.steps] == [("facts", "reject", str(pid), "--sink", "home")]


OTTO_CHAT = "chats/2026/2026-11-28-ports-ab12.md"


def _otto(inst, *facts) -> int:
    """One more proposal for HOSTS (of the facts `facts`, besides those of `inst`); its id."""
    with closing(FactStore(inst.home / "spine.db")) as store:
        store.take("facts", (*TAKEN, *facts))
        keys = {f.key for f in facts}
        ids = [e.id for e in store.unassigned("facts") if e.fact.key in keys]
        return store.add_proposal("facts", HOSTS, "| mini | 10.0.0.2 |",
                                  "| mini | 10.0.0.9 |", "Otto's.", ids,
                                  when="2026-12-01T00:00:00")


def test_evidence_links_the_chat_file_on_the_forge(client, inst):
    """Otto's fact whose chat has a file in the wiki: its title links the file on the forge, and
    it says who said it; in English too."""
    pid = _otto(inst, fact("mini dns", "10.0.0.53", doc="claude:x", user="otto",
                           title="Ports of the mini", chat_path=OTTO_CHAT))
    item = _page(client).one(f'[data-proposal="{pid}"]')
    link = item.one("[data-chat] a")
    assert link["href"] == f"https://forge.invalid/o/facts/src/branch/main/{OTTO_CHAT}"
    assert link.text == "Ports of the mini"
    assert "gesagt von otto" in item.one("[data-origin]").text
    assert "2026-11-30" in item.one("[data-chat]").text
    page = english_page(in_english(client).get(f"{BASE}/facts"))
    assert "said by otto" in page.one(f'[data-proposal="{pid}"]').one("[data-origin]").text


def test_evidence_of_the_own_fact_without_a_file_links_the_own_chat_page(client, inst):
    item = _page(client).one(f'[data-page="{PORTS}"]').all("[data-proposal]")[0]
    link = item.one("[data-chat] a")
    assert link["href"] == f"/chats/chat?id={CHAT}"       # url_for('chats.chat', id=…)


def test_evidence_of_the_own_author_from_another_instance_is_text(client, inst):
    """A fact of the same author that another instance (the Mac mini) shared, of a chat that
    is not in this instance's SSOT: no link to the app's own chat page (it has no such chat),
    the title as text; and it is no other user's."""
    pid = _otto(inst, fact("mini dns", "10.0.0.53", doc="claude:mini-only",
                           title="Ports, on the mini"))
    item = _page(client).one(f'[data-proposal="{pid}"]')
    chat = item.one("[data-chat]")
    assert chat.all("a") == [] and "Ports, on the mini" in chat.text
    assert "gesagt von" not in item.one("[data-origin]").text


def test_evidence_of_another_user_without_a_file_is_text(client, inst):
    pid = _otto(inst, fact("mini dns", "10.0.0.53", doc="claude:x", user="otto",
                           title="Ports of the mini"))
    chat = _page(client).one(f'[data-proposal="{pid}"]').one("[data-chat]")
    assert chat.all("a") == [] and "Ports of the mini" in chat.text


def test_a_wiki_another_maintainer_decides_is_not_shown(client, inst):
    """The facts of a wiki whose maintainer is another (a former maintainer's proposals stay in
    its SSOT): no card, nothing counted, no ids to decide."""
    write_wiki_settings(inst.home / "facts", accepts=["facts"], maintainer="otto")
    view = read_facts(inst.config_path)
    assert view.sinks == () and view.total == 0
    page = _page(client)
    assert page.all("[data-proposal]") == [] and page.all("#sink-facts") == []
    assert _page(client, "/").one("nav").all('a[href="/facts"]') == []
    pid = _ids(inst)["| mini | 10.0.0.3 |"]
    response = client.post(f"{BASE}/facts/reject", headers=OWN,
                           data={"sink": "facts", "id": str(pid)})
    assert response.headers["Location"] == "/facts?error=stale"


@pytest.mark.parametrize("chat_path", ["../secrets.md", "https://evil.invalid/x.md",
                                       "chats/2026/x.txt", "_facts/otto.json"])
def test_evidence_with_a_chat_path_of_another_shape_is_text(client, inst, chat_path):
    """A `chat_path` from another user's file that is no chat file's path (chats/<year>/<name>.md)
    makes no forge link: Otto's chat is text."""
    pid = _otto(inst, fact("mini dns", "10.0.0.53", doc="claude:x", user="otto",
                           title="Ports of the mini", chat_path=chat_path))
    chat = _page(client).one(f'[data-proposal="{pid}"]').one("[data-chat]")
    assert chat.all("a") == [] and "Ports of the mini" in chat.text
