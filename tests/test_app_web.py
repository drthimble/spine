"""spine_app.web: the overview page and quitting, behind the guards of a web app on 127.0.0.1
(spec §5.11): the Host check, the Origin check of changing requests and the instance's cookie."""
import pytest

flask = pytest.importorskip("flask")

import hashlib                                                  # noqa: E402
import hmac                                                     # noqa: E402
import shlex                                                    # noqa: E402
from contextlib import closing                                  # noqa: E402
from datetime import date                                       # noqa: E402
from pathlib import Path                                        # noqa: E402

from spine.cli import main                                      # noqa: E402
from spine.log import EventLog                                  # noqa: E402
from spine.runlog import RunLog                                 # noqa: E402
from spine_app.instance import load_or_create_secret, open_instance  # noqa: E402
from spine_app.web import create_app                            # noqa: E402
from spine_app.web.routes import german_time                    # noqa: E402
from spine_app.web.security import cookie_name                  # noqa: E402

FIX_CLAUDE_CODE = Path(__file__).parent / "fixtures" / "claude_code"
PORT = 47117
BASE = f"http://127.0.0.1:{PORT}"
TODAY = date(2026, 3, 2)            # a past Monday: a page that ignored `today` would differ


class Shutdown:
    """A shutdown that counts its calls."""
    def __init__(self):
        self.calls = 0

    def __call__(self):
        self.calls += 1


@pytest.fixture
def inst(tmp_path):
    return open_instance(None, home=tmp_path / "inst")


@pytest.fixture
def secret(inst):
    return load_or_create_secret(inst)


@pytest.fixture
def shutdown():
    return Shutdown()


@pytest.fixture
def app(inst, secret, shutdown):
    return create_app(inst, secret=secret, port=PORT, shutdown=shutdown, today=lambda: TODAY)


@pytest.fixture
def client(app):
    return app.test_client()


def logged_in(client, secret):
    """`client` after the start URL: it holds the instance's cookie."""
    response = client.get(f"{BASE}/start", query_string={"key": secret})
    assert response.status_code == 303
    return client


def _quit(client, headers):
    """POST /quit with `headers`; the response is closed, so its close callbacks have run."""
    with client.post(f"{BASE}/quit", headers=headers) as response:
        status = response.status_code
    return status


def test_foreign_host_is_refused(client, secret):
    logged_in(client, secret)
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
    value = logged_in(earlier.test_client(), secret).get_cookie(cookie_name(inst),
                                                                domain="127.0.0.1").value
    later = create_app(inst, secret=secret, port=PORT, shutdown=shutdown).test_client()
    later.set_cookie(cookie_name(inst), value, domain="127.0.0.1")
    assert later.get(f"{BASE}/").status_code == 401
    logged_in(later, secret)                        # the start URL of the new start lets in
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


def test_cookie_of_other_instance_is_not_accepted(tmp_path, client, inst):
    other = open_instance(None, home=tmp_path / "other")
    assert cookie_name(other) != cookie_name(inst)
    client.set_cookie(cookie_name(other), load_or_create_secret(other), domain="127.0.0.1")
    assert client.get(f"{BASE}/").status_code == 401


def test_post_without_origin_is_refused(client, secret, shutdown):
    logged_in(client, secret)
    assert _quit(client, {}) == 403
    assert shutdown.calls == 0


def test_post_with_a_foreign_origin_is_refused(client, secret, shutdown):
    logged_in(client, secret)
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
    logged_in(client, secret)
    assert _quit(client, {"Referer": referer}) == status
    assert shutdown.calls == (1 if status == 200 else 0)


def test_quit_with_own_origin_shuts_down_after_the_response(client, secret, shutdown):
    logged_in(client, secret)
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
    response = logged_in(app.test_client(), secret).get(f"{BASE}/")
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert n_chats > 0 and f'<div class="v">{n_chats}</div>' in page
    assert '<div class="v">ingest</div>' in page and "ohne Fehler" in page
    assert "Montag, 2. März" in page
    assert str(FIX_CLAUDE_CODE) in page and "claude-code" in page


def test_overview_shows_the_state_of_the_last_run(client, inst, secret):
    db = inst.home / "spine.db"
    EventLog(db).close()                # an SSOT without chats
    started = "2026-11-14T08:00:00+00:00"
    with closing(RunLog(db)) as runs:
        run_id = runs.start("sync", started)
        runs.finish(run_id, "2026-11-14T08:01:00+00:00", 1,
                    {"error": "connection refused", "warnings": ["a", "b"]})
    logged_in(client, secret)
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


def test_overview_lists_sources_and_sinks(client, inst, secret):
    (inst.home / "chats").mkdir()
    inst.config_path.write_text('[[knowledge]]\npath = "chats"\nformat = "claude-chat"\n'
                                '[[knowledge]]\npath = "gone"\nformat = "claude-code"\n'
                                '[[sink]]\nname = "own"\nprovider = "hindsight"\n'
                                'base_url = "http://h:1"\nbank = "b"\n', encoding="utf-8")
    page = logged_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert "claude-chat" in page and "claude-code" in page and ">gone</div>" in page
    assert page.count("fehlt") == 1
    assert 'own<span class="chip">hindsight</span>' in page and ">http://h:1 · b</div>" in page


def test_overview_hides_credentials_in_a_sink_url(client, inst, secret):
    inst.config_path.write_text('[[sink]]\nname = "own"\nprovider = "hindsight"\n'
                                'base_url = "http://user:pass@host:1"\nbank = "b"\n',
                                encoding="utf-8")
    page = logged_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert "base_url must not hold a user or password" in page     # the core refuses it
    assert "pass@" not in page and "user:" not in page


def test_overview_without_data_shows_the_command(tmp_path, shutdown):
    # The CLI reads relative [[knowledge]] paths against the current folder, so the command runs
    # in the instance's folder. The default instance on macOS lies below "Application Support":
    # the folder is quoted. A fresh instance has no source yet: the page says that one is needed.
    inst = open_instance(None, home=tmp_path / "Application Support" / "spine")
    secret = load_or_create_secret(inst)
    app = create_app(inst, secret=secret, port=PORT, shutdown=shutdown)
    client = logged_in(app.test_client(), secret)
    page = client.get(f"{BASE}/").get_data(as_text=True)
    assert "Noch keine Daten eingelesen" in page
    assert f"<code>cd &#39;{inst.home}&#39; &amp;&amp; spine run</code>" in page   # HTML-escaped
    assert "--config" not in page
    assert "[[knowledge]]" in page
    (inst.home / "chats").mkdir()
    inst.config_path.write_text('db = "spine.db"\n[[knowledge]]\npath = "chats"\n'
                                'format = "claude-chat"\n', encoding="utf-8")
    page = client.get(f"{BASE}/").get_data(as_text=True)
    assert f"<code>cd &#39;{inst.home}&#39; &amp;&amp; spine run</code>" in page
    assert "[[knowledge]]" not in page


def test_overview_names_a_config_of_another_name_in_the_command(tmp_path, shutdown):
    # `spine run` reads spine.toml of the current folder by itself; another file needs --config.
    folder = tmp_path / "inst"
    folder.mkdir()
    config = folder / "other.toml"
    config.write_text('db = "spine.db"\n', encoding="utf-8")
    inst = open_instance(str(config))
    secret = load_or_create_secret(inst)
    app = create_app(inst, secret=secret, port=PORT, shutdown=shutdown)
    page = logged_in(app.test_client(), secret).get(f"{BASE}/").get_data(as_text=True)
    folder = shlex.quote(str(inst.home)).replace("'", "&#39;")             # as the page escapes it
    assert f"<code>cd {folder} &amp;&amp; spine run --config other.toml</code>" in page


def test_overview_names_the_config_it_reads(client, inst, secret):
    page = logged_in(client, secret).get(f"{BASE}/").get_data(as_text=True)
    assert (f'<div class="config" title="Die Übersicht liest diese Datei">{inst.config_path}</div>'
            in page)


def test_overview_renders_config_error(client, inst, secret):
    inst.config_path.write_text('[[sink]]\nname = "x"\nprovider = "hindsight"\naproval = "auto"\n',
                                encoding="utf-8")
    response = logged_in(client, secret).get(f"{BASE}/")
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert "unknown key(s): aproval" in page
    assert str(inst.config_path) in page
    assert "Quellen" not in page        # only the box, no cards


def test_overview_renders_db_error(client, inst, secret):
    (inst.home / "spine.db").write_bytes(b"not a database")
    response = logged_in(client, secret).get(f"{BASE}/")
    assert response.status_code == 200
    assert "file is not a database" in response.get_data(as_text=True)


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
        client.get(f"{BASE}/nothing-here"),                             # 404
        client.post(f"{BASE}/quit", headers={"Origin": BASE}),          # 200, the last page
    ]
    assert [r.status_code for r in responses] == [401, 403, 403, 200, 200, 303, 200, 404, 200]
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
