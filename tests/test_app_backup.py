"""spine_app: the card "Sicherung" of the settings page. "Herunterladen" runs `spine backup` (the
real core, waited for in the request) into a temp file of the instance and sends that file as the
download spine-<date>.db; the temp file is gone afterwards. Locked while a job runs (the jobs run
tests/app_fake_spine.py in place of `python -m spine`)."""
import sqlite3
import sys
import time
from datetime import date
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")
pytest.importorskip("tomlkit")

from spine.log import EventLog                                  # noqa: E402
from spine_app.actions import Runner, start_command             # noqa: E402
from spine_app.instance import load_or_create_secret, open_instance  # noqa: E402
from spine_app.web import create_app                            # noqa: E402
from tests.helpers import ingest_copy                           # noqa: E402

FAKE = Path(__file__).parent / "app_fake_spine.py"
FIX = Path(__file__).parent / "fixtures" / "perplexity"
TIMEOUT = 20.0
PORT = 47117
BASE = f"http://127.0.0.1:{PORT}"
OWN = {"Origin": BASE}
ING = "2026-06-06T00:00:00+00:00"
SOURCE = 'db = "spine.db"\n[[knowledge]]\npath = "chats"\nformat = "claude-chat"\n'
SAVED_TEXT = ("Sichert die ganze SSOT: Chats, Freigaben, Anreicherungen und den Stand der Ziele. "
              "Nicht dabei: spine.toml, Schlüssel und die Wikis.")


@pytest.fixture
def inst(tmp_path):
    """An instance with a source whose SSOT holds two chats."""
    inst = open_instance(None, home=tmp_path / "inst")
    inst.config_path.write_text(SOURCE, encoding="utf-8")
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


def _page(client, **query) -> str:
    response = client.get(f"{BASE}/settings", query_string=query)
    assert response.status_code == 200
    return response.get_data(as_text=True)


def _card(page: str) -> str:
    start = page.index('<section class="card" id="backup">')
    return page[start:page.index("</section>", start)]


def _events(db: Path) -> list[tuple]:
    con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        return con.execute("SELECT * FROM events ORDER BY rowid").fetchall()
    finally:
        con.close()


def _chats(db: Path) -> set[str]:
    con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        return {row[0] for row in con.execute("SELECT document_id FROM events")}
    finally:
        con.close()


def _wait_until(condition, timeout: float = TIMEOUT) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached in time")
        time.sleep(0.01)


@pytest.fixture
def running_job(inst, runner):
    """A job that runs until the test ends."""
    (inst.home / "fake.json").write_text('[{"wait_for": "go"}]', encoding="utf-8")
    job = start_command(runner, "Prüfen: Quellen", ("check", "--sources"))
    _wait_until(lambda: "waiting" in job.tail(100))
    yield job
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)


# --- the card -----------------------------------------------------------------------------------

def test_card_says_what_is_saved(client):
    card = _card(_page(client))
    assert "<h3>Sicherung</h3>" in card
    assert SAVED_TEXT in card
    assert '<form method="post" action="/settings/backup">' in card
    assert '<button class="btn primary" type="submit">Herunterladen</button>' in card


def test_the_card_opens_when_the_address_names_it(client):
    assert '<section class="card" id="backup"><details class="fold" open>' in _page(
        client, open="backup")
    assert '<section class="card" id="backup"><details class="fold">' in _page(client)


# --- downloading --------------------------------------------------------------------------------

def test_download_is_a_copy_of_the_ssot(client, inst, tmp_path):
    response = client.post(f"{BASE}/settings/backup", headers=OWN)
    assert response.status_code == 200
    assert response.headers["Content-Disposition"] == (
        f"attachment; filename=spine-{date.today():%Y-%m-%d}.db")
    data = response.get_data()
    response.close()
    got = tmp_path / "got.db"
    got.write_bytes(data)
    assert len(_chats(got)) == 2
    assert _events(got) == _events(inst.home / "spine.db")
    assert list((inst.home / "backup-tmp").iterdir()) == []


def test_a_failed_backup_shows_the_core_message_on_the_card(client, inst):
    (inst.home / "spine.db").unlink()
    response = client.post(f"{BASE}/settings/backup", headers=OWN)
    assert response.status_code == 422
    card = _card(response.get_data(as_text=True))
    assert '<details class="fold" open>' in card
    assert "backup failed:" in card
    assert list((inst.home / "backup-tmp").iterdir()) == []


def test_download_locked_while_a_job_runs(client, inst, running_job):
    card = _card(_page(client))
    assert '<button class="btn primary" type="submit" disabled>Herunterladen</button>' in card
    response = client.post(f"{BASE}/settings/backup", headers=OWN)
    assert response.status_code == 422
    card = _card(response.get_data(as_text=True))
    assert "Es läuft schon ein Lauf." in card
    assert not (inst.home / "backup-tmp").exists()


def test_a_copy_left_by_an_earlier_app_is_removed_when_the_app_is_made(inst, secret, runner):
    # An app that ended mid-download leaves its copy of the SSOT, chats deleted since included.
    stale = inst.home / "backup-tmp" / "0123abcd.db"
    stale.parent.mkdir()
    stale.write_bytes(b"SQLite format 3\x00")
    create_app(inst, secret=secret, port=PORT, shutdown=lambda: None, runner=runner)
    assert not stale.exists()


def test_download_needs_the_own_origin(client, inst):
    for headers in ({}, {"Origin": "http://evil.example"}):
        assert client.post(f"{BASE}/settings/backup", headers=headers).status_code == 403
    assert not (inst.home / "backup-tmp").exists()
