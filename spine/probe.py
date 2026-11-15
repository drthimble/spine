"""The optional `probe()` hook of the adapters (a sink, an LLM client): one read-only request
that tells whether the service is reachable and takes the key, bounded by PROBE_TIMEOUT. It
returns a short finding and raises ProbeError when the service cannot be used; `spine check`
prints either. A module of its own, so the enrichment can import it without loading the sinks."""
from __future__ import annotations

import http.client
import urllib.error
import urllib.request

# Seconds for one probe request. Read at call time, so a test can set it small.
PROBE_TIMEOUT = 10.0


class ProbeError(Exception):
    """The service cannot be used: unreachable, no answer within PROBE_TIMEOUT, the key refused,
    or an unexpected answer. The message is the reason; it never holds the key or a header."""


def probe_get(req: urllib.request.Request) -> tuple[int, bytes]:
    """Send `req` (a GET) once with PROBE_TIMEOUT; (status, body) for any HTTP answer, an error
    status included (its open body is closed). Raises ProbeError with the reason when there is
    no HTTP answer: refused, a name that does not resolve, a timeout ("timed out"), a broken
    answer. The reason is the error's text (the type's name without one; for a broken answer
    "<type>: <text>"), never a header."""
    try:
        with urllib.request.urlopen(req, timeout=PROBE_TIMEOUT) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, exc.read()
        finally:
            exc.close()                    # the error carries the open response body
    except OSError as exc:                 # URLError and a timeout ("timed out") among them
        cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        raise ProbeError(str(cause) or type(cause).__name__) from None
    except http.client.HTTPException as exc:          # a broken answer: its text may be ''
        raise ProbeError(f"{type(exc).__name__}: {exc}") from None
