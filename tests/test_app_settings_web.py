"""spine_app.web: the settings page (spec §5.7, §5.8). The start logic opens it while the instance
is not configured; its forms change spine.toml through the core's check (config_edit), uploads
land in the source's folder only, "Prüfen" runs `spine check` as a job (tests/app_fake_spine.py
in place of `python -m spine`), and a refused request gets a German page."""
import io
import json
import os
import sys
import time
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")
pytest.importorskip("tomlkit")

from spine.config import load_config                            # noqa: E402
from spine_app.actions import Runner                            # noqa: E402
from spine_app.instance import load_or_create_secret, open_instance  # noqa: E402
from spine_app.queries.settings import read_settings            # noqa: E402
from spine_app.web import create_app                            # noqa: E402

FAKE = Path(__file__).parent / "app_fake_spine.py"
TIMEOUT = 20.0
PORT = 47117
BASE = f"http://127.0.0.1:{PORT}"
OWN = {"Origin": BASE}
SOURCE = 'db = "spine.db"\n[[knowledge]]\npath = "chats"\nformat = "claude-chat"\n'


@pytest.fixture
def inst(tmp_path):
    return open_instance(None, home=tmp_path / "inst")       # fresh: no source yet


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
    response = client.get(f"{BASE}/start", query_string={"key": secret})
    assert response.status_code == 303
    return client


def _page(client) -> str:
    response = client.get(f"{BASE}/settings")
    assert response.status_code == 200
    return response.get_data(as_text=True)


def _add(client, fmt, path=""):
    return client.post(f"{BASE}/settings/sources/add", data={"format": fmt, "path": path},
                       headers=OWN)


def _upload(client, index, name, content=b"[]", path="knowledge/claude-chat"):
    return client.post(f"{BASE}/settings/sources/{index}/upload",
                       data={"path": path, "file": (io.BytesIO(content), name)},
                       content_type="multipart/form-data", headers=OWN)


def _wait_until(condition, timeout: float = TIMEOUT) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached in time")
        time.sleep(0.01)


# --- the start logic --------------------------------------------------------------------------

def test_unconfigured_instance_opens_settings(client, inst):
    # A fresh instance (no [[knowledge]]) and one the core rejects both open the settings.
    response = client.get(f"{BASE}/")
    assert response.status_code == 303 and response.headers["Location"] == "/settings"
    page = _page(client)
    assert "<h2>Einstellungen</h2>" in page and "Quellen" in page
    assert "Zuerst eine Quelle eintragen" in page
    inst.config_path.write_text(SOURCE + "[enrich]\nmodel = 1\n", encoding="utf-8")
    response = client.get(f"{BASE}/")
    assert response.status_code == 303 and response.headers["Location"] == "/settings"
    page = _page(client)
    assert "Die spine.toml lässt sich nicht verwenden" in page
    assert "[enrich]" in page and str(inst.config_path) in page
    # A known error code goes along; anything else does not.
    response = client.get(f"{BASE}/", query_string={"error": "nosource"})
    assert response.headers["Location"] == "/settings?error=nosource"
    response = client.get(f"{BASE}/", query_string={"error": "<b>frei</b>"})
    assert response.headers["Location"] == "/settings"
    page = client.get(f"{BASE}/settings?error=nosource").get_data(as_text=True)
    assert "Die spine.toml hat noch keine Quelle." in page


def test_configured_instance_opens_overview(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    response = client.get(f"{BASE}/")
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert "<h2>Übersicht</h2>" in page


def test_navigation_marks_the_current_page(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    overview = client.get(f"{BASE}/").get_data(as_text=True)
    settings = _page(client)
    assert '<a class="on" href="/">' in overview and '<a href="/settings">' in overview
    assert '<a href="/">' in settings and '<a class="on" href="/settings">' in settings


# --- sources ----------------------------------------------------------------------------------

def test_add_and_remove_source_round_trip(client, inst, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    response = _add(client, "claude-chat")              # empty path: the instance's own folder
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings#sources"
    assert (inst.home / "knowledge" / "claude-chat").is_dir()
    response = _add(client, "claude-code", "~/.claude/projects")
    assert response.status_code == 303
    projects = str(tmp_path / "home" / ".claude" / "projects")       # ~ expanded when saved
    entries = [(e.format, e.path) for e in load_config(inst.config_path).knowledge]
    assert entries == [("claude-chat", "knowledge/claude-chat"), ("claude-code", projects)]
    page = _page(client)
    assert "knowledge/claude-chat" in page and projects in page
    response = client.post(f"{BASE}/settings/sources/0/remove",
                           data={"path": "knowledge/claude-chat"}, headers=OWN)
    assert response.status_code == 303
    entries = [(e.format, e.path) for e in load_config(inst.config_path).knowledge]
    assert entries == [("claude-code", projects)]
    assert (inst.home / "knowledge" / "claude-chat").is_dir()     # the folder stays
    client.post(f"{BASE}/settings/sources/0/remove", data={"path": projects}, headers=OWN)
    assert load_config(inst.config_path).knowledge == []
    assert "knowledge" not in inst.config_path.read_text(encoding="utf-8")
    assert client.get(f"{BASE}/").headers["Location"] == "/settings"


def test_claude_code_without_a_path_takes_the_suggestion(client, inst, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert _add(client, "claude-code").status_code == 303
    assert load_config(inst.config_path).knowledge[0].path == str(
        tmp_path / "home" / ".claude" / "projects")
    page = _page(client)
    assert "~/.claude/projects" in page and "cleanupPeriodDays" in page
    assert "~/.claude/settings.json" in page


def test_rejected_source_keeps_the_input_and_the_file(client, inst):
    before = inst.config_path.read_bytes()
    response = _add(client, "no-such-format", "some/where")
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert "unknown format &#39;no-such-format&#39;" in page        # the core's message
    assert 'value="some/where"' in page                           # the input is kept
    assert inst.config_path.read_bytes() == before
    assert not (inst.home / "spine.toml.new").exists()
    response = _add(client, "hermes", "  ")                       # no folder, no suggestion
    assert response.status_code == 422
    assert "Bitte einen Pfad angeben" in response.get_data(as_text=True)
    assert inst.config_path.read_bytes() == before


def test_remove_of_a_changed_list_is_refused(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    before = inst.config_path.read_bytes()
    for index, path in ((0, "other"), (3, "chats")):
        response = client.post(f"{BASE}/settings/sources/{index}/remove", data={"path": path},
                               headers=OWN)
        assert response.status_code == 422
        assert "inzwischen geändert" in response.get_data(as_text=True)
    assert inst.config_path.read_bytes() == before


# --- uploads ----------------------------------------------------------------------------------

@pytest.fixture
def chat_folder(client, inst):
    assert _add(client, "claude-chat").status_code == 303
    return inst.home / "knowledge" / "claude-chat"


def test_upload_lands_in_the_source_folder(client, chat_folder):
    response = _upload(client, 0, "claude-export-2026-11-15.json", b'[{"x": 1}]')
    assert response.status_code == 303 and response.headers["Location"] == "/settings#sources"
    assert (chat_folder / "claude-export-2026-11-15.json").read_bytes() == b'[{"x": 1}]'
    page = _page(client)
    assert "1 Datei" in page


def test_upload_name_must_match_the_pattern(client, chat_folder):
    response = _upload(client, 0, "notes.txt")
    assert response.status_code == 422
    page = response.get_data(as_text=True)
    assert "claude-export*.json" in page
    assert list(chat_folder.iterdir()) == []


def test_upload_never_overwrites(client, chat_folder):
    for content in (b"[1]", b"[2]", b"[3]"):
        assert _upload(client, 0, "claude-export.json", content).status_code == 303
    assert (chat_folder / "claude-export.json").read_bytes() == b"[1]"
    assert (chat_folder / "claude-export-1.json").read_bytes() == b"[2]"
    assert (chat_folder / "claude-export-2.json").read_bytes() == b"[3]"


def test_upload_whose_new_name_misses_the_pattern_is_refused(client, inst, tmp_path):
    # chatgpt reads exactly conversations.json: a second one cannot get another name.
    folder = tmp_path / "gpt"
    folder.mkdir()
    (folder / "conversations.json").write_bytes(b"old")
    assert _add(client, "chatgpt", str(folder)).status_code == 303
    response = _upload(client, 0, "conversations.json", b"new", path=str(folder))
    assert response.status_code == 422
    assert "liegt schon" in response.get_data(as_text=True)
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
    assert "zu groß" in page and "Request Entity Too Large" not in page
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
    assert "Die Datei lässt sich nicht speichern" in response.get_data(as_text=True)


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


def test_wrong_key_and_foreign_host_get_the_german_page(app, secret):
    client = app.test_client()
    for url in (f"{BASE}/start?key={secret}x", f"http://evil.example:{PORT}/settings"):
        response = client.get(url)
        assert response.status_code == 403
        page = response.get_data(as_text=True)
        assert "Diese Anfrage nimmt die App nicht an" in page
        assert secret not in page


# --- Prüfen -----------------------------------------------------------------------------------

def test_check_button_runs_spine_check(client, inst, runner):
    inst.config_path.write_text(
        SOURCE + '[[sink]]\nname = "own"\nprovider = "hindsight"\nbase_url = "http://h:1"\n'
                 'bank = "b"\n', encoding="utf-8")
    for part, title, argv in (("sources", "Prüfen: Quellen", ["check", "--sources"]),
                              ("enrich", "Prüfen: Sprachmodell", ["check", "--enrich"]),
                              ("sink-own", "Prüfen: own", ["check", "--sink", "own"])):
        response = client.post(f"{BASE}/settings/check/{part}", headers=OWN)
        assert response.status_code == 303 and response.headers["Location"] == "/settings"
        job = runner.current()
        assert job is not None and job.title == title
        assert job.wait(TIMEOUT)
        line = "argv " + json.dumps(argv + ["--config", str(inst.config_path.resolve())])
        assert line in job.tail(100)
        page = _page(client)
        assert title in page
    # The run panel of the settings polls with back=settings and returns there.
    response = client.get(f"{BASE}/run", query_string={"back": "settings"})
    assert response.headers["HX-Redirect"] == "/settings"
    for back in ("overview", "elsewhere", "https://evil.example/"):
        response = client.get(f"{BASE}/run", query_string={"back": back})
        assert response.headers["HX-Redirect"] == "/"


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
    _wait_until(lambda: "waiting" in job.tail(100))
    page = _page(client)
    assert 'hx-get="/run?back=settings"' in page
    response = client.post(f"{BASE}/settings/check/sources", headers=OWN)
    assert response.headers["Location"] == "/settings?error=busy"
    assert "Es läuft schon ein Lauf." in client.get(
        f"{BASE}/settings?error=busy").get_data(as_text=True)
    response = client.post(f"{BASE}/run/cancel", data={"back": "settings"}, headers=OWN)
    assert response.headers["Location"] == "/settings"
    assert job.wait(TIMEOUT)


# --- a broken spine.toml ----------------------------------------------------------------------

def test_broken_toml_shows_message_and_locks_forms(client, inst):
    inst.config_path.write_text("[[knowledge]\npath = 1\n", encoding="utf-8")
    before = inst.config_path.read_bytes()
    page = _page(client)
    assert "Die spine.toml lässt sich nicht verwenden" in page
    assert str(inst.config_path) in page
    assert "<fieldset disabled>" in page and "<fieldset>" not in page
    response = _add(client, "claude-chat")
    assert response.status_code == 422
    assert inst.config_path.read_bytes() == before
    assert not (inst.home / "knowledge").exists()        # nothing made for a refused save
    inst.config_path.write_bytes(b"db = \"\xff\"\n")
    page = _page(client)
    assert "is not UTF-8 text" in page and "<fieldset disabled>" in page


# --- what the page shows of the other sections ------------------------------------------------

def test_secrets_show_only_whether_they_are_set(client, inst):
    (inst.home / "areas.txt").write_text("Homelab: Server\n", encoding="utf-8")
    inst.config_path.write_text(
        SOURCE + '[enrich]\nbase_url = "http://llm:4000"\nmodel = "m"\nareas = "areas.txt"\n'
                 'api_key_file = "secrets/llm-api-key"\n'
                 '[[sink]]\nname = "own"\nprovider = "hindsight"\nbase_url = "http://h:1"\n'
                 'bank = "b"\napi_key_env = "OWN_KEY"\n', encoding="utf-8")
    (inst.secrets_dir / "llm-api-key").write_text("sk-VERY-SECRET\n", encoding="utf-8")
    view = read_settings(inst)
    assert view.editable and view.config_error is None
    assert view.enrich.key_set and view.enrich.key_env is None
    assert view.areas_text == "Homelab: Server\n"
    assert view.hindsight[0].key_set and view.hindsight[0].key_env == "OWN_KEY"
    page = _page(client)
    assert "sk-VERY-SECRET" not in page and "gesetzt" in page
    (inst.secrets_dir / "llm-api-key").write_text("", encoding="utf-8")       # empty: not set
    assert not read_settings(inst).enrich.key_set


def test_a_secret_placed_by_hand_counts_as_set(inst):
    inst.config_path.write_text(
        SOURCE + '[[sink]]\nname = "w"\nprovider = "wiki"\nrepo = "wikis/w"\n', encoding="utf-8")
    assert not read_settings(inst).wiki.key_set
    (inst.secrets_dir / "wiki-w-token").write_text("tok\n", encoding="utf-8")
    view = read_settings(inst)
    assert view.wiki.name == "w" and view.wiki.key_set


def test_a_url_with_credentials_is_never_shown(client, inst):
    inst.config_path.write_text(
        SOURCE + '[[sink]]\nname = "own"\nprovider = "hindsight"\n'
                 'base_url = "http://user:pass@host:1"\nbank = "b"\n', encoding="utf-8")
    page = _page(client)
    assert "base_url must not hold a user or password" in page        # the core refuses it
    assert "pass@" not in page and "user:" not in page
