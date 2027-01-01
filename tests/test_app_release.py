"""spine_app.web.release: what the overview says of a newer Dr.Thimble and of an update to it, and
the page of an update that runs (the check itself: test_app_release_check.py; its card in the
settings: test_app_settings_data.py; the update: test_app_update_prepare.py)."""
import json
import os
import shutil
import subprocess
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")
pytest.importorskip("tomlkit")

from spine_app.actions import Busy, Held                         # noqa: E402
from spine_app.instance import open_instance                    # noqa: E402
from spine_app.release_check import Release, refresh            # noqa: E402
from spine_app.update_helper import _only_one, shown            # noqa: E402
from spine_app.update_prepare import CODES, STEPS, PrepareError  # noqa: E402
from spine_app.web import release                               # noqa: E402
from spine_app.web.state import EXTENSION                       # noqa: E402
from tests.app_helpers import (BASE, OWN, app, client, github_answers,  # noqa: E402,F401
                               github_fails, github_is_not_asked, in_english, published, runner,
                               secret)
from tests.app_html import english_page, fields, form, notes, parse    # noqa: E402

OLD, NEW = "26l30o11", "27a14p20"


@pytest.fixture
def inst(tmp_path):
    inst = open_instance(None, home=tmp_path / "inst")
    (inst.home / "chats").mkdir()
    # With a source: without one the overview sends the browser to the settings.
    inst.config_path.write_text('db = "spine.db"\n[[sources]]\npath = "chats"\n'
                                'format = "claude-chat"\n', encoding="utf-8")
    return inst


@pytest.mark.parametrize("version, build", [
    ("2.2.0+26l30o11", "26l30o11"), ("2.3.0+26l30o26.dev", None), ("2.3.0", None), (None, None)])
def test_only_a_published_build_counts(monkeypatch, version, build):
    monkeypatch.setattr(release, "installed_version", lambda: version)
    assert release.installed_build() == build


def test_without_a_build_nothing_is_asked_or_shown(client, monkeypatch):
    published(monkeypatch, None)
    calls = github_answers(monkeypatch, github_is_not_asked)
    page = parse(client.get(f"{BASE}/").text)
    assert page.one("[data-card=chats]")            # the overview, no redirect
    assert not page.all("#release") and client.get(f"{BASE}/release").text.strip() == ""
    assert calls == []


def test_the_overview_opens_at_once_and_asks_afterwards(client, monkeypatch):
    published(monkeypatch, "26l30o11")
    calls = github_answers(monkeypatch, lambda: Release("27a14p20", "Finds <b>more</b>."))
    [waiting] = parse(client.get(f"{BASE}/").text).all("#release")
    assert waiting.get("hx-get") == "/release" and waiting.get("hx-trigger") == "load"
    assert waiting.text == "" and calls == []
    answer = client.get(f"{BASE}/release")
    assert "Finds &lt;b&gt;more&lt;/b&gt;." in answer.text
    card = parse(answer.text).one("#release")
    assert not card.has("hx-get")                   # no loop
    assert "Neue Version von Dr.Thimble" in card.text
    assert "27a14p20" in card.text and "26l30o11" in card.text
    link = card.one("a.btn")
    assert link.get("href") == Release("27a14p20", "").url and link.get("target") == "_blank"
    # Known now: the next overview shows it by itself and asks nobody.
    known = parse(client.get(f"{BASE}/").text).one("#release")
    assert "27a14p20" in known.text and not known.has("hx-get")
    assert known.closest(".cols") is None           # full width, below the other cards
    assert calls == [False]


@pytest.mark.parametrize("installed", ["27a14p20", "27a15a00"])
def test_the_installed_or_an_older_release_shows_no_card(client, monkeypatch, installed):
    published(monkeypatch, installed)
    github_answers(monkeypatch, lambda: Release("27a14p20", ""))
    assert client.get(f"{BASE}/release").text.strip() == ""
    assert not parse(client.get(f"{BASE}/").text).all("#release")


def test_a_failure_stays_off_the_overview_and_keeps_the_card(client, inst, monkeypatch):
    published(monkeypatch, "26l30o11")
    github_answers(monkeypatch, github_fails())
    first = client.get(f"{BASE}/release")
    assert first.status_code == 200 and first.text.strip() == ""
    refresh(inst.updates_dir, now=datetime.now(UTC) - timedelta(days=2), force=True,
            fetch=lambda: Release("27a14p20", ""))
    due = parse(client.get(f"{BASE}/").text).one("#release")
    assert "27a14p20" in due.text and due.has("hx-get")     # shown while it asks
    card = client.get(f"{BASE}/release").text
    assert "27a14p20" in card and "no route" not in card


@pytest.mark.parametrize("app_table", ["update_check = false", "port = 1"])
def test_switched_off_or_unusable_asks_nobody(client, inst, monkeypatch, app_table):
    published(monkeypatch, "26l30o11")
    calls = github_answers(monkeypatch, github_is_not_asked)
    refresh(inst.updates_dir, force=True, fetch=lambda: Release("27a14p20", ""))
    with inst.config_path.open("a", encoding="utf-8") as config:
        config.write(f"\n[app]\n{app_table}\n")
    assert not parse(client.get(f"{BASE}/").text).all("#release")
    assert client.get(f"{BASE}/release").text.strip() == "" and calls == []


def test_the_head_points_to_the_card(client, inst, monkeypatch):
    published(monkeypatch, "26l30o11")
    github_answers(monkeypatch, github_is_not_asked)
    assert not parse(client.get(f"{BASE}/").text).all("a[href='#release']")
    refresh(inst.updates_dir, force=True, fetch=lambda: Release("27a14p20", ""))
    assert parse(client.get(f"{BASE}/").text).one("a[href='#release']").text == "Neue Version ↓"


def test_the_card_in_english(client, monkeypatch):
    published(monkeypatch, "26l30o11")
    github_answers(monkeypatch, lambda: Release("27a14p20", ""))
    page = english_page(in_english(client).get(f"{BASE}/release"))
    assert "New version of Dr.Thimble" in page.one("#release").text


# --- the update -------------------------------------------------------------------------------

@pytest.fixture
def update(app):
    """The app's Update; nothing is ever started, its `started` lists what would have been."""
    update = app.extensions[EXTENSION].update
    update.started = []

    def start(new):
        update.started.append(new)
        update.step, update.error = "check", None

    update.start = start
    return update


@pytest.fixture
def offered(client, inst, monkeypatch):
    """A newer release is known, and Spine can update to it by itself."""
    published(monkeypatch, OLD)
    github_answers(monkeypatch, github_is_not_asked)
    monkeypatch.setattr(release, "can_update", lambda instance, build, new: True)
    refresh(inst.updates_dir, force=True, fetch=lambda: Release(NEW, "", "0" * 64, 7))


def overview(client):
    return parse(client.get(f"{BASE}/").text)


def write_state(inst, status, **fields):
    """state.json as the helper leaves it."""
    inst.updates_dir.mkdir(exist_ok=True)
    state = {"status": status, "step": "check", "error": None, "from": {"spine": OLD}, "to": NEW,
             "at": "2027-01-01T10:00:00+00:00", "restore": None, **fields}
    (inst.updates_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")


def restore_command(inst):
    folder = inst.updates_dir / "backup new"        # a space: it has to be quoted
    return ["/uv/python", "-I", str(folder / "update_helper.py"), "restore", str(folder)]


def click(client, path="/release/update"):
    return client.post(f"{BASE}{path}", headers=OWN)


def click_ok(client, card):
    """OK in `card`, as the browser sends it."""
    return client.post(f"{BASE}/release/seen", data=fields(form(card, "/release/seen")),
                       headers=OWN)


@pytest.mark.parametrize("can", [True, False])
def test_the_button_replaces_the_download(client, offered, monkeypatch, can):
    monkeypatch.setattr(release, "can_update", lambda instance, build, new: can)
    card = overview(client).one("#release")
    assert len(card.all("form[action='/release/update']")) == can
    assert ("Lade das Zip herunter" in card.text) is not can
    assert ("Deine Daten werden vorher gesichert." in card.text) is can
    link = card.one("a[target=_blank]")
    assert link.get("href") == Release(NEW, "").url
    assert link.text == ("Alle Änderungen ↗" if can else "Änderungen und Download ↗")


def test_the_button_is_locked_during_a_run(client, inst, offered, runner):
    assert not form(overview(client), "/release/update").one("button").has("disabled")
    (inst.home / "fake.json").write_text(json.dumps({"*": {"sleep": 30}}), encoding="utf-8")
    runner.start("Aktualisieren", lambda job: None if job.steps else ("run",))
    button = form(overview(client), "/release/update").one("button")
    assert button.has("disabled") and button["title"] == "Gesperrt, solange ein Lauf läuft"
    runner.cancel()


@pytest.mark.parametrize("on, said", [
    ((), "Thalamus und Colliculus starten danach nicht von selbst"),
    (("colliculus",), "Thalamus startet danach nicht von selbst: Der Schalter in Spine ist aus."),
    (("thalamus", "colliculus"), None)])
def test_the_card_says_which_apps_stay_off(client, inst, offered, monkeypatch, on, said):
    monkeypatch.setattr("spine_app.companions.Companion.find", lambda self, argv0=None: None)
    with inst.config_path.open("a", encoding="utf-8") as config:
        config.write("\n[app]\n" + "".join(f"{key} = true\n" for key in on))
    card = overview(client).one("#release").text
    assert said in card if said else "nicht von selbst" not in card


def test_a_click_leads_to_the_steps(client, offered, update):
    response = click(client)
    assert response.status_code == 303
    assert response.headers["Location"] == "/release/progress"
    [new] = update.started
    assert new.build == NEW and new.sha256
    assert click(client).headers["Location"] == "/release/progress"     # it runs already
    assert len(update.started) == 1
    page = parse(client.get(f"{BASE}/release/progress").text)
    assert "in einem neuen Tab geöffnet, kannst du diese Seite schließen" in page.text
    assert "Lass diese Seite offen" in page.text and not page.all("nav")
    said = set()
    for step in STEPS:
        update.step = step
        answer = client.get(f"{BASE}/release/step")
        part = parse(answer.text).one("#update-step")
        said.add(part.text)
        assert "HX-Redirect" not in answer.headers and answer.headers["Cache-Control"] == "no-store"
        waits = step == "helper"
        assert part.has("data-update-wait") is waits
        assert part.get("hx-trigger") == (None if waits else "every 1s")
        assert part.has("hx-get") is not waits
        # What app.js asks and where it goes.
        assert (part["data-update-health"], part["data-update-step"], part["data-update-home"]) \
            == ("/health", "/release/step", "/#release")
    assert len(said) == len(STEPS) and "" not in said


@pytest.mark.parametrize("refusal, code", [(Busy("a job"), "busy"), (Held("a backup"), "held")])
def test_a_runner_at_work_refuses_the_update(client, offered, update, refusal, code):
    def start(new):
        raise refusal
    update.start = start
    assert click(client).headers["Location"] == f"/?error={code}"


def test_what_is_not_offered_does_not_start(client, offered, update, monkeypatch):
    monkeypatch.setattr(release, "can_update", lambda instance, build, new: False)
    assert click(client).headers["Location"] == "/#release"
    monkeypatch.setattr(release, "can_update", lambda instance, build, new: True)
    published(monkeypatch, NEW)
    assert click(client).headers["Location"] == "/#release"
    published(monkeypatch, None)
    assert click(client).headers["Location"] == "/#release"
    assert update.started == []


def test_the_waiting_page_knows_the_way_back_from_the_start(client, inst, update):
    # A command of an earlier update is for another backup.
    write_state(inst, "updated", restore=restore_command(inst))
    update.step = "check"
    page = parse(client.get(f"{BASE}/release/progress").text)
    stuck = page.one("[data-update-stuck]")
    assert stuck.has("hidden")
    assert [code.text for code in stuck.all("code")] == [
        str(inst.logs_dir / "update.log"), str(inst.updates_dir / "backup-new" / "RESTORE.txt"),
        str(inst.updates_dir / "state.json")]
    assert "noch nichts verändert" in stuck.text and "starte den Computer neu" in stuck.text
    assert "was seit der Sicherung dazugekommen ist" in stuck.text
    assert "restore" not in stuck.text and not stuck.all("[data-copy]")


def test_without_an_update_its_page_leads_to_the_overview(client):
    response = client.get(f"{BASE}/release/progress")
    assert response.status_code == 303 and response.headers["Location"] == "/#release"
    # As the helper that gave up does, and a new Spine.
    answer = client.get(f"{BASE}/release/step")
    assert answer.status_code == 200 and answer.headers["HX-Redirect"] == "/#release"


@pytest.mark.parametrize("code", CODES)
def test_a_preparation_that_fails_says_nothing_was_changed(client, offered, update, code):
    update.error = PrepareError(code, "no <route>\nat all")
    assert client.get(f"{BASE}/release/step").headers["HX-Redirect"] == "/#release"
    raw = client.get(f"{BASE}/").text
    assert "no &lt;route&gt;<br>at all" in raw
    page = parse(raw)
    card = page.one("#release")
    [(kind, text)] = notes(card)
    assert kind == "warn" and "Es wurde nichts verändert." in text
    assert len(set(release.ERRORS.values())) == len(CODES) == len(release.ERRORS)
    assert "update.log" not in card.text                # it tells of the helper alone
    # To try again, unless only the installer run by hand can help.
    assert len(card.all("form[action='/release/update']")) == (code != "builds")
    assert ("Lade das Zip herunter, entpacke" in card.text) is (code == "builds")
    assert page.one("a[href='#release']").text == "Update ↓"
    assert click_ok(client, card).headers["Location"] == "/"
    assert update.error is None and not notes(overview(client).one("#release"))


RESULTS = {
    "updated": ("ok", f"Aktualisiert auf {NEW}."),
    "restored": ("warn", "Die alte Version ist wieder da"),
    "aborted": ("warn", "Das Update hat nicht begonnen."),
    "failed": ("warn", "ließ sich nicht ganz zurückholen"),
    "interrupted": ("warn", "Das Update wurde unterbrochen.")}


@pytest.mark.parametrize("known", ["newer", "no newer", "switched off", "no build"])
@pytest.mark.parametrize("status", RESULTS)
def test_the_result_stands_on_the_overview_until_seen(client, inst, monkeypatch, status, known):
    published(monkeypatch, None if known == "no build" else OLD)
    github_answers(monkeypatch, lambda: Release(NEW if known == "newer" else OLD, ""))
    client.get(f"{BASE}/release")
    monkeypatch.setattr(release, "can_update", lambda instance, build, new: True)
    if known == "switched off":
        with inst.config_path.open("a", encoding="utf-8") as config:
            config.write("\n[app]\nupdate_check = false\n")
    inst.logs_dir.mkdir(exist_ok=True)
    (inst.logs_dir / "update.log").write_text(
        "".join(f"line {n} <i>\n" for n in range(1, 31)), encoding="utf-8")
    command = restore_command(inst)
    write_state(inst, "running" if status == "interrupted" else status, step="install",
                error="exit <b>1</b>", restore=None if status == "aborted" else command)
    raw = client.get(f"{BASE}/").text
    page = parse(raw)
    card = page.one("#release")
    kind, heading = RESULTS[status]
    [(shown_kind, text)] = notes(card)
    assert shown_kind == kind and heading in text
    assert "exit <b>" not in raw and "<i>" not in raw
    assert ("exit &lt;b&gt;1" in raw) is (status != "updated")
    mends = status in ("failed", "interrupted")
    assert [code.text for code in card.all("#restore-command")] == [shown(command)] * mends
    assert len(card.all("[data-copy=restore-command]")) == mends
    assert ("Er ersetzt alles, was seit der Sicherung dazugekommen ist." in text) is mends
    assert (os.path.join(command[-1], "RESTORE.txt") in text) is mends      # before the click
    assert ("Das nächste geglückte Update ersetzt diese Sicherung" in text) is mends
    if status == "updated":
        assert not card.all("details")
    else:
        fold = card.one("details")
        assert not fold.has("open")
        assert str(inst.logs_dir / "update.log") in fold.text
        assert fold.one("pre").raw_text.splitlines() == [f"line {n} <i>" for n in range(11, 31)]
    offers = known == "newer" and not mends
    assert len(card.all("form[action='/release/update']")) == offers
    assert (f"{NEW} ist da" in card.text) is offers
    jump = [link.text for link in page.all("a[href='#release']")]
    assert jump == (["Update ↓"] if status != "updated" else ["Neue Version ↓"] if offers else [])
    assert click_ok(client, card).headers["Location"] == "/"
    assert not (inst.updates_dir / "state.json").exists()
    after = overview(client).all("#release")
    assert not any(notes(card) for card in after) and len(after) == (known == "newer")


def test_going_back_by_hand_is_no_failed_update(client, inst, offered):
    # The command of RESTORE.txt also takes back an update that worked; then there is no error.
    write_state(inst, "restored", step="reinstall", restore=restore_command(inst))
    card = overview(client).one("#release")
    assert "Die alte Version ist wieder da, mit den Daten der Sicherung." in card.text
    assert "nicht geklappt" not in card.text
    write_state(inst, "restored", step="reinstall", error="why")
    assert "nicht geklappt" in overview(client).one("#release").text


def test_the_result_comes_before_a_newer_release(client, inst, offered):
    write_state(inst, "updated", to=OLD)
    card = overview(client).one("#release")
    assert card.one("[data-note]").pos < form(card, "/release/update").pos


@pytest.mark.parametrize("status", ["failed", "interrupted"])
def test_a_result_without_log_or_command_points_to_the_file(client, inst, status):
    write_state(inst, "running" if status == "interrupted" else status, step="install")
    card = overview(client).one("#release")
    [(_, text)] = notes(card)
    assert not card.all("details, #restore-command, [data-copy]")
    assert "Dieser Befehl" not in text
    assert str(inst.updates_dir / "backup-new" / "RESTORE.txt") in text


def test_ok_forgets_only_what_it_was_clicked_for(client, inst, update):
    write_state(inst, "updated")
    old = overview(client).one("#release")
    write_state(inst, "failed", at="2027-01-02T10:00:00+00:00", restore=restore_command(inst))
    assert click_ok(client, old).status_code == 303
    assert click(client, "/release/seen").status_code == 303            # says for none
    assert "nicht ganz zurückholen" in overview(client).one("#release").text
    update.error = PrepareError("space")
    click_ok(client, old)
    assert update.error is not None
    update.step = "check"                       # nor while the next one is prepared
    click(client, "/release/seen")
    assert (inst.updates_dir / "state.json").exists()


@pytest.mark.parametrize("config", ["[app]\nupdate_check = true\n", "sources = 1\n"])
@pytest.mark.parametrize("part", ["sources", "data"])
def test_the_settings_tell_the_result_while_there_is_no_overview(client, inst, offered, config,
                                                                 part):
    write_state(inst, "failed", restore=restore_command(inst))
    page = f"{BASE}/settings/{part}"
    assert not parse(client.get(page).text).all("#release")     # the overview has it
    inst.config_path.write_text(config, encoding="utf-8")
    assert client.get(f"{BASE}/").headers["Location"].startswith("/settings")
    shown_page = parse(client.get(page).text)
    card = shown_page.one("#release")
    assert card.one("#restore-command").pos < shown_page.one("[data-part]").pos
    write_state(inst, "restored")
    card = parse(client.get(page).text).one("#release")
    assert notes(card) and NEW not in card.text and not card.has("hx-get")  # no release
    write_state(inst, "running")
    with _only_one(inst.updates_dir):
        again = parse(client.get(page).text).one("#release")["hx-get"]
    write_state(inst, "restored")
    card = parse(client.get(f"{BASE}{again}").text).one("#release")
    assert notes(card) and NEW not in card.text
    click_ok(client, card)
    assert not parse(client.get(page).text).all("#release")


@pytest.mark.skipif(shutil.which("node") is None, reason="runs app.js in node")
def test_how_the_page_waits_for_spine():
    here = Path(__file__).parent
    done = subprocess.run(
        ["node", str(here / "app_wait_check.js"),
         str(here.parent / "spine_app" / "web" / "static" / "app.js")],
        check=False, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.count("ok ") == 10


@pytest.mark.parametrize("config", ["", "\n[app]\nupdate_check = false\n"])
def test_the_new_spine_waits_for_the_helper(client, inst, offered, monkeypatch, config):
    with inst.config_path.open("a", encoding="utf-8") as file:
        file.write(config)
    write_state(inst, "running", step="check", restore=restore_command(inst))
    with _only_one(inst.updates_dir):
        page = overview(client)
        asked = parse(client.get(f"{BASE}/release").text)
        for card in (page.one("#release"), asked.one("#release")):
            assert "Das Update wird noch geprüft" in card.text
            assert (card["hx-get"], card["hx-trigger"]) == ("/release", "every 1s")
            assert not card.all("form, [data-note], #restore-command")
        assert page.one("a[href='#release']").text == "Update ↓"
        write_state(inst, "updated")
    card = parse(client.get(f"{BASE}/release").text).one("#release")
    assert f"Aktualisiert auf {NEW}." in card.text and not card.has("hx-get")


def test_the_overview_follows_an_update_that_is_prepared(client, offered, update):
    update.step = "download"
    card = overview(client).one("#release")
    assert card["hx-trigger"] == "every 1s" and not card.all("form")
    assert card.one("a")["href"] == "/release/progress"


def test_a_check_is_still_made_beside_a_result(client, inst, monkeypatch):
    published(monkeypatch, OLD)
    calls = github_answers(monkeypatch, lambda: Release(NEW, ""))
    write_state(inst, "restored")
    assert overview(client).one("#release")["hx-trigger"] == "load"
    card = parse(client.get(f"{BASE}/release").text).one("#release")
    assert calls == [False] and notes(card) and f"{NEW} ist da" in card.text
    assert not card.has("hx-get")


@pytest.mark.parametrize("path", ["/release/update", "/release/seen"])
def test_a_foreign_page_cannot_start_an_update(client, inst, offered, update, path):
    write_state(inst, "restored")
    assert client.post(f"{BASE}{path}").status_code == 403
    assert update.started == [] and (inst.updates_dir / "state.json").exists()


@pytest.mark.parametrize("status", [*RESULTS, "finishing", "prepared"])
def test_the_update_in_english(client, inst, offered, update, status):
    write_state(inst, {"interrupted": "running", "finishing": "running",
                       "prepared": "updated"}.get(status, status), step="install", error="why",
                restore=restore_command(inst))
    update.step = "unpack" if status == "prepared" else ""
    with _only_one(inst.updates_dir) if status == "finishing" else nullcontext():
        card = english_page(in_english(client).get(f"{BASE}/release")).one("#release")
    assert "Dr.Thimble update" in card.text
    if status == "prepared":
        english_page(client.get(f"{BASE}/release/progress")).one("[data-update-stuck]")
