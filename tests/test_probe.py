"""probe_get, the bounded GET both probes send: any HTTP answer as (status, body), everything
else a ProbeError whose message holds neither the key nor the URL."""
import http.client
import io
import re
import urllib.error
import urllib.request

import pytest

from spine import probe
from spine.probe import INVALID_URL, Notice, ProbeError, probe_get
from tests.helpers import FakeResponse, auth_follows_redirect

KEY = "pk-very-secret-key"


@pytest.fixture(autouse=True)
def short_probe(monkeypatch):
    monkeypatch.setattr(probe, "PROBE_TIMEOUT", 0.2)


class _FailingBody(io.BytesIO):
    """An error's body whose read fails, e.g. a server that stalls or drops inside it."""

    def __init__(self, error: Exception) -> None:
        super().__init__(b"")
        self.error = error

    def read(self, *args):
        raise self.error


@pytest.mark.parametrize("error, reason", [
    (TimeoutError("timed out"), "timed out"),
    (http.client.IncompleteRead(b"", 100),
     "IncompleteRead: IncompleteRead(0 bytes read, 100 more expected)"),
], ids=["stalls", "drops"])
def test_a_failure_while_reading_an_error_body_is_a_probe_error(monkeypatch, error, reason):
    errors = []

    def fake_urlopen(req, timeout):
        errors.append(urllib.error.HTTPError(req.full_url, 500, "err", {}, _FailingBody(error)))
        raise errors[-1]

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(ProbeError, match=f"^{re.escape(reason)}$"):
        probe_get("http://h/x", KEY)
    assert errors[0].fp.closed


@pytest.mark.parametrize("url", [
    "localhost/v1/models",                 # no scheme
    "h:8888/v1/models",                    # no scheme, the host taken for one
    "ftp://h/v1/models",
    "http:///v1/models",                   # no host
    "http://user:s3cret@h/v1/models",
    "http://s3cret@h/v1/models",
    "http://h:s3cret/v1/models",           # a port that is no number
    "http://h:70000/v1/models",            # a port out of range
    "http://a..b/",                        # an empty label (IDNA)
    f"http://{'a' * 70}.lan/",             # a label too long (IDNA)
], ids=["no-scheme", "host-as-scheme", "ftp", "no-host", "user-password", "user", "bad-port",
        "port-range", "empty-label", "long-label"])
def test_an_invalid_url_is_a_probe_error_that_does_not_repeat_it(monkeypatch, url):
    def fake_urlopen(req, timeout):
        raise AssertionError("no request for an invalid URL")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(ProbeError) as exc_info:
        probe_get(url, KEY)
    assert str(exc_info.value) == INVALID_URL
    assert "s3cret" not in INVALID_URL and "localhost" not in INVALID_URL


def test_an_invalid_url_http_client_refuses_is_a_probe_error_that_does_not_repeat_it(
        monkeypatch):
    def fake_urlopen(req, timeout):
        raise http.client.InvalidURL(f"URL can't contain control characters. {req.selector!r}")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(ProbeError, match=f"^{re.escape(INVALID_URL)}$"):
        probe_get("http://h/banks/a b/documents", KEY)


def test_a_unicode_error_while_sending_is_an_invalid_url(monkeypatch):
    # getaddrinfo encodes the host with IDNA: its UnicodeError is a ValueError, not an OSError.
    def fake_urlopen(req, timeout):
        raise UnicodeEncodeError("idna", "h", 0, 1, "label empty or too long")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(ProbeError, match=f"^{re.escape(INVALID_URL)}$"):
        probe_get("http://h/v1/models", KEY)


def test_the_key_does_not_follow_a_redirect(monkeypatch):
    seen = []

    def fake_urlopen(req, timeout):
        seen.append(req)
        return FakeResponse(200, b"{}")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert probe_get("http://h/v1/models", KEY) == (200, b"{}")
    assert seen[0].get_header("Authorization") == f"Bearer {KEY}"
    assert not auth_follows_redirect(seen[0])


def test_a_notice_is_a_str():
    notice = Notice("bank x does not exist yet")
    assert isinstance(notice, str) and notice == "bank x does not exist yet"
