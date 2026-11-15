"""The optional `probe()` hook of the adapters (a sink, an LLM client): one read-only request
that tells whether the service is reachable and takes the key, bounded by PROBE_TIMEOUT. It
returns a short finding (a Notice for one worth a note) and raises ProbeError when the service
cannot be used; `spine check` prints either. A module of its own, so the enrichment can import it
without loading the sinks."""
from __future__ import annotations

import http.client
import urllib.error
import urllib.parse
import urllib.request

# Seconds for one probe request. Read at call time, so a test can set it small.
PROBE_TIMEOUT = 10.0

# The reason for a URL urllib cannot send to. Fixed, so it never repeats the URL: a user and
# password in it would end up in the output.
INVALID_URL = "invalid URL: base_url needs http:// or https://, a host, and no user or password"


class ProbeError(Exception):
    """The service cannot be used: unreachable, no answer within PROBE_TIMEOUT, the key refused,
    an invalid URL, or an unexpected answer. The message is the reason; it never holds the key, a
    header or the URL."""


class Notice(str):
    """A finding that is fine but worth a note (e.g. a bank not created yet); spine check shows
    it as warn. A probe returns it like any other finding (`-> str`)."""


def probe_get(url: str, api_key: str | None = None) -> tuple[int, bytes]:
    """GET `url` once, with `api_key` (if any) as its bearer token, within PROBE_TIMEOUT; (status,
    body) for any HTTP answer, an error status included (its open body is read and closed).
    Raises ProbeError with the reason when there is none: INVALID_URL for a URL that is not
    http(s)://host... or holds a user, else the error's text (the type's name without one; for a
    broken answer "<type>: <text>"), e.g. "timed out", also while reading an error's body."""
    try:
        parts = urllib.parse.urlsplit(url)
        parts.port                         # raises ValueError for a port that is no number
        if parts.scheme not in ("http", "https") or not parts.hostname or "@" in parts.netloc:
            raise ValueError
        req = urllib.request.Request(url, method="GET")
    except ValueError:
        raise ProbeError(INVALID_URL) from None
    if api_key:
        req.add_header("Authorization", f"Bearer {api_key}")
    try:
        try:
            with urllib.request.urlopen(req, timeout=PROBE_TIMEOUT) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, exc.read()    # a failure while reading goes to the outer try
            finally:
                exc.close()                # the error carries the open response body
    except OSError as exc:                 # URLError and a timeout ("timed out") among them
        cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        raise ProbeError(str(cause) or type(cause).__name__) from None
    except http.client.InvalidURL:         # its text repeats the URL
        raise ProbeError(INVALID_URL) from None
    except http.client.HTTPException as exc:          # a broken answer: its text may be ''
        raise ProbeError(f"{type(exc).__name__}: {exc}") from None
