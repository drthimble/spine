"""spine_app: the card "Sicherung" of the settings page. "Herunterladen" runs `spine backup --only
<the ticked parts>` (the real core, waited for in the request) into a temp file of the instance
and sends that file as the download spine-<date>.zip; the temp file is gone afterwards.
"Hochladen" takes a backup zip into restore/upload.zip, shows the preview of `spine restore` (the
real core) and "Endgültig wiederherstellen" runs `spine restore --yes` as a job of the real core
(core_runner); the upload is gone after the job, after a refusal and when the app starts. Locked
while a job runs (the jobs of `runner` run tests/app_fake_spine.py in place of `python -m
spine`)."""
import io
import json
import shutil
import sqlite3
import zipfile
from datetime import date
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")
pytest.importorskip("tomlkit")

from spine.log import EventLog                                  # noqa: E402
from spine_app.actions import Runner, one_step                  # noqa: E402
from spine_app.instance import open_instance, remove_ssot_copies  # noqa: E402
from spine_app.web import create_app                            # noqa: E402
from spine_app.web.settings.data import upload_fingerprint     # noqa: E402
from tests.helpers import ingest_copy                           # noqa: E402
from tests.wiki_helpers import init_repo                        # noqa: E402
from tests.app_helpers import (BASE, OWN, PORT, TIMEOUT, app, client,  # noqa: E402,F401
                               in_english, in_german, log_in, runner, secret, settings_raw,
                               strict, wait_until)
from tests.app_html import (Node, disabled, english_page, fields, form, is_open,  # noqa: E402
                            notes, parse)

FIX = Path(__file__).parent / "fixtures" / "perplexity"
ING = "2026-06-06T00:00:00+00:00"
SOURCE = 'db = "spine.db"\n[[knowledge]]\npath = "chats"\nformat = "claude-chat"\n'
HELD = ("Gerade läuft eine andere kurze Aktion, etwa eine Sicherung oder eine Vorschau; bitte "
        "gleich noch einmal versuchen.")
SAVED_TEXT = ("Sichert die gewählten Teile in ein Zip. Nicht dabei: Schlüssel, andere Wikis und "
              "Rohdaten.")
HOME = ('\n[[sink]]\nname = "home"\nprovider = "wiki"\nrepo = "wikis/home"\nhome = true\n'
        'maintain_pages = false\n')
NO_HOME_WIKI = "Es gibt kein Home-Wiki (ein Wiki-Ziel mit home = true oder das einzige)"
CONFIG_HINT = ("Nur mit Konfiguration enthält die Sicherung keine Chats und lässt sich als Vorlage "
               "weitergeben.")
# What the browser sends of the card's ticks in `inst` (no home wiki: its tick is greyed).
SHOWN = ["db", "config"]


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
    response = client.get(f"{BASE}/settings/data", query_string=query)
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
def home(inst):
    """`inst` with a home wiki (no forge) whose working copy holds one file git sees."""
    inst.config_path.write_text(SOURCE + HOME, encoding="utf-8")
    repo = init_repo(inst.home / "wikis" / "home")
    (repo / "note.md").write_text("# Note\n", encoding="utf-8")
    return repo


def _ticks(card: Node) -> dict[str, Node]:
    """The ticks of the card's download form, by the part they choose."""
    return {box["value"]: box
            for box in form(card, "/settings/backup").all("input[type=checkbox][name=parts]")}


def _zip(data: bytes) -> tuple[set[str], dict]:
    """The names in the backup zip `data` and its stamp (backup.json)."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return set(zf.namelist()), json.loads(zf.read("backup.json"))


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
    page = _page(client)
    assert parse(page).one("[data-part=data] > [data-help]").text == (
        "Hier sicherst du Datenbank, Home-Wiki und Konfiguration und stellst sie wieder her, und "
        "hier steht, wo die Instanz ihre Dateien hat.")
    card = _card(page)
    assert card.one("h3").text == "Sicherung"
    assert card.one("[data-state]").text == "Datenbank, Home-Wiki und Konfiguration"
    assert SAVED_TEXT in card.text
    download = form(card, "/settings/backup")
    assert download["method"] == "post"
    ticks = _ticks(card)
    assert list(ticks) == ["db", "wiki", "config"]
    # Each part there is ticked; the greyed home wiki (`inst` has none) is not.
    assert [part for part, box in ticks.items() if box.has("checked")] == SHOWN
    assert [box.closest("label").text for box in ticks.values()] == [
        "Datenbank (SSOT)", "Home-Wiki", "Konfiguration (spine.toml)"]
    assert CONFIG_HINT in download.text
    assert fields(download) == {"parts": SHOWN}
    button = download.one("button")
    assert button.text == "Herunterladen" and not disabled(button)


def test_wiki_tick_is_greyed_without_a_home_wiki(client, inst):
    # The core's reason (backup_home) stands under the greyed tick, in the page's language.
    card = _card(_page(client))
    ticks = _ticks(card)
    assert disabled(ticks["wiki"]) and not ticks["wiki"].has("checked")
    assert not disabled(ticks["db"]) and not disabled(ticks["config"])
    assert NO_HOME_WIKI in form(card, "/settings/backup").text
    page = english_page(in_english(client).get(f"{BASE}/settings/data"))
    download = form(page.one("[data-card=backup]"), "/settings/backup")
    assert "there is no home wiki (a wiki sink with home = true, or the only one)" \
        in download.text


def test_wiki_tick_is_open_with_a_home_wiki(client, inst, home):
    card = _card(_page(client))
    wiki = _ticks(card)["wiki"]
    assert wiki.has("checked") and not disabled(wiki)
    assert NO_HOME_WIKI not in card.text
    assert fields(form(card, "/settings/backup")) == {"parts": ["db", "wiki", "config"]}


def test_the_card_opens_when_the_address_names_it(client):
    assert _opened(_card(_page(client, open="backup")))
    assert not _opened(_card(_page(client)))


# --- downloading --------------------------------------------------------------------------------

def test_download_is_a_zip_of_the_ticked_parts_with_the_ssot(client, inst, home, tmp_path):
    response = client.post(f"{BASE}/settings/backup", data={"parts": ["db", "wiki", "config"]},
                           headers=OWN)
    assert response.status_code == 200
    assert response.headers["Content-Disposition"] == (
        f"attachment; filename=spine-{date.today():%Y-%m-%d}.zip")
    data = response.get_data()
    response.close()
    names, stamp = _zip(data)
    assert stamp["parts"] == ["db", "wiki", "config"]
    assert {"spine.db", "home/note.md", "config/spine.toml"} <= names
    got = tmp_path / "got.db"
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        got.write_bytes(zf.read("spine.db"))
    assert len(_chats(got)) == 2
    assert _events(got) == _events(inst.home / "spine.db")
    assert list((inst.home / "backup-tmp").iterdir()) == []


def test_download_is_a_zip_with_the_ticked_parts(client, inst):
    response = client.post(f"{BASE}/settings/backup", data={"parts": ["config"]}, headers=OWN)
    assert response.status_code == 200
    data = response.get_data()
    response.close()
    names, stamp = _zip(data)
    assert stamp["parts"] == ["config"]
    assert "spine.db" not in names and "config/spine.toml" in names
    assert not any(name.startswith("home/") for name in names)
    assert list((inst.home / "backup-tmp").iterdir()) == []


def test_download_without_a_tick_is_refused(client, inst):
    for data in ({}, {"parts": []}):
        response = client.post(f"{BASE}/settings/backup", data=data, headers=OWN)
        assert response.status_code == 422
        card = _card(response.get_data(as_text=True))
        assert _opened(card)
        assert _warnings(card) == ["Kein Teil gewählt."]
    assert not (inst.home / "backup-tmp").exists()
    response = in_english(client).post(f"{BASE}/settings/backup", headers=OWN)
    assert _warnings(english_page(response, 422).one("[data-card=backup]")) == [
        "No part chosen."]


def test_an_unknown_part_is_refused(client, inst):
    # A part the card does not offer is no tick left out quietly: it is refused.
    response = client.post(f"{BASE}/settings/backup", data={"parts": ["db", "raw"]},
                           headers=OWN)
    assert response.status_code == 422
    [refusal] = _warnings(_card(response.get_data(as_text=True)))
    assert refusal == UNKNOWN_PART
    assert not (inst.home / "backup-tmp").exists()


def test_a_failed_backup_shows_the_core_message_on_the_card(client, inst):
    # The core's refusal (`backup failed: no database at …`, coded) in the page's language.
    db = inst.home / "spine.db"
    db.unlink()
    response = client.post(f"{BASE}/settings/backup", data={"parts": SHOWN}, headers=OWN)
    body = response.get_data()
    response.close()                        # a download sent after all leaves no file open
    assert response.status_code == 422
    card = _card(body.decode("utf-8"))
    assert _opened(card)
    [refusal] = _warnings(card)
    assert refusal == f"Unter {db} liegt keine Datenbank"
    assert list((inst.home / "backup-tmp").iterdir()) == []
    response = in_english(client).post(f"{BASE}/settings/backup", data={"parts": SHOWN},
                                       headers=OWN)
    assert _warnings(english_page(response, 422).one("[data-card=backup]")) == [
        f"no database at {db}"]


def test_download_locked_while_a_job_runs(client, inst, running_job):
    card = _card(_page(client))
    download = form(card, "/settings/backup")
    assert disabled(download.one("button", text="Herunterladen"))
    assert all(disabled(box) for box in _ticks(card).values())
    response = client.post(f"{BASE}/settings/backup", data={"parts": SHOWN}, headers=OWN)
    assert response.status_code == 422
    card = _card(response.get_data(as_text=True))
    assert _warnings(card) == ["Es läuft schon ein Lauf."]
    assert not (inst.home / "backup-tmp").exists()


def test_a_job_started_while_the_download_is_made_is_refused(client, inst, runner,
                                                              monkeypatch):
    """The download holds the runner (Runner.hold) from its check to its copy: a job started
    meanwhile (from another tab) is refused, and none runs beside it."""
    from spine_app.web.settings import data
    real, refused = data.run_spine, []

    def run_spine(*args, **kwargs):
        refused.append(client.post(f"{BASE}/update", headers=OWN))
        return real(*args, **kwargs)

    monkeypatch.setattr(data, "run_spine", run_spine)
    assert _download(client).startswith(b"PK\x03\x04")
    [response] = refused
    assert response.status_code == 303 and response.headers["Location"] == "/?error=held"
    assert runner.current() is None
    page = client.get(f"{BASE}/?error=held", follow_redirects=True)
    assert HELD in _warnings(parse(page.get_data(as_text=True)))
    # Once the download is made, a job starts again.
    assert client.post(f"{BASE}/update", headers=OWN).headers["Location"] == "/"
    assert runner.current().wait(TIMEOUT)


def test_a_job_started_while_the_restore_preview_is_made_is_refused(client, inst, runner,
                                                                    monkeypatch):
    """The upload of a backup holds the runner up to its preview: a job started meanwhile is
    refused (it could be a restore of the file being written)."""
    from spine_app.web.settings import data
    backup = _download(client)
    real, refused = data.run_spine, []

    def run_spine(*args, **kwargs):
        refused.append(client.post(f"{BASE}/update", headers=OWN))
        return real(*args, **kwargs)

    monkeypatch.setattr(data, "run_spine", run_spine)
    assert _upload(client, backup).status_code == 200
    [response] = refused
    assert response.status_code == 303 and response.headers["Location"] == "/?error=held"
    assert runner.current() is None


def test_backup_and_restore_refused_while_another_action_holds_the_runner(client, inst, runner):
    upload = inst.home / "restore" / "upload.zip"
    upload.parent.mkdir()
    upload.write_bytes(b"SQLite format 3\x00")
    with runner.hold("summary"):
        response = client.post(f"{BASE}/settings/backup", data={"parts": SHOWN}, headers=OWN)
        assert response.status_code == 422
        assert _warnings(_card(response.get_data(as_text=True))) == [HELD]
        assert not (inst.home / "backup-tmp").exists()
        # The upload of a preview being shown in another tab is neither replaced nor removed.
        for response in (_upload(client, b"other"),
                         _confirm(client, upload),
                         client.post(f"{BASE}/settings/restore/cancel", headers=OWN)):
            assert response.status_code == 422
            assert _warnings(_card(response.get_data(as_text=True))) == [HELD]
            assert upload.read_bytes() == b"SQLite format 3\x00"
    assert runner.current() is None


def test_a_copy_left_by_an_earlier_app_is_removed_when_the_app_starts(inst):
    # An app that ended mid-download leaves its copy of the SSOT, chats deleted since included;
    # launcher.serve removes it before it serves (tests/test_app_launcher.py).
    stale = inst.home / "backup-tmp" / "0123abcd.zip"
    stale.parent.mkdir()
    stale.write_bytes(b"SQLite format 3\x00")
    remove_ssot_copies(inst)
    assert not stale.exists()


def test_download_needs_the_own_origin(client, inst):
    for headers in ({}, {"Origin": "http://evil.example"}):
        assert client.post(f"{BASE}/settings/backup", data={"parts": SHOWN},
                           headers=headers).status_code == 403
    assert not (inst.home / "backup-tmp").exists()


# --- restoring ----------------------------------------------------------------------------------

THIRD = Path(__file__).parent / "fixtures" / "chatgpt" / "linear.json"
CONFIRM_TEXT = "Was ersetzt wird, bleibt daneben als ….before-restore liegen (nur das letzte)."
NOT_IN_BACKUP = "nicht in der Sicherung"
MISSING_DB = ("Was seit der Sicherung eingelesen wurde, fehlt danach in der SSOT; der nächste Lauf "
              "liest es wieder ein, soweit die Quelldateien noch da sind. Freigaben seit der "
              "Sicherung fehlen ebenso: Diese Chats werden wieder gefragt.")
MISSING_WIKI = ("Chat-Dateien von Chats, die seit der Sicherung eingelesen wurden, fehlen danach "
                "im Home-Wiki, bis der nächste Lauf sie schreibt.")
UNKNOWN_PART = "Unbekannter Teil 'raw' (die Teile: db, wiki, config)"
UPDATE = "Vorschau aktualisieren"


@pytest.fixture
def core_runner(inst):
    """A runner of the real core (`python -m spine`): the restore job replaces spine.db."""
    runner = Runner(inst.config_path, inst.logs_dir)
    yield runner
    runner.shutdown()


@pytest.fixture
def core_client(inst, secret, core_runner):
    app = strict(create_app(inst, secret=secret, port=PORT, shutdown=lambda: None,
                            runner=core_runner))
    return log_in(app.test_client(), secret)


def _upload(client, content: bytes, name: str = "spine-2026-11-17.zip"):
    return client.post(f"{BASE}/settings/restore",
                       data={"file": (io.BytesIO(content), name)},
                       content_type="multipart/form-data", headers=OWN)


def _confirm(client, upload: Path, parts=SHOWN):
    """"Endgültig wiederherstellen" of a preview of `upload` as it is now, of the `parts`."""
    return client.post(f"{BASE}/settings/restore/confirm",
                       data={"fingerprint": upload_fingerprint(upload), "parts": list(parts)},
                       headers=OWN)


def _repreview(client, upload: Path, parts):
    """"Vorschau aktualisieren" of the preview of `upload` as it is now, with the ticks `parts`."""
    return client.post(f"{BASE}/settings/restore/preview",
                       data={"fingerprint": upload_fingerprint(upload), "parts": list(parts)},
                       headers=OWN)


def _restore_ticks(page: Node) -> dict[str, Node]:
    """The ticks of the preview's form, by the part they choose."""
    return {box["value"]: box for box in
            form(page, "/settings/restore/preview").all("input[type=checkbox][name=parts]")}


def _ticked(page: Node) -> list[str]:
    return [part for part, box in _restore_ticks(page).items()
            if box.has("checked") and not disabled(box)]


def _zip_of(path: Path, *, db: Path | None = None, config: str | None = None) -> Path:
    """A backup zip at `path` made by the core's writer: the database `db`, a spine.toml with
    the text `config`."""
    from spine.backup_zip import write_backup_zip
    toml = None
    if config is not None:
        toml = path.parent / "zip-spine.toml"
        toml.write_text(config, encoding="utf-8")
    write_backup_zip(path, created="2026-11-19T00:00:00+00:00", db_file=db, wiki=(),
                     config=[("spine.toml", toml)] if toml is not None else ())
    return path


def _download(client, parts=SHOWN) -> bytes:
    """The download of the card with the ticks `parts` (by default what `inst` shows ticked)."""
    response = client.post(f"{BASE}/settings/backup", data={"parts": list(parts)}, headers=OWN)
    assert response.status_code == 200
    data = response.get_data()
    response.close()
    return data


def test_the_card_offers_the_restore(client):
    card = _card(_page(client))
    upload = form(card, "/settings/restore")
    assert upload["method"] == "post" and upload["enctype"] == "multipart/form-data"
    file = upload.one("input[type=file][name=file]")
    assert file.has("required") and not disabled(file) and file["accept"] == ".zip"
    assert not disabled(upload.one("button", text="Hochladen"))
    assert "höchstens 512 MB" in card.text
    assert "Ersetzt die gewählten Teile durch eine Sicherung. Vorher zeigt die App, was sich " \
        "ändert." in card.text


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
    assert "re-run with --yes" not in page.text and "spine-message" not in page.text
    assert "--- db ---" in preview and "--- config ---" in preview
    assert any(text.startswith(CONFIRM_TEXT) for text in _warnings(page))
    # The button sends the fingerprint of the upload it previewed, the one in restore/, and the
    # parts it previewed.
    confirm = form(page, "/settings/restore/confirm")
    upload = inst.home / "restore" / "upload.zip"
    assert confirm["method"] == "post"
    assert fields(confirm) == {"fingerprint": upload_fingerprint(upload), "parts": SHOWN}
    assert confirm.one("button").text == "Endgültig wiederherstellen"
    assert upload.read_bytes() == backup
    assert _chats(db) == before | {new}         # the preview changes nothing

    response = core_client.post(f"{BASE}/settings/restore/confirm", data=fields(confirm),
                                headers=OWN)
    assert response.status_code == 303
    job = core_runner.current()
    assert job.title == "Wiederherstellen"
    assert job.wait(TIMEOUT)
    assert job.rc == 0, job.tail(50)
    assert [step.argv for step in job.steps] == [
        ("restore", str(upload), "--only", "db,config", "--yes")]
    assert _chats(db) == before
    assert new in _chats(inst.home / "spine.db.before-restore")
    assert not upload.exists()


def test_upload_takes_a_zip_and_shows_ticks_for_its_parts(client, inst):
    response = _upload(client, _download(client))
    assert response.status_code == 200
    page = parse(response.get_data(as_text=True))
    upload = inst.home / "restore" / "upload.zip"
    ticks = _restore_ticks(page)
    assert list(ticks) == ["db", "wiki", "config"]
    assert [box.closest("label").text for box in ticks.values()] == [
        "Datenbank (SSOT)", "Home-Wiki", "Konfiguration (spine.toml)"]
    assert all(box.has("data-repreview") for box in ticks.values())
    # The parts of the stamp, ticked as previewed; the home wiki is not in the zip.
    assert _ticked(page) == SHOWN
    assert disabled(ticks["wiki"]) and not ticks["wiki"].has("checked")
    repreview = form(page, "/settings/restore/preview")
    assert NOT_IN_BACKUP in repreview.text
    assert repreview["method"] == "post"
    assert fields(repreview) == {"fingerprint": upload_fingerprint(upload), "parts": SHOWN}
    assert repreview.one("button").text == UPDATE
    assert "parts: db, config" in page.one("[data-card=preview] pre").raw_text


def test_parts_not_in_the_backup_are_greyed(client, inst):
    response = _upload(client, _download(client, ["config"]))
    assert response.status_code == 200
    page = parse(response.get_data(as_text=True))
    ticks = _restore_ticks(page)
    assert disabled(ticks["db"]) and disabled(ticks["wiki"]) and not disabled(ticks["config"])
    assert _ticked(page) == ["config"]
    assert form(page, "/settings/restore/preview").text.count(NOT_IN_BACKUP) == 2
    assert fields(form(page, "/settings/restore/confirm"))["parts"] == "config"


def test_repreview_runs_the_preview_with_the_ticked_parts(client, inst, monkeypatch):
    from spine_app.web.settings import data
    assert _upload(client, _download(client)).status_code == 200
    upload = inst.home / "restore" / "upload.zip"
    real, argvs = data.run_spine, []

    def run_spine(config_path, argv, **kwargs):
        argvs.append(tuple(argv))
        return real(config_path, argv, **kwargs)

    monkeypatch.setattr(data, "run_spine", run_spine)
    response = _repreview(client, upload, ["db"])
    assert response.status_code == 200
    assert argvs == [("restore", str(upload), "--only", "db")]
    page = parse(response.get_data(as_text=True))
    preview = page.one("[data-card=preview] pre").raw_text
    assert "not chosen: config" in preview and "--- config ---" not in preview
    # The ticks as previewed: config is in the backup, so it can be ticked again.
    assert _ticked(page) == ["db"]
    assert not disabled(_restore_ticks(page)["config"])
    assert fields(form(page, "/settings/restore/confirm")) == {
        "fingerprint": upload_fingerprint(upload), "parts": "db"}
    assert upload.exists()


def test_repreview_without_a_tick_shows_no_confirmation(client, inst):
    assert _upload(client, _download(client)).status_code == 200
    upload = inst.home / "restore" / "upload.zip"
    response = _repreview(client, upload, [])
    assert response.status_code == 422
    page = parse(response.get_data(as_text=True))
    assert "Kein Teil gewählt." in _warnings(page)
    assert _ticked(page) == []
    assert not page.all('form[action="/settings/restore/confirm"]')
    assert form(page, "/settings/restore/cancel")
    assert upload.exists()


def test_a_refused_part_can_be_unticked(client, inst, tmp_path):
    """A part the core refuses (here a spine.toml that is no valid configuration here) leaves
    the preview's page with the refusal and the ticks, no confirmation: without that part the
    preview shows, and the rest can be restored."""
    backup = _zip_of(tmp_path / "b.zip", db=inst.home / "spine.db", config="db = 1\n")
    response = _upload(client, backup.read_bytes())
    assert response.status_code == 422
    page = parse(response.get_data(as_text=True))
    # The core's line holds two codes (config_invalid and the config's own), so it stands as the
    # core wrote it.
    assert _warnings(page) == ["restore failed: the backup's spine.toml is no valid config here: "
                               "`db` must be a non-empty string"]
    assert not page.all('form[action="/settings/restore/confirm"]')
    assert _ticked(page) == SHOWN
    upload = inst.home / "restore" / "upload.zip"
    assert upload.exists()
    response = _repreview(client, upload, ["db"])
    assert response.status_code == 200
    page = parse(response.get_data(as_text=True))
    assert fields(form(page, "/settings/restore/confirm"))["parts"] == "db"


def _notes(page: Node) -> list[str]:
    """The paragraphs of the preview's warning (what is replaced, what is missing after)."""
    return [p.text for note in page.all(".note.warn") for p in note.all("p")]


def test_the_missing_notes_follow_the_previewed_parts(client, inst, home):
    """What is missing after the restore: the SSOT's imports and approvals with the part db, the
    home wiki's chat files with the part wiki, neither with the config alone."""
    assert _upload(client, _download(client, ["db", "wiki", "config"])).status_code == 200
    upload = inst.home / "restore" / "upload.zip"
    for parts, missing in ((["db", "wiki", "config"], [MISSING_DB, MISSING_WIKI]),
                           (["db"], [MISSING_DB]), (["wiki"], [MISSING_WIKI]),
                           (["config"], [])):
        response = _repreview(client, upload, parts)
        assert response.status_code == 200, parts
        assert _notes(parse(response.get_data(as_text=True))) == [CONFIRM_TEXT, *missing], parts


def test_a_repreview_while_another_preview_holds_the_runner_stays_on_the_page(client, inst,
                                                                               runner):
    """Two ticks changed in a row: the second preview finds the first holding the runner. The
    page stays (its ticks as sent, the note to try again, no "Restore now"), so the upload can
    still be previewed without uploading it again."""
    assert _upload(client, _download(client)).status_code == 200
    upload = inst.home / "restore" / "upload.zip"
    fingerprint = upload_fingerprint(upload)
    with runner.hold("restore preview"):
        response = _repreview(client, upload, ["db"])
    assert response.status_code == 422
    page = parse(response.get_data(as_text=True))
    assert HELD in _warnings(page)
    assert _ticked(page) == ["db"] and not disabled(_restore_ticks(page)["config"])
    assert fields(form(page, "/settings/restore/preview")) == {
        "fingerprint": fingerprint, "parts": "db"}
    assert not page.all('form[action="/settings/restore/confirm"]')
    assert upload.exists()
    # Once the runner is free, the same form shows the preview.
    response = _repreview(client, upload, ["db"])
    assert response.status_code == 200
    assert fields(form(parse(response.get_data(as_text=True)),
                       "/settings/restore/confirm"))["parts"] == "db"


def test_a_part_the_page_does_not_offer_is_refused(client, inst, runner):
    # Fail loud: an unknown part is refused, not filtered out.
    assert _upload(client, _download(client)).status_code == 200
    upload = inst.home / "restore" / "upload.zip"
    for response in (_repreview(client, upload, ["db", "raw"]),
                     _confirm(client, upload, ["db", "raw"])):
        assert response.status_code == 422
        assert _warnings(_card(response.get_data(as_text=True))) == [UNKNOWN_PART]
        assert upload.exists()
    assert runner.current() is None


def test_a_stale_repreview_is_refused(client, inst):
    assert _upload(client, _download(client)).status_code == 200
    upload = inst.home / "restore" / "upload.zip"
    response = client.post(f"{BASE}/settings/restore/preview",
                           data={"fingerprint": "0-0", "parts": ["db"]}, headers=OWN)
    assert response.status_code == 422
    card = _card(response.get_data(as_text=True))
    assert _opened(card) and _warnings(card) == [STALE_PREVIEW]
    assert upload.exists()
    upload.unlink()
    response = _repreview(client, upload, ["db"])
    assert response.status_code == 422
    [refusal] = _warnings(_card(response.get_data(as_text=True)))
    assert "noch einmal hochladen" in refusal


def test_repreview_locked_while_a_job_runs(client, inst, running_job):
    upload = inst.home / "restore" / "upload.zip"
    upload.parent.mkdir()
    upload.write_bytes(b"PK of a preview")
    response = _repreview(client, upload, ["db"])
    assert response.status_code == 422
    assert _warnings(_card(response.get_data(as_text=True))) == ["Es läuft schon ein Lauf."]
    assert upload.read_bytes() == b"PK of a preview"


def test_confirm_restores_exactly_the_previewed_parts(client, inst, runner):
    upload = inst.home / "restore" / "upload.zip"
    upload.parent.mkdir()
    upload.write_bytes(b"PK of a preview")
    response = _confirm(client, upload, ["config"])
    assert response.status_code == 303
    job = runner.current()
    assert job.wait(TIMEOUT)
    assert [step.argv for step in job.steps] == [
        ("restore", str(upload), "--only", "config", "--yes")]
    assert not upload.exists()


def test_confirm_without_parts_is_refused(client, inst, runner):
    upload = inst.home / "restore" / "upload.zip"
    upload.parent.mkdir()
    upload.write_bytes(b"PK of a preview")
    response = _confirm(client, upload, [])
    assert response.status_code == 422
    card = _card(response.get_data(as_text=True))
    assert _opened(card) and _warnings(card) == ["Kein Teil gewählt."]
    assert runner.current() is None
    assert upload.exists()


HINDSIGHT = ('\n[[sink]]\nname = "main"\nprovider = "hindsight"\nbase_url = "http://h:1"\n'
             'bank = "main"\napi_key_file = "secrets/hindsight-main-key"\n')


def test_settings_show_the_core_complaint_after_a_config_restore(core_client, inst,
                                                                  core_runner):
    """The app reads spine.toml at every request: once a config is restored, the settings
    show what the core finds missing in it (here the key of a sink)."""
    inst.config_path.write_text(SOURCE + HINDSIGHT, encoding="utf-8")
    backup = _download(core_client, ["config"])
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    state = "[data-card=hindsight] [data-state]"
    assert parse(settings_raw(core_client, parts=("sinks",))).one(state).text == "keine"
    response = _upload(core_client, backup)
    assert response.status_code == 200
    confirm = fields(form(parse(response.get_data(as_text=True)), "/settings/restore/confirm"))
    assert confirm["parts"] == "config"
    assert core_client.post(f"{BASE}/settings/restore/confirm", data=confirm,
                            headers=OWN).status_code == 303
    job = core_runner.current()
    assert job.wait(TIMEOUT) and job.rc == 0, job.tail(50)
    page = parse(settings_raw(core_client, parts=("sinks",)))
    assert page.one(state).text == "1 Bank · Schlüssel nicht gesetzt"


def test_restored_home_wiki_is_found_by_ensure_home_wiki(inst, home):
    """A restored config names a home wiki whose working copy is gone: the restore makes it
    (the part wiki), and the app's next start (ensure_home_wiki) finds it there: no second
    repository, no error."""
    from spine.cli import main
    from spine_app.home_wiki import ensure_home_wiki
    from tests.app_helpers import FAKE
    from tests.wiki_helpers import commits
    (inst.home / "areas.txt").write_text("ai\n", encoding="utf-8")
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write('\n[enrich]\nbase_url = "http://x"\nmodel = "m"\nareas = "areas.txt"\n')
    out = inst.home / "b.zip"
    config = str(inst.config_path)
    assert main(["backup", str(out), "--config", config]) == 0
    shutil.rmtree(home)
    assert main(["restore", str(out), "--yes", "--config", config]) == 0
    assert (home / "note.md").read_text(encoding="utf-8") == "# Note\n"
    assert ensure_home_wiki(inst.config_path, command=FAKE) is None
    assert [path.parent for path in inst.home.rglob(".git")] == [home]
    assert commits(home)


STALE_PREVIEW = ("Nicht wiederhergestellt: Diese Vorschau ist veraltet, inzwischen wurde eine "
                 "andere Sicherung hochgeladen. Bitte deren Vorschau ansehen oder die Datei noch "
                 "einmal hochladen.")


def test_a_confirmation_restores_only_the_upload_it_previewed(client, inst, runner):
    """Tab A shows the preview of one upload, tab B uploads another (the same file, replaced):
    A's "Endgültig wiederherstellen" is refused and leaves B's upload for B's preview. So is a
    confirmation without the fingerprint of its preview."""
    response = _upload(client, _download(client))
    assert response.status_code == 200
    previewed = fields(form(parse(response.get_data(as_text=True)), "/settings/restore/confirm"))
    upload = inst.home / "restore" / "upload.zip"
    upload.write_bytes(b"SQLite format 3\x00 of tab B")
    for data in (previewed, {}, {"fingerprint": ""}):
        response = client.post(f"{BASE}/settings/restore/confirm", data=data, headers=OWN)
        assert response.status_code == 422
        card = _card(response.get_data(as_text=True))
        assert _opened(card) and _warnings(card) == [STALE_PREVIEW]
        assert upload.read_bytes() == b"SQLite format 3\x00 of tab B"
    assert runner.current() is None
    assert len(_chats(inst.home / "spine.db")) == 2


@pytest.mark.parametrize("kind", ["db", "jsonl"])
def test_a_bare_db_upload_is_refused_at_the_card(client, inst, kind):
    # A bare .db (the SSOT file itself) and any other file that is no zip.
    content = ((inst.home / "spine.db").read_bytes() if kind == "db"
               else b'{"document_id": "x"}\n')
    response = _upload(client, content, name="spine-2026-11-17.db")
    assert response.status_code == 422
    card = _card(response.get_data(as_text=True))
    assert _opened(card)
    [refusal] = _warnings(card)
    upload = inst.home / "restore" / "upload.zip"
    assert refusal == f"{upload} ist keine Spine-Sicherung (ein Zip von spine backup)"
    assert not upload.exists()
    assert len(_chats(inst.home / "spine.db")) == 2
    response = _upload(in_english(client), content, name="spine-2026-11-17.db")
    assert _warnings(english_page(response, 422).one("[data-card=backup]")) == [
        f"{upload} is no Spine backup (a zip made by spine backup)"]


def test_a_last_line_like_the_question_without_its_code_is_no_preview(client, inst,
                                                                       monkeypatch):
    """The restore preview is known by the code of the core's question, not by the text of the
    last line: an output that ends with that text but has no code is a refusal, the upload goes."""
    from spine_app.web.settings import data
    output = "backup: chats=2\nre-run with --yes to restore"
    monkeypatch.setattr(data, "run_spine", lambda *args, **kwargs: (2, output, []))
    response = _upload(client, b"SQLite format 3\x00")
    assert response.status_code == 422
    card = _card(response.get_data(as_text=True))
    assert _warnings(card) == [output.replace("\n", " ")]
    assert not card.all('form[action="/settings/restore/confirm"]')
    assert not (inst.home / "restore" / "upload.zip").exists()


def test_a_line_after_the_coded_question_is_no_preview(client, inst, monkeypatch):
    """A line after the question (a database error at the end of the run, say) makes the output
    no preview, although it holds the question's code: a refusal, the upload goes."""
    from spine.messages import Message
    from spine_app.web.settings import data
    output = ("backup: chats=2\nre-run with --yes to restore\n"
              "cannot use the database spine.db: database is locked")
    monkeypatch.setattr(data, "run_spine", lambda *args, **kwargs: (
        2, output, [Message("restore.ask", {})]))
    response = _upload(client, b"SQLite format 3\x00")
    assert response.status_code == 422
    card = _card(response.get_data(as_text=True))
    assert _warnings(card) == [output.replace("\n", " ")]
    assert not card.all('form[action="/settings/restore/confirm"]')
    assert not (inst.home / "restore" / "upload.zip").exists()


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
    upload = inst.home / "restore" / "upload.zip"
    upload.parent.mkdir()
    upload.write_bytes(b"SQLite format 3\x00")
    response = _confirm(client, upload)
    assert response.status_code == 422
    assert _warnings(_card(response.get_data(as_text=True))) == ["Es läuft schon ein Lauf."]
    assert not upload.exists()
    assert running_job.title == "Prüfen: Quellen"


def test_a_refused_confirmation_leaves_an_upload_another_action_writes(client, inst, runner,
                                                                       monkeypatch):
    """Refused as a job runs, the confirmation removes its upload under a hold: when the job
    ended meanwhile and another tab's upload holds the runner (it writes that file now), the
    file stays."""
    from spine_app.web.settings import data
    upload = inst.home / "restore" / "upload.zip"
    upload.parent.mkdir()
    upload.write_bytes(b"SQLite format 3\x00")
    monkeypatch.setattr(data, "start_job", lambda title, plan: "busy")
    with runner.hold("restore preview"):
        response = _confirm(client, upload)
    assert response.status_code == 422
    assert _warnings(_card(response.get_data(as_text=True))) == ["Es läuft schon ein Lauf."]
    assert upload.read_bytes() == b"SQLite format 3\x00"


def test_an_upload_a_refused_confirmation_cannot_remove_is_no_error(client, inst, runner,
                                                                    monkeypatch):
    # Windows: a file another process has open cannot be removed. The refusal stands, no 500.
    from spine_app.web.settings import data
    upload = inst.home / "restore" / "upload.zip"
    upload.parent.mkdir()
    upload.write_bytes(b"SQLite format 3\x00")
    monkeypatch.setattr(data, "start_job", lambda title, plan: "busy")
    real = Path.unlink

    def unlink(path, missing_ok=False):
        if path == upload:
            raise PermissionError(13, "in use")
        real(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    response = _confirm(client, upload)
    assert response.status_code == 422
    assert _warnings(_card(response.get_data(as_text=True))) == ["Es läuft schon ein Lauf."]
    assert upload.exists()


def test_a_second_confirm_keeps_the_upload_the_running_restore_reads(client, inst, runner):
    """A double click: the second POST finds the restore of the first running and leaves its
    upload alone (the job's plan removes it)."""
    (inst.home / "fake.json").write_text('[{"wait_for": "go"}]', encoding="utf-8")
    upload = inst.home / "restore" / "upload.zip"
    upload.parent.mkdir()
    upload.write_bytes(b"SQLite format 3\x00")
    assert _confirm(client, upload).status_code == 303
    job = runner.current()
    assert job.title == "Wiederherstellen"
    wait_until(lambda: "waiting" in job.tail(100))
    response = _confirm(client, upload)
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
    stale = inst.home / "restore" / "upload.zip"
    stale.parent.mkdir()
    stale.write_bytes(b"SQLite format 3\x00")
    remove_ssot_copies(inst)
    assert not stale.parent.exists()


def test_what_a_killed_restore_left_is_removed_when_the_app_starts(inst):
    # A restore job killed in its copy (SIGKILL after the 10 s of Cancel) leaves a copy of the
    # backup beside the SSOT, chats deleted since included.
    stale = [inst.home / "spine.db.restore-tmp", inst.home / "spine.db.restore-tmp-wal",
             inst.home / ".spine.db.restore-tmp.x1y2.tmp"]
    for path in stale:
        path.write_bytes(b"SQLite format 3\x00")
    unrelated = inst.home / ".spine.db.restore-tmp-old.x1y2.tmp"
    unrelated.write_text("unrelated", encoding="utf-8")
    remove_ssot_copies(inst)
    assert [p for p in stale if p.exists()] == []
    assert unrelated.read_text(encoding="utf-8") == "unrelated"
    assert (inst.home / "spine.db").exists()


def test_restore_needs_the_own_origin(client, inst):
    for headers in ({}, {"Origin": "http://evil.example"}):
        assert client.post(f"{BASE}/settings/restore", headers=headers).status_code == 403
        assert client.post(f"{BASE}/settings/restore/confirm", headers=headers).status_code == 403
        assert client.post(f"{BASE}/settings/restore/cancel", headers=headers).status_code == 403
        assert client.post(f"{BASE}/settings/restore/preview",
                           headers=headers).status_code == 403
    assert not (inst.home / "restore").exists()


def test_cancel_removes_the_upload_and_shows_the_card(client, inst):
    upload = inst.home / "restore" / "upload.zip"
    upload.parent.mkdir()
    upload.write_bytes(b"SQLite format 3\x00")
    response = client.post(f"{BASE}/settings/restore/cancel", headers=OWN)
    assert response.status_code == 303
    assert response.headers["Location"].endswith("/settings/data?open=backup#backup")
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
    assert (inst.home / "restore" / "upload.zip").exists()
    assert core_client.post(f"{BASE}/settings/restore/cancel", headers=OWN).status_code == 303
    assert not (inst.home / "restore" / "upload.zip").exists()


def test_cancel_removes_nothing_while_a_job_runs(client, inst, running_job):
    # The running job may be the restore that reads the upload.
    upload = inst.home / "restore" / "upload.zip"
    upload.parent.mkdir()
    upload.write_bytes(b"SQLite format 3\x00")
    response = client.post(f"{BASE}/settings/restore/cancel", headers=OWN)
    assert response.status_code == 422
    assert _warnings(_card(response.get_data(as_text=True))) == ["Es läuft schon ein Lauf."]
    assert upload.exists()


# --- in English ---------------------------------------------------------------------------------

def test_data_renders_in_english(client, inst):
    client = in_english(client)
    page = english_page(client.get(f"{BASE}/settings/data", query_string={"open": "backup"}))
    assert page.one("[data-part=data] > [data-help]").text == (
        "Here you back up and restore the database, the home wiki and the configuration, and see "
        "where the instance keeps its files.")
    card = page.one("[data-card=backup]")
    assert card.one("h3").text == "Backup"
    assert card.one("[data-state]").text == "database, home wiki and configuration"
    assert ("Saves the chosen parts in one zip. Not included: keys, other wikis and raw "
            "data.") in card.text
    download = form(card, "/settings/backup")
    assert [box.closest("label").text for box in _ticks(card).values()] == [
        "Database (SSOT)", "Home wiki", "Configuration (spine.toml)"]
    assert ("With the configuration alone the backup holds no chats and can be passed on as a "
            "template.") in download.text
    assert download.one("button").text == "Download"
    upload = form(card, "/settings/restore")
    assert upload.one("input[type=file]")["aria-label"] == "Backup to restore"
    assert upload.one("button").text == "Upload"
    assert "Restore" in [row.text for row in card.all(".t")]
    assert "Replaces the chosen parts with a backup. The app first shows you what will change." \
        in card.text
    assert [p.text for p in card.one("[data-help]").all("p")] == [
        "The file is called spine-<date>.zip. With the database or the home wiki it holds every "
        "chat word for word; keep it safe.",
        "The app accepts backups of up to 512 MB. Restore a larger one in the terminal: "
        "spine restore <file>."]
    instance = page.one("[data-card=instance]")
    assert instance.one("h3").text == "Instance"
    rows = [(row.one(".t").text, row.all(".d")[0].text, row.all(".d")[1].text)
            for row in instance.all(".row")]
    assert rows == [
        ("Instance folder", "The keys (secrets/) and the wikis (wikis/) are kept here too.",
         str(inst.home)),
        ("Settings", "The spine.toml these pages write.", str(inst.config_path)),
        ("Database (SSOT)", "Every imported chat; “Download” backs it up with the tick "
         "“Database (SSOT)”.",
         str((inst.home / "spine.db").resolve())),
        ("Logs", "The output of every run, and logs/app.log.", str(inst.logs_dir))]


def test_backup_refusals_render_in_english(app, client, inst, runner, monkeypatch, caplog):
    from spine_app.web.settings import data
    client = in_english(client)

    def refusal(response, status=422) -> str:
        [text] = _warnings(english_page(response, status).one("[data-card=backup]"))
        return text

    (inst.home / "backup-tmp").write_text("a file, no folder", encoding="utf-8")
    assert refusal(client.post(f"{BASE}/settings/backup", data={"parts": SHOWN},
                               headers=OWN)).startswith(
        "The backup cannot be created: ")
    (inst.home / "restore").write_text("a file, no folder", encoding="utf-8")
    assert refusal(_upload(client, b"SQLite format 3\x00")).startswith(
        "The file cannot be saved: ")
    assert "cannot remove the upload" in caplog.text   # no file there to remove: logged, no 500
    (inst.home / "restore").unlink()
    assert refusal(client.post(f"{BASE}/settings/restore", data={},
                               content_type="multipart/form-data", headers=OWN)) \
        == "Please choose a file."
    assert refusal(client.post(f"{BASE}/settings/restore/confirm", headers=OWN)) == (
        "There is no uploaded backup. Please upload the file again and check its preview.")
    upload = inst.home / "restore" / "upload.zip"
    upload.parent.mkdir()
    upload.write_bytes(b"SQLite format 3\x00")
    assert refusal(client.post(f"{BASE}/settings/restore/confirm",
                               data={"fingerprint": "0-0"}, headers=OWN)) == (
        "Not restored: this preview is out of date, as another backup has been uploaded since. "
        "Please look at that backup's preview, or upload the file again.")
    with runner.hold("summary"):
        assert refusal(client.post(f"{BASE}/settings/backup", data={"parts": SHOWN},
                                   headers=OWN)) == (
            "Another short action, such as a backup or a preview, is in progress; please try "
            "again in a moment.")
    real = Path.unlink

    def unlink(path, missing_ok=False):
        if path == upload:
            raise PermissionError(13, "in use")
        real(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    assert refusal(client.post(f"{BASE}/settings/restore/cancel", headers=OWN)).startswith(
        "The uploaded backup cannot be removed: ")
    monkeypatch.setattr(Path, "unlink", real)
    monkeypatch.setattr(data, "start_job", lambda title, plan: "busy")
    assert refusal(_confirm(client, upload)) == "A run is already in progress."
    app.config["MAX_CONTENT_LENGTH"] = 10
    assert refusal(_upload(client, b"x" * 100), 413) == (
        "The file is too large: the app accepts at most 10 bytes.")


def test_restore_preview_renders_in_english(core_client, inst, core_runner):
    client = in_english(core_client)
    page = english_page(_upload(client, _download(client)))
    assert page.one("title").text.startswith("Restore?")
    assert page.one("h2").text == "Restore?"
    assert page.one(".eyebrow").text == "Settings · Backup"
    assert page.one("[data-card=preview] h3").text == "Preview"
    assert "backup: chats=2 " in page.one("[data-card=preview] pre").raw_text
    assert _warnings(page) == [
        "Whatever is replaced is kept beside it as ….before-restore (only the latest copy is "
        "kept). Anything imported since the backup will then be missing from the SSOT; the next "
        "run imports it again, as long as the source files are still there. Approvals made "
        "since the backup are missing too: you will be asked about those chats again."]
    assert [box.closest("label").text for box in _restore_ticks(page).values()] == [
        "Database (SSOT)", "Home wiki", "Configuration (spine.toml)"]
    repreview = form(page, "/settings/restore/preview")
    assert "not in the backup" in repreview.text
    assert repreview.one("button").text == "Update preview"
    confirm = form(page, "/settings/restore/confirm")
    assert confirm.one("button").text == "Restore now"
    assert form(page, "/settings/restore/cancel").one("button").text == "Cancel"
    assert client.post(f"{BASE}/settings/restore/confirm", data=fields(confirm),
                       headers=OWN).status_code == 303
    job = core_runner.current()
    assert job.title == "Restore"           # the starter's language
    assert job.wait(TIMEOUT) and job.rc == 0, job.tail(50)


def test_a_restore_started_in_english_keeps_its_upload_from_a_german_click(client, inst, runner):
    """A restore job keeps the title of its starter's language: a second click from a tab in
    German still finds it a restore, and leaves the upload it reads alone."""
    (inst.home / "fake.json").write_text('[{"wait_for": "go"}]', encoding="utf-8")
    upload = inst.home / "restore" / "upload.zip"
    upload.parent.mkdir()
    upload.write_bytes(b"SQLite format 3\x00")
    assert _confirm(in_english(client), upload).status_code == 303
    job = runner.current()
    assert job.title == "Restore"
    wait_until(lambda: "waiting" in job.tail(100))
    response = _confirm(in_german(client), upload)
    assert response.status_code == 422
    assert _warnings(_card(response.get_data(as_text=True))) == ["Es läuft schon ein Lauf."]
    assert upload.exists()
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    assert not upload.exists()
