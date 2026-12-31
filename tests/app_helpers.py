"""What the app's tests (tests/test_app_*.py) share: the address the test client calls, the fake
CLI, a bounded wait, the fixtures of a logged-in client and those of a fake Thalamus and a fake
Colliculus (fake_thalamus, fake_colliculus).

The settings are four pages; settings_page reads the ones a test is about as one (a card is found
wherever it stands).

A test module takes the fixtures by importing them and defines its own `inst` (the instance the
app runs on), which they use:

    from tests.app_helpers import BASE, OWN, app, client, runner, secret  # noqa: F401

Any of them can be overridden in the module the same way. Flask is imported only inside the
fixtures, so modules that test the app's parts without it import this module as well.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

FAKE = Path(__file__).resolve().parent / "app_fake_spine.py"   # in place of `python -m spine`
FAKE_COMPANION = Path(__file__).resolve().parent / "app_fake_companion.py"  # of `thalamus app`
TIMEOUT = 20.0
PORT = 47117
BASE = f"http://127.0.0.1:{PORT}"
OWN = {"Origin": BASE}                # a changing request from the app's own pages
# The pages of the settings (/settings/<part>), in the order of their tab bar.
SETTINGS_PARTS = ("sources", "processing", "sinks", "data")


def wait_until(condition, timeout: float = TIMEOUT) -> None:
    """Wait, bounded, until condition() is true."""
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached in time")
        time.sleep(0.01)


def output_value(job, prefix: str) -> str:
    """The rest of the first output line of `job` that starts with `prefix`."""
    return next(line[len(prefix):] for line in job.tail(10**6) if line.startswith(prefix))


def body_field(page) -> str:
    """The text of the page's field `body` (a chat's summary), as it stands."""
    return page.one("textarea[name=body]").raw_text


def settings_raw(client, query: str = "", parts=SETTINGS_PARTS) -> str:
    """The pages `parts` of the settings as sent (`query` e.g. "?saved=wiki"), one after the
    other (for what must not be in any of them: secrets, escaping)."""
    sent = []
    for part in parts:
        response = client.get(f"{BASE}/settings/{part}{query}")
        assert response.status_code == 200, (part, response.status_code)
        sent.append(response.get_data(as_text=True))
    return "".join(sent)


def settings_page(client, query: str = "", parts=SETTINGS_PARTS):
    """The pages `parts` of the settings as one, as the user sees them: the first page, with the
    cards of the others (their [data-part]) after its own, so a card is found wherever it
    stands; the head, the run panel and the messages above the cards are the first page's."""
    from tests.app_html import parse
    first, *rest = (parse(settings_raw(client, query, (part,))) for part in parts)
    own = first.one("[data-part]")
    for page in rest:
        cards = page.one("[data-part]")
        cards.parent = own.parent
        own.parent.children.append(cards)
    return first


def strict(app):
    """`app` with a missing text failing (language.STRICT): a page that renders a key without a
    text answers 500 instead of falling back to the English text or the key."""
    from spine_app.web.language import STRICT
    app.config[STRICT] = True
    return app


def in_german(client):
    """`client` with the language cookie `de`: the app's tests from before its English check its
    German texts; a test of the English sets `en` itself (in_english)."""
    return _in_language(client, "de")


def in_english(client):
    """`client` with the language cookie `en`, as the switcher sets it."""
    return _in_language(client, "en")


def _in_language(client, lang: str):
    from spine_app.web.language import language_cookie
    from spine_app.web.state import EXTENSION
    instance = client.application.extensions[EXTENSION].instance
    client.set_cookie(language_cookie(instance), lang, domain="127.0.0.1")
    return client


def in_request(app, lang: str):
    """A request context of `app` in the language `lang` (by its cookie, as the switcher sets
    it): for what makes its texts in the request's language outside a page (run_panel's
    run_context and run_hints, the filters)."""
    from spine_app.web.language import language_cookie
    from spine_app.web.state import EXTENSION
    instance = app.extensions[EXTENSION].instance
    return app.test_request_context(f"{BASE}/", headers={
        "Cookie": f"{language_cookie(instance)}={lang}"})


def log_in(client, secret: str):
    """`client` after the start URL: it holds the instance's cookie, and the language `de`
    (in_german)."""
    response = client.get(f"{BASE}/start", query_string={"key": secret})
    assert response.status_code == 303
    return in_german(client)


@pytest.fixture
def secret(inst):
    from spine_app.instance import load_or_create_secret
    return load_or_create_secret(inst)


@pytest.fixture
def runner(inst):
    """A runner whose jobs run the fake CLI; its scenario is fake.json next to the spine.toml."""
    from spine_app.actions import Runner
    runner = Runner(inst.config_path, inst.logs_dir, command=(sys.executable, str(FAKE)))
    yield runner
    runner.shutdown()


@pytest.fixture
def app(inst, secret, runner):
    from spine_app.web import create_app
    return strict(create_app(inst, secret=secret, port=PORT, shutdown=lambda: None,
                             runner=runner))


@pytest.fixture
def client(app, secret):
    """A test client that went through the start URL, in German (log_in)."""
    return log_in(app.test_client(), secret)


@pytest.fixture
def fake_thalamus(tmp_path):
    """The launcher of a fake Thalamus (_fake_companion)."""
    with _fake_companion(tmp_path / "fake_thalamus", "thalamus") as exe:
        yield exe


@pytest.fixture
def fake_colliculus(tmp_path):
    """The launcher of a fake Colliculus (_fake_companion)."""
    with _fake_companion(tmp_path / "fake_colliculus", "colli") as exe:
        yield exe


@contextmanager
def _fake_companion(folder: Path, command: str):
    """The launcher `command` of a fake companion app (tests/app_fake_companion.py) in the new
    `folder` of its own (the fake keeps its state there); a fake still running at the end is asked
    to quit, then killed."""
    folder.mkdir()
    script = folder / FAKE_COMPANION.name
    shutil.copy(FAKE_COMPANION, script)
    if sys.platform == "win32":
        exe = folder / f"{command}.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
    else:
        exe = folder / command
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n',
                       encoding="utf-8")
        exe.chmod(0o755)
    yield exe
    running = folder / "running.json"
    if running.exists():
        pid = json.loads(running.read_text(encoding="utf-8"))["pid"]
        (folder / "quit").touch()
        deadline = time.monotonic() + 5
        while running.exists() and time.monotonic() < deadline:     # it removes it as it ends
            time.sleep(0.05)
        if running.exists():
            os.kill(pid, signal.SIGKILL if hasattr(signal, "SIGKILL") else signal.SIGTERM)


def companion_scenario(exe: Path, **scenario) -> None:
    """The scenario of the fake companion app `exe` from its next call on."""
    (exe.parent / "scenario.json").write_text(json.dumps(scenario), encoding="utf-8")


def companion_handovers(exe: Path, count: int) -> list[list[str]]:
    """The argv of each `app --include` the running fake `exe` took over (it started no
    second one), once there are `count` of them: start() returns as soon as the running one
    answers, which may be before the process that hands over has written its line."""
    path = exe.parent / "handovers.log"

    def taken() -> list[str]:
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    deadline = time.monotonic() + 15
    while len(taken()) < count and time.monotonic() < deadline:
        time.sleep(0.05)
    return [json.loads(line) for line in taken()]


def published(monkeypatch, build: str | None) -> None:
    """Spine is installed from the published Dr.Thimble `build` (None: from none)."""
    from spine_app.web import release
    monkeypatch.setattr(release, "installed_build", lambda: build)


def github_answers(monkeypatch, fetch) -> list[bool]:
    """A check for new versions asks `fetch`, never GitHub; the list grows by one per check asked
    for, by whether it was forced."""
    from spine_app import release_check
    from spine_app.web import release
    calls: list[bool] = []

    def refresh(folder, *, force=False):
        calls.append(force)
        return release_check.refresh(folder, force=force, fetch=fetch)

    monkeypatch.setattr(release, "refresh", refresh)
    return calls


def github_fails(kind: str = "unreachable", detail: str = "no route"):
    """A `fetch` for github_answers that fails."""
    def fetch():
        from spine_app.release_check import CheckError
        raise CheckError(kind, detail)
    return fetch


def github_is_not_asked():
    """A `fetch` for github_answers that must not run."""
    raise AssertionError("asked GitHub")
