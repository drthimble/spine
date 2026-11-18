"""spine_app: the card "Sicherung" of the settings page. "Herunterladen" runs `spine backup` (the
real core, waited for in the request) into a temp file of the instance and sends that file as the
download spine-<date>.db; the temp file is gone afterwards. "Hochladen" takes a backup into
restore/upload.db, shows the preview of `spine restore` (the real core) and "Endgültig
wiederherstellen" runs `spine restore --yes` as a job of the real core (core_runner); the upload is
gone after the job, after a refusal and when the app starts. Locked while a job runs (the jobs of
`runner` run tests/app_fake_spine.py in place of `python -m spine`)."""
import io
import sqlite3
from datetime import date
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")
pytest.importorskip("tomlkit")

from spine.log import EventLog                                  # noqa: E402
from spine_app.actions import Runner, one_step                  # noqa: E402
from spine_app.instance import open_instance, remove_ssot_copies  # noqa: E402
from spine_app.web import create_app                            # noqa: E402
from tests.helpers import ingest_copy                           # noqa: E402
from tests.app_helpers import (BASE, OWN, PORT, TIMEOUT, app, client,  # noqa: E402,F401
                               runner, secret, wait_until)
from tests.app_html import Node, disabled, fields, form, is_open, notes, parse  # noqa: E402

FIX = Path(__file__).parent / "fixtures" / "perplexity"
ING = "2026-06-06T00:00:00+00:00"
SOURCE = 'db = "spine.db"\n[[knowledge]]\npath = "chats"\nformat = "claude-chat"\n'
HELD = ("Gerade läuft eine andere Aktion (eine Sicherung, eine Vorschau oder das Speichern einer "
        "Zusammenfassung); bitte gleich noch einmal versuchen.")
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


def _page(client, **query) -> str:
    response = client.get(f"{BASE}/settings/daten", query_string=query)
    assert response.status_code == 200
    return response.get_data(as_text=True)


def _card(page: str) -> Node:
    """The card "Sicherung" of the settings page `page`."""
    return parse(page).one("[data-card=backup]")


def _opened(card: Node) -> bool:
    """Whether the card shows its content (its fold is open)."""
    return is_open(card.one("details"))


def _warnings(node: Node) -> list[str]:
    return [text for kind, text in notes(node) if kind == "warn"]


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


@pytest.fixture
def running_job(inst, runner):
    """A job that runs until the test ends."""
    (inst.home / "fake.json").write_text('[{"wait_for": "go"}]', encoding="utf-8")
    job = runner.start("Prüfen: Quellen", one_step(("check", "--sources")))
    wait_until(lambda: "waiting" in job.tail(100))
    yield job
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)


# --- the card -----------------------------------------------------------------------------------

def test_card_says_what_is_saved(client):
    card = _card(_page(client))
    assert card.one("h3").text == "Sicherung"
    assert SAVED_TEXT in card.text
    download = form(card, "/settings/backup")
    assert download["method"] == "post" and fields(download) == {}
    button = download.one("button")
    assert button.text == "Herunterladen" and not disabled(button)


def test_the_card_opens_when_the_address_names_it(client):
    assert _opened(_card(_page(client, open="backup")))
    assert not _opened(_card(_page(client)))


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
    assert _opened(card)
    [refusal] = _warnings(card)
    assert refusal.startswith("backup failed:")
    assert list((inst.home / "backup-tmp").iterdir()) == []


def test_download_locked_while_a_job_runs(client, inst, running_job):
    card = _card(_page(client))
    assert disabled(form(card, "/settings/backup").one("button", text="Herunterladen"))
    response = client.post(f"{BASE}/settings/backup", headers=OWN)
    assert response.status_code == 422
    card = _card(response.get_data(as_text=True))
    assert _warnings(card) == ["Es läuft schon ein Lauf."]
    assert not (inst.home / "backup-tmp").exists()


def test_a_job_started_while_the_download_is_made_is_refused(client, inst, runner,
                                                              monkeypatch):
    """The download holds the runner (Runner.hold) from its check to its copy: a job started
    meanwhile (from another tab) is refused, and none runs beside it."""
    from spine_app.web.settings import daten
    real, refused = daten.run_spine, []

    def run_spine(*args, **kwargs):
        refused.append(client.post(f"{BASE}/update", headers=OWN))
        return real(*args, **kwargs)

    monkeypatch.setattr(daten, "run_spine", run_spine)
    assert _download(client).startswith(b"SQLite format 3\x00")
    [response] = refused
    assert response.status_code == 303 and response.headers["Location"] == "/?error=held"
    assert runner.current() is None
    page = client.get(f"{BASE}/?error=held", follow_redirects=True)
    assert HELD in _warnings(parse(page.get_data(as_text=True)))
    # Once the download is made, a job starts again.
    assert client.post(f"{BASE}/update", headers=OWN).headers["Location"] == "/"
    assert runner.current().wait(TIMEOUT)


def test_backup_and_restore_refused_while_another_action_holds_the_runner(client, inst, runner):
    upload = inst.home / "restore" / "upload.db"
    upload.parent.mkdir()
    upload.write_bytes(b"SQLite format 3\x00")
    with runner.hold("summary"):
        response = client.post(f"{BASE}/settings/backup", headers=OWN)
        assert response.status_code == 422
        assert _warnings(_card(response.get_data(as_text=True))) == [HELD]
        assert not (inst.home / "backup-tmp").exists()
        # The upload of a preview being shown in another tab is neither replaced nor removed.
        for response in (_upload(client, b"other"),
                         client.post(f"{BASE}/settings/restore/confirm", headers=OWN),
                         client.post(f"{BASE}/settings/restore/cancel", headers=OWN)):
            assert response.status_code == 422
            assert _warnings(_card(response.get_data(as_text=True))) == [HELD]
            assert upload.read_bytes() == b"SQLite format 3\x00"
    assert runner.current() is None


def test_a_copy_left_by_an_earlier_app_is_removed_when_the_app_starts(inst):
    # An app that ended mid-download leaves its copy of the SSOT, chats deleted since included;
    # launcher.serve removes it before it serves (tests/test_app_launcher.py).
    stale = inst.home / "backup-tmp" / "0123abcd.db"
    stale.parent.mkdir()
    stale.write_bytes(b"SQLite format 3\x00")
    remove_ssot_copies(inst)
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
    upload = form(card, "/settings/restore")
    assert upload["method"] == "post" and upload["enctype"] == "multipart/form-data"
    file = upload.one("input[type=file][name=file]")
    assert file.has("required") and not disabled(file)
    assert not disabled(upload.one("button", text="Hochladen"))
    assert "höchstens 512 MB" in card.text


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
    page = parse(response.get_data(as_text=True))
    preview = page.one("[data-card=preview] pre").raw_text
    assert "backup: chats=2 " in preview
    assert "current: chats=3 " in preview
    assert f"only in the current database: 1 chats ({new})" in preview
    assert "re-run with --yes" not in page.text
    assert any(text.startswith(CONFIRM_TEXT) for text in _warnings(page))
    # The button sends nothing but itself: the upload is the one in restore/.
    confirm = form(page, "/settings/restore/confirm")
    assert confirm["method"] == "post" and fields(confirm) == {}
    assert confirm.one("button").text == "Endgültig wiederherstellen"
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
    assert _opened(card)
    [refusal] = _warnings(card)
    assert refusal.startswith("restore failed:")
    assert not (inst.home / "restore" / "upload.db").exists()
    assert len(_chats(inst.home / "spine.db")) == 2


def test_restore_without_a_file_is_refused(client, inst):
    response = client.post(f"{BASE}/settings/restore", data={},
                           content_type="multipart/form-data", headers=OWN)
    assert response.status_code == 422
    assert _warnings(_card(response.get_data(as_text=True))) == ["Bitte eine Datei wählen."]


def test_confirm_without_an_upload_is_refused(client, inst, runner):
    response = client.post(f"{BASE}/settings/restore/confirm", headers=OWN)
    assert response.status_code == 422
    [refusal] = _warnings(_card(response.get_data(as_text=True)))
    assert "noch einmal hochladen" in refusal
    assert runner.current() is None


def test_too_large_upload_shows_on_the_backup_card(app, client, inst):     # Review Focus 5
    app.config["MAX_CONTENT_LENGTH"] = 10
    response = _upload(client, b"SQLite format 3\x00" + b"x" * 100)
    assert response.status_code == 413
    page = response.get_data(as_text=True)
    card = _card(page)
    assert _opened(card)
    [refusal] = _warnings(card)
    assert refusal.startswith("Die Datei ist zu groß: Die App nimmt höchstens 10 Bytes an.")
    assert parse(page).text.count("Die Datei ist zu groß") == 1   # not at the sources as well
    assert not (inst.home / "restore").exists()


def test_restore_locked_while_a_job_runs(client, inst, running_job):
    upload_form = form(_card(_page(client)), "/settings/restore")
    assert disabled(upload_form.one("input[type=file][name=file]"))
    assert disabled(upload_form.one("button", text="Hochladen"))
    response = _upload(client, b"SQLite format 3\x00")
    assert response.status_code == 422
    assert _warnings(_card(response.get_data(as_text=True))) == ["Es läuft schon ein Lauf."]
    assert not (inst.home / "restore").exists()
    # A preview shown before the job started: its confirmation is refused, the upload goes.
    upload = inst.home / "restore" / "upload.db"
    upload.parent.mkdir()
    upload.write_bytes(b"SQLite format 3\x00")
    response = client.post(f"{BASE}/settings/restore/confirm", headers=OWN)
    assert response.status_code == 422
    assert _warnings(_card(response.get_data(as_text=True))) == ["Es läuft schon ein Lauf."]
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
    wait_until(lambda: "waiting" in job.tail(100))
    response = client.post(f"{BASE}/settings/restore/confirm", headers=OWN)
    assert response.status_code == 422
    assert _warnings(_card(response.get_data(as_text=True))) == ["Es läuft schon ein Lauf."]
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
    [refusal] = _warnings(_card(page))
    assert refusal.startswith("Die Datei ist zu groß")
    assert parse(page).text.count("Die Datei ist zu groß") == 1


def test_an_upload_left_by_an_earlier_app_is_removed_when_the_app_starts(inst):
    stale = inst.home / "restore" / "upload.db"
    stale.parent.mkdir()
    stale.write_bytes(b"SQLite format 3\x00")
    remove_ssot_copies(inst)
    assert not stale.parent.exists()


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
    assert response.headers["Location"].endswith("/settings/daten?open=backup#backup")
    assert not upload.exists()
    assert _opened(_card(_page(client, open="backup")))
    # Nothing to remove (a second click, say): the same way back.
    assert client.post(f"{BASE}/settings/restore/cancel", headers=OWN).status_code == 303


def test_the_preview_cancels_by_a_post(core_client, inst):
    response = _upload(core_client, _download(core_client))
    assert response.status_code == 200
    cancel = form(parse(response.get_data(as_text=True)), "/settings/restore/cancel")
    assert cancel["method"] == "post" and fields(cancel) == {}
    assert cancel.one("button").text == "Abbrechen"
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
    assert _warnings(_card(response.get_data(as_text=True))) == ["Es läuft schon ein Lauf."]
    assert upload.exists()
