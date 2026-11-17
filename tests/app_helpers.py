"""What the app's tests (tests/test_app_*.py) share: the address the test client calls, the fake
CLI, a bounded wait and the fixtures of a logged-in client.

A test module takes the fixtures by importing them and defines its own `inst` (the instance the
app runs on), which they use:

    from tests.app_helpers import BASE, OWN, app, client, runner, secret  # noqa: F401

Any of them can be overridden in the module the same way. Flask is imported only inside the
fixtures, so modules that test the app's parts without it import this module as well.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

FAKE = Path(__file__).resolve().parent / "app_fake_spine.py"   # in place of `python -m spine`
TIMEOUT = 20.0
PORT = 47117
BASE = f"http://127.0.0.1:{PORT}"
OWN = {"Origin": BASE}                # a changing request from the app's own pages


def wait_until(condition, timeout: float = TIMEOUT) -> None:
    """Wait, bounded, until condition() is true."""
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached in time")
        time.sleep(0.01)


def log_in(client, secret: str):
    """`client` after the start URL: it holds the instance's cookie."""
    response = client.get(f"{BASE}/start", query_string={"key": secret})
    assert response.status_code == 303
    return client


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
    return create_app(inst, secret=secret, port=PORT, shutdown=lambda: None, runner=runner)


@pytest.fixture
def client(app, secret):
    """A test client that went through the start URL."""
    return log_in(app.test_client(), secret)
