"""The requests the adapters send (the Hindsight and radar sinks, the LLM client, the probes): a
urllib request with an optional JSON body and an optional bearer token, and the sinks' POST of
JSON (post_json). A module of its own, so
the enrichment can import it without loading the sinks."""
from __future__ import annotations

import json
import urllib.error
import urllib.request


def bearer_request(url: str, method: str = "GET", *, api_key: str | None = None,
                   payload: object = None) -> urllib.request.Request:
    """A `method` request to `url`: with `payload` (not None) its body as JSON (UTF-8, with
    Content-Type application/json), with `api_key` (not empty) the key as its bearer token, in
    an unredirected header (urllib's redirect handler copies the other headers to another
    host). Raises ValueError for a URL urllib cannot send to, as urllib.request.Request does."""
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, method=method)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    if api_key:
        req.add_unredirected_header("Authorization", f"Bearer {api_key}")
    return req


def post_json(url: str, payload: object, *, api_key: str | None, timeout: float) -> None:
    """POST `payload` as JSON to `url` (bearer_request) and wait for the answer, whose body is
    not read. urllib raises HTTPError for any status outside 2xx that it does not follow. It goes
    on to the caller as it is (a sink's runner records only its code and reason), its open
    response body closed first."""
    req = bearer_request(url, "POST", api_key=api_key, payload=payload)
    try:
        with urllib.request.urlopen(req, timeout=timeout):
            pass
    except urllib.error.HTTPError as exc:
        exc.close()
        raise
