"""spine_app: the card "Sicherung" of the settings page. "Herunterladen" runs `spine backup` (the
real core, waited for in the request) into a temp file of the instance and sends that file as the
download spine-<date>.db; the temp file is gone afterwards. "Hochladen" takes a backup into
restore/upload.db, shows the preview of `spine restore` (the real core) and "Endgültig
wiederherstellen" runs `spine restore --yes` as a job of the real core (core_runner); the upload is
gone after the job, after a refusal and when the app is made. Locked while a job runs (the jobs of
`runner` run tests/app_fake_spine.py in place of `python -m spine`)."""
import io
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


# --- restoring ----------------------------------------------------------------------------------

THIRD = Path(__file__).parent / "fixtures" / "chatgpt" / "linear.json"
CONFIRM_TEXT = ("Die aktuelle Datenbank wird ersetzt und bleibt als spine.db.vor-wiederherstellung "
                "liegen (nur die letzte).")


@pytest.fixture
def core_runner(inst):
    """A runner of the real core (`python -m spine`): the restore job replaces spine.db."""
    runner = Runner(inst.config_path, inst.logs_dir)
    yield runner
    runner.shutdown()


@pytest.fixture
def core_client(inst, secret, core_runner):
    app = create_app(inst, secret=secret, port=PORT, shutdown=lambda: None, runner=core_runner)
    client = app.test_client()
    assert client.get(f"{BASE}/start", query_string={"key": secret}).status_code == 303
    return client


def _upload(client, content: bytes, name: str = "spine-2026-11-17.db"):
    return client.post(f"{BASE}/settings/restore",
                       data={"file": (io.BytesIO(content), name)},
                       content_type="multipart/form-data", headers=OWN)


def _download(client) -> bytes:
    response = client.post(f"{BASE}/settings/backup", headers=OWN)
    assert response.status_code == 200
    data = response.get_data()
    response.close()
    return data


def test_the_card_offers_the_restore(client):
    card = _card(_page(client))
    assert '<form class="inline" method="post" enctype="multipart/form-data" ' \
           'action="/settings/restore"><fieldset>' in card
    assert '<input type="file" name="file" required>' in card
    assert "höchstens 512 MB" in card


def test_restore_shows_the_preview_then_restores(core_client, inst, core_runner):
    db = inst.home / "spine.db"
    backup = _download(core_client)
    before = _chats(db)
    log = EventLog(db)
    ingest_copy(THIRD, source="chatgpt", log=log, now=ING)
    log.close()
    (new,) = _chats(db) - before

    response = _upload(core_client, backup)
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert "backup: chats=2 " in page
    assert "current: chats=3 " in page
    assert f"only in the current database: 1 chats ({new})" in page
    assert "re-run with --yes" not in page
    assert CONFIRM_TEXT in page
    assert ('<form method="post" action="/settings/restore/confirm">'
            '<button class="btn primary" type="submit">Endgültig wiederherstellen</button>'
            '</form>') in page
    upload = inst.home / "restore" / "upload.db"
    assert upload.read_bytes() == backup
    assert _chats(db) == before | {new}         # the preview changes nothing

    response = core_client.post(f"{BASE}/settings/restore/confirm", headers=OWN)
    assert response.status_code == 303
    job = core_runner.current()
    assert job.title == "Wiederherstellen"
    assert job.wait(TIMEOUT)
    assert job.rc == 0, job.tail(50)
    assert [step.argv for step in job.steps] == [("restore", str(upload), "--yes")]
    assert _chats(db) == before
    assert new in _chats(inst.home / "spine.db.vor-wiederherstellung")
    assert not upload.exists()


def test_restore_refusal_is_shown_on_the_card(client, inst):
    response = _upload(client, b'{"document_id": "x"}\n', name="dump.jsonl")
    assert response.status_code == 422
    card = _card(response.get_data(as_text=True))
    assert '<details class="fold" open>' in card
    assert "restore failed:" in card
    assert not (inst.home / "restore" / "upload.db").exists()
    assert len(_chats(inst.home / "spine.db")) == 2


def test_restore_without_a_file_is_refused(client, inst):
    response = client.post(f"{BASE}/settings/restore", data={},
                           content_type="multipart/form-data", headers=OWN)
    assert response.status_code == 422
    assert "Bitte eine Datei wählen." in _card(response.get_data(as_text=True))


def test_confirm_without_an_upload_is_refused(client, inst, runner):
    response = client.post(f"{BASE}/settings/restore/confirm", headers=OWN)
    assert response.status_code == 422
    assert "noch einmal hochladen" in _card(response.get_data(as_text=True))
    assert runner.current() is None


def test_too_large_upload_shows_on_the_backup_card(app, client, inst):     # Review Focus 5
    app.config["MAX_CONTENT_LENGTH"] = 10
    response = _upload(client, b"SQLite format 3\x00" + b"x" * 100)
    assert response.status_code == 413
    page = response.get_data(as_text=True)
    card = _card(page)
    assert '<details class="fold" open>' in card
    assert "Die Datei ist zu groß: Die App nimmt höchstens 10 Bytes an." in card
    assert page.count("Die Datei ist zu groß") == 1           # not at the sources as well
    assert not (inst.home / "restore").exists()


def test_restore_locked_while_a_job_runs(client, inst, running_job):
    card = _card(_page(client))
    assert ('<form class="inline" method="post" enctype="multipart/form-data" '
            'action="/settings/restore"><fieldset disabled>') in card
    response = _upload(client, b"SQLite format 3\x00")
    assert response.status_code == 422
    assert "Es läuft schon ein Lauf." in _card(response.get_data(as_text=True))
    assert not (inst.home / "restore").exists()
    # A preview shown before the job started: its confirmation is refused, the upload goes.
    upload = inst.home / "restore" / "upload.db"
    upload.parent.mkdir()
    upload.write_bytes(b"SQLite format 3\x00")
    response = client.post(f"{BASE}/settings/restore/confirm", headers=OWN)
    assert response.status_code == 422
    assert "Es läuft schon ein Lauf." in _card(response.get_data(as_text=True))
    assert not upload.exists()
    assert running_job.title == "Prüfen: Quellen"


def test_a_second_confirm_keeps_the_upload_the_running_restore_reads(client, inst, runner):
    """A double click: the second POST finds the restore of the first running and leaves its
    upload alone (the job's plan removes it)."""
    (inst.home / "fake.json").write_text('[{"wait_for": "go"}]', encoding="utf-8")
    upload = inst.home / "restore" / "upload.db"
    upload.parent.mkdir()
    upload.write_bytes(b"SQLite format 3\x00")
    assert client.post(f"{BASE}/settings/restore/confirm", headers=OWN).status_code == 303
    job = runner.current()
    assert job.title == "Wiederherstellen"
    _wait_until(lambda: "waiting" in job.tail(100))
    response = client.post(f"{BASE}/settings/restore/confirm", headers=OWN)
    assert response.status_code == 422
    assert "Es läuft schon ein Lauf." in _card(response.get_data(as_text=True))
    assert upload.exists()
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    assert not upload.exists()                  # the job's plan removed it


def test_too_large_upload_under_a_script_name_shows_on_the_backup_card(app, client, inst):
    """Behind a proxy that mounts the app under a prefix (SCRIPT_NAME), the restore's upload is
    still told from a source's."""
    app.config["MAX_CONTENT_LENGTH"] = 10
    response = client.post("/settings/restore", base_url=f"{BASE}/spine",
                           data={"file": (io.BytesIO(b"x" * 100), "spine.db")},
                           content_type="multipart/form-data", headers=OWN)
    assert response.status_code == 413
    page = response.get_data(as_text=True)
    assert "Die Datei ist zu groß" in _card(page)
    assert page.count("Die Datei ist zu groß") == 1


def test_an_upload_left_by_an_earlier_app_is_removed_when_the_app_is_made(inst, secret, runner):
    stale = inst.home / "restore" / "upload.db"
    stale.parent.mkdir()
    stale.write_bytes(b"SQLite format 3\x00")
    create_app(inst, secret=secret, port=PORT, shutdown=lambda: None, runner=runner)
    assert not stale.parent.exists()


def test_what_a_killed_restore_left_is_removed_when_the_app_is_made(inst, secret, runner):
    # A restore job killed in its copy (SIGKILL after the 10 s of "Abbrechen") leaves a copy of
    # the backup beside the SSOT, chats deleted since included.
    stale = [inst.home / "spine.db.restore-tmp", inst.home / "spine.db.restore-tmp-wal",
             inst.home / ".spine.db.restore-tmp.x1y2.tmp"]
    for path in stale:
        path.write_bytes(b"SQLite format 3\x00")
    unrelated = inst.home / ".spine.db.restore-tmp-old.x1y2.tmp"
    unrelated.write_text("unrelated", encoding="utf-8")
    create_app(inst, secret=secret, port=PORT, shutdown=lambda: None, runner=runner)
    assert [p for p in stale if p.exists()] == []
    assert unrelated.read_text(encoding="utf-8") == "unrelated"
    assert (inst.home / "spine.db").exists()


def test_restore_needs_the_own_origin(client, inst):
    for headers in ({}, {"Origin": "http://evil.example"}):
        assert client.post(f"{BASE}/settings/restore", headers=headers).status_code == 403
        assert client.post(f"{BASE}/settings/restore/confirm", headers=headers).status_code == 403
        assert client.post(f"{BASE}/settings/restore/cancel", headers=headers).status_code == 403
    assert not (inst.home / "restore").exists()


def test_cancel_removes_the_upload_and_shows_the_card(client, inst):
    upload = inst.home / "restore" / "upload.db"
    upload.parent.mkdir()
    upload.write_bytes(b"SQLite format 3\x00")
    response = client.post(f"{BASE}/settings/restore/cancel", headers=OWN)
    assert response.status_code == 303
    assert response.headers["Location"].endswith("/settings?open=backup#backup")
    assert not upload.exists()
    assert '<section class="card" id="backup"><details class="fold" open>' in _page(
        client, open="backup")
    # Nothing to remove (a second click, say): the same way back.
    assert client.post(f"{BASE}/settings/restore/cancel", headers=OWN).status_code == 303


def test_the_preview_cancels_by_a_post(core_client, inst):
    response = _upload(core_client, _download(core_client))
    assert response.status_code == 200
    assert ('<form method="post" action="/settings/restore/cancel">'
            '<button class="btn plain" type="submit">Abbrechen</button></form>'
            ) in response.get_data(as_text=True)
    assert (inst.home / "restore" / "upload.db").exists()
    assert core_client.post(f"{BASE}/settings/restore/cancel", headers=OWN).status_code == 303
    assert not (inst.home / "restore" / "upload.db").exists()


def test_cancel_removes_nothing_while_a_job_runs(client, inst, running_job):
    # The running job may be the restore that reads the upload.
    upload = inst.home / "restore" / "upload.db"
    upload.parent.mkdir()
    upload.write_bytes(b"SQLite format 3\x00")
    response = client.post(f"{BASE}/settings/restore/cancel", headers=OWN)
    assert response.status_code == 422
    assert "Es läuft schon ein Lauf." in _card(response.get_data(as_text=True))
    assert upload.exists()
