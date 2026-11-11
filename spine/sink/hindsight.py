# spine/sink/hindsight.py
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

from spine.sink.base import SinkDocument


class HindsightSink:
    """Hindsight memory-bank provider. upsert => POST one item (async per the async_ flag:
    true returns immediately + extracts in the background); Hindsight replaces on
    document_id (verified — see spike/RESULTS.md). delete => one DELETE per document."""

    # Uses the conversation's areas (tags) when they exist: with a [tagger] configured it waits
    # for settled tags, so a new chat is not sent first without tags and again right after.
    uses = frozenset({"areas"})

    def __init__(self, base_url: str, bank: str, api_key: str | None = None,
                 timeout: float = 120.0) -> None:
        self._url = f"{base_url.rstrip('/')}/v1/default/banks/{bank}/memories"
        self._documents_url = f"{base_url.rstrip('/')}/v1/default/banks/{bank}/documents"
        self.namespace = bank
        self._api_key = api_key
        self._timeout = timeout

    def upsert(self, doc: SinkDocument, *, async_: bool = False) -> None:
        entry: dict = {"content": doc.content, "document_id": doc.document_id}
        if doc.context:
            entry["context"] = doc.context
        if doc.timestamp:
            entry["timestamp"] = doc.timestamp
        if doc.tags:
            entry["tags"] = list(doc.tags)
        # async_=True => Hindsight returns immediately and extracts in the background
        # (the docs' recommendation for large content; avoids blocking the POST).
        body = json.dumps({"async": async_, "items": [entry]}).encode("utf-8")
        req = urllib.request.Request(self._url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        if self._api_key:
            req.add_header("Authorization", f"Bearer {self._api_key}")
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:
            if resp.status >= 300:
                raise RuntimeError(f"upsert failed: HTTP {resp.status}")

    def delete(self, document_ids: list[str]) -> None:
        for document_id in document_ids:
            # Branch ids carry ':' and '#'; encode everything so '#' is not read as a fragment.
            url = f"{self._documents_url}/{urllib.parse.quote(document_id, safe='')}"
            req = urllib.request.Request(url, method="DELETE")
            if self._api_key:
                req.add_header("Authorization", f"Bearer {self._api_key}")
            try:
                with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                    status = resp.status
            except urllib.error.HTTPError as exc:
                status = exc.code
                exc.close()                # the error carries the open response body
            # 404: already deleted, or a branch Hindsight never received -> done either way.
            if status != 404 and not 200 <= status < 300:
                raise RuntimeError(f"delete failed for {document_id}: HTTP {status}")
