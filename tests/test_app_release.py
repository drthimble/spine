"""spine_app.web.release: what the overview says of a newer Dr.Thimble (the check itself:
test_app_release_check.py; its card in the settings: test_app_settings_data.py)."""
from datetime import UTC, datetime, timedelta

import pytest

flask = pytest.importorskip("flask")
pytest.importorskip("tomlkit")

from spine_app.instance import open_instance                    # noqa: E402
from spine_app.release_check import Release, refresh            # noqa: E402
from spine_app.web import release                               # noqa: E402
from tests.app_helpers import (BASE, app, client, github_answers, github_fails,  # noqa: E402,F401
                               github_is_not_asked, in_english, published, runner, secret)
from tests.app_html import english_page, parse                  # noqa: E402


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
