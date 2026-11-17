"""The requests the adapters send (the Hindsight and radar sinks, the LLM client, the probes): a
urllib request with an optional JSON body and an optional bearer token. A module of its own, so
the enrichment can import it without loading the sinks."""
from __future__ import annotations

import json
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
