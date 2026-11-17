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
from contextlib import closing                                  # noqa: E402
from datetime import date                                       # noqa: E402
from pathlib import Path                                        # noqa: E402
from types import SimpleNamespace                               # noqa: E402

from spine.check import _thinking_result                        # noqa: E402
from spine.cli import main                                      # noqa: E402
from spine.enrich.llm import LENGTH_ERROR                       # noqa: E402
from spine.enrich.thinking import (THINKING_LINE, ThinkingFinding,  # noqa: E402
                                   ThinkingWay)
from spine.log import EventLog                                  # noqa: E402
from spine.runlog import RunLog                                 # noqa: E402
from spine.wiki.repo import RUN_WIKI_INIT                       # noqa: E402
from spine_app.actions import Runner, StepProgress, one_step    # noqa: E402
from spine_app.instance import load_or_create_secret, open_instance  # noqa: E402
from spine_app.queries.overview import RunInfo                  # noqa: E402
from spine_app.thinking import (NOTE_HELD, NOTE_MODEL_CHANGED,  # noqa: E402
                                NOTE_NOT_WRITTEN, NOTE_OFF, NOTE_RAISED)
from spine_app.web import create_app                            # noqa: E402
from spine_app.web.routes import (RUN_LINES, german_time, run_context, run_hints,  # noqa: E402
                                  runs_now)
from spine_app.web.security import cookie_name                  # noqa: E402
from tests.app_helpers import (BASE, FAKE, OWN, PORT, TIMEOUT, log_in,  # noqa: E402,F401
                               runner, secret, wait_until)

FIX_CLAUDE_CODE = Path(__file__).parent / "fixtures" / "claude_code"
HTMX = Path(__file__).parent.parent / "spine_app" / "web" / "static" / "htmx.min.js"
HTMX_SHA256 = "e209dda5c8235479f3166defc7750e1dbcd5a5c1808b7792fc2e6733768fb447"   # htmx 2.0.4
TODAY = date(2026, 3, 2)            # a past Monday: a page that ignored `today` would differ


class Shutdown:
    """A shutdown that counts its calls."""
    def __init__(self):
        self.calls = 0

    def __call__(self):
        self.calls += 1


CONFIGURED = 'db = "spine.db"\n[[knowledge]]\npath = "chats"\nformat = "claude-chat"\n'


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
    return create_app(inst, secret=secret, port=PORT, shutdown=shutdown, today=lambda: TODAY)


@pytest.fixture
def client(app):
    return app.test_client()


def _quit(client, headers):
    """POST /quit with `headers`; the response is closed, so its close callbacks have run."""
    with client.post(f"{BASE}/quit", headers=headers) as response:
        status = response.status_code
    return status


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
    assert "Bitte über die Verknüpfung öffnen" in response.get_data(as_text=True)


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
    earlier = create_app(inst, secret=secret, port=PORT, shutdown=shutdown)
    value = log_in(earlier.test_client(), secret).get_cookie(cookie_name(inst),
                                                                domain="127.0.0.1").value
    later = create_app(inst, secret=secret, port=PORT, shutdown=shutdown).test_client()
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
    other_client = log_in(create_app(other, secret=other_secret, port=PORT,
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


OPEN = {"routes.start", "routes.health", "static"}       # all a request without the cookie reaches


def _requests(app):
    """Every route of `app` with every method its view serves (OPTIONS aside), as (endpoint,
    method, URL); a route's arguments filled with stand-ins."""
    adapter = app.url_map.bind(f"127.0.0.1:{PORT}")
    found = []
    for rule in app.url_map.iter_rules():
        values = {name: 0 if type(converter).__name__ == "IntegerConverter" else "x"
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
    assert {"routes.quit", "settings.save_wiki", "chats.confirm_delete"} <= {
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
                assert "Bitte über die Verknüpfung öffnen" in response.get_data(as_text=True)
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
                   f'[[knowledge]]\npath = "{FIX_CLAUDE_CODE}"\nformat = "claude-code"\n',
                   encoding="utf-8")
    assert main(["ingest", "--config", str(cfg)]) == 0
    with closing(EventLog(home / "spine.db")) as log:
        n_chats = len(log.document_overview())
    inst = open_instance(str(cfg))
    app = create_app(inst, secret=secret, port=PORT, shutdown=shutdown, today=lambda: TODAY)
    response = log_in(app.test_client(), secret).get(f"{BASE}/")
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert n_chats > 0 and f'<div class="v">{n_chats}</div>' in page
    assert '<div class="v">ingest</div>' in page and "ohne Fehler" in page
    assert "Montag, 2. März" in page
    assert str(FIX_CLAUDE_CODE) in page and '<div class="t">Claude Code</div>' in page


def test_overview_shows_the_state_of_the_last_run(client, inst, secret):
    db = inst.home / "spine.db"
    EventLog(db).close()                # an SSOT without chats
    started = "2026-11-14T08:00:00+00:00"
    with closing(RunLog(db)) as runs:
        run_id = runs.start("sync", started)
        runs.finish(run_id, "2026-11-14T08:01:00+00:00", 1,
                    {"error": "connection refused", "warnings": ["a", "b"]})
    log_in(client, secret)
    page = client.get(f"{BASE}/").get_data(as_text=True)
    # The page shows the start in local time (in Anchorage that is the 13th): the expected text
    # comes from the template's own filter, so the test holds in every time zone.
    assert '<div class="v">sync</div>' in page
    assert f'<div class="s">{german_time(started)}</div>' in page
    assert "mit Meldungen · 2 Warnungen" in page and "connection refused" in page
    with closing(RunLog(db)) as runs:
        runs.start("run", "2026-11-14T09:00:00+00:00")
    page = client.get(f"{BASE}/").get_data(as_text=True)
    assert '<div class="v">run</div>' in page and "läuft oder abgebrochen" in page


def _finished_run(inst, details) -> None:
    """One finished `run` with `details` in the instance's spine.db (no chats)."""
    db = inst.home / "spine.db"
    EventLog(db).close()
    with closing(RunLog(db)) as runs:
        run_id = runs.start("run", "2026-11-14T08:00:00+00:00")
        runs.finish(run_id, "2026-11-14T08:01:00+00:00", 0, details)


def test_overview_shows_enrich_and_sink_counts(client, inst, secret):
    own = {"n_conversations": 5, "n_failed": 1, "n_deferred": 0, "n_excluded": 0,
           "n_unapproved": 2}
    _finished_run(inst, {"enrich": {"n_enriched": 3, "n_left": 7}, "sinks": {"own": own}})
    page = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert "3 angereichert, 7 offen" in page
    # The run's unapproved chats are left out: the targets show the chats open now (plan R2).
    assert 'own: 2 übertragen · <span class="err">1 Fehler</span></div>' in page
    assert "wartet" not in page and "ohne Freigabe" not in page     # only counts above 0


def test_deferred_shows_as_waiting_not_error(client, inst, secret):
    own = {"n_conversations": 3, "n_failed": 0, "n_deferred": 3, "n_excluded": 0,
           "n_unapproved": 0, "finish_error": None}
    _finished_run(inst, {"sinks": {"own": own}})
    page = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert 'own: <span class="wait">3 wartet</span></div>' in page
    assert "übertragen" not in page and " Fehler</span>" not in page
    assert 'class="err"' not in page and 'class="s err"' not in page


def test_sink_error_is_shown(client, inst, secret):
    _finished_run(inst, {"sinks": {"own": {"error": "cannot reach <hindsight>"},
                                   "wiki": {"n_conversations": 0, "finish_error": "push failed"}}})
    page = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert '<div class="s err">own: cannot reach &lt;hindsight&gt;</div>' in page
    assert '<div class="s err">wiki: push failed</div>' in page
    assert "nichts Neues" not in page       # a sink with an error has its error, not that


def test_overview_says_when_a_sink_had_nothing_to_do(client, inst, secret):
    _finished_run(inst, {"sinks": {"own": {"n_conversations": 0}}})
    page = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert '<div class="s">own: nichts Neues</div>' in page


def test_overview_lists_sources_and_sinks(client, inst, secret):
    (inst.home / "chats").mkdir()
    (inst.home / "knowledge" / "claude-chat-export").mkdir(parents=True)
    inst.config_path.write_text('[[knowledge]]\npath = "chats"\nformat = "claude-chat"\n'
                                '[[knowledge]]\npath = "gone"\nformat = "claude-code"\n'
                                '[[knowledge]]\npath = "knowledge/claude-chat-export"\n'
                                'format = "claude-chat-export"\n'
                                '[[knowledge]]\npath = "knowledge/chatgpt"\nformat = "chatgpt"\n'
                                '[[sink]]\nname = "own"\nprovider = "hindsight"\n'
                                'base_url = "http://h:1"\nbank = "b"\n', encoding="utf-8")
    page = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    sources = page[page.index("<h3>Quellen</h3>"):page.index("<h3>Ziele</h3>")]
    # By name; a hand-written path and Claude Code's folder are shown, the instance's folders not.
    for name in ("claude.ai – Konsole (mit Anhängen)", "Claude Code",
                 "claude.ai – offizieller Export", "ChatGPT"):
        assert f'<div class="t">{name}' in sources, name
    assert ">chats</div>" in sources and ">gone</div>" in sources
    assert "knowledge/claude-chat-export" not in sources
    assert "claude-chat" not in sources and "claude-code" not in sources
    # A missing folder of the instance names itself on its chip only.
    assert '<span class="chip red" title="knowledge/chatgpt fehlt">fehlt</span>' in sources
    assert ">knowledge/chatgpt</div>" not in sources
    assert page.count(">fehlt</span>") == 2
    assert 'own<span class="chip">hindsight</span>' in page and ">http://h:1 · b</div>" in page


def _target(page: str, name: str) -> str:
    """The head of the row of the sink `name` in the overview's targets: its name and chips."""
    start = page.index(f'<div class="t">{name}<span class="chip">')
    return page[start:page.index("</div>", start)]


def test_the_targets_say_what_each_sink_does(client, inst, secret):
    inst.config_path.write_text(
        'author = "Ada Example"\n' + CONFIGURED +
        '[[sink]]\nname = "wiki"\nprovider = "wiki"\nrepo = "wiki"\nhome = true\n'
        'forge = "forgejo"\nweb_url = "https://forgejo.example/me/wiki"\nwith_author = true\n'
        '[[sink]]\nname = "team-wiki"\nprovider = "wiki"\nrepo = "team"\nforge = "forgejo"\n'
        'web_url = "https://forgejo.example/team/wiki"\nbranch = "dev"\nmode = "pr_only"\n'
        'token_env = "TEAM_TOKEN"\ntags = ["ai", "homelab"]\ninclude_untagged = true\n'
        '[[sink]]\nname = "local"\nprovider = "wiki"\nrepo = "local"\n'
        '[[sink]]\nname = "own"\nprovider = "hindsight"\nbase_url = "http://h:1"\nbank = "own"\n'
        '[[sink]]\nname = "team"\nprovider = "hindsight"\nbase_url = "http://h:1"\n'
        'bank = "team"\ncontent = "summary"\ntags = ["ai"]\n'
        '[[sink]]\nname = "r"\nprovider = "radar"\nbase_url = "http://r:1"\nbank = "r"\n',
        encoding="utf-8")
    page = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    chip = '<span class="chip">{}</span>'.format
    wiki = _target(page, "wiki")
    assert chip("direkt nach main") in wiki and chip("alle Chats") in wiki
    assert chip("mit Autor") in wiki and "Bereiche" not in wiki      # no filter: every area
    team_wiki = _target(page, "team-wiki")
    assert chip("Pull-Request") in team_wiki and "direkt nach" not in team_wiki
    assert chip("Bereiche: ai, homelab + ohne Bereich") in team_wiki
    # An auto sink with a filter takes the chats of its areas: its "Bereiche" chip says so.
    assert "mit Autor" not in team_wiki and "alle Chats" not in team_wiki
    local = _target(page, "local")                   # no forge: it publishes nowhere
    assert "direkt nach" not in local and "Pull-Request" not in local
    assert chip("ganze Chats") in _target(page, "own") and chip("alle Chats") in _target(page, "own")
    team = _target(page, "team")
    assert chip("Zusammenfassungen") in team and chip("Bereiche: ai") in team
    assert "alle Chats" not in team
    radar = _target(page, "r")
    assert chip("alle Chats") in radar and "ganze Chats" not in radar


def _wiki_finish(inst, finish, **counts) -> None:
    """A finished run whose wiki sink sent one chat and recorded `finish`."""
    _finished_run(inst, {"sinks": {"wiki": {"n_conversations": 1, **counts, "finish": finish}}})


def test_the_last_run_says_where_a_wiki_published(client, inst, secret):
    _wiki_finish(inst, {"chats_new": 1, "pushed": "main", "committed": True, "page_failures": []})
    page = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert '<div class="s">wiki: 1 übertragen · nach main gepusht</div>' in page
    url = "https://forgejo.example/me/wiki/pulls/7"
    _wiki_finish(inst, {"pull_request": url, "updated": True})
    page = client.get(f"{BASE}/").get_data(as_text=True)
    link = f'<a href="{url}" target="_blank" rel="noreferrer">Pull-Request</a>'
    assert f'<div class="s">wiki: 1 übertragen · {link}</div>' in page
    assert "Zweig geschützt" not in page and "gepusht" not in page
    # The push to the protected branch was refused: the pull request instead.
    _wiki_finish(inst, {"pull_request": url, "fallback": True})
    page = client.get(f"{BASE}/").get_data(as_text=True)
    assert f'<div class="s">wiki: 1 übertragen · {link} (Zweig geschützt)</div>' in page


def test_merge_request_wording_on_gitlab(client, inst, secret):
    # GitLab says merge request: in the targets, the settings' rows and form, and the run line.
    inst.config_path.write_text(
        CONFIGURED +
        '[[sink]]\nname = "wiki"\nprovider = "wiki"\nrepo = "wiki"\nhome = true\n'
        'forge = "gitlab"\nweb_url = "https://gitlab.com/g/s/p"\nmode = "pr_only"\n'
        'token_env = "WIKI_TOKEN"\n'
        '[[sink]]\nname = "team-wiki"\nprovider = "wiki"\nrepo = "team"\nforge = "forgejo"\n'
        'web_url = "https://forgejo.example/team/wiki"\nmode = "pr_only"\n'
        'token_env = "TEAM_TOKEN"\n', encoding="utf-8")
    mr = "https://gitlab.com/g/s/p/-/merge_requests/7"
    pr = "https://forgejo.example/team/wiki/pulls/7"
    _finished_run(inst, {"sinks": {"wiki": {"n_conversations": 1, "finish": {"pull_request": mr}},
                                   "team-wiki": {"n_conversations": 1,
                                                 "finish": {"pull_request": pr}}}})
    chip = '<span class="chip">{}</span>'.format
    page = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert chip("Merge-Request") in _target(page, "wiki")
    assert "Pull-Request" not in _target(page, "wiki")
    assert chip("Pull-Request") in _target(page, "team-wiki")
    link = '<a href="{}" target="_blank" rel="noreferrer">{}</a>'.format
    assert f'<div class="s">wiki: 1 übertragen · {link(mr, "Merge-Request")}</div>' in page
    assert f'<div class="s">team-wiki: 1 übertragen · {link(pr, "Pull-Request")}</div>' in page
    settings = client.get(f"{BASE}/settings").get_data(as_text=True)
    start = settings.index('<section class="card" id="wiki">')
    card = settings[start:settings.index("</section>", start)]
    rows, add = card.split("Wiki hinzufügen")[:2]
    wiki, team = rows.split('<div class="row sink">')[1:]
    assert chip("Merge-Request") in wiki and "Pull-Request" not in wiki
    assert '<option value="pr_only" selected>als Merge-Request</option>' in wiki
    assert chip("Pull-Request") in team and "Merge-Request" not in team
    assert '<option value="pr_only" selected>als Pull-Request</option>' in team
    assert '<option value="pr_only">als Pull-Request</option>' in add          # new: Forgejo
    # The card's state line names the home wiki's way.
    assert "wiki (ohne Arbeitskopie) · Merge-Request" in card


@pytest.mark.parametrize("url", ["javascript:alert(1)", "https://[x", "http://[abc]/pulls/7"])
def test_a_pull_request_with_an_odd_address_is_named_without_a_link(client, inst, secret, url):
    # Also one urlsplit refuses: the page still loads.
    _wiki_finish(inst, {"pull_request": url})
    response = log_in(client, secret).get(f"{BASE}/")
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert '<div class="s">wiki: 1 übertragen · Pull-Request</div>' in page
    assert url not in page


def test_the_last_run_shows_a_failed_publish_and_failed_pages_in_red(client, inst, secret):
    _wiki_finish(inst, {"pages_failed": 2, "committed": True,
                        "page_failures": ["ai/x: timed out", "ai/y: <invalid> page"],
                        "publish_error": "git push to main failed: <denied>"})
    page = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert ('<div class="s err">wiki: Veröffentlichen gescheitert: git push to main failed: '
            '&lt;denied&gt;</div>') in page
    # The failures with their reasons in the title, one per line.
    assert ('<div class="s">wiki: 1 übertragen · <span class="err" title="ai/x: timed out\n'
            'ai/y: &lt;invalid&gt; page">2 Seiten gescheitert</span></div>') in page
    _wiki_finish(inst, {"pages_failed": 1, "page_failures": ["ai/x: timed out"]},
                 n_conversations=0)
    page = client.get(f"{BASE}/").get_data(as_text=True)
    assert ('<div class="s">wiki: <span class="err" title="ai/x: timed out">1 Seite '
            'gescheitert</span></div>') in page
    assert "nichts Neues" not in page


def test_a_failed_publish_alone_is_no_nothing_new(client, inst, secret):
    _wiki_finish(inst, {"publish_error": "boom"}, n_conversations=0)
    page = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert '<div class="s err">wiki: Veröffentlichen gescheitert: boom</div>' in page
    assert "nichts Neues" not in page


def test_an_older_run_without_a_finish_shows_only_its_counts(client, inst, secret):
    _wiki_finish(inst, "pushed=main")
    page = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert '<div class="s">wiki: 1 übertragen</div>' in page


def test_overview_names_the_config_it_reads(client, inst, secret):
    page = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert (f'<div class="config" title="Die Übersicht liest diese Datei">{inst.config_path}</div>'
            in page)


def test_overview_renders_db_error(client, inst, secret):
    (inst.home / "spine.db").write_bytes(b"not a database")
    response = log_in(client, secret).get(f"{BASE}/")
    assert response.status_code == 200
    assert "file is not a database" in response.get_data(as_text=True)


def test_overview_points_a_forge_wiki_without_working_copy_to_the_settings(client, inst,
                                                                           secret):
    inst.config_path.write_text(
        CONFIGURED + '[[sink]]\nname = "wiki"\nprovider = "wiki"\nrepo = "wiki"\n'
                     'forge = "forgejo"\nweb_url = "https://forgejo.example/me/wiki"\n',
        encoding="utf-8")
    note = "Die Wiki „wiki“ hat noch keine Arbeitskopie."
    page = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert note in page and 'href="/settings?open=wiki#wiki"' in page     # opens the card
    # The button stays: the note only says where the working copy is made.
    assert '<button class="btn primary" type="submit">Jetzt aktualisieren</button>' in page
    (inst.home / "wiki").mkdir()
    assert note not in client.get(f"{BASE}/").get_data(as_text=True)


HOME_MISSING = ("Die eigene Wiki fehlt oder hat keine Arbeitskopie. Die App legt sie beim Start "
                "an; scheitert das, steht der Grund in logs/app.log.")


def test_overview_says_when_the_home_wiki_is_missing(client, inst, secret):
    enrich = '[enrich]\nbase_url = "http://llm:1"\nmodel = "m"\nareas = "areas.txt"\n'
    (inst.home / "areas.txt").write_text("ai\n", encoding="utf-8")
    inst.config_path.write_text(CONFIGURED + enrich, encoding="utf-8")
    page = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert HOME_MISSING in page
    inst.config_path.write_text(
        CONFIGURED + enrich + '[[sink]]\nname = "home"\nprovider = "wiki"\nrepo = "wikis/home"\n'
                              'home = true\nmaintain_pages = false\n', encoding="utf-8")
    assert HOME_MISSING in client.get(f"{BASE}/").get_data(as_text=True)
    (inst.home / "wikis" / "home").mkdir(parents=True)
    page = client.get(f"{BASE}/").get_data(as_text=True)
    assert HOME_MISSING not in page and "keine Arbeitskopie" not in page
    # Without [enrich] there is nothing to miss.
    inst.config_path.write_text(CONFIGURED, encoding="utf-8")
    assert HOME_MISSING not in client.get(f"{BASE}/").get_data(as_text=True)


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
        client.get(f"{BASE}/settings"),                                 # 200, the settings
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


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _value(job, prefix: str) -> str:
    """The rest of the first output line of `job` that starts with `prefix`."""
    return next(line[len(prefix):] for line in job.tail(10**6) if line.startswith(prefix))


def _write_config(inst, *, knowledge=True, sinks=True, enrich=False, extra="") -> None:
    """The instance's spine.toml with db = "spine.db" and, as asked, a [[knowledge]] source, a
    [[sink]] and [enrich]; `extra` goes at the end."""
    text = 'db = "spine.db"\n'
    if knowledge:
        text += '[[knowledge]]\npath = "chats"\nformat = "claude-chat"\n'
    if sinks:
        text += ('[[sink]]\nname = "h"\nprovider = "hindsight"\n'
                 'base_url = "http://h:1"\nbank = "b"\n')
    if enrich:
        text += '[enrich]\nbase_url = "http://x"\nmodel = "m"\nareas = "areas.txt"\n'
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
    return create_app(inst, secret=secret, port=PORT, shutdown=shutdown, today=lambda: TODAY,
                      runner=runner)


@pytest.fixture
def run_client(run_app, secret):
    return log_in(run_app.test_client(), secret)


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
    assert job is not None and job.title == "Jetzt aktualisieren"
    assert job.wait(TIMEOUT)
    assert [step.argv for step in job.steps] == [PORTION + ("7",)]
    page = run_client.get(f"{BASE}/").get_data(as_text=True)
    assert "fertig" in page and "7 von 7 angereichert" in page
    assert "hx-trigger" not in page                     # nothing to poll once it ended


def test_update_while_running_shows_busy(run_client, runner, inst):
    _write_config(inst)
    _scenario(inst, {"wait_for": "go"})
    job = _start(run_client, runner)
    response = run_client.post(f"{BASE}/update", headers=OWN)
    assert response.status_code == 303 and response.headers["Location"] == "/?error=busy"
    assert runner.current() is job
    page = run_client.get(f"{BASE}/?error=busy").get_data(as_text=True)
    assert "Es läuft schon ein Lauf." in page
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)


def test_update_with_broken_config_shows_config(run_client, runner, inst):
    inst.config_path.write_text('[[sink]]\nname = "x"\nprovider = "hindsight"\naproval = "auto"\n',
                                encoding="utf-8")
    response = run_client.post(f"{BASE}/update", headers=OWN)
    assert response.status_code == 303 and response.headers["Location"] == "/?error=config"
    # / sends a spine.toml the core rejects to the settings, the code along.
    page = run_client.get(f"{BASE}/?error=config", follow_redirects=True).get_data(as_text=True)
    assert "<h2>Einstellungen</h2>" in page
    assert "Der Lauf ist nicht gestartet: Die spine.toml lässt sich nicht verwenden." in page
    assert "unknown key(s): aproval" in page            # the core's message, read afresh
    # An [app] table the app cannot use is the same error, with the app's message.
    _write_config(inst, extra="[app]\nenrich_batch = 0\n")
    response = run_client.post(f"{BASE}/update", headers=OWN)
    assert response.headers["Location"] == "/?error=config"
    page = run_client.get(f"{BASE}/?error=config").get_data(as_text=True)
    assert "[app] enrich_batch must be a positive integer" in page
    assert runner.current() is None


def test_update_without_a_source_shows_nosource(run_client, runner, inst):
    _write_config(inst, knowledge=False)
    response = run_client.post(f"{BASE}/update", headers=OWN)
    assert response.status_code == 303 and response.headers["Location"] == "/?error=nosource"
    page = run_client.get(f"{BASE}/?error=nosource",
                          follow_redirects=True).get_data(as_text=True)
    assert "<h2>Einstellungen</h2>" in page
    assert "Der Lauf ist nicht gestartet: Die spine.toml hat noch keine Quelle." in page
    assert runner.current() is None


def test_update_whose_log_cannot_be_created_shows_log(inst, secret, shutdown):
    # logs/ cannot be written (here a file is in its way): the page says so, no bare 500.
    blocked = inst.home / "blocked"
    blocked.write_text("", encoding="utf-8")
    runner = Runner(inst.config_path, blocked / "logs", command=(sys.executable, str(FAKE)))
    client = log_in(create_app(inst, secret=secret, port=PORT, shutdown=shutdown,
                                  today=lambda: TODAY, runner=runner).test_client(), secret)
    _write_config(inst)
    response = client.post(f"{BASE}/update", headers=OWN)
    assert response.status_code == 303 and response.headers["Location"] == "/?error=log"
    page = client.get(f"{BASE}/?error=log").get_data(as_text=True)
    assert ("Der Lauf ist nicht gestartet: Die Logdatei unter logs/ lässt sich nicht anlegen."
            in page)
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
        page = run_client.get(f"{BASE}/?error=config",
                              follow_redirects=True).get_data(as_text=True)
    finally:
        inst.config_path.chmod(0o644)
    assert "Der Lauf ist nicht gestartet: Die spine.toml lässt sich nicht verwenden." in page
    assert f"cannot read {inst.config_path}: " in page
    assert runner.current() is None


def test_progress_counts_failed_chats_in_the_total(run_client, runner, inst):
    _write_config(inst, enrich=True)
    enrich = {"n_enriched": 0, "n_left": 0, "failed": [["A", "HTTP 500"]]}
    _scenario(inst, {"run": {"command": "run", "details": {"enrich": enrich}}, "rc": 1})
    run_client.post(f"{BASE}/update", headers=OWN)
    assert runner.current().wait(TIMEOUT)
    page = run_client.get(f"{BASE}/").get_data(as_text=True)
    assert "0 von 1 angereichert · 1 gescheitert" in page


def test_an_unknown_error_code_shows_nothing(run_client):
    page = run_client.get(f"{BASE}/", query_string={"error": "<b>frei</b>"}).get_data(as_text=True)
    assert "frei" not in page and "nicht gestartet" not in page


def test_run_partial_polls_while_running_and_refreshes_when_done(run_client, runner, inst):
    _write_config(inst)                                 # without [enrich]: one step, no Anhalten
    _scenario(inst, {"lines": ["hallo"], "wait_for": "go"})
    job = _start(run_client, runner)
    response = run_client.get(f"{BASE}/run")
    assert response.status_code == 200 and "HX-Refresh" not in response.headers
    part = response.get_data(as_text=True)
    assert 'hx-get="/run?back=overview"' in part and 'hx-trigger="every 1s"' in part
    assert 'hx-swap="outerHTML"' in part
    assert "läuft" in part and "hallo" in part and "$ spine run" in part
    assert "Abbrechen" in part and "Anhalten" not in part
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    response = run_client.get(f"{BASE}/run")
    # To the overview itself: a reload would keep an ?error= of the address.
    assert response.status_code == 200 and response.headers["HX-Redirect"] == "/"
    assert "HX-Refresh" not in response.headers
    part = response.get_data(as_text=True)
    assert "hx-trigger" not in part and "fertig" in part
    assert "Abbrechen" not in part


@pytest.mark.parametrize("argv, stoppable", [(("run", "--enrich", "--limit", "25"), True),
                                             (("check", "--enrich"), False),
                                             (("run",), False)])
def test_only_the_portions_of_run_enrich_can_be_stopped(runner, inst, argv, stoppable):
    # "Anhalten" lets a portion end and starts no further one: a check of the language model
    # (`check --enrich`) is no portion, and stopping it would skip what its job writes after it.
    _scenario(inst, {"wait_for": "go"})
    job = runner.start("t", one_step(argv))
    wait_until(lambda: "waiting" in job.tail(100))
    assert run_context(job)["stoppable"] is stoppable
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)


def test_run_partial_without_a_job_goes_to_the_overview(run_client):
    response = run_client.get(f"{BASE}/run")
    assert response.status_code == 200 and response.headers["HX-Redirect"] == "/"
    assert "hx-trigger" not in response.get_data(as_text=True)


def test_running_job_survives_a_new_page_load(run_app, run_client, runner, inst, secret):
    _write_config(inst, enrich=True)
    _scenario(inst, _portion(25, 0, lines=["eine Zeile"], wait_for="go"))
    job = _start(run_client, runner)
    # The tab was closed: another browser session (no state of the first) opens the overview.
    page = log_in(run_app.test_client(), secret).get(f"{BASE}/").get_data(as_text=True)
    assert "eine Zeile" in page and 'hx-trigger="every 1s"' in page and "läuft" in page
    assert "Anhalten" in page and "Abbrechen" in page
    assert '<button class="btn primary" type="submit" disabled>Jetzt aktualisieren</button>' in page
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)


def test_stop_and_cancel_need_the_own_origin(run_client, runner, inst):
    _write_config(inst, enrich=True)
    _scenario(inst, _portion(25, 50, wait_for="go"))
    job = _start(run_client, runner)
    for path in ("/run/stop", "/run/cancel", "/update"):
        assert run_client.post(f"{BASE}{path}").status_code == 403
        assert run_client.post(f"{BASE}{path}",
                               headers={"Origin": "http://evil.example"}).status_code == 403
    assert job.state == "running" and not job.stop_requested and runner.current() is job
    response = run_client.post(f"{BASE}/run/stop", headers=OWN)
    assert response.status_code == 303 and response.headers["Location"] == "/"
    assert job.stop_requested
    part = run_client.get(f"{BASE}/run").get_data(as_text=True)
    assert "hält nach dieser Portion an" in part
    response = run_client.post(f"{BASE}/run/cancel", headers=OWN)
    assert response.status_code == 303 and response.headers["Location"] == "/"
    assert job.wait(TIMEOUT) and job.state == "cancelled"
    assert "abgebrochen" in run_client.get(f"{BASE}/").get_data(as_text=True)


def test_quit_during_a_run_asks_first(run_client, runner, inst, shutdown):
    _write_config(inst)
    _scenario(inst, {"wait_for": "go"})
    job = _start(run_client, runner)
    with run_client.post(f"{BASE}/quit", headers=OWN) as response:
        assert response.status_code == 200
        page = response.get_data(as_text=True)
    assert shutdown.calls == 0 and job.state == "running"
    assert "Lauf abbrechen und beenden" in page
    assert '<input type="hidden" name="cancel" value="1">' in page
    assert '<a class="btn plain" href="/">Weiterlaufen lassen</a>' in page
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT) and job.state == "done"


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX")
def test_quit_with_cancel_leaves_no_child(run_client, runner, inst, shutdown):
    _write_config(inst)
    _scenario(inst, {"grandchild": True, "wait_for": "go"})
    job = _start(run_client, runner)
    child, grandchild = int(_value(job, "pid ")), int(_value(job, "grandchild "))
    with run_client.post(f"{BASE}/quit", data={"cancel": "1"}, headers=OWN) as response:
        assert response.status_code == 200
        assert "beendet" in response.get_data(as_text=True)
    assert shutdown.calls == 1
    assert job.wait(TIMEOUT) and job.state == "cancelled"
    assert not _alive(child)
    wait_until(lambda: not _alive(grandchild))        # reaped by init once it is dead


def test_quit_with_cancel_without_a_run_quits(run_client, shutdown):
    with run_client.post(f"{BASE}/quit", data={"cancel": "1"}, headers=OWN) as response:
        assert response.status_code == 200 and "beendet" in response.get_data(as_text=True)
    assert shutdown.calls == 1


def test_output_is_escaped(run_client, runner, inst):
    _write_config(inst)
    _scenario(inst, {"lines": ["<script>alert(1)</script>"]})
    run_client.post(f"{BASE}/update", headers=OWN)
    assert runner.current().wait(TIMEOUT)
    for path in ("/", "/run"):
        page = run_client.get(f"{BASE}{path}").get_data(as_text=True)
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
        assert "<script>alert" not in page


# --- the run panel's output: copying it, its height, the German hints ---------------------------

COPY_RUN = '<button class="btn plain small" type="button" data-copy="run-out">Kopieren</button>'
COPY_COMMAND = ('<button class="btn plain small" type="button" data-copy="command">Kopieren'
                '</button>')
# The core's messages the panel knows (verbatim, as the core says them) and its German hints.
WIKI_LINE = f"wiki repo /w/home-wiki does not exist {RUN_WIKI_INIT}"
TOKENS_LINE = "enrich A: " + LENGTH_ERROR.format(limit=" (8192)")
WIKI_HINT = ("Die Arbeitskopie der Wiki fehlt noch: in den Einstellungen bei der Wiki "
             "„Arbeitskopie anlegen“.")
TOKENS_HINT = ("Das Sprachmodell hat Antworten abgeschnitten, vermutlich denkt es erst. Beim "
               "Sprachmodell auf „Prüfen“ drücken: Das schaltet den Denkmodus ab oder erhöht die "
               "Ausgabegrenze.")


def test_run_hints_name_each_known_message_once():
    assert run_hints(["$ spine run", WIKI_LINE, "noch einmal: " + WIKI_LINE]) == [WIKI_HINT]
    assert run_hints([TOKENS_LINE, TOKENS_LINE]) == [TOKENS_HINT]
    assert run_hints([TOKENS_LINE, WIKI_LINE]) == [WIKI_HINT, TOKENS_HINT]    # the table's order
    assert run_hints(["spine wiki init", "max_output_tokens (8192)", ""]) == []
    assert run_hints([]) == []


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


def _check_line(kind: str) -> str:
    """The [enrich] line of `spine check --enrich` whose test question found `kind` ("direct",
    "off", "raise" or "stuck"), as spine.check words it and spine.cli prints it."""
    finding = ThinkingFinding(kind, way=WAY.name if kind == "off" else None,
                              extra_body=WAY.extra_body if kind == "off" else None,
                              max_output_tokens=16384 if kind == "raise" else None)
    result = _thinking_result("[enrich]", "reachable; model m listed; ", finding, "m", [WAY])
    return f"{result.status:<4}  {result.subject}: {result.detail}"


def test_run_hints_of_the_language_models_check():
    assert run_hints([_check_line("off"), OFF_SETTING, NOTE_OFF]) == [OFF_HINT]
    # The check's lines give no hint of a run's cut-off answers.
    assert run_hints([_check_line("direct"), "all checks passed"]) == [DIRECT_HINT]
    # The line of a raise and the stuck one both say no known way turns it off: only the stuck
    # one gives its hint.
    assert run_hints([_check_line("raise"), RAISE_SETTING, NOTE_RAISED]) == [RAISED_HINT]
    assert run_hints([_check_line("stuck"), "all checks passed"]) == [STUCK_HINT]
    assert run_hints([_check_line("off"), OFF_SETTING, NOTE_MODEL_CHANGED]) == [CHANGED_HINT]
    assert run_hints([_check_line("off"), OFF_SETTING, NOTE_HELD]) == [HELD_HINT]
    assert run_hints([_check_line("raise"), RAISE_SETTING, NOTE_HELD]) == [HELD_HINT]
    unwritten = NOTE_NOT_WRITTEN + "[enrich] extra_body must be a table"
    assert run_hints([_check_line("off"), OFF_SETTING, unwritten]) == [NOT_WRITTEN_HINT]


def test_run_context_hints_at_the_lines_the_panel_shows(run_client, runner, inst):
    _write_config(inst)
    _scenario(inst, {"lines": [WIKI_LINE], "rc": 2},
              {"lines": [WIKI_LINE], "repeat": RUN_LINES})
    run_client.post(f"{BASE}/update", headers=OWN)
    assert runner.current().wait(TIMEOUT)
    assert run_context(runner.current())["hints"] == [WIKI_HINT]
    # A line that left the last RUN_LINES the panel shows no longer gives its hint.
    run_client.post(f"{BASE}/update", headers=OWN)
    job = runner.current()
    assert job.wait(TIMEOUT) and WIKI_LINE in job.tail(10**6)
    assert run_context(job)["hints"] == []


@pytest.mark.parametrize("line, hint, other", [(WIKI_LINE, WIKI_HINT, TOKENS_HINT),
                                               (TOKENS_LINE, TOKENS_HINT, WIKI_HINT)])
def test_the_run_panel_shows_a_hint_once_under_the_output(run_client, runner, inst, line, hint,
                                                          other):
    _write_config(inst)
    _scenario(inst, {"lines": [line, "dazwischen", line], "rc": 1})
    run_client.post(f"{BASE}/update", headers=OWN)
    assert runner.current().wait(TIMEOUT)
    page = run_client.get(f"{BASE}/").get_data(as_text=True)
    assert page.count(hint) == 1 and other not in page
    assert f'<div class="note run-hint">{hint}</div>' in page
    out = page.index('<pre id="run-out">')
    assert out < page.index("</details>", out) < page.index(hint)     # outside the fold


def test_the_run_panel_shows_no_hint_for_other_output(run_client, runner, inst):
    _write_config(inst)
    _scenario(inst, {"lines": ["hallo"], "rc": 1})
    run_client.post(f"{BASE}/update", headers=OWN)
    assert runner.current().wait(TIMEOUT)
    page = run_client.get(f"{BASE}/").get_data(as_text=True)
    assert "hallo" in page and "run-hint" not in page


def test_the_output_and_the_command_have_copy_buttons(run_client, runner, inst):
    _write_config(inst)
    _scenario(inst, {"lines": ["hallo"], "wait_for": "go"})
    job = _start(run_client, runner)
    page = run_client.get(f"{BASE}/").get_data(as_text=True)
    # The button copies the element its data-copy names: the output as shown, the command.
    assert '<code id="command">spine run</code> ' + COPY_COMMAND in page
    for page in (page, run_client.get(f"{BASE}/run").get_data(as_text=True)):
        assert page.count(COPY_RUN) == 1
        assert page.index(COPY_RUN) < page.index('<pre id="run-out">') < page.index("hallo")
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    assert COPY_RUN in run_client.get(f"{BASE}/").get_data(as_text=True)    # and once it ended


def test_the_output_has_a_fixed_height_only_while_running(run_client, runner, inst):
    # While the output grows, Anhalten and Abbrechen stay where they are.
    _write_config(inst)
    _scenario(inst, {"wait_for": "go"})
    job = _start(run_client, runner)
    for path in ("/", "/run"):
        assert '<div class="out running">' in run_client.get(f"{BASE}{path}").get_data(
            as_text=True)
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    page = run_client.get(f"{BASE}/").get_data(as_text=True)
    assert '<div class="out">' in page and "out running" not in page


# --- the run panel's bar (how far the running step got) and its folded output -------------------

@pytest.mark.parametrize("argv, lines, bar", [
    (("run", "--enrich", "--limit", "25"), ["--- enrich ---", "[12/100] a -> enriched x"],
     {"done": 12, "total": 100, "text": "Zusammenfassungen: 12 von 100"}),
    (("run",), ["--- sync ---", "[3/7] a -> 2 items"],
     {"done": 3, "total": 7, "text": "Übertragen: 3 von 7"}),
    (("run",), ["--- sync ---", "--- sink: my_wiki ---", "[1/200] a -> 1 items"],
     {"done": 1, "total": 200, "text": "Übertragen nach my_wiki: 1 von 200"}),
    (("run",), ["--- sink: wiki ---", "[5/5] a -> 1 items", "--- sink: bank ---"],
     {"done": None, "total": None, "text": "Übertragen nach bank"}),
    (("run",), ["  [claude-code] /x.jsonl: new=1"],
     {"done": None, "total": None, "text": "Quellen einlesen"}),
    (("ingest",), [], {"done": None, "total": None, "text": "Quellen einlesen"}),
    (("check", "--enrich"), ["[enrich] ok"], {"done": None, "total": None, "text": None}),
    (("run",), ["--- wiki pages ---"], {"done": None, "total": None, "text": "wiki pages"}),
    pytest.param(("ingest",), ["--- archive ---", "[3/10] claude-code/p/s.jsonl -> archived"],
                 {"done": 3, "total": 10, "text": "Rohdaten sichern: 3 von 10"}, id="archive"),
])
def test_the_bar_names_the_running_section(runner, inst, argv, lines, bar):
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
    part = run_client.get(f"{BASE}/run").get_data(as_text=True)
    assert '<progress aria-label="Fortschritt" max="7" value="3">' in part
    assert "Übertragen: 3 von 7" in part
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    # A step that counts nothing: a bar that runs, without a value.
    job = runner.start("t", one_step(("run",)))
    wait_until(lambda: "waiting" in job.tail(100))
    part = run_client.get(f"{BASE}/run").get_data(as_text=True)
    bar = re.search(r'<div class="run-bar">.*?</div>', part, re.S)
    assert bar is not None and "<progress" in bar[0] and "value=" not in bar[0]
    assert "Übertragen" in bar[0]
    (inst.home / "go2").touch()
    assert job.wait(TIMEOUT)


def test_the_output_is_folded_while_running(run_client, runner, inst):
    _scenario(inst, {"lines": ["hallo"], "wait_for": "go"})
    job = runner.start("t", one_step(("run",)))
    wait_until(lambda: "waiting" in job.tail(100))
    part = run_client.get(f"{BASE}/run").get_data(as_text=True)
    assert '<details class="run-out">' in part and '<details class="run-out" open>' not in part
    assert (part.index('<details class="run-out">') < part.index("<summary>Ausgabe</summary>")
            < part.index('<pre id="run-out">') < part.index("hallo") < part.index("</details>"))
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)


@pytest.mark.parametrize("rc, is_open", [(0, False), (2, True)])
def test_the_output_of_an_ended_job_is_open_only_after_a_failure(run_client, runner, inst, rc,
                                                                  is_open):
    # The panel as the page that loads once the job ended shows it: after an error its messages
    # are in view.
    _scenario(inst, {"lines": ["x"], "rc": rc})
    job = runner.start("t", one_step(("run",)))
    assert job.wait(TIMEOUT) and job.rc == rc
    response = run_client.get(f"{BASE}/run")
    assert response.headers["HX-Redirect"] == "/"
    part = response.get_data(as_text=True)
    assert ('<details class="run-out" open>' in part) is is_open
    assert ('<details class="run-out">' in part) is not is_open


def test_the_output_of_an_ended_check_is_open(run_client, runner, inst):
    # A check's output is its result, a line per check: open once it ended, also without an
    # error; folded only while it runs.
    _scenario(inst, {"lines": ["ok    source claude-chat"], "wait_for": "go"})
    job = runner.start("t", one_step(("check", "--sources")))
    wait_until(lambda: "waiting" in job.tail(100))
    assert '<details class="run-out">' in run_client.get(f"{BASE}/run").get_data(as_text=True)
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT) and job.rc == 0
    assert '<details class="run-out" open>' in run_client.get(f"{BASE}/run").get_data(
        as_text=True)


def test_the_output_of_a_cancelled_job_is_open(run_client, runner, inst):
    _scenario(inst, {"lines": ["x"], "wait_for": "go"})
    job = runner.start("t", one_step(("run",)))
    wait_until(lambda: "waiting" in job.tail(100))
    runner.cancel()
    assert job.wait(TIMEOUT) and job.state == "cancelled"
    assert '<details class="run-out" open>' in run_client.get(f"{BASE}/run").get_data(
        as_text=True)


def test_the_last_run_says_it_runs_while_the_app_runs_a_job(run_client, runner, inst):
    _write_config(inst)
    EventLog(inst.home / "spine.db").close()
    _scenario(inst, {"run": {"command": "run", "details": {}}, "wait_for": "go"},
              {"wait_for": "go2"},
              {"run": {"command": "sync", "details": {}}, "wait_for": "go3"})
    job = _start(run_client, runner)                    # its run is in the run log, unfinished
    page = run_client.get(f"{BASE}/").get_data(as_text=True)
    assert '<div class="v">run</div>' in page
    assert '<div class="s">läuft</div>' in page and "läuft oder abgebrochen" not in page
    run_client.post(f"{BASE}/run/cancel", headers=OWN)
    assert job.wait(TIMEOUT) and job.state == "cancelled"
    # Unfinished, and the app runs nothing: it may still run in a terminal, or was cancelled.
    page = run_client.get(f"{BASE}/").get_data(as_text=True)
    assert '<div class="s">läuft oder abgebrochen</div>' in page
    # The next `spine run` of the app, before its child recorded its run: the cancelled run of
    # the same command is still the last one, and it started before this job.
    job = _start(run_client, runner)
    assert job.step_argv == ("run",)
    page = run_client.get(f"{BASE}/").get_data(as_text=True)
    assert 'hx-trigger="every 1s"' in page                 # the job runs
    assert '<div class="s">läuft oder abgebrochen</div>' in page
    (inst.home / "go2").touch()
    assert job.wait(TIMEOUT)
    # A run that started during a job but is not its step's command (a terminal's `spine sync`
    # beside a check) is not the job's either.
    assert run_client.post(f"{BASE}/settings/check/sources", headers=OWN).status_code == 303
    job = runner.current()
    wait_until(lambda: "waiting" in job.tail(100))
    page = run_client.get(f"{BASE}/").get_data(as_text=True)
    assert '<div class="v">sync</div>' in page and 'hx-trigger="every 1s"' in page
    assert '<div class="s">läuft oder abgebrochen</div>' in page
    (inst.home / "go3").touch()
    assert job.wait(TIMEOUT)


def test_runs_now_compares_the_starts_as_times():
    # A run that started when the job did, or later, is the job's; one a microsecond before is
    # not. Compared as times, not as text; a start that is no ISO time with a zone is no proof.
    job = SimpleNamespace(state="running", step_argv=("run",),
                          started_at="2026-11-15T21:00:05.500000+00:00")

    def run(started_at, command="run", finished_at=None):
        return RunInfo(command=command, started_at=started_at, finished_at=finished_at, rc=None,
                       error=None, n_warnings=0)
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


def test_the_stylesheet_is_served(client):
    # How the pages look is the browser's to judge; that the stylesheet comes is the app's.
    response = client.get(f"{BASE}/static/app.css")         # a static file: no cookie needed
    assert response.status_code == 200 and response.mimetype == "text/css"
    assert response.get_data(as_text=True).strip()
    response.close()


def test_the_app_script_is_served_and_every_page_loads_it(client, secret):
    response = client.get(f"{BASE}/static/app.js")       # a static file: no cookie needed
    assert response.status_code == 200
    script = response.get_data(as_text=True)
    response.close()
    # The browser runs it, pytest cannot: at least the parts it is made of are there.
    for part in ('document.addEventListener("click"', "navigator.clipboard.writeText",
                 'document.execCommand("copy")', "Kopiert",
                 'document.addEventListener("htmx:beforeRequest"', "event.preventDefault()",
                 # only the panel's poll, and not while the pointer is on its "Kopieren" or a
                 # press on its "Ausgabe" goes on
                 "event.detail.elt", '"#run [data-copy]:hover"',
                 'document.addEventListener("pointerdown"', 'document.addEventListener("pointerup"',
                 'document.addEventListener("pointercancel"',
                 'document.addEventListener("contextmenu"', '"#run details.run-out > summary"',
                 # the folded output stays as the user set it across the poll
                 'document.addEventListener("toggle"', '"htmx:afterSwap"',
                 '"#run details.run-out"', "details.open = runOutOpen"):
        assert part in script
    # Not while the pointer only rests on "Ausgabe": the output opened to watch goes on. And not
    # once the panel settled: until then (htmx's settle delay) it would stand closed.
    assert "summary:hover" not in script and '"htmx:afterSettle"' not in script
    log_in(client, secret)
    for path in ("/", "/settings"):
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
    page = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert '<button class="btn primary" type="submit">Jetzt aktualisieren</button>' in page
    assert f'<code id="command">{command}</code>' in page
    assert "cd " not in page                            # the hint of stage A is gone


def test_overview_names_a_config_of_another_name_in_the_command(tmp_path, shutdown):
    folder = tmp_path / "inst"
    folder.mkdir()
    config = folder / "other.toml"
    config.write_text('db = "spine.db"\n[[knowledge]]\npath = "chats"\nformat = "claude-chat"\n',
                      encoding="utf-8")
    inst = open_instance(str(config))
    secret = load_or_create_secret(inst)
    app = create_app(inst, secret=secret, port=PORT, shutdown=shutdown)
    page = log_in(app.test_client(), secret).get(f"{BASE}/").get_data(as_text=True)
    assert '<code id="command">spine ingest --config other.toml</code>' in page


def test_the_button_is_locked_with_an_unusable_app_table(client, inst, secret):
    # A spine.toml the core rejects, or one without a source, opens the settings instead
    # (tests/test_app_settings_web.py); an [app] the app cannot use shows the overview, locked.
    inst.config_path.write_text(CONFIGURED + "[app]\nenrich_batch = 0\n", encoding="utf-8")
    page = log_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert '<button class="btn primary" type="submit" disabled>Jetzt aktualisieren</button>' in page
    assert "[app] enrich_batch must be a positive integer" in page
