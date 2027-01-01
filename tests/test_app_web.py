"""spine_app.web: the overview page, runs ("Jetzt aktualisieren") and quitting, behind the guards
of a web app on 127.0.0.1 (spec §5.11): the Host check, the Origin check of changing requests and
the instance's cookie. Runs use tests/app_fake_spine.py in place of `python -m spine`."""
import pytest

flask = pytest.importorskip("flask")

import hashlib                                                  # noqa: E402
import hmac                                                     # noqa: E402
import json                                                     # noqa: E402
import os                                                       # noqa: E402
import re                                                       # noqa: E402
import sys                                                      # noqa: E402
import threading                                                # noqa: E402
import time                                                     # noqa: E402
from contextlib import closing                                  # noqa: E402
from datetime import date                                       # noqa: E402
from pathlib import Path                                        # noqa: E402
from types import SimpleNamespace                               # noqa: E402

from spine.check import _thinking_result                        # noqa: E402
from spine.cli import main                                      # noqa: E402
from spine.enrich.llm import AnswerCutOff                       # noqa: E402
from spine.enrich.tags import stale_tags_warning                # noqa: E402
from spine.enrich.thinking import (THINKING_LINE, ThinkingFinding,  # noqa: E402
                                   ThinkingWay)
from spine.log import EventLog                                  # noqa: E402
from spine.messages import (MESSAGE_LINE, Message, coded, messages_of,  # noqa: E402
                            record_messages)
from spine.messages import parse_line as parse_message          # noqa: E402
from spine.runlog import RunLog                                 # noqa: E402
from spine.wiki.paths import PATHS_FILE, render_paths          # noqa: E402
from spine.wiki.repo import MissingWorkingCopy                  # noqa: E402
from spine_app import companions                                # noqa: E402
from spine_app.companions import COLLICULUS, THALAMUS, CompanionError  # noqa: E402
from spine_app.actions import Runner, StepProgress, one_step    # noqa: E402
from spine_app.instance import load_or_create_secret, open_instance  # noqa: E402
from spine_app.queries.overview import RunInfo                  # noqa: E402
from spine_app.thinking import (NOTE_HELD, NOTE_MODEL_CHANGED,  # noqa: E402
                                NOTE_NOT_WRITTEN, NOTE_OFF, NOTE_RAISED)
from spine_app.web import create_app                            # noqa: E402
from spine_app.web.filters import local_time                    # noqa: E402
from spine_app.web.overview import _companion_row, run_starts, runs_now                  # noqa: E402
from spine_app.web.run_panel import (RUN_LINES, run_bar, run_context,  # noqa: E402
                                     run_hints)
from spine_app.web.security import cookie_name                  # noqa: E402
from spine_app.web.sidebar import sidebar_cookie                # noqa: E402
from tests.app_helpers import (BASE, FAKE, OWN, PORT, TIMEOUT, fake_colliculus, fake_thalamus,  # noqa: E402,F401
                               in_english, in_german, in_request, log_in, output_value, runner,
                               secret, strict, companion_handovers, companion_scenario,
                               wait_until)
from tests.app_html import (UMLAUT, Node, disabled, english_page, fields, is_open,  # noqa: E402
                            notes, parse)
from tests.helpers import AUTHOR_LINE, alive                    # noqa: E402
from tests.wiki_helpers import write_wiki_settings              # noqa: E402

FIX_CLAUDE_CODE = Path(__file__).parent / "fixtures" / "claude_code"
HTMX = Path(__file__).parent.parent / "spine_app" / "web" / "static" / "htmx.min.js"
HTMX_SHA256 = "d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717"   # htmx 2.0.11
TODAY = date(2026, 3, 2)            # a past Monday: a page that ignored `today` would differ


class Shutdown:
    """A shutdown that counts its calls."""
    def __init__(self):
        self.calls = 0

    def __call__(self):
        self.calls += 1


# A source, and the author a wiki sink needs.
CONFIGURED = ('db = "spine.db"\n' + AUTHOR_LINE
              + '[[sources]]\npath = "chats"\nformat = "claude-chat"\n')


def strict_app(*args, **kwargs):
    """create_app, with a missing text failing (app_helpers.strict)."""
    return strict(create_app(*args, **kwargs))


@pytest.fixture
def inst(tmp_path):
    """An instance with a source: / shows its overview (without one, / opens the settings, see
    tests/test_app_settings_web.py)."""
    inst = open_instance(None, home=tmp_path / "inst")
    inst.config_path.write_text(CONFIGURED, encoding="utf-8")
    return inst


@pytest.fixture
def shutdown():
    return Shutdown()


@pytest.fixture
def app(inst, secret, shutdown):
    return strict_app(inst, secret=secret, port=PORT, shutdown=shutdown, today=lambda: TODAY)


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def german(app):
    """The test within a request of the app in German: run_context and run_hints make their
    texts in the request's language."""
    with in_request(app, "de"):
        yield


def _quit(client, headers):
    """POST /quit with `headers`; the response is closed, so its close callbacks have run."""
    with client.post(f"{BASE}/quit", headers=headers) as response:
        status = response.status_code
    return status


def _page(client, path: str = "/", **kwargs) -> Node:
    """The page at `path` as the user sees it."""
    return parse(client.get(f"{BASE}{path}", **kwargs).get_data(as_text=True))


def _last_run(page: Node) -> Node:
    """The overview's tile of the last run."""
    return page.one("[data-card=last-run]")


def _lines(page: Node, sink: str) -> list[str]:
    """The texts of the lines of the sink `sink` in the overview's last run, in their order."""
    return [line.text for line in _last_run(page).all(f'[data-sink="{sink}"]')]


def _marks(page: Node, sink: str) -> list[tuple[str, str]]:
    """What the lines of the sink `sink` in the overview's last run mark as an error (red) or as
    held back (grey): (the mark, the text marked), in their order; a whole line or a part of it."""
    return [(marked["data-mark"], marked.text)
            for line in _last_run(page).all(f'[data-sink="{sink}"]')
            for marked in ([line] if line.has("data-mark") else line.all("[data-mark]"))]


def _started(inst) -> str:
    """The start of the instance's last run as the page shows it (in local time: the template's
    own filter, so a test holds in every time zone)."""
    with closing(RunLog(inst.home / "spine.db", readonly=True)) as runs:
        return local_time(runs.last()[0].started_at, "de")


def _button(page: Node) -> Node:
    """The overview's "Jetzt aktualisieren"."""
    return page.one("button", text="Jetzt aktualisieren")


def test_foreign_host_is_refused(client, secret):
    log_in(client, secret)
    for path in ("/", "/health"):
        assert client.get(f"http://evil.example:{PORT}{path}").status_code == 403


def test_localhost_host_is_accepted(client):
    assert client.get(f"http://localhost:{PORT}/health").status_code == 200


def test_own_host_on_another_port_is_refused(client):
    assert client.get("http://127.0.0.1:9999/health").status_code == 403


def test_the_allowed_port_is_read_per_request(app, client):
    app.config["PORT"] = 50000          # what a server started on port 0 sets once it has one
    assert client.get(f"{BASE}/health").status_code == 403
    assert client.get("http://127.0.0.1:50000/health").status_code == 200


def test_health_names_the_app_and_the_instance(client, inst):
    response = client.get(f"{BASE}/health")
    assert response.status_code == 200
    assert response.get_json() == {"app": "spine-app", "instance": inst.instance_id}


def test_health_with_a_nonce_proves_the_secret(client, inst, secret):
    nonce = "0123456789abcdef" * 2
    response = client.get(f"{BASE}/health", query_string={"nonce": nonce})
    assert response.status_code == 200
    expected = hmac.new(secret.encode(), b"spine-app health " + nonce.encode(),
                        hashlib.sha256).hexdigest()
    assert response.get_json() == {"app": "spine-app", "instance": inst.instance_id,
                                   "proof": expected}
    assert secret not in response.get_data(as_text=True)
    other = client.get(f"{BASE}/health", query_string={"nonce": "f" * 32}).get_json()["proof"]
    assert other != expected                # bound to the nonce


@pytest.mark.parametrize("nonce", ["", "abc", "0" * 31, "0" * 33, "g" * 32, "A" * 32])
def test_health_without_a_valid_nonce_gives_no_proof(client, inst, nonce):
    response = client.get(f"{BASE}/health", query_string={"nonce": nonce})
    assert response.status_code == 200
    assert response.get_json() == {"app": "spine-app", "instance": inst.instance_id}


def test_without_cookie_shows_the_locked_page(client):
    response = client.get(f"{BASE}/")
    assert response.status_code == 401
    # A browser without the language cookie (nor Accept-Language) reads it in English.
    assert "Please open the app with its shortcut" in response.get_data(as_text=True)
    # A page of a refused request loads no script (nor does the refusal of a changing one).
    assert parse(response.get_data(as_text=True)).all("script") == []
    refused = client.post(f"{BASE}/quit", headers={"Origin": "http://evil.example"})
    assert refused.status_code == 403 and parse(refused.get_data(as_text=True)).all("script") == []


def test_a_warning_is_an_alert_and_a_confirmation_a_status(client, inst, secret):
    # A screen reader says a warning (the job did not start) at once.
    page = _page(log_in(client, secret), "/?error=busy")
    [warning] = page.all("[data-note=warn]")
    assert warning["role"] == "alert" and warning.text == "Es läuft schon ein Lauf."


def test_start_sets_the_cookie_and_redirects_without_the_key(client, inst, secret):
    response = client.get(f"{BASE}/start", query_string={"key": secret})
    assert response.status_code == 303
    assert response.headers["Location"].endswith("/")
    assert "key" not in response.headers["Location"]
    set_cookie = response.headers["Set-Cookie"]
    assert set_cookie.startswith(f"{cookie_name(inst)}=")
    for attribute in ("HttpOnly", "SameSite=Strict", "Max-Age=31536000", "Path=/"):
        assert attribute in set_cookie
    assert client.get(f"{BASE}/").status_code == 200


def test_cookie_value_is_not_the_secret(client, inst, secret):
    response = client.get(f"{BASE}/start", query_string={"key": secret})
    assert response.status_code == 303
    assert secret not in response.headers["Set-Cookie"]
    value = client.get_cookie(cookie_name(inst), domain="127.0.0.1").value
    assert value and value != secret
    assert client.get(f"{BASE}/").status_code == 200
    # The secret itself is no cookie value any more.
    client.set_cookie(cookie_name(inst), secret, domain="127.0.0.1")
    assert client.get(f"{BASE}/").status_code == 401


def test_cookie_of_an_earlier_start_is_refused(inst, secret, shutdown):
    earlier = strict_app(inst, secret=secret, port=PORT, shutdown=shutdown)
    value = log_in(earlier.test_client(), secret).get_cookie(cookie_name(inst),
                                                                domain="127.0.0.1").value
    later = strict_app(inst, secret=secret, port=PORT, shutdown=shutdown).test_client()
    later.set_cookie(cookie_name(inst), value, domain="127.0.0.1")
    assert later.get(f"{BASE}/").status_code == 401
    log_in(later, secret)                        # the start URL of the new start lets in
    assert later.get(f"{BASE}/").status_code == 200


def test_start_with_a_wrong_key_is_refused(client, secret):
    for query in ({"key": secret + "x"}, {}):
        response = client.get(f"{BASE}/start", query_string=query)
        assert response.status_code == 403
        assert "Set-Cookie" not in response.headers


def test_cookie_with_a_wrong_value_is_not_accepted(client, inst, secret):
    client.set_cookie(cookie_name(inst), secret + "x", domain="127.0.0.1")
    assert client.get(f"{BASE}/").status_code == 401


def test_a_key_or_cookie_that_is_not_ascii_is_refused(client, inst):
    response = client.get(f"{BASE}/start", query_string={"key": "schlüssel"})
    assert response.status_code == 403
    client.set_cookie(cookie_name(inst), "schlüssel", domain="127.0.0.1")
    assert client.get(f"{BASE}/").status_code == 401


def test_cookie_of_other_instance_is_not_accepted(tmp_path, app, inst, shutdown):
    # A real cookie value of another instance's app lets in there, but not here: neither under
    # that instance's cookie name nor under this one's.
    other = open_instance(None, home=tmp_path / "other")
    other.config_path.write_text(CONFIGURED, encoding="utf-8")
    other_secret = load_or_create_secret(other)
    other_client = log_in(strict_app(other, secret=other_secret, port=PORT,
                                        shutdown=shutdown).test_client(), other_secret)
    value = other_client.get_cookie(cookie_name(other), domain="127.0.0.1").value
    assert other_client.get(f"{BASE}/").status_code == 200
    assert cookie_name(other) != cookie_name(inst)
    for name in (cookie_name(other), cookie_name(inst)):
        client = app.test_client()
        client.set_cookie(name, value, domain="127.0.0.1")
        assert client.get(f"{BASE}/").status_code == 401, name


def test_a_refused_htmx_request_reloads_the_page(client):
    # A tab of an earlier start keeps polling GET /run: htmx does not swap a 401, so it is told
    # to load the page anew, which then shows the locked page.
    response = client.get(f"{BASE}/run", headers={"HX-Request": "true"})
    assert response.status_code == 401 and response.headers["HX-Refresh"] == "true"
    response = client.get(f"{BASE}/run")
    assert response.status_code == 401 and "HX-Refresh" not in response.headers


def test_post_without_origin_is_refused(client, secret, shutdown):
    log_in(client, secret)
    assert _quit(client, {}) == 403
    assert shutdown.calls == 0


def test_post_with_a_foreign_origin_is_refused(client, secret, shutdown):
    log_in(client, secret)
    assert _quit(client, {"Origin": "http://evil.example"}) == 403
    assert _quit(client, {"Origin": "null"}) == 403
    assert _quit(client, {"Origin": "http://evil.example", "Referer": f"{BASE}/"}) == 403
    assert shutdown.calls == 0


@pytest.mark.parametrize("referer, status", [
    (f"{BASE}/", 200),
    ("http://evil.example/", 403),
    (f"{BASE}.evil.example/", 403),         # starts with the app's origin, but is another host
])
def test_without_origin_the_referer_decides(client, secret, shutdown, referer, status):
    log_in(client, secret)
    assert _quit(client, {"Referer": referer}) == status
    assert shutdown.calls == (1 if status == 200 else 0)


OPEN = {"session.start", "session.health", "static"}     # all a request without the cookie reaches


def _requests(app):
    """Every route of `app` with every method its view serves (OPTIONS aside), as (endpoint,
    method, URL); a route's arguments filled with stand-ins."""
    adapter = app.url_map.bind(f"127.0.0.1:{PORT}")
    found = []
    for rule in app.url_map.iter_rules():
        stand_ins = {"IntegerConverter": lambda _: 0, "AnyConverter": lambda c: min(c.items)}
        values = {name: stand_ins.get(type(converter).__name__, lambda _: "x")(converter)
                  for name, converter in rule._converters.items()}
        url = adapter.build(rule.endpoint, values, force_external=True)
        found += [(rule.endpoint, method, url) for method in sorted(rule.methods - {"OPTIONS"})]
    return found


def test_every_changing_route_takes_requests_of_the_own_pages_only(run_app, secret, runner):
    # Every route that changes anything, now and later: without Origin and Referer, or from a
    # foreign page, 403 before its view runs, with the cookie as well.
    client = log_in(run_app.test_client(), secret)
    changing = [(endpoint, method, url) for endpoint, method, url in _requests(run_app)
                if method not in ("GET", "HEAD")]
    assert {"session.quit", "sinks.save_wiki", "chats.confirm_delete"} <= {
        endpoint for endpoint, _, _ in changing}
    for endpoint, method, url in changing:
        for headers in ({}, {"Origin": "http://evil.example"}, {"Referer": "http://evil.example/"}):
            with client.open(url, method=method, headers=headers) as response:
                assert response.status_code == 403, (endpoint, method, headers)
                assert "Diese Anfrage nimmt die App nicht an" in response.get_data(as_text=True)
    assert runner.current() is None


def test_every_route_but_the_start_health_and_static_files_needs_the_cookie(run_app, runner):
    # A request from the app's own page without the instance's cookie reaches no view but
    # these three: the page that asks to open the app through its shortcut.
    client = run_app.test_client()
    requests = _requests(run_app)
    assert OPEN <= {endpoint for endpoint, _, _ in requests}
    for endpoint, method, url in requests:
        if endpoint in OPEN:
            continue
        headers = {} if method in ("GET", "HEAD") else OWN
        with client.open(url, method=method, headers=headers) as response:
            assert response.status_code == 401, (endpoint, method)
            if method != "HEAD":
                assert "Please open the app with its shortcut" in response.get_data(
                    as_text=True)                                   # no language cookie
    assert runner.current() is None


def test_quit_with_own_origin_shuts_down_after_the_response(client, secret, shutdown):
    log_in(client, secret)
    response = client.post(f"{BASE}/quit", headers={"Origin": BASE})
    assert response.status_code == 200
    assert "beendet" in response.get_data(as_text=True)
    assert shutdown.calls == 0          # not within the view: the page must go out first
    response.close()
    assert shutdown.calls == 1


def test_quit_without_cookie_is_refused(client, shutdown):
    assert _quit(client, {"Origin": BASE}) == 401
    assert shutdown.calls == 0


def test_overview_renders_counts(tmp_path, secret, shutdown):
    home = tmp_path / "inst"            # the instance of the fixtures, ingested by the CLI
    cfg = home / "spine.toml"
    cfg.write_text(f'db = "spine.db"\n'
                   f'[[sources]]\npath = "{FIX_CLAUDE_CODE}"\nformat = "claude-code"\n',
                   encoding="utf-8")
    assert main(["ingest", "--config", str(cfg)]) == 0
    with closing(EventLog(home / "spine.db")) as log:
        n_chats = len(log.document_overview())
    inst = open_instance(str(cfg))
    app = strict_app(inst, secret=secret, port=PORT, shutdown=shutdown, today=lambda: TODAY)
    response = log_in(app.test_client(), secret).get(f"{BASE}/")
    assert response.status_code == 200
    page = parse(response.get_data(as_text=True))
    assert n_chats > 0
    # The fixtures' chats are of June 2026, after TODAY: all of them count as this week's.
    chats = page.one("[data-card=chats]")
    assert chats.one(".k").text == "Chats in der Datenbank"
    assert chats.one(".v").text == str(n_chats)
    assert f"{n_chats} davon mit neuen Nachrichten in den letzten 7 Tagen" in chats.text
    assert re.fullmatch(f"Letzter Lauf Quellen eingelesen gestartet {re.escape(_started(inst))} "
                        r"· Dauer \d+ s fertig, ohne Fehler", _last_run(page).text)
    assert "Montag, 2. März" in page.text
    source = FIX_CLAUDE_CODE.as_posix()
    row = page.one("[data-card=sources]").one(f'[data-source="{source}"]')
    assert row.text == f"Claude Code {source}"


def test_overview_shows_the_state_of_the_last_run(client, inst, secret):
    db = inst.home / "spine.db"
    EventLog(db).close()                # an SSOT without chats
    started = "2026-11-14T08:00:00+00:00"
    with closing(RunLog(db)) as runs:
        run_id = runs.start("sync", started)
        runs.finish(run_id, "2026-11-14T08:01:00+00:00", 1,
                    {"error": "connection refused", "warnings": ["a", "b"]})
    log_in(client, secret)
    # The page shows the start in local time (in Anchorage that is the 13th): the expected text
    # comes from the template's own filter, so the test holds in every time zone.
    card = _last_run(_page(client))
    assert card.one(".v").text == "Übertragen"
    assert f"gestartet {local_time(started, 'de')} · Dauer 1 min fertig, mit Fehlern" in card.text
    assert card.one('[data-reasons="warnings"] summary').text == "2 Warnungen"
    assert [li.text for li in card.all('[data-reasons="warnings"] li')] == ["a", "b"]
    assert "Beendet mit Fehler: connection refused" in card.text
    with closing(RunLog(db)) as runs:
        runs.start("run", "2026-11-14T09:00:00+00:00")
    assert _last_run(_page(client)).text == (
        f"Letzter Lauf Aktualisierung gestartet {local_time('2026-11-14T09:00:00+00:00', 'de')} "
        "nicht beendet (läuft im Terminal oder wurde abgebrochen)")


def _finished_run(inst, details) -> None:
    """One finished `run` with `details` in the instance's spine.db (no chats)."""
    db = inst.home / "spine.db"
    EventLog(db).close()
    with closing(RunLog(db)) as runs:
        run_id = runs.start("run", "2026-11-14T08:00:00+00:00")
        runs.finish(run_id, "2026-11-14T08:01:00+00:00", 0, details)


HELD_ENRICHMENT = "2 Chats zurückgehalten, noch ohne Zusammenfassung"


def _spec_example(inst) -> None:
    """The run of the spec's example: an update with three sinks (the home wiki, another wiki, a
    bank) that summarized 5 chats, left 84 and held 2 back from each sink for their summary."""
    (inst.home / "tags.txt").write_text("ai\n", encoding="utf-8")
    inst.config_path.write_text(
        CONFIGURED +
        '[sinks.home]\nprovider = "wiki"\nrepo = "wikis/home"\n'
        'home = true\n'
        '[sinks.my_test_wiki]\nprovider = "wiki"\nrepo = "wikis/my"\n'
        '[hindsight.test_install]\nurl = "http://h:1"\n'
        '[sinks.test_install]\nprovider = "hindsight"\n'
        'hindsight = "test_install"\nbank = "b"\n'
        '[enrich]\nbase_url = "http://llm:1"\nmodel = "m"\ntags = "tags.txt"\n'
        "[app]\nenrich_batch = 5\n", encoding="utf-8")
    held = {"n_conversations": 2, "n_deferred": 2, "n_waiting": {"enrichment": 2, "home wiki": 0}}
    _finished_run(inst, {"enrich": {"n_enriched": 5, "n_left": 84},
                         "sinks": {name: held for name in ("home", "my_test_wiki",
                                                           "test_install")}})


def test_the_last_run_reads_as_the_spec_example(client, inst, secret):
    _spec_example(inst)
    page = _page(log_in(client, secret))
    card = _last_run(page)
    assert card.one(".v").text == "Aktualisierung"
    assert f"gestartet {_started(inst)} · Dauer 1 min" in card.text
    assert "fertig, ohne Fehler" in card.text
    assert ("5 Chats zusammengefasst · 84 noch nicht zusammengefasst, die nächsten 5 beim "
            "nächsten Klick") in card.text
    assert _lines(page, "home") == [f"Home-Wiki home: {HELD_ENRICHMENT}"]
    assert _lines(page, "my_test_wiki") == [f"my_test_wiki (Wiki): {HELD_ENRICHMENT}"]
    assert _lines(page, "test_install") == [f"test_install (Hindsight): {HELD_ENRICHMENT}"]
    assert _marks(page, "home") == [("held", HELD_ENRICHMENT)]
    assert card.first("[title]") is None


def test_the_overview_explains_its_words(client, inst, secret):
    _write_config(inst, enrich=True, extra="[app]\nenrich_batch = 5\n")
    page = _page(log_in(client, secret))
    help = page.one('[data-help="overview"]')
    assert help.tag == "details" and not help.has("open")
    assert help.pos > _last_run(page).one(".v").pos                # at the end of the card
    assert _last_run(page).first('[data-help="overview"]') is help
    assert help.one("summary").text == "Was heißt das?"
    assert [p.text for p in help.all("p")] == [
        "Ein Klick auf „Jetzt aktualisieren“ liest die Quellen ein, fasst bis zu 5 Chats "
        "zusammen, die noch nicht zusammengefasst sind, und überträgt die Chats an die Ziele.",
        "„Noch nicht zusammengefasst“ heißt: Der Chat hat noch keine Zusammenfassung, oder seine "
        "Zusammenfassung ist veraltet, weil der Chat seitdem gewachsen ist oder Spine "
        "Zusammenfassungen inzwischen anders schreibt. Ziele, die ihn schon haben, behalten "
        "ihn in der alten Fassung, bis er neu zusammengefasst ist.",
        "„Zurückgehalten“ heißt: Ein Ziel nimmt einen Chat noch nicht auf, weil dem Chat etwas "
        "fehlt – seine Zusammenfassung oder seine Datei im Home-Wiki. Das ist kein Fehler: "
        "Sobald es da ist, überträgt der nächste Lauf den Chat."]
    # [app] unusable: no number, the setting by its name.
    _write_config(inst, enrich=True, extra="[app]\nenrich_batch = 0\n")
    help = _page(client).one('[data-help="overview"]')
    assert ("fasst so viele Chats zusammen, wie „Chats je Aktualisierung“ angibt"
            in help.text)
    # Without a language model a click summarizes nothing, without a sink it only reads in:
    # no help either way.
    _write_config(inst, extra="[app]\nenrich_batch = 5\n")
    assert _page(client).first('[data-help="overview"]') is None
    _write_config(inst, sinks=False, enrich=True, extra="[app]\nenrich_batch = 5\n")
    assert _page(client).first('[data-help="overview"]') is None
    _write_config(inst, enrich=True, extra="[app]\nenrich_batch = 5\n")
    help = english_page(in_english(client).get(f"{BASE}/")).one('[data-help="overview"]')
    assert help.one("summary").text == "What does this mean?"
    assert [p.text.split(":")[0] for p in help.all("p")] == [
        "A click on “Update now” reads the sources in, summarizes up to 5 chats that are not "
        "summarized yet, and sends the chats to the sinks.", "“Not summarized yet” means",
        "“Held back” means"]


def test_a_chat_held_for_two_reasons_counts_in_both(client, inst, secret):
    # One chat held back for both reasons counts in both parts; a reason the app
    # does not know (a newer core) is a holding back without a reason, never its raw name.
    own = {"n_conversations": 1, "n_deferred": 1, "n_waiting": {"enrichment": 1, "home wiki": 1}}
    other = {"n_conversations": 1, "n_deferred": 1, "n_waiting": {"later": 1}}
    # Several reasons it does not know: one part, summed, after the known ones.
    more = {"n_conversations": 4, "n_deferred": 4,
            "n_waiting": {"later": 1, "enrichment": 1, "sooner": 2}}
    _finished_run(inst, {"sinks": {"own": own, "other": other, "more": more}})
    page = _page(log_in(client, secret))
    assert _lines(page, "own") == ["own: 1 Chat zurückgehalten, noch ohne Zusammenfassung · "
                                   "1 Chat zurückgehalten, noch nicht im Home-Wiki"]
    assert _marks(page, "own") == [("held", "1 Chat zurückgehalten, noch ohne Zusammenfassung"),
                                   ("held", "1 Chat zurückgehalten, noch nicht im Home-Wiki")]
    assert _lines(page, "other") == ["other: 1 Chat zurückgehalten"]
    assert _lines(page, "more") == ["more: 1 Chat zurückgehalten, noch ohne Zusammenfassung · "
                                    "3 Chats zurückgehalten"]
    assert _marks(page, "more") == [("held", "1 Chat zurückgehalten, noch ohne Zusammenfassung"),
                                    ("held", "3 Chats zurückgehalten")]
    assert "later" not in _last_run(page).text and "sooner" not in _last_run(page).text


def test_overview_shows_enrich_and_sink_counts(client, inst, secret):
    own = {"n_conversations": 5, "n_failed": 1, "n_deferred": 0, "n_excluded": 0,
           "n_unapproved": 2}
    _finished_run(inst, {"enrich": {"n_enriched": 3, "n_left": 7}, "sinks": {"own": own}})
    page = _page(log_in(client, secret))
    text = _last_run(page).text
    assert "3 Chats zusammengefasst · 7 noch nicht zusammengefasst, beim nächsten Klick" in text
    assert _lines(page, "own") == ["own: 2 Chats übertragen · 2 Chats nicht übertragen, "
                                   "Freigabe offen · 1 Chat nicht übertragen (Fehler)"]
    assert _marks(page, "own") == [("error", "1 Chat nicht übertragen (Fehler)")]
    # Only counts above 0.
    assert "zurückgehalten" not in text and "zusammengefasst (Fehler)" not in text


def test_deferred_shows_as_held_not_error(client, inst, secret):
    # A record from before n_waiting: held back, without a reason.
    own = {"n_conversations": 3, "n_failed": 0, "n_deferred": 3, "n_excluded": 0,
           "n_unapproved": 0, "finish_error": None}
    _finished_run(inst, {"sinks": {"own": own}})
    page = _page(log_in(client, secret))
    assert _lines(page, "own") == ["own: 3 Chats zurückgehalten"]
    assert _marks(page, "own") == [("held", "3 Chats zurückgehalten")]          # not an error
    assert "fertig, ohne Fehler" in _last_run(page).text


def test_failure_reasons_are_escaped_and_name_an_unknown_chat_by_its_id(client, inst, secret):
    # A reason with HTML in it, of a chat that is not in the SSOT.
    failed = [["gone:1", "<b>HTTP 500</b>"]]
    _finished_run(inst, {"enrich": {"n_enriched": 0, "n_left": 0, "n_failed": 1,
                                    "failed": failed},
                         "sinks": {"own": {"n_conversations": 1, "n_failed": 1,
                                           "failed": failed}}})
    raw = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert "&lt;b&gt;HTTP 500&lt;/b&gt;" in raw and "<b>HTTP 500</b>" not in raw
    page = parse(raw)
    reasons = page.one('[data-reasons="enrich"]')
    assert reasons.one("summary").text == "Gründe" and "gone:1: <b>HTTP 500</b>" in reasons.text
    # None left: no part for it; the 0 summarized stays beside the failure.
    assert ("0 Chats zusammengefasst · 1 Chat nicht zusammengefasst (Fehler)"
            in _last_run(page).text)
    assert "0 noch nicht" not in _last_run(page).text
    assert ("error", "1 Chat nicht zusammengefasst (Fehler)") in [
        (mark["data-mark"], mark.text) for mark in _last_run(page).all("[data-mark]")]
    sink = page.one('[data-reasons="sink:own"]')
    assert sink.one("summary").text == "Gründe" and "gone:1: <b>HTTP 500</b>" in sink.text
    assert _lines(page, "own") == ["own: 1 Chat nicht übertragen (Fehler)"]


def test_the_last_run_lists_its_warnings_in_the_page_language(client, inst, secret):
    _finished_run(inst, record_messages({"warnings": [stale_tags_warning("team", ["x"])]}))
    page = _page(log_in(client, secret))
    box = page.one('[data-reasons="warnings"]')
    assert box.one("summary").text == "1 Warnung"
    assert box.one("li").text == ("Der Tag-Filter des Ziels „team“ nennt Tags, die in "
                                  "keiner Liste stehen: x")


def test_a_run_that_caught_up_names_nothing_left(client, inst, secret):
    _finished_run(inst, {"enrich": {"n_enriched": 5, "n_left": 0}})
    text = _last_run(_page(log_in(client, secret))).text
    assert "5 Chats zusammengefasst" in text
    assert "noch nicht zusammengefasst" not in text and "beim nächsten Klick" not in text


def test_left_without_a_usable_app_table_names_no_number(client, inst, secret):
    inst.config_path.write_text(CONFIGURED + "[app]\nenrich_batch = 0\n", encoding="utf-8")
    _finished_run(inst, {"enrich": {"n_enriched": 5, "n_left": 84}})
    text = _last_run(_page(log_in(client, secret))).text
    assert "84 noch nicht zusammengefasst" in text and "beim nächsten Klick" not in text


def test_the_duration_is_shown_only_for_a_time_that_adds_up(client, inst, secret):
    db = inst.home / "spine.db"
    EventLog(db).close()
    with closing(RunLog(db)) as runs:
        run_id = runs.start("ingest", "2026-11-14T08:00:00+00:00")
        runs.finish(run_id, "2026-11-14T08:00:42+00:00", 0, {})
    page = _page(log_in(client, secret))
    assert _last_run(page).one(".v").text == "Quellen eingelesen"
    assert "· Dauer 42 s" in _last_run(page).text
    with closing(RunLog(db)) as runs:     # a clock that went back: no duration
        run_id = runs.start("wiki", "2026-11-14T09:00:00+00:00")
        runs.finish(run_id, "2026-11-14T08:59:00+00:00", 0, {})
    card = _last_run(_page(client))
    assert card.one(".v").text == "Wiki-Änderung" and "Dauer" not in card.text
    with closing(RunLog(db)) as runs:     # a command the app has no word for
        run_id = runs.start("frobnicate", "2026-11-14T10:00:00+00:00")
        runs.finish(run_id, "2026-11-14T10:01:30+00:00", 0, {})
    card = _last_run(_page(client))
    assert card.one(".v").text == "frobnicate" and "· Dauer 2 min" in card.text


def test_sink_error_is_shown(client, inst, secret):
    _finished_run(inst, {"sinks": {"own": {"error": "cannot reach <hindsight>"},
                                   "wiki": {"n_conversations": 0, "finish_error": "push failed"}}})
    raw = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert "cannot reach &lt;hindsight&gt;" in raw and "<hindsight>" not in raw     # escaped
    page = parse(raw)
    # A sink with an error has its error, not "nichts zu übertragen".
    assert _lines(page, "own") == ["own: nicht übertragen (Fehler): cannot reach <hindsight>"]
    assert _lines(page, "wiki") == ["wiki: Abschluss gescheitert: push failed"]
    assert _marks(page, "own") == [
        ("error", "own: nicht übertragen (Fehler): cannot reach <hindsight>")]
    assert _marks(page, "wiki") == [("error", "wiki: Abschluss gescheitert: push failed")]
    assert "nichts zu übertragen" not in _last_run(page).text


def test_overview_says_when_a_sink_had_nothing_to_do(client, inst, secret):
    _finished_run(inst, {"sinks": {"own": {"n_conversations": 0}}})
    page = _page(log_in(client, secret))
    assert _lines(page, "own") == ["own: nichts zu übertragen"] and _marks(page, "own") == []


def test_overview_lists_sources_and_sinks(client, inst, secret):
    (inst.home / "chats").mkdir()
    (inst.home / "knowledge" / "claude-chat-export").mkdir(parents=True)
    inst.config_path.write_text('[[sources]]\npath = "chats"\nformat = "claude-chat"\n'
                                '[[sources]]\npath = "gone"\nformat = "claude-code"\n'
                                '[[sources]]\npath = "knowledge/claude-chat-export"\n'
                                'format = "claude-chat-export"\n'
                                '[[sources]]\npath = "knowledge/chatgpt"\nformat = "chatgpt"\n'
                                '[[sources]]\npath = "knowledge/home"\nformat = "openwebui"\n'
                                'name = "home"\n'
                                '[hindsight.own]\nurl = "http://h:1"\n[sinks.own]\n'
                                'provider = "hindsight"\nhindsight = "own"\nbank = "b"\n', encoding="utf-8")
    (inst.home / "knowledge" / "home").mkdir()
    page = _page(log_in(client, secret))
    sources = page.one("[data-card=sources]")
    row = {source["data-source"]: source for source in sources.all("[data-source]")}
    assert list(row) == ["chats", "gone", "knowledge/claude-chat-export", "knowledge/chatgpt",
                         "knowledge/home"]
    # A name of its own stands before the format's; the default name is the format's alone.
    assert row["knowledge/home"].text == "home · OpenWebUI"
    # By name, not by format; a hand-written path and Claude Code's folder are shown, the
    # instance's folders not (nor on hover).
    assert row["chats"].text == "Claude chats"
    assert row["gone"].text == f"Claude Code {MISSING} gone"
    assert row["knowledge/claude-chat-export"].text == "Claude (offizieller Export)"
    assert row["knowledge/claude-chat-export"].first("[title]") is None
    assert "claude-chat" not in sources.text and "claude-code" not in sources.text
    # A missing folder of the instance names itself on its chip only.
    assert row["knowledge/chatgpt"].text == f"ChatGPT {MISSING}"
    assert row["knowledge/chatgpt"].one("[data-chip]")["title"] == "knowledge/chatgpt fehlt"
    assert [chip for source in row.values() for chip in source.chips] == [MISSING, MISSING]
    own = page.one("[data-card=sinks]").one("[data-sink=own]")
    assert own.text == "own Hindsight erhält ganze Chats alle Chats http://h:1 · b"


MISSING = "Datei oder Ordner fehlt – wird nicht eingelesen"


def test_a_missing_source_says_it_is_not_read_in(client, inst, secret):
    inst.config_path.write_text('db = "spine.db"\n[[sources]]\npath = "gone"\n'
                                'format = "claude-code"\n', encoding="utf-8")
    [chip] = _page(log_in(client, secret)).one('[data-source="gone"]').all("[data-chip]")
    assert chip.text == "Datei oder Ordner fehlt – wird nicht eingelesen"
    assert not chip.has("title")        # a hand-written path stands beside it


def test_overview_links_into_the_chats_the_approvals_and_the_settings(client, inst, secret):
    # The tile "Chats" leads to the chats (and to the open approvals while a sink takes them);
    # a source's and a sink's name to its row in the settings. A radar has no row there.
    inst.config_path.write_text(
        CONFIGURED + '[[sources]]\npath = "projects"\nformat = "claude-code"\n'
        '[hindsight.own]\nurl = "http://h:1"\n'
        '[sinks.own]\nprovider = "hindsight"\nhindsight = "own"\nbank = "b"\n'
        '[sinks.team]\nprovider = "wiki"\nrepo = "wikis/team"\n'
        'approval = "manual"\n'
        '[sinks.radar]\nprovider = "radar"\nbase_url = "http://r:1"\nbank = "r"\n',
        encoding="utf-8")
    page = _page(log_in(client, secret))
    chats = page.one("[data-card=chats]")
    assert chats.one("a", text="0")["href"] == "/chats"
    assert "Freigabe" not in chats.text                 # none open: no line
    sources = page.one("[data-card=sources]")
    assert [a["href"] for a in sources.all("a")] == ["/settings/sources?open=sources#source-0",
                                                     "/settings/sources?open=sources#source-1"]
    sinks = page.one("[data-card=sinks]")
    assert sinks.one("[data-sink=own] a", text="own")["href"] \
        == "/settings/sinks?open=hindsight#sink-own"
    assert sinks.one("[data-sink=team] a", text="team")["href"] \
        == "/settings/sinks?open=wiki#sink-team"
    assert sinks.one("[data-sink=radar]").all("a") == []
    # the anchors are there
    settings = _page(client, "/settings/sinks?open=hindsight")
    settings.one("#sink-own")
    assert is_open(settings.one("[data-card=hindsight] > details"))
    _page(client, "/settings/sources").one("#source-1")
    # Without a manual sink the tile has no line of approvals.
    inst.config_path.write_text(CONFIGURED, encoding="utf-8")
    assert "Freigabe" not in _page(client).one("[data-card=chats]").text


@pytest.mark.parametrize("n, text", [(3, "3 Freigaben offen"), (1, "1 Freigabe offen"),
                                     (0, None)])
def test_open_approvals_read_as_freigaben_offen(client, inst, secret, monkeypatch, n, text):
    # The tile's line and the navigation's badge say the same; with none open there is neither.
    monkeypatch.setattr("spine_app.web.approvals.approvals_nav", lambda: n)
    page = _page(log_in(client, secret))
    chats = page.one("[data-card=chats]")
    badge = page.one("nav").first(".badge")
    if text is None:
        assert "Freigabe" not in chats.text and badge is None
        return
    assert chats.one("a", text=text)["href"] == "/approvals"
    assert (badge.text, badge["title"]) == (str(n), text)


def test_topics_name_their_wiki_or_why_there_is_none(client, inst, secret):
    team = '[sinks.team]\nprovider = "wiki"\nrepo = "wikis/team"\n'
    inst.config_path.write_text(CONFIGURED + team, encoding="utf-8")
    paths = inst.home / "wikis" / "team" / PATHS_FILE
    paths.parent.mkdir(parents=True)
    write_wiki_settings(inst.home / "wikis" / "team")      # this instance builds its pages
    paths.write_text(render_paths({"ai/a": "ai/a-aaaaaa.md", "b": "b/b-bbbbbb.md"}),
                     encoding="utf-8")
    topics = _page(log_in(client, secret)).one("[data-card=topics]")
    assert (topics.one(".k").text, topics.one(".v").text) == ("Themenseiten im Wiki „team“", "2")
    assert topics.all(".s") == []
    # The wiki has no page yet (no _meta/paths.toml): "–" and why.
    paths.unlink()
    topics = _page(client).one("[data-card=topics]")
    assert topics.text == "Themenseiten im Wiki „team“ – noch keine Themenseite angelegt"
    # No wiki whose pages this instance builds.
    write_wiki_settings(inst.home / "wikis" / "team", pages=False)
    topics = _page(client).one("[data-card=topics]")
    assert topics.text == "Themenseiten – kein Wiki pflegt Themenseiten"
    inst.config_path.write_text(CONFIGURED, encoding="utf-8")
    assert _page(client).one("[data-card=topics]").text == \
        "Themenseiten – kein Wiki pflegt Themenseiten"


def test_topics_list_every_wiki_when_there_are_several(client, inst, secret):
    wikis = "".join(f'[sinks.{name}]\nprovider = "wiki"\nrepo = "wikis/{name}"\n{home}'
                    for name, home in (("base", "home = true\n"), ("team", ""), ("own", "")))
    inst.config_path.write_text(CONFIGURED + wikis, encoding="utf-8")
    write_wiki_settings(inst.home / "wikis" / "base", pages=False)
    for name in ("team", "own"):
        write_wiki_settings(inst.home / "wikis" / name)
    (inst.home / "wikis" / "team" / PATHS_FILE).write_text(
        render_paths({"ai/a": "ai/a-aaaaaa.md"}), encoding="utf-8")
    topics = _page(log_in(client, secret)).one("[data-card=topics]")
    assert topics.one(".k").text == "Themenseiten"
    assert [row.text for row in topics.all(".per-wiki")] == ["team 1", "own –"]


def test_sink_chips_say_what_the_sink_does(client, inst, secret, monkeypatch):
    # The home wiki says so right after its provider; a manual sink counts its open approvals.
    monkeypatch.setattr("spine_app.web.approvals.approvals_open", lambda name: 3)
    inst.config_path.write_text(
        CONFIGURED +
        '[sinks.home]\nprovider = "wiki"\nrepo = "home"\nhome = true\n'
        '[hindsight.team]\nurl = "http://h:1"\n[sinks.team]\n'
        'provider = "hindsight"\nhindsight = "team"\nbank = "team"\n'
        'approval = "manual"\n', encoding="utf-8")
    page = _page(log_in(client, secret))
    assert _target(page, "home") == ["Wiki", "Home-Wiki", "alle Chats"]
    assert _target(page, "team") == ["Hindsight", "erhält ganze Chats",
                                     "nur freigegebene · 3 Freigaben offen"]
    monkeypatch.setattr("spine_app.web.approvals.approvals_open", lambda name: 1)
    assert "nur freigegebene · 1 Freigabe offen" in _target(_page(client), "team")
    # Nothing open: the chip says what the sink takes, without "· 0 Freigaben offen", and
    # still links to the sink's card.
    monkeypatch.setattr("spine_app.web.approvals.approvals_open", lambda name: 0)
    page = _page(client)
    assert _target(page, "team") == ["Hindsight", "erhält ganze Chats", "nur freigegebene"]
    chip = page.one("[data-card=sinks]").one('[data-sink="team"] a[data-chip]')
    assert chip.text == "nur freigegebene" and chip["href"] == "/approvals#sink-team"
    assert not chip.has("title")


def _target(page: Node, name: str) -> list[str]:
    """The chips of the sink `name` in the overview's targets: its provider, then what it does."""
    return page.one("[data-card=sinks]").one(f'[data-sink="{name}"]').chips


def test_the_targets_say_what_each_sink_does(client, inst, secret):
    inst.config_path.write_text(
        CONFIGURED +
        '[wikis.wiki]\nweb_url = "https://forgejo.example/me/wiki"\n'
        'forge = "forgejo"\n[sinks.wiki]\nprovider = "wiki"\n'
        'repo = "wiki"\nhome = true\nwiki = "wiki"\n'
        '[wikis.team_wiki]\nweb_url = "https://forgejo.example/team/wiki"\n'
        'forge = "forgejo"\nbranch = "dev"\ntoken_env = "TEAM_TOKEN"\n'
        '[sinks.team_wiki]\nprovider = "wiki"\nrepo = "team"\n'
        'wiki = "team_wiki"\ntags = ["ai", "homelab"]\n'
        'include_untagged = true\n'
        '[sinks.local]\nprovider = "wiki"\nrepo = "local"\n'
        '[hindsight.own]\nurl = "http://h:1"\n'
        '[sinks.own]\nprovider = "hindsight"\nhindsight = "own"\nbank = "own"\n'
        'with_author = true\n'
        '[hindsight.team]\nurl = "http://h:1"\n[sinks.team]\n'
        'provider = "hindsight"\nhindsight = "team"\nbank = "team"\n'
        'content = "summary"\ntags = ["ai"]\n'
        '[sinks.r]\nprovider = "radar"\nbase_url = "http://r:1"\nbank = "r"\n',
        encoding="utf-8")
    page = _page(log_in(client, secret))
    # No filter: every tag, no "Tags" chip.
    assert _target(page, "wiki") == ["Wiki", "Home-Wiki", "veröffentlicht direkt in main",
                                     "alle Chats"]
    # An auto sink with a filter takes the chats of its tags: its "Tags" chip says so.
    assert _target(page, "team_wiki") == ["Wiki", "veröffentlicht direkt in dev",
                                          "Tags: ai, homelab + ohne Tag"]
    assert _target(page, "local") == ["Wiki", "alle Chats"]     # no forge: it publishes nowhere
    assert _target(page, "own") == ["Hindsight", "erhält ganze Chats", "alle Chats",
                                    "nennt den Autor"]
    assert _target(page, "team") == ["Hindsight", "erhält Zusammenfassungen", "Tags: ai"]
    assert _target(page, "r") == ["Radar", "alle Chats"]


def _wiki_finish(inst, finish, **counts) -> None:
    """A finished run whose wiki sink sent one chat and recorded `finish`."""
    _finished_run(inst, {"sinks": {"wiki": {"n_conversations": 1, **counts, "finish": finish}}})


def test_the_last_run_says_where_a_wiki_published(client, inst, secret):
    _wiki_finish(inst, {"chats_new": 1, "pushed": "main", "committed": True, "page_failures": []})
    page = _page(log_in(client, secret))
    assert _lines(page, "wiki") == ["wiki: 1 Chat übertragen · im Zweig main veröffentlicht"]
    assert _last_run(page).one("[data-sink=wiki]").first("a") is None


def test_the_last_run_shows_a_failed_publish_and_failed_pages_in_red(client, inst, secret):
    _wiki_finish(inst, {"pages_failed": 2, "committed": True,
                        "page_failures": ["ai/x: timed out", "ai/y: <invalid> page"],
                        "publish_error": "git push to main failed: <denied>"})
    raw = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert "&lt;denied&gt;" in raw and "<denied>" not in raw                    # escaped
    assert "&lt;invalid&gt;" in raw and "<invalid>" not in raw
    page = parse(raw)
    published = ("wiki: Veröffentlichen gescheitert: git push to main failed: <denied>. Der "
                 "nächste Lauf versucht es erneut.")
    assert _lines(page, "wiki") == [
        published, "wiki: 1 Chat übertragen · 2 Themenseiten nicht aktualisiert (Fehler)"]
    assert _marks(page, "wiki") == [
        ("error", published), ("error", "2 Themenseiten nicht aktualisiert (Fehler)")]
    # The failures with their reasons fold out under the line, one per line; no title.
    reasons = _last_run(page).one('[data-reasons="sink:wiki"]')
    assert reasons.one("summary").text == "Gründe"
    assert [li.text for li in reasons.all("li")] == ["ai/x: timed out", "ai/y: <invalid> page"]
    assert _last_run(page).first("[data-sink=wiki] [title]") is None
    _wiki_finish(inst, {"pages_failed": 1, "page_failures": ["ai/x: timed out"]},
                 n_conversations=0)
    page = _page(client)
    assert _lines(page, "wiki") == ["wiki: 1 Themenseite nicht aktualisiert (Fehler)"]
    assert _marks(page, "wiki") == [("error", "1 Themenseite nicht aktualisiert (Fehler)")]
    assert [li.text for li in _last_run(page).all('[data-reasons="sink:wiki"] li')] == [
        "ai/x: timed out"]
    assert "nichts zu übertragen" not in _last_run(page).text


def test_the_last_run_shows_the_failed_facts_step_on_its_own(client, inst, secret):
    """A wiki's facts step that failed has its own red count, apart from the topic pages; its
    reasons fold out with the others."""
    _wiki_finish(inst, {"pages_failed": 1, "page_failures": ["ai/x: timed out"],
                        "facts_files": [["_facts/otto.json", "not JSON"]],
                        "facts_error": "the facts basket in s.db: locked"})
    page = _page(log_in(client, secret))
    line = ("wiki: 1 Chat übertragen · 1 Themenseite nicht aktualisiert (Fehler) · Fakten nicht "
            "abgeglichen (2 Fehler)")
    assert _lines(page, "wiki") == [line]
    assert _marks(page, "wiki") == [
        ("error", "1 Themenseite nicht aktualisiert (Fehler)"),
        ("error", "Fakten nicht abgeglichen (2 Fehler)")]
    assert [li.text for li in _last_run(page).all('[data-reasons="sink:wiki"] li')] == [
        "ai/x: timed out", "_facts/otto.json: not JSON", "the facts basket in s.db: locked"]


def test_a_failed_publish_alone_is_no_nothing_new(client, inst, secret):
    _wiki_finish(inst, {"publish_error": "boom"}, n_conversations=0)
    page = _page(log_in(client, secret))
    assert _lines(page, "wiki") == [
        "wiki: Veröffentlichen gescheitert: boom. Der nächste Lauf versucht es erneut."]
    assert "nichts zu übertragen" not in _last_run(page).text


def test_an_older_run_without_a_finish_shows_only_its_counts(client, inst, secret):
    _wiki_finish(inst, None)
    assert _lines(_page(log_in(client, secret)), "wiki") == ["wiki: 1 Chat übertragen"]


def test_the_files_of_the_instance_are_named_once_on_the_page_data(client, inst, secret):
    # The overview and the settings' heads name no file; the card "Instanz" names each.
    log_in(client, secret)
    assert str(inst.config_path) not in _page(client).text
    for part in ("sources", "processing", "sinks"):
        assert str(inst.config_path) not in client.get(f"{BASE}/settings/{part}").get_data(
            as_text=True)
    card = parse(client.get(f"{BASE}/settings/data").get_data(as_text=True)).one(
        "[data-card=instance]")
    paths = [code.text for code in card.all("code")]
    assert paths == [str(inst.home), str(inst.config_path), str(inst.home / "spine.db"),
                     str(inst.logs_dir)]


def test_overview_renders_db_error(client, inst, secret):
    (inst.home / "spine.db").write_bytes(b"not a database")
    response = log_in(client, secret).get(f"{BASE}/")
    assert response.status_code == 200
    assert "file is not a database" in response.get_data(as_text=True)


def test_overview_points_a_forge_wiki_without_working_copy_to_the_settings(client, inst,
                                                                           secret):
    inst.config_path.write_text(
        CONFIGURED + '[wikis.wiki]\nweb_url = "https://forgejo.example/me/wiki"\n'
                     'forge = "forgejo"\n[sinks.wiki]\nprovider = "wiki"\n'
                     'repo = "wiki"\nwiki = "wiki"\n',
        encoding="utf-8")
    note = ("Das Wiki „wiki“ hat noch keine Arbeitskopie. In den Einstellungen „Arbeitskopie "
            "anlegen“.")
    page = _page(log_in(client, secret))
    link = page.one("[data-note]", text=note).one("a")
    assert link["href"] == "/settings/sinks?open=wiki#sink-wiki"      # opens the card at the wiki
    # The button stays: the note only says where the working copy is made.
    assert not disabled(_button(page))
    (inst.home / "wiki").mkdir()
    assert "hat noch keine Arbeitskopie" not in _page(client).text


HOME_REST = (" Solange halten andere Wikis und Ziele, die Zusammenfassungen brauchen, ihre Chats "
             "zurück. Die App legt es beim Start an; scheitert das, steht der Grund in "
             "logs/app.log.")
HOME_NONE = "Es ist kein Home-Wiki eingetragen." + HOME_REST
HOME_NO_COPY = "Das Home-Wiki „home“ hat keine Arbeitskopie." + HOME_REST


def test_overview_says_when_the_home_wiki_is_missing(client, inst, secret):
    enrich = '[enrich]\nbase_url = "http://llm:1"\nmodel = "m"\ntags = "tags.txt"\n'
    (inst.home / "tags.txt").write_text("ai\n", encoding="utf-8")
    inst.config_path.write_text(CONFIGURED + enrich, encoding="utf-8")
    assert ("info", HOME_NONE) in notes(_page(log_in(client, secret)))
    inst.config_path.write_text(
        CONFIGURED + enrich + '[sinks.home]\nprovider = "wiki"\nrepo = "wikis/home"\n'
                              'home = true\n', encoding="utf-8")
    page = _page(client)
    assert ("info", HOME_NO_COPY) in notes(page) and HOME_NONE not in page.text
    (inst.home / "wikis" / "home").mkdir(parents=True)
    page = _page(client)
    assert "Home-Wiki „home“" not in page.text and "keine Arbeitskopie" not in page.text
    # Without [enrich] there is nothing to miss.
    inst.config_path.write_text(CONFIGURED, encoding="utf-8")
    assert "kein Home-Wiki" not in _page(client).text


# --- the card "Begleit-Apps", its row Thalamus ------------------------------------------------

THALAMUS_ON = CONFIGURED + "[app]\nthalamus = true\n"
THALAMUS_ROW = "Thalamus: MCP-Server für das Gedächtnis deiner Agenten"


@pytest.fixture
def thalamus_calls(monkeypatch):
    """Thalamus as the overview finds it (`exe`, None: not installed) and how often a page asked
    whether it runs (`url_calls`): running_url counted, the fake's own answer passed on."""
    calls = SimpleNamespace(exe=None, url_calls=0, finds=0)

    def find(argv0=None):
        calls.finds += 1
        return calls.exe

    def url(exe):
        calls.url_calls += 1
        return real_running_url(exe)

    real_running_url = THALAMUS.running_url
    monkeypatch.setattr(THALAMUS, "find", find)
    monkeypatch.setattr(THALAMUS, "running_url", url)
    return calls


def _thalamus_card(page: Node) -> Node:
    """Thalamus' row in the card "Begleit-Apps"."""
    return page.one("[data-card=apps] [data-app=thalamus]")


def _assert_thalamus_logo(node: Node) -> None:
    """`node` shows Thalamus' logo (copies of its day icon and night logo) and no line
    icon; alt="", the text beside it names the app."""
    img = node.one("img")
    assert (img["class"], img["src"], img["alt"]) == (
        "app-logo", "/static/thalamus-day.svg", "")
    night = node.one("source")
    assert (night["srcset"], night["media"]) == (
        "/static/thalamus-logo.svg", "(prefers-color-scheme: dark)")
    assert node.first("svg") is None


def _card_buttons(card: Node) -> list[tuple[str, str]]:
    """The card's buttons: (text, the route its form posts to)."""
    return [(button.text, button.closest("form")["action"]) for button in card.all("button")]


def test_no_thalamus_card_when_switched_off(client, inst, secret, thalamus_calls, fake_thalamus):
    thalamus_calls.exe = fake_thalamus
    THALAMUS.start(fake_thalamus, inst.config_path, inst.logs_dir)     # running all the same
    thalamus_calls.url_calls = 0
    page = _page(log_in(client, secret))
    assert page.first("[data-card=apps]") is None
    assert "Begleit-Apps" not in page.text
    assert thalamus_calls.finds == 0 and thalamus_calls.url_calls == 0


def test_thalamus_card_running(client, inst, secret, thalamus_calls, fake_thalamus):
    inst.config_path.write_text(THALAMUS_ON, encoding="utf-8")
    thalamus_calls.exe = fake_thalamus
    url = THALAMUS.start(fake_thalamus, inst.config_path, inst.logs_dir)
    thalamus_calls.url_calls = 0
    page = _page(log_in(client, secret))
    card = _thalamus_card(page)
    assert thalamus_calls.url_calls == 1                    # once per page load
    assert page.one("[data-card=apps] h3").text == "Begleit-Apps"
    assert card["id"] == "thalamus"                         # the anchor its buttons come back to
    assert card.one(".t").text == THALAMUS_ROW
    _assert_thalamus_logo(card.one(".t"))                   # before its name, as in the sidebar
    assert card.one(".d").text == "Thalamus läuft."
    link = card.one("a", text="Öffnen ↗")
    assert (link["href"], link["target"], link["rel"]) == (url, "_blank", "noreferrer")
    assert _card_buttons(card) == [("Stoppen", "/thalamus/stop#thalamus")]
    assert notes(card) == []
    # In English.
    page = english_page(in_english(client).get(f"{BASE}/"))
    card = _thalamus_card(page)
    assert page.one("[data-card=apps] h3").text == "Companion apps"
    assert card.one(".t").text == "Thalamus: MCP server for your agents' memory"
    assert card.one(".d").text == "Thalamus is running."
    assert card.one("a", text="Open ↗")["href"] == url
    assert [text for text, _ in _card_buttons(card)] == ["Stop"]


def test_thalamus_card_not_running(client, inst, secret, thalamus_calls, fake_thalamus):
    # Not running, or not answering in time: the card cannot tell the two apart.
    inst.config_path.write_text(THALAMUS_ON, encoding="utf-8")
    thalamus_calls.exe = fake_thalamus
    card = _thalamus_card(_page(log_in(client, secret)))
    assert thalamus_calls.url_calls == 1
    assert card.one(".t").text == THALAMUS_ROW
    assert card.one(".d").text == "Thalamus läuft nicht oder antwortet nicht."
    assert card.first("a") is None
    assert _card_buttons(card) == [("Starten", "/thalamus/start#thalamus")]
    card = _thalamus_card(english_page(in_english(client).get(f"{BASE}/")))
    assert card.one(".d").text == "Thalamus is not running or does not answer."
    assert [text for text, _ in _card_buttons(card)] == ["Start"]


@pytest.mark.parametrize("running", [False, True], ids=["not_yet", "answering"])
def test_thalamus_card_while_the_app_starts_it(client, inst, secret, thalamus_calls,
                                               fake_thalamus, monkeypatch, running):
    # The app opens its overview while its own start of Thalamus runs: the row says so, offers
    # no "Start" and fetches itself from the overview every second; one that answers already is
    # running.
    inst.config_path.write_text(THALAMUS_ON, encoding="utf-8")
    thalamus_calls.exe = fake_thalamus
    url = THALAMUS.start(fake_thalamus, inst.config_path, inst.logs_dir) if running else None
    monkeypatch.setattr(THALAMUS, "starting", lambda: True)
    card = _thalamus_card(_page(log_in(client, secret)))
    if running:
        assert card.one(".d").text == "Thalamus läuft."
        assert card.one("a", text="Öffnen ↗")["href"] == url
        assert card.get("hx-get") is None
        return
    assert card.one(".t").text == THALAMUS_ROW
    assert card.one(".d").text == "Thalamus wird gerade gestartet …"
    assert card.first("a") is None and card.all("button") == []
    assert (card["hx-get"], card["hx-trigger"], card["hx-select"], card["hx-swap"]) == (
        "/", "every 1s", "#thalamus", "outerHTML")
    card = _thalamus_card(english_page(in_english(client).get(f"{BASE}/")))
    assert card.one(".d").text == "Thalamus is starting …"
    # Once the start has ended, the card fetched anew shows the state, without polling.
    monkeypatch.setattr(THALAMUS, "starting", lambda: False)
    card = _thalamus_card(english_page(client.get(f"{BASE}/")))
    assert card.one(".d").text == "Thalamus is not running or does not answer."
    assert card.get("hx-get") is None


def test_a_start_that_ends_while_the_row_asks_still_counts(monkeypatch, tmp_path):
    # The companion comes up, and Spine's own start of it ends, just after it was asked for its URL: the
    # row says "starting" and asks again. Asked the other way round it would offer "Start" for good.
    under_way = [True]

    def not_yet(exe):
        under_way.clear()

    monkeypatch.setattr(THALAMUS, "find", lambda: tmp_path / "thalamus")
    monkeypatch.setattr(THALAMUS, "starting", lambda: bool(under_way))
    monkeypatch.setattr(THALAMUS, "running_url", not_yet)
    row = _companion_row(THALAMUS)
    assert row["url"] is None and row["starting"]


def test_thalamus_route_waits_for_the_apps_start(client, inst, secret, thalamus_calls,
                                                 fake_thalamus, monkeypatch):
    # The sidebar's item asks Thalamus only once the app's own start of it has ended.
    inst.config_path.write_text(THALAMUS_ON, encoding="utf-8")
    thalamus_calls.exe = fake_thalamus
    order = []
    monkeypatch.setattr(THALAMUS, "wait_for_start",
                        lambda timeout=companions.START_TIMEOUT: order.append("waited"))
    real_url = THALAMUS.running_url
    monkeypatch.setattr(THALAMUS, "running_url",
                        lambda exe: order.append("asked") or real_url(exe))
    response = log_in(client, secret).get(f"{BASE}/thalamus")
    assert response.status_code == 303
    assert order == ["waited", "asked"]


def test_thalamus_card_not_installed(client, inst, secret, thalamus_calls):
    inst.config_path.write_text(THALAMUS_ON, encoding="utf-8")
    card = _thalamus_card(_page(log_in(client, secret)))
    assert thalamus_calls.finds == 1 and thalamus_calls.url_calls == 0
    assert notes(card) == [("info", "Thalamus ist nicht installiert; installiere Spine mit "
                                    "Dr.Thimble neu.")]
    assert card.first("a") is None and card.all("button") == []
    # A start or stop sent all the same (a page from before Thalamus went) changes nothing.
    for route in ("start", "stop"):
        response = client.post(f"{BASE}/thalamus/{route}", headers=OWN)
        assert response.status_code == 303
        assert response.headers["Location"] == "/#thalamus"


def test_start_and_stop_from_the_card(client, inst, secret, thalamus_calls, fake_thalamus):
    inst.config_path.write_text(THALAMUS_ON, encoding="utf-8")
    thalamus_calls.exe = fake_thalamus
    log_in(client, secret)
    response = client.post(f"{BASE}/thalamus/start", headers=OWN)
    assert response.status_code == 303
    assert response.headers["Location"] == "/#thalamus"
    url = THALAMUS.running_url(fake_thalamus)
    assert url is not None
    starts = (fake_thalamus.parent / "starts.log").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in starts] == [
        ["app", "--include", str(inst.config_path), "--no-browser"]]
    card = _thalamus_card(_page(client))
    assert card.one("a", text="Öffnen ↗")["href"] == url
    # Started once more while it runs: the include goes to the running one, no second start.
    assert client.post(f"{BASE}/thalamus/start", headers=OWN).status_code == 303
    assert len((fake_thalamus.parent / "starts.log").read_text(
        encoding="utf-8").splitlines()) == 1
    assert len(companion_handovers(fake_thalamus, 1)) == 1
    response = client.post(f"{BASE}/thalamus/stop", headers=OWN)
    assert response.status_code == 303
    assert response.headers["Location"] == "/#thalamus"
    assert THALAMUS.running_url(fake_thalamus) is None
    assert _card_buttons(_thalamus_card(_page(client))) == [
        ("Starten", "/thalamus/start#thalamus")]
    # The switch stays as it was: the card starts and stops, the settings decide.
    assert inst.config_path.read_text(encoding="utf-8") == THALAMUS_ON


def test_start_error_shows_in_the_card(client, inst, secret, thalamus_calls, fake_thalamus):
    # The overview at once (422), the error in the card: never through the address.
    inst.config_path.write_text(THALAMUS_ON, encoding="utf-8")
    thalamus_calls.exe = fake_thalamus
    log_in(client, secret)
    companion_scenario(fake_thalamus, fail_start=True)
    response = client.post(f"{BASE}/thalamus/start", headers=OWN)
    assert response.status_code == 422
    card = _thalamus_card(parse(response.get_data(as_text=True)))
    [warning] = card.all("[data-note=warn]")
    assert warning["role"] == "alert"
    assert warning.text.startswith("Thalamus ist nicht gestartet:")
    assert warning.text.endswith("fake thalamus: cannot start")
    assert len(warning.all("br")) >= 1                      # the heading on a line of its own
    assert _card_buttons(card) == [("Starten", "/thalamus/start#thalamus")]
    # Loaded again, the error is gone; the address carries none.
    assert _thalamus_card(_page(client)).all("[data-note=warn]") == []
    assert _thalamus_card(_page(client, "/?thalamus_error=x")).all("[data-note=warn]") == []
    # A stop that fails says so the same way, in the language of the page that sent it.
    companion_scenario(fake_thalamus)
    THALAMUS.start(fake_thalamus, inst.config_path, inst.logs_dir)
    companion_scenario(fake_thalamus, fail_quit=True)
    response = in_english(client).post(f"{BASE}/thalamus/stop", headers=OWN)
    [warning] = _thalamus_card(english_page(response, 422)).all("[data-note=warn]")
    assert warning.text == "Thalamus did not stop: fake thalamus: cannot quit"


@pytest.mark.parametrize("output, shown", [
    ("<b>x</b>", "Thalamus ist nicht gestartet: <b>x</b>"),
    ("", "Thalamus ist nicht gestartet: keine Ausgabe, siehe logs/thalamus.log")],
    ids=["escaped", "empty"])
def test_start_output_is_text_and_never_empty(client, inst, secret, thalamus_calls,
                                              fake_thalamus, monkeypatch, output, shown):
    # Thalamus' output is the page's to escape, never markup; a start that printed nothing (an
    # empty log) names the log instead.
    inst.config_path.write_text(THALAMUS_ON, encoding="utf-8")
    thalamus_calls.exe = fake_thalamus

    def fails(exe, config_path, logs_dir):
        raise CompanionError(output)

    monkeypatch.setattr(THALAMUS, "start", fails)
    response = log_in(client, secret).post(f"{BASE}/thalamus/start", headers=OWN)
    assert response.status_code == 422
    raw = response.get_data(as_text=True)
    assert "<b>x</b>" not in raw
    [warning] = _thalamus_card(parse(raw)).all("[data-note=warn]")
    assert warning.text == shown


def test_start_and_stop_do_nothing_while_switched_off(client, inst, secret, thalamus_calls,
                                                      fake_thalamus):
    # A page from before the switch went off: back to the overview, Thalamus left as it is.
    thalamus_calls.exe = fake_thalamus
    THALAMUS.start(fake_thalamus, inst.config_path, inst.logs_dir)
    url = THALAMUS.running_url(fake_thalamus)
    log_in(client, secret)
    for route in ("stop", "start"):
        response = client.post(f"{BASE}/thalamus/{route}", headers=OWN)
        assert response.status_code == 303
        assert response.headers["Location"] == "/#thalamus"
    assert THALAMUS.running_url(fake_thalamus) == url
    THALAMUS.stop(fake_thalamus)
    assert client.post(f"{BASE}/thalamus/start", headers=OWN).status_code == 303
    assert THALAMUS.running_url(fake_thalamus) is None
    assert len((fake_thalamus.parent / "starts.log").read_text(
        encoding="utf-8").splitlines()) == 1
    assert thalamus_calls.finds == 0


# --- Thalamus in the sidebar (GET /thalamus) ---------------------------------------------------

def _thalamus_link(page: Node) -> Node | None:
    return page.first('nav a[href="/thalamus"]')


def test_sidebar_has_no_thalamus_when_switched_off(client, inst, secret, thalamus_calls,
                                                   fake_thalamus):
    thalamus_calls.exe = fake_thalamus
    log_in(client, secret)
    for path in ("/", "/settings/data", "/chats"):
        assert _thalamus_link(_page(client, path)) is None
    assert thalamus_calls.url_calls == 0


def test_sidebar_links_thalamus_when_switched_on(client, inst, secret, thalamus_calls,
                                                 fake_thalamus):
    inst.config_path.write_text(THALAMUS_ON, encoding="utf-8")
    thalamus_calls.exe = fake_thalamus
    THALAMUS.start(fake_thalamus, inst.config_path, inst.logs_dir)
    thalamus_calls.url_calls = 0
    log_in(client, secret)
    # After "Einstellungen", into a new tab, never asking Thalamus: the overview asks once for
    # its card only, the settings page not at all.
    page = _page(client)
    assert thalamus_calls.url_calls == 1
    link = _thalamus_link(page)
    assert (link.text, link["target"], link["rel"]) == ("Thalamus ↗", "_blank", "noreferrer")
    _assert_thalamus_logo(link)                     # Thalamus' logo instead of a line icon
    assert [a["href"] for a in page.all("nav a")][-2:] == ["/settings", "/thalamus"]
    assert not link.has("title")
    page = _page(client, "/settings/data")
    assert thalamus_calls.url_calls == 1
    assert _thalamus_link(page).text == "Thalamus ↗"
    # Folded, the link names itself in its title, as the others do.
    client.set_cookie(sidebar_cookie(inst), "1", domain="127.0.0.1")
    link = _thalamus_link(_page(client, "/chats"))
    assert link["title"] == link.text == "Thalamus ↗"
    _assert_thalamus_logo(link)
    assert thalamus_calls.url_calls == 1
    assert _thalamus_link(english_page(in_english(client).get(f"{BASE}/chats"))).text == \
        "Thalamus ↗"


def test_thalamus_route_redirects_to_its_url(client, inst, secret, thalamus_calls,
                                             fake_thalamus):
    inst.config_path.write_text(THALAMUS_ON, encoding="utf-8")
    thalamus_calls.exe = fake_thalamus
    url = THALAMUS.start(fake_thalamus, inst.config_path, inst.logs_dir)
    thalamus_calls.url_calls = 0
    response = log_in(client, secret).get(f"{BASE}/thalamus")
    assert response.status_code == 303
    assert response.headers["Location"] == url
    assert thalamus_calls.url_calls == 1


@pytest.mark.parametrize("case", ["not_installed", "not_running", "no_answer"])
def test_thalamus_route_goes_to_the_card(client, inst, secret, thalamus_calls, fake_thalamus,
                                         monkeypatch, case):
    # The card shows the state and "Starten"; one that does not answer ends after
    # STATUS_TIMEOUT.
    inst.config_path.write_text(THALAMUS_ON, encoding="utf-8")
    if case != "not_installed":
        thalamus_calls.exe = fake_thalamus
    if case == "no_answer":
        THALAMUS.start(fake_thalamus, inst.config_path, inst.logs_dir)
        companion_scenario(fake_thalamus, hang_url=True)
        monkeypatch.setattr(companions, "STATUS_TIMEOUT", 0.5)
        thalamus_calls.url_calls = 0
    began = time.monotonic()
    response = log_in(client, secret).get(f"{BASE}/thalamus")
    assert time.monotonic() - began < 5
    assert response.status_code == 303
    assert response.headers["Location"] == "/#thalamus"
    assert thalamus_calls.url_calls == (0 if case == "not_installed" else 1)


def test_thalamus_route_while_switched_off(client, inst, secret, thalamus_calls, fake_thalamus):
    # A page from before the switch went off: the overview, Thalamus not asked.
    thalamus_calls.exe = fake_thalamus
    THALAMUS.start(fake_thalamus, inst.config_path, inst.logs_dir)
    thalamus_calls.url_calls = 0
    response = log_in(client, secret).get(f"{BASE}/thalamus")
    assert response.status_code == 303
    assert response.headers["Location"] == "/"
    assert thalamus_calls.finds == 0 and thalamus_calls.url_calls == 0


def test_sidebar_with_invalid_app_table(client, inst, secret, thalamus_calls, fake_thalamus):
    # An [app] the app cannot use counts as switched off, on every page and at the route.
    inst.config_path.write_text(THALAMUS_ON + "port = 1\n", encoding="utf-8")
    thalamus_calls.exe = fake_thalamus
    log_in(client, secret)
    for path in ("/", "/settings/data", "/chats"):
        response = client.get(f"{BASE}{path}")
        assert response.status_code == 200
        assert _thalamus_link(parse(response.get_data(as_text=True))) is None
    response = client.get(f"{BASE}/thalamus")
    assert response.status_code == 303 and response.headers["Location"] == "/"
    assert thalamus_calls.url_calls == 0


# --- Colliculus beside Thalamus ----------------------------------------------------------------

BOTH_ON = CONFIGURED + "[app]\nthalamus = true\ncolliculus = true\n"
COLLICULUS_ROW = "Colliculus: Fragen, über die es sich zu sprechen lohnt"


@pytest.fixture
def both(monkeypatch, fake_thalamus, fake_colliculus):
    """Both companion apps installed, as fakes: (Thalamus, Colliculus)."""
    monkeypatch.setattr(THALAMUS, "find", lambda argv0=None: fake_thalamus)
    monkeypatch.setattr(COLLICULUS, "find", lambda argv0=None: fake_colliculus)
    return fake_thalamus, fake_colliculus


def _app_rows(page: Node) -> dict[str, Node]:
    return {row["data-app"]: row for row in page.all("[data-card=apps] [data-app]")}


def test_colliculus_alone(client, inst, secret, both):
    # Only what is switched on shows: its row and its link, nothing of Thalamus.
    inst.config_path.write_text(CONFIGURED + "[app]\ncolliculus = true\n", encoding="utf-8")
    page = _page(log_in(client, secret))
    [(key, row)] = _app_rows(page).items()
    assert key == row["id"] == "colliculus"
    assert row.one(".t").text == COLLICULUS_ROW
    img = row.one("img")
    assert (img["class"], img["src"]) == ("app-logo", "/static/colliculus-day.svg")
    assert row.one("source")["srcset"] == "/static/colliculus-logo.svg"
    for path in (img["src"], row.one("source")["srcset"]):
        with client.get(f"{BASE}{path}") as response:
            assert response.status_code == 200
    assert row.one(".d").text == "Colliculus läuft nicht oder antwortet nicht."
    assert _card_buttons(row) == [("Starten", "/colliculus/start#colliculus")]
    assert _thalamus_link(page) is None
    link = page.one('nav a[href="/colliculus"]')
    assert (link.text, link["target"], link["rel"]) == ("Colliculus ↗", "_blank", "noreferrer")
    row = _app_rows(english_page(in_english(client).get(f"{BASE}/")))["colliculus"]
    assert row.one(".t").text == "Colliculus: questions worth talking about"


def test_both_apps_each_in_its_own_state(client, inst, secret, both, monkeypatch):
    inst.config_path.write_text(BOTH_ON, encoding="utf-8")
    url = COLLICULUS.start(both[1], inst.config_path, inst.logs_dir)
    monkeypatch.setattr(THALAMUS, "starting", lambda: True)
    page = _page(log_in(client, secret))
    rows = _app_rows(page)
    assert list(rows) == ["thalamus", "colliculus"]
    assert [a["href"] for a in page.all("nav a")][-3:] == ["/settings", "/thalamus", "/colliculus"]
    # Only the one that is starting fetches itself anew.
    assert rows["thalamus"]["hx-select"] == "#thalamus"
    assert rows["thalamus"].one(".d").text == "Thalamus wird gerade gestartet …"
    assert rows["colliculus"].get("hx-get") is None
    assert rows["colliculus"].one("a", text="Öffnen ↗")["href"] == url
    assert _card_buttons(rows["colliculus"]) == [("Stoppen", "/colliculus/stop#colliculus")]


def test_one_app_missing_leaves_the_other_row_as_it_is(client, inst, secret, both, monkeypatch):
    inst.config_path.write_text(BOTH_ON, encoding="utf-8")
    monkeypatch.setattr(COLLICULUS, "find", lambda argv0=None: None)
    THALAMUS.start(both[0], inst.config_path, inst.logs_dir)
    rows = _app_rows(_page(log_in(client, secret)))
    assert rows["thalamus"].one(".d").text == "Thalamus läuft."
    assert notes(rows["colliculus"]) == [
        ("info", "Colliculus ist nicht installiert; installiere Spine mit Dr.Thimble neu.")]
    assert rows["colliculus"].all("button") == []


def test_colliculus_opened_started_and_stopped(client, inst, secret, both):
    inst.config_path.write_text(BOTH_ON, encoding="utf-8")
    log_in(client, secret)
    assert client.get(f"{BASE}/colliculus").headers["Location"] == "/#colliculus"   # none runs
    response = client.post(f"{BASE}/colliculus/start", headers=OWN)
    assert response.headers["Location"] == "/#colliculus"
    url = COLLICULUS.running_url(both[1])
    assert url is not None and THALAMUS.running_url(both[0]) is None
    assert client.get(f"{BASE}/colliculus").headers["Location"] == url
    assert (inst.logs_dir / "colliculus.log").exists()
    assert client.post(f"{BASE}/colliculus/stop", headers=OWN).status_code == 303
    assert COLLICULUS.running_url(both[1]) is None


def test_a_failure_stands_in_its_own_row(client, inst, secret, both):
    inst.config_path.write_text(BOTH_ON, encoding="utf-8")
    companion_scenario(both[1], fail_start=True)
    response = log_in(client, secret).post(f"{BASE}/colliculus/start", headers=OWN)
    assert response.status_code == 422
    rows = _app_rows(parse(response.get_data(as_text=True)))
    [warning] = rows["colliculus"].all("[data-note=warn]")
    assert warning.text == ("Colliculus ist nicht gestartet: fake colliculus: cannot start")
    assert rows["thalamus"].all("[data-note=warn]") == []


def test_two_apps_that_do_not_answer_cost_one_timeout(client, inst, secret, both, monkeypatch):
    inst.config_path.write_text(BOTH_ON, encoding="utf-8")
    for exe in both:
        companion_scenario(exe, hang_url=True)
    monkeypatch.setattr(companions, "STATUS_TIMEOUT", 1.5)
    log_in(client, secret)
    began = time.monotonic()
    rows = _app_rows(_page(client))
    assert time.monotonic() - began < 2.8
    assert [row.one(".d").text for row in rows.values()] == [
        "Thalamus läuft nicht oder antwortet nicht.",
        "Colliculus läuft nicht oder antwortet nicht."]


def test_only_the_companions_have_such_routes(client, inst, secret):
    log_in(client, secret)
    assert client.get(f"{BASE}/hypothalamus").status_code == 404
    assert client.post(f"{BASE}/hypothalamus/start", headers=OWN).status_code == 404


def test_every_response_forbids_framing(client, secret):
    # Another port of 127.0.0.1 is the same site for the browser (SameSite ignores ports): its page
    # could show the app in a frame and trick clicks into it, unless every answer forbids frames.
    responses = [
        client.get(f"{BASE}/"),                                         # 401, the locked page
        client.get(f"http://evil.example:{PORT}/"),                     # 403, a foreign host
        client.get(f"{BASE}/start", query_string={"key": secret + "x"}),  # 403, a wrong key
        client.get(f"{BASE}/health"),
        client.get(f"{BASE}/static/app.css"),
        client.get(f"{BASE}/start", query_string={"key": secret}),      # 303
        client.get(f"{BASE}/"),                                         # 200, the overview
        client.get(f"{BASE}/settings/sources"),                         # 200, the settings
        client.get(f"{BASE}/nothing-here"),                             # 404
        client.post(f"{BASE}/quit", headers={"Origin": BASE}),          # 200, the last page
    ]
    assert [r.status_code for r in responses] == [401, 403, 403, 200, 200, 303, 200, 200, 404,
                                                  200]
    for response in responses:
        assert response.headers["X-Frame-Options"] == "DENY"
        assert response.headers["Content-Security-Policy"] == "frame-ancestors 'none'"
        response.close()


def test_secret_never_in_rendered_pages(client, secret):
    locked = client.get(f"{BASE}/")
    assert locked.status_code == 401
    pages = [locked, client.get(f"{BASE}/health"),
             client.get(f"{BASE}/health", query_string={"nonce": "0" * 32}),
             client.get(f"{BASE}/start", query_string={"key": secret})]
    overview = client.get(f"{BASE}/")
    assert overview.status_code == 200
    pages.append(overview)
    for response in pages:
        assert secret not in response.get_data(as_text=True)


# --- runs: "Jetzt aktualisieren", the live output, Anhalten, Abbrechen ---------------------------

PORTION = ("run", "--enrich", "--limit")


def _write_config(inst, *, sources=True, sinks=True, enrich=False, extra="") -> None:
    """The instance's spine.toml with db = "spine.db" and, as asked, a [[sources]] entry, a
    sink and [enrich]; `extra` goes at the end."""
    text = 'db = "spine.db"\n'
    if sources:
        text += '[[sources]]\npath = "chats"\nformat = "claude-chat"\n'
    if sinks:
        text += ('[hindsight.h]\nurl = "http://h:1"\n[sinks.h]\n'
                 'provider = "hindsight"\nhindsight = "h"\nbank = "b"\n')
    if enrich:
        text += '[enrich]\nbase_url = "http://x"\nmodel = "m"\ntags = "tags.txt"\n'
    inst.config_path.write_text(text + extra, encoding="utf-8")


def _scenario(inst, *entries) -> None:
    """What the fake spine does on its calls (tests/app_fake_spine.py)."""
    (inst.home / "fake.json").write_text(json.dumps(list(entries)), encoding="utf-8")


def _portion(n_enriched, n_left, **entry) -> dict:
    """A fake `run --enrich` portion that writes a run record with these counts."""
    enrich = {"n_enriched": n_enriched, "n_left": n_left, "failed": []}
    return {"run": {"command": "run", "details": {"enrich": enrich}}, **entry}


@pytest.fixture
def run_app(inst, secret, shutdown, runner):
    return strict_app(inst, secret=secret, port=PORT, shutdown=shutdown, today=lambda: TODAY,
                      runner=runner)


@pytest.fixture
def run_client(run_app, secret):
    return log_in(run_app.test_client(), secret)


def _panel(client, path: str = "/") -> Node:
    """The run panel on the page at `path` (GET /run is the panel alone)."""
    return _page(client, path).one("[data-card=run]")


def _state(run: Node) -> str:
    """The run panel's state line: "läuft · gestartet <start>", "fertig, ohne Fehler · gestartet
    <start>", ..."""
    return run.one("[data-state]").text


def _out(run: Node) -> Node:
    """The run panel's output."""
    return run.one("pre#run-out")


def _fold(run: Node) -> Node:
    """The fold "Ausgabe" the output is in."""
    fold = _out(run).closest("details")
    assert fold.one("summary").text == "Ausgabe"
    return fold


def _buttons(node: Node) -> list[str]:
    """The texts of the buttons in `node`."""
    return [button.text for button in node.all("button")]


def _start(client, runner):
    """POST /update from the app's own page; the job it started, once its child waits."""
    response = client.post(f"{BASE}/update", headers=OWN)
    assert response.status_code == 303
    assert response.headers["Location"] == "/"
    job = runner.current()
    assert job is not None
    wait_until(lambda: "waiting" in job.tail(100) or job.state != "running")
    return job


def test_update_starts_a_job_and_redirects(run_client, runner, inst):
    _write_config(inst, enrich=True, extra="[app]\nenrich_batch = 7\n")
    _scenario(inst, _portion(7, 0))
    response = run_client.post(f"{BASE}/update", headers=OWN)
    assert response.status_code == 303 and response.headers["Location"] == "/"
    job = runner.current()
    assert job is not None and job.title == "Aktualisierung"
    assert job.wait(TIMEOUT)
    assert [step.argv for step in job.steps] == [PORTION + ("7",)]
    page = _page(run_client)
    run = page.one("[data-card=run]")
    assert run.one("h3").text == "Aktualisierung"
    assert _state(run).startswith("fertig, ohne Fehler · gestartet ")
    assert not run.one("[data-state]").has("title")      # a return code only when it is not 0
    assert "7 von 7 Chats zusammengefasst, die eine neue Zusammenfassung brauchten" in run.text
    assert run.first("[data-reasons]") is None           # nothing failed
    assert page.first("[hx-trigger]") is None           # nothing to poll once it ended
    assert run.first(".run-left") is None                # nothing waits


def test_update_without_chats_to_summarize_names_no_progress(run_client, runner, inst):
    # Nothing needed a summary: no "0 von 0 Chats zusammengefasst …".
    _write_config(inst, enrich=True, extra="[app]\nenrich_batch = 7\n")
    _scenario(inst, _portion(0, 0))
    job = _start(run_client, runner)
    assert job.wait(TIMEOUT)
    run = _panel(run_client)
    assert _state(run).startswith("fertig, ohne Fehler · gestartet ")
    assert run.first(".run-progress") is None and "0 von 0" not in run.text
    assert run.first(".run-left") is None


@pytest.mark.parametrize("n_left, text", [
    (12, "12 Chats sind noch nicht zusammengefasst. Der nächste Klick fasst bis zu 7 weitere "
         "zusammen."),
    (1, "1 Chat ist noch nicht zusammengefasst. Der nächste Klick fasst bis zu 7 weitere "
        "zusammen."),
])
def test_update_leaves_the_rest_for_the_next_click(run_client, runner, inst, n_left, text):
    # One click summarizes one portion; the panel says how many chats are not summarized yet
    # and how many the next click takes (the step's --limit).
    _write_config(inst, enrich=True, extra="[app]\nenrich_batch = 7\n")
    _scenario(inst, _portion(7, n_left, wait_for="go"), _portion(7, 0))
    job = _start(run_client, runner)
    assert _panel(run_client).first(".run-left") is None      # not while it runs
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    assert [step.argv for step in job.steps] == [PORTION + ("7",)]
    run = _panel(run_client)
    assert (f"7 von {7 + n_left} Chats zusammengefasst, die eine neue Zusammenfassung brauchten"
            == run.one(".run-progress").text)
    left = run.one(".run-left")
    assert (left["data-note"], left.text) == ("info", text)


def test_update_while_running_shows_busy(run_client, runner, inst):
    _write_config(inst)
    _scenario(inst, {"wait_for": "go"})
    job = _start(run_client, runner)
    response = run_client.post(f"{BASE}/update", headers=OWN)
    assert response.status_code == 303 and response.headers["Location"] == "/?error=busy"
    assert runner.current() is job
    assert ("warn", "Es läuft schon ein Lauf.") in notes(_page(run_client, "/?error=busy"))
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)


def test_update_with_broken_config_shows_config(run_client, runner, inst):
    inst.config_path.write_text('[sinks.x]\nprovider = "hindsight"\naproval = "auto"\n',
                                encoding="utf-8")
    response = run_client.post(f"{BASE}/update", headers=OWN)
    assert response.status_code == 303 and response.headers["Location"] == "/?error=config"
    # / sends a spine.toml the core rejects to the settings, the code along.
    page = _page(run_client, "/?error=config", follow_redirects=True)
    assert page.one("h2").text == "Einstellungen"
    assert ("warn", "Der Lauf ist nicht gestartet: Die spine.toml lässt sich nicht verwenden."
            ) in notes(page)
    assert "unbekannte Schlüssel: aproval" in page.text  # the core's message, read afresh
    # An [app] table the app cannot use is the same error, with the app's message.
    _write_config(inst, extra="[app]\nenrich_batch = 0\n")
    response = run_client.post(f"{BASE}/update", headers=OWN)
    assert response.headers["Location"] == "/?error=config"
    assert ("[app] enrich_batch muss eine ganze Zahl von 1 bis 10000 sein"
            in _page(run_client, "/?error=config").text)
    assert runner.current() is None


def test_update_without_a_source_shows_nosource(run_client, runner, inst):
    _write_config(inst, sources=False)
    response = run_client.post(f"{BASE}/update", headers=OWN)
    assert response.status_code == 303 and response.headers["Location"] == "/?error=nosource"
    page = _page(run_client, "/?error=nosource", follow_redirects=True)
    assert page.one("h2").text == "Einstellungen"
    assert ("warn", "Der Lauf ist nicht gestartet: Die spine.toml hat noch keine Quelle."
            ) in notes(page)
    assert runner.current() is None


def test_update_whose_log_cannot_be_created_shows_log(inst, secret, shutdown):
    # logs/ cannot be written (here a file is in its way): the page says so, no bare 500.
    blocked = inst.home / "blocked"
    blocked.write_text("", encoding="utf-8")
    runner = Runner(inst.config_path, blocked / "logs", command=(sys.executable, str(FAKE)))
    client = log_in(strict_app(inst, secret=secret, port=PORT, shutdown=shutdown,
                                  today=lambda: TODAY, runner=runner).test_client(), secret)
    _write_config(inst)
    response = client.post(f"{BASE}/update", headers=OWN)
    assert response.status_code == 303 and response.headers["Location"] == "/?error=log"
    assert ("warn", "Der Lauf ist nicht gestartet: Die Logdatei unter logs/ lässt sich nicht "
                    "anlegen.") in notes(_page(client, "/?error=log"))
    assert runner.current() is None


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0,
                    reason="a file mode that keeps its owner out (POSIX, not root)")
def test_update_with_an_unreadable_config_shows_config(run_client, runner, inst):
    # A spine.toml the app cannot read is the config's fault, not the log file's: "config",
    # and the page shows why.
    _write_config(inst)
    inst.config_path.chmod(0)
    try:
        response = run_client.post(f"{BASE}/update", headers=OWN)
        assert response.status_code == 303
        assert response.headers["Location"] == "/?error=config"
        page = _page(run_client, "/?error=config", follow_redirects=True)
    finally:
        inst.config_path.chmod(0o644)
    assert ("warn", "Der Lauf ist nicht gestartet: Die spine.toml lässt sich nicht verwenden."
            ) in notes(page)
    # The OS's reason stays English inside the German sentence (os_reason, a parameter).
    assert f"{inst.config_path} lässt sich nicht lesen: Permission denied" in page.text
    assert runner.current() is None


def test_progress_counts_failed_chats_in_the_total(run_client, runner, inst):
    _write_config(inst, enrich=True)
    enrich = {"n_enriched": 0, "n_left": 0, "failed": [["A", "HTTP 500"]]}
    _scenario(inst, {"run": {"command": "run", "details": {"enrich": enrich}}, "rc": 1})
    run_client.post(f"{BASE}/update", headers=OWN)
    assert runner.current().wait(TIMEOUT)
    panel = _panel(run_client)
    assert ("0 von 1 Chat zusammengefasst, der eine neue Zusammenfassung brauchte · "
            "1 Chat nicht zusammengefasst (Fehler)") in panel.text
    reasons = panel.one('details.reasons[data-reasons="enrich"]')
    assert reasons.one("summary").text == "Gründe"
    assert "A: HTTP 500" in reasons.text                  # not in the SSOT: by its id


@pytest.mark.parametrize("details, rc, word", [
    ({"warnings": ["w"]}, 2, "fertig, mit Warnungen"),
    ({"enrich": {"n_failed": 1, "failed": [["A", "x"]]}}, 2, "fertig, mit Fehlern"),
    ({"error": "boom"}, 1, "fertig, mit Fehlern"),
    (None, 2, "fertig, mit Fehlern"),                    # no run record: no sign of either
])
def test_the_panel_names_the_state_as_the_overview_does(run_client, runner, inst,
                                                        details, rc, word):
    # The word of run_outcome, the same as on the overview; "rc" only in the
    # title of the state.
    _write_config(inst, enrich=True)
    entry = {"rc": rc}
    if details is not None:
        entry["run"] = {"command": "run", "details": details}
    _scenario(inst, entry)
    run_client.post(f"{BASE}/update", headers=OWN)
    assert runner.current().wait(TIMEOUT)
    run = _panel(run_client)
    assert _state(run).startswith(f"{word} · gestartet ")
    assert run.one("[data-state]")["title"] == f"Rückgabewert {rc}" and "rc" not in _state(run)
    page = _page(run_client)
    if details is not None:              # the overview's card names the same run alike
        assert page.one("[data-card=last-run] [data-state]").text == word


def test_an_unknown_error_code_shows_nothing(run_client):
    page = run_client.get(f"{BASE}/", query_string={"error": "<b>frei</b>"}).get_data(as_text=True)
    assert "frei" not in page and "nicht gestartet" not in page


def test_run_partial_polls_while_running_and_refreshes_when_done(run_client, runner, inst):
    _write_config(inst)                                 # without [enrich]: one step, no Anhalten
    _scenario(inst, {"lines": ["hallo"], "wait_for": "go"})
    job = _start(run_client, runner)
    response = run_client.get(f"{BASE}/run")
    assert response.status_code == 200 and "HX-Refresh" not in response.headers
    run = parse(response.get_data(as_text=True)).one("[data-card=run]")
    assert run["hx-get"] == "/run?back=overview" and run["hx-trigger"] == "every 1s"
    assert run["hx-swap"] == "outerHTML"
    assert _state(run).startswith("läuft · ")
    assert "$ spine run" in _out(run).raw_text and "hallo" in _out(run).raw_text
    assert "Abbrechen" in _buttons(run) and "Anhalten" not in _buttons(run)
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    response = run_client.get(f"{BASE}/run")
    # To the overview itself: a reload would keep an ?error= of the address.
    assert response.status_code == 200 and response.headers["HX-Redirect"] == "/"
    assert "HX-Refresh" not in response.headers
    run = parse(response.get_data(as_text=True)).one("[data-card=run]")
    assert not run.has("hx-trigger") and _state(run).startswith("fertig, ohne Fehler · ")
    assert "Abbrechen" not in _buttons(run)


def test_run_partial_without_a_job_goes_to_the_overview(run_client):
    response = run_client.get(f"{BASE}/run")
    assert response.status_code == 200 and response.headers["HX-Redirect"] == "/"
    assert parse(response.get_data(as_text=True)).first("[hx-trigger]") is None


def test_running_job_survives_a_new_page_load(run_app, run_client, runner, inst, secret):
    _write_config(inst, enrich=True)
    _scenario(inst, _portion(25, 0, lines=["eine Zeile"], wait_for="go"))
    job = _start(run_client, runner)
    # The tab was closed: another browser session (no state of the first) opens the overview.
    page = _page(log_in(run_app.test_client(), secret))
    run = page.one("[data-card=run]")
    assert "eine Zeile" in _out(run).raw_text and run["hx-trigger"] == "every 1s"
    assert _state(run).startswith("läuft · ")
    assert "Abbrechen" in _buttons(run)
    assert disabled(_button(page))
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)


def test_cancel_needs_the_own_origin(run_client, runner, inst):
    _write_config(inst, enrich=True)
    _scenario(inst, _portion(25, 50, wait_for="go"))
    job = _start(run_client, runner)
    for path in ("/run/cancel", "/update"):
        assert run_client.post(f"{BASE}{path}").status_code == 403
        assert run_client.post(f"{BASE}{path}",
                               headers={"Origin": "http://evil.example"}).status_code == 403
    assert job.state == "running" and runner.current() is job
    response = run_client.post(f"{BASE}/run/cancel", headers=OWN)
    assert response.status_code == 303 and response.headers["Location"] == "/"
    assert job.wait(TIMEOUT) and job.state == "cancelled"
    assert _state(_panel(run_client)).startswith("abgebrochen · ")


def test_quit_during_a_run_asks_first(run_client, runner, inst, shutdown):
    _write_config(inst)
    _scenario(inst, {"wait_for": "go"})
    job = _start(run_client, runner)
    with run_client.post(f"{BASE}/quit", headers=OWN) as response:
        assert response.status_code == 200
        page = parse(response.get_data(as_text=True))
    assert shutdown.calls == 0 and job.state == "running"
    # The page's own form (the nav's "Beenden" posts to /quit as well, without cancel).
    quit_form = page.one("input[name=cancel]").closest("form")
    assert quit_form["action"] == "/quit"
    assert _buttons(quit_form) == ["Lauf abbrechen und beenden"]
    assert fields(quit_form) == {"cancel": "1"}
    assert page.one("a", text="Weiterlaufen lassen")["href"] == "/"
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT) and job.state == "done"


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX")
def test_quit_with_cancel_leaves_no_child(run_client, runner, inst, shutdown):
    _write_config(inst)
    _scenario(inst, {"grandchild": True, "wait_for": "go"})
    job = _start(run_client, runner)
    child, grandchild = int(output_value(job, "pid ")), int(output_value(job, "grandchild "))
    with run_client.post(f"{BASE}/quit", data={"cancel": "1"}, headers=OWN) as response:
        assert response.status_code == 200
        assert "beendet" in response.get_data(as_text=True)
    assert shutdown.calls == 1
    assert job.wait(TIMEOUT) and job.state == "cancelled"
    assert not alive(child)
    wait_until(lambda: not alive(grandchild))        # reaped by init once it is dead


def test_quit_with_cancel_without_a_run_quits(run_client, shutdown):
    with run_client.post(f"{BASE}/quit", data={"cancel": "1"}, headers=OWN) as response:
        assert response.status_code == 200 and "beendet" in response.get_data(as_text=True)
    assert shutdown.calls == 1


def test_quit_during_a_restore_says_it_waits_for_it(run_client, runner, inst, shutdown):
    """The quit page of a restore, which cannot be cancelled, says no word of cancelling:
    quitting waits until the restore is done (Runner.shutdown), then the app quits."""
    _scenario(inst, {"wait_for": "go"})
    upload = inst.restore_dir / "upload.zip"
    upload.parent.mkdir()
    upload.write_bytes(b"PK of a preview")
    assert run_client.post(f"{BASE}/settings/restore/confirm", data={"parts": ["db"]},
                           headers=OWN).status_code == 303
    job = runner.current()
    wait_until(lambda: "waiting" in job.tail(100))
    expected = {
        in_german: ("Es läuft noch ein Lauf: Wiederherstellen Eine Wiederherstellung lässt sich "
                    "nicht abbrechen. Beim Beenden wartet die App, bis sie fertig ist, und "
                    "beendet sich dann. Lässt du ihn weiterlaufen, kannst du den Tab schließen: "
                    "Er läuft weiter, und die Übersicht zeigt ihn beim nächsten Öffnen.",
                    "Nach dem Ende beenden", "Weiterlaufen lassen"),
        in_english: ("A run is still in progress: Wiederherstellen A restore cannot be "
                     "cancelled. Quitting waits until it is done; then the app quits. If you "
                     "let it run, you can close the tab: it keeps going, and the overview shows "
                     "it the next time you open the app.",
                     "Quit once it is done", "Let it run"),
    }
    for language, (text, button, keep) in expected.items():
        with language(run_client).post(f"{BASE}/quit", headers=OWN) as response:
            assert response.status_code == 200
            page = parse(response.get_data(as_text=True))
        assert notes(page) == [("info", text)]
        # The page's own form (the nav's "Beenden" posts to /quit as well, without cancel).
        quit_form = page.one("input[name=cancel]").closest("form")
        assert quit_form["action"] == "/quit"
        assert _buttons(quit_form) == [button]
        assert fields(quit_form) == {"cancel": "1"}
        assert page.one("a", text=keep)["href"] == "/"
        main = page.one("main").text.lower()
        assert "abbrechen und" not in main and "cancel the run" not in main
    assert shutdown.calls == 0
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT) and job.state == "done"


def test_a_restore_job_has_no_cancel_button(run_client, runner, inst, shutdown):
    """A restore killed mid-swap could leave no database: its run panel has no "Abbrechen", and
    neither POST /run/cancel nor quitting with cancel=1 ends it."""
    _scenario(inst, {"wait_for": "go"})
    upload = inst.restore_dir / "upload.zip"
    upload.parent.mkdir()
    upload.write_bytes(b"PK of a preview")
    response = run_client.post(f"{BASE}/settings/restore/confirm", data={"parts": ["db"]},
                               headers=OWN)
    assert response.status_code == 303
    job = runner.current()
    wait_until(lambda: "waiting" in job.tail(100))
    run = _panel(run_client, "/run")
    assert run["hx-trigger"] == "every 1s"
    assert not run.all('form[action="/run/cancel"]') and "Abbrechen" not in _buttons(run)
    assert run_client.post(f"{BASE}/run/cancel", headers=OWN).status_code == 303
    with run_client.post(f"{BASE}/quit", data={"cancel": "1"}, headers=OWN) as response:
        assert response.status_code == 200
    assert shutdown.calls == 1
    assert not job.wait(0.3) and job.state == "running"
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT) and job.state == "done" and job.rc == 0
    assert not upload.exists()


def test_output_is_escaped(run_client, runner, inst):
    _write_config(inst)
    _scenario(inst, {"lines": ["<script>alert(1)</script>"]})
    run_client.post(f"{BASE}/update", headers=OWN)
    assert runner.current().wait(TIMEOUT)
    for path in ("/", "/run"):
        page = run_client.get(f"{BASE}{path}").get_data(as_text=True)
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
        assert "<script>alert" not in page
        # and the user reads the line as it was written
        assert "<script>alert(1)</script>" in _out(parse(page)).raw_text


# --- the run panel's output: copying it, its height, the German hints ---------------------------

def _said(line: str) -> list[str]:
    """The lines the core prints for `line` with SPINE_MESSAGES=json (spine.messages.say): the
    JSON line of each coded message it holds, then the line."""
    return [message.json_line() for message in messages_of(line)] + [line]


def _job(messages=(), notes=()) -> SimpleNamespace:
    """What run_hints reads of a job: its coded messages and the app's notes."""
    return SimpleNamespace(messages=list(messages), notes=list(notes))


# The core's messages the panel knows (as the core says them: coded, the code's JSON line before
# the line that carries it) and its German hints.
WIKI_MESSAGE = MissingWorkingCopy("/w/home-wiki").message
TOKENS_MESSAGE = AnswerCutOff(8192).message
WIKI_LINE = "sink 'home': " + WIKI_MESSAGE.text
TOKENS_LINE = "[2/3] A -> FAILED: " + TOKENS_MESSAGE.text
WIKI_LINES = [WIKI_MESSAGE.json_line(), WIKI_LINE]
TOKENS_LINES = [TOKENS_MESSAGE.json_line(), TOKENS_LINE]
WIKI_HINT = ("Die Arbeitskopie des Wikis fehlt noch: in den Einstellungen beim Wiki "
             "„Arbeitskopie anlegen“.")
TOKENS_HINT = ("Das Sprachmodell hat Antworten abgeschnitten, vermutlich denkt es erst. Beim "
               "Sprachmodell auf „Prüfen“ drücken: Das schaltet den Denkmodus ab oder erhöht die "
               "Ausgabegrenze.")
LOOP_HINT = ("Das Sprachmodell hat eine Antwort nicht zu Ende gebracht, vermutlich hat es sich in "
             "einer Wiederholung verfangen. Der nächste Lauf versucht es noch einmal. Trifft es "
             "immer wieder denselben Chat oder dieselbe Seite, nennt die Hilfe beim "
             "Sprachmodell (unter „Mehr dazu“), was bleibt.")


def test_run_hints_name_each_known_message_once(german):
    assert run_hints(_job([WIKI_MESSAGE, WIKI_MESSAGE])) == [WIKI_HINT]
    assert run_hints(_job([TOKENS_MESSAGE, AnswerCutOff(None).message])) == [TOKENS_HINT]
    assert run_hints(_job([TOKENS_MESSAGE, WIKI_MESSAGE])) == [WIKI_HINT, TOKENS_HINT]
    assert run_hints(_job()) == []
    # A wiki without its working copy leaves its tags out too: both codes, one hint.
    no_copy = Message("tags.sink.no_copy", {"name": "home"})
    assert run_hints(_job([no_copy])) == [WIKI_HINT]
    assert run_hints(_job([TOKENS_MESSAGE, no_copy, WIKI_MESSAGE])) == [WIKI_HINT, TOKENS_HINT]


@pytest.mark.parametrize("enrich, hint", [
    ("extra_body = { chat_template_kwargs = { enable_thinking = false } }", LOOP_HINT),
    ("extra_body = { chat_template_kwargs = { enable_thinking = true } }", TOKENS_HINT),
    ("extra_body = 1", TOKENS_HINT), ("", TOKENS_HINT), ("not toml", TOKENS_HINT)])
def test_a_cut_off_answer_with_thinking_off_is_no_thinking(german, inst, enrich, hint):
    # "Prüfen" finds nothing to turn off then: the hint says what it is instead, a loop.
    inst.config_path.write_text(f'[enrich]\nmodel = "m"\n{enrich}\n', encoding="utf-8")
    assert run_hints(_job([TOKENS_MESSAGE, WIKI_MESSAGE])) == [WIKI_HINT, hint]


@pytest.mark.parametrize("code, hint", [
    ("wiki.no_working_copy", "Die Arbeitskopie des Wikis fehlt noch"),
    ("tags.sink.no_copy", "Die Arbeitskopie des Wikis fehlt noch"),
    ("enrich.answer_cut", "Das Sprachmodell hat Antworten abgeschnitten"),
    ("check.thinking.direct", "Das Modell antwortet direkt."),
    ("check.thinking.forced", "Das Modell denkt und lässt sich nicht abschalten")])
def test_hint_by_code(german, code, hint):
    # By the code alone: its parameters, its English text and the line around it do not count.
    [text] = run_hints(_job([Message(code, {"path": "/x", "limit": ""})]))
    assert text.startswith(hint)


def test_no_hint_by_text_alone(run_client, runner, inst, german):
    # The core's English text without its code (a chat's title, a line of another program), the
    # text of an app's note as output: no hint. The panel reads codes and notes, never text.
    _write_config(inst)
    _scenario(inst, {"lines": [WIKI_LINE, TOKENS_LINE, "ok    [enrich]: reachable; answers "
                               "directly", "warn  [enrich]: reachable; thinks first and no "
                               "known way turns it off", NOTE_OFF, NOTE_NOT_WRITTEN + "x"]})
    run_client.post(f"{BASE}/update", headers=OWN)
    job = runner.current()
    assert job.wait(TIMEOUT) and WIKI_LINE in job.tail(100)
    assert run_context(job)["hints"] == []


# The language model's check (`spine check --enrich`): its [enrich] line after the test question,
# as the core prints it, the setting it found and the note of the app's job.
WAY = ThinkingWay("chat_template_kwargs.enable_thinking",
                  {"chat_template_kwargs": {"enable_thinking": False}})
OFF_SETTING = THINKING_LINE + json.dumps({"model": "m", "way": WAY.name,
                                          "extra_body": WAY.extra_body})
RAISE_SETTING = THINKING_LINE + '{"model":"m","max_output_tokens":16384}'
OFF_HINT = ("Der Denkmodus ist abgeschaltet; die Einstellung steht in der spine.toml unter "
            "[enrich] extra_body.")
RAISED_HINT = ("Der Denkmodus lässt sich nicht abschalten; max_output_tokens steht jetzt auf "
               "16384.")
DIRECT_HINT = ("Das Modell antwortet direkt. Schneidet ein Lauf trotzdem ab, nennt die Hilfe "
               "beim Sprachmodell (unter „Mehr dazu“), was bleibt.")
STUCK_HINT = ("Das Modell denkt und lässt sich nicht abschalten; die Hilfe beim Sprachmodell "
              "(unter „Mehr dazu“) nennt, was bleibt.")
CHANGED_HINT = ("Nicht eingetragen: Das Modell oder seine Adresse wurde inzwischen geändert; "
                "noch einmal prüfen.")
HELD_HINT = "Die spine.toml enthält diese Einstellung schon; nichts geändert."
NOT_WRITTEN_HINT = ("Die spine.toml ließ sich nicht schreiben; der Grund steht in der Zeile "
                    "darüber. Danach noch einmal prüfen.")


def _check_lines(kind: str) -> list[str]:
    """The lines of the [enrich] check of `spine check --enrich` whose test question found
    `kind` ("direct", "off", "raise" or "stuck"), as spine.check words it and spine.cli prints
    it for the app: a coded one after its code's JSON line."""
    finding = ThinkingFinding(kind, way=WAY.name if kind == "off" else None,
                              extra_body=WAY.extra_body if kind == "off" else None,
                              max_output_tokens=16384 if kind == "raise" else None)
    result = _thinking_result("[enrich]", "reachable; model m listed; ", finding, "m", [WAY])
    return _said(coded(f"{result.status:<4}  {result.subject}: {result.detail}", result.detail))


def _check_job(kind: str, *notes: str) -> SimpleNamespace:
    """What run_hints reads of the job of the language model's check: the codes of its lines
    (_check_lines) and the app's `notes`."""
    return _job([message for line in _check_lines(kind) if (message := parse_message(line))],
                notes)


def test_run_hints_of_the_language_models_check(german):
    assert run_hints(_check_job("off", NOTE_OFF)) == [OFF_HINT]
    # The check's lines give no hint of a run's cut-off answers.
    assert run_hints(_check_job("direct")) == [DIRECT_HINT]
    # The line of a raise and the stuck one both say no known way turns it off: only the stuck
    # one gives its hint.
    assert run_hints(_check_job("raise", NOTE_RAISED)) == [RAISED_HINT]
    assert run_hints(_check_job("stuck")) == [STUCK_HINT]
    assert run_hints(_check_job("off", NOTE_MODEL_CHANGED)) == [CHANGED_HINT]
    assert run_hints(_check_job("off", NOTE_HELD)) == [HELD_HINT]
    assert run_hints(_check_job("raise", NOTE_HELD)) == [HELD_HINT]
    # A note is known by its name: the reason after it does not count.
    assert run_hints(_check_job("off", NOTE_NOT_WRITTEN)) == [NOT_WRITTEN_HINT]


def test_the_check_job_gives_its_hints(run_client, runner, inst, german):
    # Through the runner: the check's coded line hides its code, the hint comes from it.
    _write_config(inst)
    _scenario(inst, {"lines": [*_check_lines("stuck"), "all checks passed"]})
    run_client.post(f"{BASE}/update", headers=OWN)
    job = runner.current()
    assert job.wait(TIMEOUT)
    context = run_context(job)
    assert context["hints"] == [STUCK_HINT]
    assert not any(MESSAGE_LINE in line for line in context["lines"])


def test_run_context_hints_at_the_jobs_messages(run_client, runner, inst, german):
    _write_config(inst)
    _scenario(inst, {"lines": WIKI_LINES, "rc": 2},
              {"lines": WIKI_LINES, "repeat": RUN_LINES})
    run_client.post(f"{BASE}/update", headers=OWN)
    assert runner.current().wait(TIMEOUT)
    assert run_context(runner.current())["hints"] == [WIKI_HINT]
    # The hint comes from the job's messages: also once its line left the last RUN_LINES the
    # panel shows.
    run_client.post(f"{BASE}/update", headers=OWN)
    job = runner.current()
    assert job.wait(TIMEOUT) and WIKI_LINE not in run_context(job)["lines"]
    assert run_context(job)["hints"] == [WIKI_HINT]


@pytest.mark.parametrize("lines, hint, other", [(WIKI_LINES, WIKI_HINT, TOKENS_HINT),
                                                (TOKENS_LINES, TOKENS_HINT, WIKI_HINT)])
def test_the_run_panel_shows_a_hint_once_under_the_output(run_client, runner, inst, lines, hint,
                                                          other):
    _write_config(inst)
    _scenario(inst, {"lines": [*lines, "dazwischen", *lines], "rc": 1})
    run_client.post(f"{BASE}/update", headers=OWN)
    assert runner.current().wait(TIMEOUT)
    page = run_client.get(f"{BASE}/").get_data(as_text=True)
    assert page.count(hint) == 1 and other not in page
    run = parse(page).one("[data-card=run]")
    assert notes(run) == [("info", hint)]
    # Under the output, outside its fold: in view while the output is folded.
    note = run.one("[data-note]")
    assert note.closest("details") is None and note.pos > _out(run).pos


def test_unknown_code_shows_core_text(run_client, runner, inst):
    # A code the app does not know (a newer or an older core): no hint and no error, the core's
    # English line after it shows as it is; its JSON line never.
    _write_config(inst)
    unknown = MESSAGE_LINE + '{"code":"x.newer","params":{"what":"<b>"}}'
    _scenario(inst, {"lines": [unknown, "the core says <b> in English"], "rc": 1})
    run_client.post(f"{BASE}/update", headers=OWN)
    job = runner.current()
    assert job.wait(TIMEOUT) and job.messages == [Message("x.newer", {"what": "<b>"})]
    for path in ("/", "/run"):
        response = run_client.get(f"{BASE}{path}")
        assert response.status_code == 200
        run = parse(response.get_data(as_text=True))
        assert "the core says <b> in English" in _out(run).raw_text
        assert MESSAGE_LINE not in response.get_data(as_text=True)
        assert notes(run.one("[data-card=run]")) == []


@pytest.mark.parametrize("end", ["done", "cancel"])
def test_message_line_never_shown_in_the_panel(run_client, runner, inst, end):
    # Neither while the job runs nor once it ended (or was cancelled); a broken one is a line
    # like any other.
    _write_config(inst)
    _scenario(inst, {"lines": [*TOKENS_LINES, MESSAGE_LINE + "{"], "wait_for": "go"})
    job = _start(run_client, runner)
    for path in ("/", "/run"):
        page = run_client.get(f"{BASE}{path}").get_data(as_text=True)
        assert page.count(MESSAGE_LINE) == 1 and MESSAGE_LINE + "{" in page
    if end == "done":
        (inst.home / "go").touch()
    else:
        run_client.post(f"{BASE}/run/cancel", headers=OWN)
    assert job.wait(TIMEOUT)
    for path in ("/", "/run"):
        page = run_client.get(f"{BASE}{path}").get_data(as_text=True)
        assert page.count(MESSAGE_LINE) == 1 and TOKENS_LINE in _out(parse(page)).raw_text


def test_the_run_panel_shows_no_hint_for_other_output(run_client, runner, inst):
    _write_config(inst)
    _scenario(inst, {"lines": ["hallo"], "rc": 1})
    run_client.post(f"{BASE}/update", headers=OWN)
    assert runner.current().wait(TIMEOUT)
    run = _panel(run_client)
    assert "hallo" in _out(run).raw_text and notes(run) == []


def test_the_output_and_the_command_have_copy_buttons(run_client, runner, inst):
    _write_config(inst)
    _scenario(inst, {"lines": ["hallo"], "wait_for": "go"})
    job = _start(run_client, runner)
    page = _page(run_client)
    # The button copies the element its data-copy names (app.js): the command, the output as
    # shown. A button of type "button" submits no form.
    copy = page.one("button[data-copy=command]")
    assert copy.text == "Kopieren" and copy["type"] == "button"
    # What it says for a moment once copied, and then again: the script has no text of its own.
    assert (copy["data-copied-label"], copy["data-copy-label"]) == ("Kopiert", "Kopieren")
    assert page.one("#command").text == "spine run"
    for shown in (page, _page(run_client, "/run")):
        copy = shown.one("button[data-copy=run-out]")
        assert copy.text == "Kopieren" and copy["type"] == "button"
        assert "hallo" in shown.one("#run-out").raw_text
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    page = _page(run_client)                                # and once it ended
    assert page.one("button[data-copy=run-out]").text == "Kopieren"
    assert "hallo" in page.one("#run-out").raw_text


# --- the run panel's bar (how far the running step got) and its folded output -------------------

@pytest.mark.parametrize("argv, lines, bar", [
    (("run", "--enrich", "--limit", "25"), ["--- enrich ---", "[12/100] a -> enriched x"],
     {"done": 12, "total": 100, "text": "Chats zusammenfassen: 12 von 100 Chats"}),
    (("run",), ["--- sync ---", "[3/7] a -> 2 items"],
     {"done": 3, "total": 7, "text": "An die Ziele übertragen: 3 von 7 Chats"}),
    (("run",), ["--- sync ---", "--- sink: my_wiki ---", "[1/200] a -> 1 items"],
     {"done": 1, "total": 200, "text": "Übertragen nach my_wiki: 1 von 200 Chats"}),
    (("run",), ["--- sink: wiki ---", "[5/5] a -> 1 items", "--- sink: bank ---"],
     {"done": None, "total": None, "text": "Übertragen nach bank"}),
    (("run",), ["  [claude-code] /x.jsonl: new=1"],
     {"done": None, "total": None, "text": "Quellen einlesen"}),
    (("ingest",), [], {"done": None, "total": None, "text": "Quellen einlesen"}),
    (("check", "--enrich"), ["[enrich] ok"], {"done": None, "total": None, "text": None}),
    (("run",), ["--- wiki pages ---"], {"done": None, "total": None, "text": "wiki pages"}),
    pytest.param(("ingest",), ["--- archive ---", "[3/10] claude-code/p/s.jsonl -> archived"],
                 {"done": 3, "total": 10, "text": "Rohdaten archivieren: 3 von 10 Dateien"},
                 id="archive"),
])
def test_the_bar_names_the_running_section(runner, inst, german, argv, lines, bar):
    _scenario(inst, {"lines": lines, "wait_for": "go"})
    job = runner.start("t", one_step(argv))
    wait_until(lambda: "waiting" in job.tail(100))
    assert run_context(job)["bar"] == bar
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    assert run_context(job)["bar"] is None               # only while the job runs


def test_the_bar_names_nothing_between_two_steps(runner, inst):
    # While the plan decides the next step, the job still holds the last step's numbers; each
    # step starts afresh, so the bar shows none of them.
    _scenario(inst, {"lines": ["--- sync ---", "[3/7] a -> 2 items"]})
    asked, go = threading.Event(), threading.Event()

    def plan(job):
        if not job.steps:
            return ["run"]
        asked.set()
        go.wait(TIMEOUT)
        return None

    job = runner.start("t", plan)
    try:
        assert asked.wait(TIMEOUT)
        assert job.state == "running" and job.step_argv is None
        assert job.step_progress == StepProgress("sync", 3, 7)
        assert run_context(job)["bar"] == {"done": None, "total": None, "text": None}
    finally:
        go.set()                    # a failed assertion must not leave the plan waiting
    assert job.wait(TIMEOUT)


def test_the_panel_shows_a_bar_with_its_count(run_client, runner, inst):
    _scenario(inst, {"lines": ["--- sync ---", "[3/7] a -> 2 items"], "wait_for": "go"},
              {"lines": ["--- sync ---"], "wait_for": "go2"})
    job = runner.start("t", one_step(("run",)))
    wait_until(lambda: "waiting" in job.tail(100))
    run = _panel(run_client, "/run")
    bar = run.one("progress")
    assert (bar["aria-label"], bar["max"], bar["value"]) == ("Fortschritt", "7", "3")
    assert "An die Ziele übertragen: 3 von 7 Chats" in run.text
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    # A step that counts nothing: a bar that runs, without a value.
    job = runner.start("t", one_step(("run",)))
    wait_until(lambda: "waiting" in job.tail(100))
    run = _panel(run_client, "/run")
    bar = run.one("progress")
    assert bar["aria-label"] == "Fortschritt" and not bar.has("value") and not bar.has("max")
    assert "An die Ziele übertragen" in run.text
    (inst.home / "go2").touch()
    assert job.wait(TIMEOUT)


def test_the_output_is_folded_while_running(run_client, runner, inst):
    _scenario(inst, {"lines": ["hallo"], "wait_for": "go"})
    job = runner.start("t", one_step(("run",)))
    wait_until(lambda: "waiting" in job.tail(100))
    run = _panel(run_client, "/run")
    assert not is_open(_fold(run)) and "hallo" in _out(run).raw_text
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)


@pytest.mark.parametrize("rc, out_open", [(0, False), (2, True)])
def test_the_output_of_an_ended_job_is_open_only_after_a_failure(run_client, runner, inst, rc,
                                                                  out_open):
    # The panel as the page that loads once the job ended shows it: after an error its messages
    # are in view.
    _scenario(inst, {"lines": ["x"], "rc": rc})
    job = runner.start("t", one_step(("run",)))
    assert job.wait(TIMEOUT) and job.rc == rc
    response = run_client.get(f"{BASE}/run")
    assert response.headers["HX-Redirect"] == "/"
    run = parse(response.get_data(as_text=True)).one("[data-card=run]")
    assert is_open(_fold(run)) is out_open


def test_the_output_of_an_ended_check_is_open(run_client, runner, inst):
    # A check's output is its result, a line per check: open once it ended, also without an
    # error; folded only while it runs.
    _scenario(inst, {"lines": ["ok    source claude-chat"], "wait_for": "go"})
    job = runner.start("t", one_step(("check", "--sources")))
    wait_until(lambda: "waiting" in job.tail(100))
    assert not is_open(_fold(_panel(run_client, "/run")))
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT) and job.rc == 0
    assert is_open(_fold(_panel(run_client, "/run")))


def test_the_output_of_a_cancelled_job_is_open(run_client, runner, inst):
    _scenario(inst, {"lines": ["x"], "wait_for": "go"})
    job = runner.start("t", one_step(("run",)))
    wait_until(lambda: "waiting" in job.tail(100))
    runner.cancel()
    assert job.wait(TIMEOUT) and job.state == "cancelled"
    assert is_open(_fold(_panel(run_client, "/run")))


def test_the_last_run_says_it_runs_while_the_app_runs_a_job(run_client, runner, inst):
    _write_config(inst)
    EventLog(inst.home / "spine.db").close()
    _scenario(inst, {"run": {"command": "run", "details": {}}, "wait_for": "go"},
              {"wait_for": "go2"},
              {"run": {"command": "sync", "details": {}}, "wait_for": "go3"})
    job = _start(run_client, runner)                    # its run is in the run log, unfinished
    assert _last_run(_page(run_client)).text == (
        f"Letzter Lauf Aktualisierung gestartet {_started(inst)} läuft")
    run_client.post(f"{BASE}/run/cancel", headers=OWN)
    assert job.wait(TIMEOUT) and job.state == "cancelled"
    # Unfinished, and the app runs nothing: it may still run in a terminal, or was cancelled.
    unfinished = (f"Letzter Lauf Aktualisierung gestartet {_started(inst)} nicht beendet "
                  "(läuft im Terminal oder wurde abgebrochen)")
    assert _last_run(_page(run_client)).text == unfinished
    # The next `spine run` of the app, before its child recorded its run: the cancelled run of
    # the same command is still the last one in the run log, but the card shows this job's: the
    # page is not loaded again before the job ends.
    job = _start(run_client, runner)
    assert job.step_argv == ("run",)
    page = _page(run_client)
    assert page.one("[data-card=run]")["hx-trigger"] == "every 1s"      # the job runs
    started = local_time(job.started_at, "de")
    assert _last_run(page).text == f"Letzter Lauf Aktualisierung gestartet {started} läuft"
    (inst.home / "go2").touch()
    assert job.wait(TIMEOUT)
    # A run that started during a job but is not its step's command (a terminal's `spine sync`
    # beside a check) is not the job's either.
    assert run_client.post(f"{BASE}/settings/check/sources", headers=OWN).status_code == 303
    job = runner.current()
    wait_until(lambda: "waiting" in job.tail(100))
    page = _page(run_client)
    assert page.one("[data-card=run]")["hx-trigger"] == "every 1s"
    assert _last_run(page).text == (f"Letzter Lauf Übertragen gestartet {_started(inst)} "
                                    "nicht beendet (läuft im Terminal oder wurde abgebrochen)")
    (inst.home / "go3").touch()
    assert job.wait(TIMEOUT)


def test_runs_now_compares_the_starts_as_times():
    # A run that started when the job did, or later, is the job's; one a microsecond before is
    # not. Compared as times, not as text; a start that is no ISO time with a zone is no proof.
    job = SimpleNamespace(state="running", step_argv=("run",),
                          started_at="2026-11-15T21:00:05.500000+00:00")

    def run(started_at, command="run", finished_at=None):
        return RunInfo(command=command, started_at=started_at, finished_at=finished_at, rc=None,
                       error=None)
    assert runs_now(run("2026-11-15T21:00:05.500000+00:00"), job)
    assert runs_now(run("2026-11-15T21:00:06+00:00"), job)
    assert runs_now(run("2026-11-15T22:00:05.5+01:00"), job)       # another zone, same moment
    assert not runs_now(run("2026-11-15T21:00:05.499999+00:00"), job)
    assert not runs_now(run("2026-11-15T21:00:05+00:00"), job)      # the same second, before
    assert not runs_now(run("2026-11-15T21:00:06+00:00", command="sync"), job)
    assert not runs_now(run("2026-11-15T21:00:06+00:00", finished_at="2026-11-15T21:00:07"), job)
    assert not runs_now(run("gestern"), job)
    assert not runs_now(run("2026-11-15T21:00:06"), job)            # no zone: not comparable
    assert not runs_now(None, job) and not runs_now(run("2026-11-15T21:00:06+00:00"), None)


def test_run_starts_until_the_run_log_has_the_jobs_run():
    before, at, after = (f"2026-11-15T21:00:0{s}+00:00" for s in (4, 5, 6))

    def job(argv=("run",), steps=(), state="running"):
        return SimpleNamespace(state=state, step_argv=argv, steps=list(steps), started_at=at)

    def run(started_at):
        return RunInfo(command="run", started_at=started_at, finished_at=None, rc=None,
                       error=None)
    assert run_starts(None, job()) and run_starts(run(before), job())
    assert run_starts(run(before), job(argv=None))             # its first step has not begun
    assert not run_starts(run(after), job())                   # recorded: the card shows it
    assert not run_starts(run(before), job(argv=("check",)))   # records no run
    assert not run_starts(run(before), job(argv=None, steps=["done"]))
    assert not run_starts(run(before), job(state="done"))
    assert not run_starts(run(before), None)


def test_the_overview_is_loaded_anew_when_the_user_comes_back(client, inst, secret):
    # An overview loaded before an update began would go on showing the run before it: the browser
    # keeps no copy of it, and app.js loads it anew once it is in view again (data-reload).
    _write_config(inst)
    log_in(client, secret)
    response = client.get(f"{BASE}/")
    assert response.headers["Cache-Control"] == "no-store"
    assert parse(response.get_data(as_text=True)).all("[data-reload]") != []
    # Only the overview: another page may hold text typed in and not saved yet.
    response = client.get(f"{BASE}/chats")
    assert "Cache-Control" not in response.headers
    assert parse(response.get_data(as_text=True)).all("[data-reload]") == []


def test_an_overview_with_a_failed_start_is_not_loaded_anew(client, inst, secret,
                                                            thalamus_calls, fake_thalamus):
    # It answers a POST: loading it anew would send the start again, and drop the error.
    inst.config_path.write_text(THALAMUS_ON, encoding="utf-8")
    thalamus_calls.exe = fake_thalamus
    log_in(client, secret)
    companion_scenario(fake_thalamus, fail_start=True)
    response = client.post(f"{BASE}/thalamus/start", headers=OWN)
    assert response.status_code == 422
    assert parse(response.get_data(as_text=True)).all("[data-reload]") == []


def test_a_failed_decision_on_a_fact_has_a_name_in_the_last_run(client, inst, secret):
    _write_config(inst)
    with closing(RunLog(inst.home / "spine.db")) as runs:
        run_id = runs.start("facts", "2026-11-14T09:00:00+00:00")
        runs.finish(run_id, "2026-11-14T09:00:01+00:00", 2,
                    {"facts": {"action": "confirm", "failed": [1]}})
    log_in(client, secret)
    assert _last_run(_page(client)).one(".v").text == "Fakten-Entscheidung"
    assert _last_run(_page(in_english(client))).one(".v").text == "Decision on facts"


def test_the_stylesheets_are_served(client):
    # How the pages look is the browser's to judge; that the stylesheets come is the app's:
    # base.css (shared with Thalamus) and app.css (Spine's own).
    for name in ("base.css", "app.css"):
        response = client.get(f"{BASE}/static/{name}")      # a static file: no cookie needed
        assert response.status_code == 200 and response.mimetype == "text/css"
        assert response.get_data(as_text=True).strip()
        response.close()


def test_two_cards_side_by_side_come_from_the_shared_stylesheet():
    # The overview's cards side by side (.cols) are layout both apps use: base.css (byte-identical
    # with Thalamus') holds it, two columns, one below 1020px; app.css no copy of it.
    static = Path(__file__).parent.parent / "spine_app" / "web" / "static"
    base = (static / "base.css").read_text(encoding="utf-8")
    assert ".cols{display:grid;grid-template-columns:1fr 1fr;gap:20px}" in base
    narrow = base[base.index("@media (max-width:1020px){"):]
    assert ".cols{grid-template-columns:1fr}" in narrow[:narrow.index("\n}\n")]
    assert ".cols" not in (static / "app.css").read_text(encoding="utf-8")


def test_thalamus_logo_is_served(client):
    # The copies of Thalamus' icons the sidebar and the card "Companion apps" show.
    for name in ("thalamus-day.svg", "thalamus-logo.svg"):
        response = client.get(f"{BASE}/static/{name}")    # no cookie needed
        assert response.status_code == 200 and response.mimetype == "image/svg+xml"
        assert response.get_data(as_text=True).startswith("<svg ")
        response.close()


def test_every_page_loads_the_shared_stylesheet_before_its_own(client, secret):
    # app.css builds on base.css (its tokens, and a rule of the same weight wins when later).
    log_in(client, secret)
    for path in ("/", "/settings/sources", "/chats"):
        page = client.get(f"{BASE}{path}").get_data(as_text=True)
        assert re.findall(r'<link rel="stylesheet" href="([^"]+)">', page) == [
            "/static/base.css", "/static/app.css"]


def test_every_colour_is_a_token():
    web = Path(__file__).parent.parent / "spine_app" / "web"
    files = [web / "static" / "base.css", web / "static" / "app.css", web / "static" / "app.js",
             web / "static" / "claude_chat_export.js", *sorted((web / "templates").glob("*.html"))]
    # Dark mode overrides base.css's tokens; a colour named anywhere else would stay light. So a
    # colour (hex, rgb(), hsl(), white, black) is only allowed inside a :root{…} block, the
    # tokens; currentColor and transparent are no colours of their own. A hex needs a value's
    # place: an anchor (href="#add") or an entity (&#160;) is none.
    colour = re.compile(r"(?<![&\w\"'/])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})\b"
                        r"|\brgba?\(|\bhsla?\(|:\s*(?:white|black)\b(?!-)")
    roots = re.compile(r":root\{[^}]*\}")
    found = {path.name: colour.findall(roots.sub("", path.read_text(encoding="utf-8")))
             for path in files}
    assert {name: hits for name, hits in found.items() if hits} == {}
    assert colour.findall("a{color:white}") and not colour.findall('<a href="#add">&#160;')

    # base.css names the tokens for light and for dark; bye.html, which loads no stylesheet, copies
    # the few it needs, with the same values.
    def tokens(text):
        light, dark = re.findall(r":root\{([^}]*)\}", text)
        return [dict(re.findall(r"(--[\w-]+):([^;]+)", block)) for block in (light, dark)]

    base, bye = ((web / name).read_text(encoding="utf-8")
                 for name in ("static/base.css", "templates/bye.html"))
    for text in (base, bye):
        assert "color-scheme:light dark" in text and "@media (prefers-color-scheme:dark){" in text
    # Every page (bye.html too) tells the browser before the stylesheet comes, so it does not
    # flash light.
    head = (web / "templates" / "base.html").read_text(encoding="utf-8")
    assert '<meta name="color-scheme" content="light dark">' in head
    for base_mode, bye_mode in zip(tokens(base), tokens(bye)):
        assert bye_mode and {name: base_mode.get(name) for name in bye_mode} == bye_mode


def test_the_app_script_is_served_and_every_page_loads_it(client, secret):
    response = client.get(f"{BASE}/static/app.js")       # a static file: no cookie needed
    assert response.status_code == 200
    script = response.get_data(as_text=True)
    response.close()
    # The browser runs it, pytest cannot: at least the parts it is made of are there.
    for part in ('document.addEventListener("click"', "navigator.clipboard.writeText",
                 'document.execCommand("copy")', '"data-copied-label"', '"data-copy-label"',
                 'document.addEventListener("htmx:beforeRequest"', "event.preventDefault()",
                 # only the panel's poll, and not while the pointer is on its "Copy" or a
                 # press on its "Output" goes on
                 "event.detail.elt", '"#run [data-copy]:hover"',
                 'document.addEventListener("pointerdown"', 'document.addEventListener("pointerup"',
                 'document.addEventListener("pointercancel"',
                 'document.addEventListener("contextmenu"', '"#run details.run-out > summary"',
                 # the folded output stays as the user set it across the poll
                 'document.addEventListener("toggle"', '"htmx:afterSwap"',
                 '"#run details.run-out"', "details.open = runOutOpen",
                 # the live region says a change of the state only
                 '"run-live"', "live.textContent !== said",
                 # a summary not saved yet stays when the job ends
                 '"htmx:beforeOnLoad"', '"HX-Redirect"', '"data-unsaved"',
                 # the page of an update waits for the new Spine, and says when it takes too long
                 '"[data-update-wait]"', '"htmx:sendError"', "window.location.replace(home)",
                 '"[data-update-stuck]"'):
        assert part in script
    # Not while the pointer only rests on "Ausgabe": the output opened to watch goes on. And not
    # once the panel settled: until then (htmx's settle delay) it would stand closed.
    assert "summary:hover" not in script and '"htmx:afterSettle"' not in script
    log_in(client, secret)
    for path in ("/", "/settings/sources"):
        page = client.get(f"{BASE}{path}").get_data(as_text=True)
        assert '<script src="/static/app.js" defer></script>' in page
        # No inline script and no inline handler: the pages stay fit for a strict CSP.
        assert all(" src=" in tag for tag in re.findall(r"<script[^>]*>", page))
        assert not re.search(r"\son[a-z]+=", page)


def test_htmx_is_vendored(client, secret):
    assert hashlib.sha256(HTMX.read_bytes()).hexdigest() == HTMX_SHA256
    response = client.get(f"{BASE}/static/htmx.min.js")      # a static file: no cookie needed
    assert response.status_code == 200
    response.close()
    page = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert '<script src="/static/htmx.min.js" defer></script>' in page


@pytest.mark.parametrize("config, command", [
    (dict(sinks=False), "spine ingest"),
    (dict(), "spine run"),
    (dict(enrich=True), "spine run --enrich --limit 25"),
    (dict(enrich=True, extra="[app]\nenrich_batch = 7\n"), "spine run --enrich --limit 7"),
])
def test_overview_names_the_command_of_the_button(client, inst, secret, config, command):
    # Nothing is possible only through the page: under the button stands the same command for the
    # terminal, run in the folder of the spine.toml.
    _write_config(inst, **config)
    page = _page(log_in(client, secret))
    assert not disabled(_button(page))
    assert page.one("#command").text == command
    assert "cd " not in page.text                       # the hint of stage A is gone


def test_overview_names_a_config_of_another_name_in_the_command(tmp_path, shutdown):
    folder = tmp_path / "inst"
    folder.mkdir()
    config = folder / "other.toml"
    config.write_text('db = "spine.db"\n[[sources]]\npath = "chats"\nformat = "claude-chat"\n',
                      encoding="utf-8")
    inst = open_instance(str(config))
    secret = load_or_create_secret(inst)
    app = strict_app(inst, secret=secret, port=PORT, shutdown=shutdown)
    page = _page(log_in(app.test_client(), secret))
    assert page.one("#command").text == "spine ingest --config other.toml"


def test_a_locked_update_button_says_why(run_client, runner, inst):
    # While a job runs the button says so on hover; with an [app] the app cannot use, that.
    _write_config(inst, enrich=True)
    _scenario(inst, _portion(25, 0, wait_for="go"))
    assert not _button(_page(run_client)).has("title")             # unlocked: no title
    job = _start(run_client, runner)
    button = _button(_page(run_client))
    assert disabled(button) and button["title"] == "Gesperrt, solange ein Lauf läuft"
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    _write_config(inst, enrich=True, extra="[app]\nenrich_batch = 0\n")
    button = _button(_page(run_client))
    assert disabled(button) and button["title"] == "Gesperrt, bis [app] repariert ist"
    page = english_page(in_english(run_client).get(f"{BASE}/"))
    assert page.one("button", text="Update now")["title"] == "Locked until [app] is fixed"


def test_the_button_is_locked_with_an_unusable_app_table(client, inst, secret):
    # A spine.toml the core rejects, or one without a source, opens the settings instead
    # (tests/test_app_settings_web.py); an [app] the app cannot use shows the overview, locked.
    inst.config_path.write_text(CONFIGURED + "[app]\nenrich_batch = 0\n", encoding="utf-8")
    page = _page(log_in(client, secret))
    assert disabled(_button(page))
    assert "[app] enrich_batch muss eine ganze Zahl von 1 bis 10000 sein" in page.text
    page = english_page(in_english(client).get(f"{BASE}/"))
    assert "[app] enrich_batch must be an integer from 1 to 10000" in page.text


# --- the frame, the run panel and the overview in English ---------------------------------------

def test_overview_renders_in_english(client, inst, secret):
    _write_config(inst)
    db = inst.home / "spine.db"
    EventLog(db).close()
    sinks = {"h": {"n_conversations": 5, "n_failed": 1, "n_deferred": 1, "n_excluded": 0,
                   "n_unapproved": 0},
             "wiki": {"n_conversations": 1, "finish": {
                 "pushed": "main", "pages_failed": 2, "page_failures": ["a: x", "b: y"],
                 "publish_error": "denied"}}}
    with closing(RunLog(db)) as runs:
        run_id = runs.start("run", "2026-11-14T08:00:00+00:00")
        runs.finish(run_id, "2026-11-14T08:01:00+00:00", 1,
                    {"warnings": ["w"], "enrich": {"n_enriched": 3, "n_left": 7},
                     "sinks": sinks})
    client = in_english(log_in(client, secret))
    page = english_page(client.get(f"{BASE}/?error=busy"))
    assert page.one("title").text == "Spine"
    assert page.one("h2").text == "Overview" and "Monday, March 2" in page.text
    assert page.one("button", text="Update now")
    assert page.one(".cmd").text.startswith("in a terminal: spine run")
    assert ("warn", "A run is already in progress.") in notes(page)
    assert page.one("[data-card=chats]").text == (
        "Chats in the database 0 0 of them with new messages in the last 7 days")
    assert page.one("[data-card=topics]").text == "Topic pages – no wiki maintains topic pages"
    assert _last_run(page).text.startswith(
        f"Last run Update started {local_time('2026-11-14T08:00:00+00:00', 'en')} · took 1 min "
        "finished, with errors 1 warning w "
        "3 chats summarized · 7 not summarized yet, with the next click")
    assert _lines(page, "h") == [
        "h (Hindsight): 3 chats sent · 1 chat held back · 1 chat not sent (error)"]
    assert _lines(page, "wiki") == [
        "wiki: Publishing failed: denied. The next run tries again.",
        "wiki: 1 chat sent · published to the branch main · 2 topic pages not updated (error)"]
    assert _last_run(page).one('[data-reasons="sink:wiki"] summary').text == "Reasons"
    assert page.one("[data-card=sources] .chip").text == "file or folder missing – not read in"
    assert [card.one("h3").text for card in page.all("section.card")] == ["Sources", "Sinks"]


def test_the_spec_example_renders_in_english(client, inst, secret):
    _spec_example(inst)
    page = english_page(in_english(log_in(client, secret)).get(f"{BASE}/"))
    card = _last_run(page)
    assert card.one(".v").text == "Update"
    assert "finished, no errors" in card.text
    assert ("5 chats summarized · 84 not summarized yet, the next 5 with the next click"
            in card.text)
    held = "2 chats held back, no summary yet"
    assert _lines(page, "home") == [f"Home wiki home: {held}"]
    assert _lines(page, "my_test_wiki") == [f"my_test_wiki (Wiki): {held}"]
    assert _lines(page, "test_install") == [f"test_install (Hindsight): {held}"]
    help = page.one('[data-help="overview"]')
    assert help.one("summary").text == "What does this mean?"
    assert [p.text for p in help.all("p")][1:] == [
        "“Not summarized yet” means: the chat has no summary yet, or its summary is out of date "
        "because the chat has grown since or Spine now writes summaries differently. Sinks that "
        "have it already keep the old version until it is summarized anew.",
        "“Held back” means: a sink does not take a chat yet because the chat is missing "
        "something – its summary, or its file in the home wiki. That is no error: once it is "
        "there, the next run sends the chat."]


def test_overview_notes_render_in_english(client, inst, secret):
    enrich = '[enrich]\nbase_url = "http://llm:1"\nmodel = "m"\ntags = "tags.txt"\n'
    (inst.home / "tags.txt").write_text("ai\n", encoding="utf-8")
    inst.config_path.write_text(
        CONFIGURED + enrich + '[wikis.wiki]\nweb_url = "https://forgejo.example/me/wiki"\n'
        'forge = "forgejo"\n[sinks.wiki]\nprovider = "wiki"\n'
        'repo = "wiki"\nwiki = "wiki"\n'
        "[app]\nenrich_batch = 0\n", encoding="utf-8")
    page = english_page(in_english(log_in(client, secret)).get(f"{BASE}/"))
    texts = [text for _, text in notes(page)]
    assert any(text.startswith("The [app] table of spine.toml cannot be used") and
               "“Update now” works again once it is fixed: in the settings" in text
               for text in texts)
    assert ("There is no home wiki yet. Until there is, other wikis and the sinks that need "
            "summaries hold their chats back. The app sets it up when it starts; if that fails, "
            "logs/app.log says why.") in texts
    assert ("The wiki “wiki” has no working copy yet. In the settings, click “Create working "
            "copy”.") in texts
    assert ("No data yet “Update now” imports the sources and passes them on to the "
            "sinks.") in texts


def test_run_panel_renders_in_english(run_client, runner, inst):
    _write_config(inst)
    _scenario(inst, {"lines": ["--- sync ---", "[3/7] a -> 2 items", *WIKI_LINES],
                     "wait_for": "go", "rc": 1})
    client = in_english(run_client)
    job = _start(client, runner)
    assert job.title == "Update"                # in the starter's language
    for path in ("/", "/run"):
        run = english_page(client.get(f"{BASE}{path}")).one("[data-card=run]")
        assert run.one("h3").text == "Update"
        assert _state(run).startswith("running · started ")
        assert run.one("progress")["aria-label"] == "Progress"
        assert "Sending to the sinks: 3 of 7 chats" in run.text
        assert run.one("details.run-out summary").text == "Output"
        assert _buttons(run) == ["Copy", "Cancel"]
        copy = run.one("button[data-copy=run-out]")
        assert (copy["data-copied-label"], copy["data-copy-label"]) == ("Copied", "Copy")
        assert notes(run) == [("info", "The wiki has no working copy yet. In the settings, click "
                                       "“Create working copy” for the wiki.")]
    with client.post(f"{BASE}/quit", headers=OWN) as response:
        page = english_page(response)
    assert page.one("h2").text == "Quit?"
    assert ("info", "A run is still in progress: Update Quitting cancels it. What it has "
            "written so far stays; the next run picks up from there. If you let it run, you can "
            "close the tab: it keeps going, and the overview shows it the next time you open the "
            "app.") in notes(page)
    assert _buttons(page.one("input[name=cancel]").closest("form")) == ["Cancel the run and quit"]
    assert page.one("a", text="Let it run")
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    run = english_page(client.get(f"{BASE}/")).one("[data-card=run]")
    assert _state(run).startswith("finished, with errors · started ")
    assert run.one("[data-state]")["title"] == "Return code 1"


def test_the_pages_without_the_sidebar_render_in_english(client, secret, shutdown):
    # Without a language cookie (a browser that has not chosen one, no Accept-Language) the
    # locked page is in English; with the cookie `en` the refusals and the goodbye.
    locked = english_page(client.get(f"{BASE}/"), 401)
    assert locked.one("title").text == "Locked · Spine"
    assert locked.one("h2").text == "Please open the app with its shortcut"
    wrong_key = english_page(client.get(f"{BASE}/start?key={secret}x"), 403)
    assert wrong_key.one("h2").text == "The app does not accept this request"
    assert "The key in the address does not match this app." in wrong_key.text
    foreign_host = english_page(client.get(f"http://evil.example:{PORT}/"), 403)
    assert "It was sent to another host name, not to the app's address." in foreign_host.text
    client = in_english(log_in(client, secret))
    foreign = english_page(client.post(f"{BASE}/quit"), 403)
    assert foreign.one("title").text == "Refused · Spine"
    assert "It did not come from a page of the app." in foreign.text
    with client.post(f"{BASE}/quit", headers=OWN) as response:
        bye = english_page(response)
    assert bye.one("h2").text == "The app has quit."
    assert "You can close this tab." in bye.text


def test_the_shared_blocks_render_in_english(app):
    present = SimpleNamespace(name="claude-code", format="claude-code", path="p", resolved="p",
                              exists=True, in_instance=False, files=1, files_more=False)
    missing = SimpleNamespace(**{**vars(present), "exists": False, "in_instance": True})
    form = SimpleNamespace(approval="manual", with_author=False, key_env="KEY",
                           tag_boxes=SimpleNamespace(locked=True, listed=[], chosen=["x"],
                                                     untagged=False))
    template = """{% from "_ui.html" import db_state_note, config_error_note, more, copy_button,
        remove_button, check_button, filter_form, listed_note %}
    {% from "_forms.html" import secret_state, approval_field, author_field, tag_fields,
        source_line %}
    <div id=a>{{ db_state_note(true, none) }}</div>
    <div id=b>{{ db_state_note(false, "x", "/db") }}</div>
    <div id=c>{{ config_error_note("m", "/c", "app") }}</div>
    <div id=d>{{ config_error_note("m", "/c") }}</div>
    <div id=e>{% call more() %}x{% endcall %}{{ copy_button("t") }}{{ remove_button("/r", "r") }}
      {{- check_button("sources", false) }}</div>
    <div id=f>{{ filter_form("/f", "Match", "", "", false) }}{{ listed_note(30, 10) }}</div>
    <div id=g>{{ secret_state(form) }}</div><div id=h>{{ approval_field(form) }}</div>
    <div id=i>{{ author_field(form, none) }}</div><div id=j>{{ tag_fields(form) }}</div>
    <div id=k>{{ source_line(present, files=true) }}</div>
    <div id=l>{{ source_line(missing) }}</div>"""
    with in_request(app, "en"):
        raw = flask.render_template_string(template, present=present, missing=missing, form=form)
    assert not UMLAUT.search(raw), UMLAUT.search(raw)
    page = parse(raw)
    text = {div["id"]: div.text for div in page.all("div[id]")}
    assert text["a"] == ("No data yet “Update now” on the overview imports the sources; then the "
                         "chats show up here.")
    assert text["b"] == "The database cannot be read x File: /db"
    assert text["c"] == "The [app] table of spine.toml cannot be used m File: /c"
    assert text["d"] == "spine.toml cannot be used m File: /c"
    assert text["e"] == "More x Copy Remove Check"
    assert page.one("#e button[title]", text="Check")["title"] == (
        "Checks this section with spine check")
    assert text["f"] == ("Match Filter 30 chats: the table shows the newest 10. The filter "
                         "narrows them down.")
    assert text["g"] == "set (environment variable KEY)"
    assert text["h"] == "Approval automatic (all chats) by me (approved chats only)"
    assert page.one("#i label").text == "with author"
    assert page.one("#i .hint").text == "needs an author (see the Author section)"
    assert text["j"] == ("Tags x also chats without a tag Locked until the Tags section has a "
                         "valid list; saving keeps the filter as it is.")
    assert text["k"] == "Claude Code 1 file p"
    assert text["l"] == "Claude Code file or folder missing – not read in"
    assert page.one("#l .chip")["title"] == "p is missing"


def test_an_update_and_a_cancel_render_in_english(run_client, runner, inst):
    # "Update now" with `run --enrich`: its bar, "Cancel", its progress and the chats not
    # summarized yet once it ended; then a cancelled one.
    _write_config(inst, enrich=True)
    enrich = {"n_enriched": 3, "n_left": 7, "failed": [["A", "HTTP 500"]]}
    _scenario(inst, {"run": {"command": "run", "details": {"enrich": enrich}}, "wait_for": "go",
                     "lines": ["--- enrich ---", "[1/5] b -> enriched x"]},
              {"wait_for": "never"})
    client = in_english(run_client)
    job = _start(client, runner)
    run = english_page(client.get(f"{BASE}/run")).one("[data-card=run]")
    assert "Summarizing chats: 1 of 5 chats" in run.text
    assert _buttons(run) == ["Copy", "Cancel"]
    assert run.one("button", text="Cancel")["title"] == "Stops the running command immediately"
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    run = english_page(client.get(f"{BASE}/")).one("[data-card=run]")
    assert run.one(".run-progress").text == ("3 of 11 chats summarized that needed a new summary"
                                             " · 1 chat not summarized (error)")
    assert run.one('[data-reasons="enrich"] summary').text == "Reasons"
    assert "A: HTTP 500" in run.one('[data-reasons="enrich"]').text
    left = run.one(".run-left")
    assert (left["data-note"], left.text) == (
        "info", "7 chats are not summarized yet. The next click summarizes up to 25 more.")
    job = _start(client, runner)
    client.post(f"{BASE}/run/cancel", headers=OWN)
    assert job.wait(TIMEOUT) and job.state == "cancelled"
    assert _state(english_page(client.get(f"{BASE}/")).one("[data-card=run]")).startswith(
        "cancelled · ")


@pytest.mark.parametrize("argv, progress, text", [
    (("run",), StepProgress(), "Reading sources"),
    (("ingest",), StepProgress(), "Reading sources"),
    (("run",), StepProgress("enrich", 2, 9), "Summarizing chats: 2 of 9 chats"),
    (("run",), StepProgress("sync"), "Sending to the sinks"),
    (("run",), StepProgress("sink: my_wiki", 1, 200), "Sending to my_wiki: 1 of 200 chats"),
    (("ingest",), StepProgress("archive", 3, 10), "Archiving raw data: 3 of 10 files"),
    (("run",), StepProgress("wiki pages"), "wiki pages"),
    (("run",), StepProgress("wiki pages", 3, 7), "wiki pages: 3 of 7"),
    (("enrich", "--all"), StepProgress(), None),
    (("enrich", "--all"), StepProgress("enrich", 1, 4), "Summarizing chats: 1 of 4 chats"),
    (("wiki", "rewrite"), StepProgress("rewrite", 2, 5), "Rewriting chat files: 2 of 5 chats"),
])
def test_the_bar_names_the_section_in_english(app, argv, progress, text):
    job = SimpleNamespace(state="running", step_argv=argv, step_progress=progress)
    with in_request(app, "en"):
        assert run_bar(job)["text"] == text


@pytest.mark.parametrize("argv, progress, text", [
    (("run",), StepProgress("enrich", 3, 7), "Chats zusammenfassen: 3 von 7 Chats"),
    (("run",), StepProgress("archive", 12, 40), "Rohdaten archivieren: 12 von 40 Dateien"),
    (("run",), StepProgress("sink: team", 1, 2), "Übertragen nach team: 1 von 2 Chats"),
    (("run",), StepProgress("sync", 1, 2), "An die Ziele übertragen: 1 von 2 Chats"),
    (("run",), StepProgress("other", 3, 7), "other: 3 von 7"),
    (("wiki", "rewrite"), StepProgress("rewrite", 2, 5),
     "Chat-Dateien neu schreiben: 2 von 5 Chats"),
])
def test_the_bar_counts_chats_and_files(app, argv, progress, text):
    # Each count says what it counts: chats when summarizing and sending, files when archiving;
    # a section the app does not know counts without a noun.
    job = SimpleNamespace(state="running", step_argv=argv, step_progress=progress)
    with in_request(app, "de"):
        assert run_bar(job)["text"] == text
