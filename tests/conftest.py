"""Fixtures for the tests of several modules."""
import os
from contextlib import ExitStack, closing

import pytest


@pytest.fixture
def loopback(monkeypatch):
    """git talks to 127.0.0.1 and localhost directly, without the user's system and global
    configuration (and so without his keychain)."""
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)


@pytest.fixture
def close_after():
    """close_after(store) returns the store and closes it when the test ends (anything with
    close(): EventLog, CursorStore, EnrichStore, ApprovalStore, RunLog), last opened first."""
    with ExitStack() as stack:
        yield lambda store: stack.enter_context(closing(store))
