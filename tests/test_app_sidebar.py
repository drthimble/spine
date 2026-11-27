"""spine_app.web.sidebar: the button that folds the sidebar to a rail of icons (POST /sidebar), its
cookie, and the page rendered folded or not."""
import re
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")

from spine_app.instance import open_instance                    # noqa: E402
from spine_app.web.language import language_cookie              # noqa: E402
from spine_app.web.sidebar import sidebar_cookie                # noqa: E402
from tests.app_helpers import (BASE, OWN, app, client, runner,  # noqa: E402,F401
                               secret)
from tests.app_html import parse                                # noqa: E402


@pytest.fixture
def inst(tmp_path):
    return open_instance(None, home=tmp_path / "inst")


def _cookie(client, inst):
    cookie = client.get_cookie(sidebar_cookie(inst), domain="127.0.0.1")
    return None if cookie is None else cookie.value


def _page(client, path="/chats"):
    return parse(client.get(f"{BASE}{path}").get_data(as_text=True))


def test_fold_sets_cookie_and_redirects_back(client, inst):
    response = client.post(f"{BASE}/sidebar", data={"folded": "1", "next": "/chats"}, headers=OWN)
    assert response.status_code == 303
    assert response.headers["Location"] == "/chats"
    set_cookie = response.headers["Set-Cookie"]
    assert set_cookie.startswith(f"spine_side_{inst.instance_id}=1;")
    for attribute in ("HttpOnly", "SameSite=Strict", "Max-Age=31536000", "Path=/"):
        assert attribute in set_cookie
    response = client.post(f"{BASE}/sidebar", data={"folded": "0", "next": "/"}, headers=OWN)
    assert response.status_code == 303 and _cookie(client, inst) == "0"


def test_fold_refuses_any_other_value(client, inst):
    for data in ({"folded": "yes", "next": "/"}, {"next": "/"}):
        response = client.post(f"{BASE}/sidebar", data=data, headers=OWN)
        assert response.status_code == 400
        assert _cookie(client, inst) is None


@pytest.mark.parametrize("target", ["//evil.example", "http://evil.example/", "evil", ""])
def test_fold_ignores_foreign_next(client, target):
    response = client.post(f"{BASE}/sidebar", data={"folded": "1", "next": target}, headers=OWN)
    assert response.status_code == 303 and response.headers["Location"] == "/"


def test_fold_needs_app_origin(client, inst):
    response = client.post(f"{BASE}/sidebar", data={"folded": "1", "next": "/"})
    assert response.status_code == 403
    assert _cookie(client, inst) is None


def test_fold_works_with_broken_spine_toml(client, inst):
    inst.config_path.write_text("this is [ no toml\n", encoding="utf-8")
    response = client.post(f"{BASE}/sidebar", data={"folded": "1", "next": "/settings"},
                           headers=OWN)
    assert response.status_code == 303 and _cookie(client, inst) == "1"


def test_the_page_is_unfolded_by_default(client, inst):
    client.set_cookie(language_cookie(inst), "en", domain="127.0.0.1")
    page = _page(client)
    button = page.one("form[action='/sidebar'] button[name=folded]")
    assert button["value"] == "1" and button["aria-label"] == "Collapse sidebar"
    assert page.one("form[action='/sidebar'] input[name=next]")["value"] == "/chats"
    assert not any(link.has("title") for link in page.all("nav a"))
    # Quit says what it does, folded or not.
    assert page.one("form[action='/quit'] button")["title"] == (
        "Stops Spine; during a run it first asks what becomes of the run.")


def test_the_folded_page_names_each_link_in_its_title(client, inst):
    client.set_cookie(sidebar_cookie(inst), "1", domain="127.0.0.1")
    page = _page(client)
    button = page.one("form[action='/sidebar'] button[name=folded]")
    assert button["value"] == "0" and button["aria-label"] == "Seitenleiste ausklappen"
    links = page.all("nav a")
    assert [link["title"] for link in links] == [link.text for link in links]
    assert "Chats" in [link["title"] for link in links]
    # The texts stay in the page, for screen readers.
    assert page.one("nav a[aria-current=page]").text == "Chats"
    quit_button = page.one("form[action='/quit'] button")
    assert quit_button.text == "Beenden"
    assert quit_button["title"] == (
        "Beendet Spine; während eines Laufs fragt es zuerst, was aus dem Lauf wird.")
    # Any other value of the cookie counts as unfolded.
    client.set_cookie(sidebar_cookie(inst), "x", domain="127.0.0.1")
    assert _page(client).one("form[action='/sidebar'] button[name=folded]")["value"] == "1"


def test_the_sidebar_toggle_has_a_class_of_its_own():
    """The cards fold with details.fold; the sidebar's toggle has its own class, so the narrow
    layout that hides the toggle does not hide every card."""
    static = Path(__file__).parent.parent / "spine_app" / "web" / "static"
    css = "".join((static / name).read_text(encoding="utf-8") for name in ("base.css", "app.css"))
    assert re.search(r"(?<![\w.-])\.fold\b", css.replace("details.fold", "")) is None
