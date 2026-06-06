# src/spine/sink/client.py
from __future__ import annotations

import json
import urllib.request
from typing import Protocol

from spine.sink.render import RetainItem


class HindsightClient(Protocol):
    def retain(self, item: RetainItem) -> None: ...


class FakeHindsightClient:
    """In-memory stand-in for tests. Mirrors Hindsight's document_id replace
    semantics: re-retaining a document_id overwrites it."""

    def __init__(self) -> None:
        self.docs: dict[str, str] = {}
        self.calls = 0

    def retain(self, item: RetainItem) -> None:
        self.docs[item.document_id] = item.content
        self.calls += 1


class HttpHindsightClient:
    """Real client. POST /v1/default/banks/{bank}/memories with one item,
    async=false (wait for extraction). document_id => replace upsert (Hindsight default)."""

    def __init__(self, base_url: str, bank: str, api_key: str | None = None,
                 timeout: float = 120.0) -> None:
        self._url = f"{base_url.rstrip('/')}/v1/default/banks/{bank}/memories"
        self._api_key = api_key
        self._timeout = timeout

    def retain(self, item: RetainItem) -> None:
        entry: dict = {"content": item.content, "document_id": item.document_id}
        if item.context:
            entry["context"] = item.context
        if item.timestamp:
            entry["timestamp"] = item.timestamp
        body = json.dumps({"async": False, "items": [entry]}).encode("utf-8")
        req = urllib.request.Request(self._url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        if self._api_key:
            req.add_header("Authorization", f"Bearer {self._api_key}")
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:
            if resp.status >= 300:
                raise RuntimeError(f"retain failed: HTTP {resp.status}")
