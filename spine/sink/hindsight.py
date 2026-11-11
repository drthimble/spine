# spine/sink/hindsight.py
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import replace

from spine.sink.base import SinkDocument
from spine.sink.branches import Branch
from spine.sink.render import author_context, render_branch

# Async operations that have not reached a terminal state (completed, failed, cancelled).
_OPEN_STATUSES = ("pending", "processing")
_OPERATIONS_PAGE = 100


class HindsightSink:
    """Hindsight memory-bank provider. render => render_branch's document; with an `author`
    (a `with_author` sink) only its context changes, to name the author. upsert => POST one item
    (async per the async_ flag: true returns immediately + extracts in the background); Hindsight
    replaces on document_id (verified — see spike/RESULTS.md). delete => refuses while an async
    operation for one of the documents is still open, else one DELETE per document."""

    # Uses the conversation's areas (as tags) when they exist: with [enrich] configured it waits
    # for a current enrichment, so a new chat is not sent first without areas and again right
    # after with them.
    uses = frozenset({"areas"})

    def __init__(self, base_url: str, bank: str, api_key: str | None = None,
                 timeout: float = 120.0, author: str | None = None) -> None:
        self._url = f"{base_url.rstrip('/')}/v1/default/banks/{bank}/memories"
        self._documents_url = f"{base_url.rstrip('/')}/v1/default/banks/{bank}/documents"
        self._operations_url = f"{base_url.rstrip('/')}/v1/default/banks/{bank}/operations"
        self.namespace = bank
        self._api_key = api_key
        self._timeout = timeout
        self._author = author

    def render(self, branch: Branch, tags: tuple[str, ...] = ()) -> SinkDocument:
        doc = render_branch(branch, tags)
        if self._author is None:
            return doc                     # exactly render_branch's document, context included
        return replace(doc, context=author_context(self._author, doc.context))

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
        # An async retain still pending or running would re-create a document deleted now (the
        # DELETE answers 404 and the extraction writes it afterwards). Refuse instead: the chat
        # stays on the delete list and a re-run deletes once Hindsight has finished.
        blocking = self._open_operations_for(set(document_ids))
        if blocking:
            ids = ", ".join(sorted({op["document_id"] for op in blocking}))
            ops = ", ".join(f"{op.get('task_type')} {op.get('id')} {op.get('status')}"
                            for op in blocking)
            raise RuntimeError(f"Hindsight still has open operations for {ids} ({ops}); "
                               f"re-run the delete once they have finished")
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

    def _open_operations_for(self, document_ids: set[str]) -> list[dict]:
        """The pending or processing async operations that will (re)write one of `document_ids`.
        Pending is read before processing, so an operation that starts between the two reads is
        still seen. The status is checked here too: a server that ignored the filter cannot let a
        finished operation block the delete."""
        found: dict[str, dict] = {}
        for status in _OPEN_STATUSES:
            offset = 0
            while True:
                query = urllib.parse.urlencode({"status": status, "limit": _OPERATIONS_PAGE,
                                                "offset": offset})
                operations, total = self._operations_page(f"{self._operations_url}?{query}")
                for op in operations:
                    if op.get("status") in _OPEN_STATUSES and op.get("document_id") in document_ids:
                        found[op.get("id")] = op
                offset += len(operations)
                if not operations or offset >= total:   # an empty page ends a stale `total`
                    break
        return list(found.values())

    def _operations_page(self, url: str) -> tuple[list[dict], int]:
        """One page of GET .../operations as (operations, total). Anything else than the documented
        shape raises: read as "nothing open", it would let the delete run blind."""
        req = urllib.request.Request(url, method="GET")
        if self._api_key:
            req.add_header("Authorization", f"Bearer {self._api_key}")
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                page = json.load(resp)
        except urllib.error.HTTPError as exc:
            exc.close()                    # the error carries the open response body
            raise RuntimeError(f"cannot list open operations: HTTP {exc.code}") from None
        except ValueError:                 # not JSON, e.g. a proxy's error page
            page = None
        operations = page.get("operations") if isinstance(page, dict) else None
        total = page.get("total") if isinstance(page, dict) else None
        if (not isinstance(operations, list) or not all(isinstance(op, dict) for op in operations)
                or not isinstance(total, int) or isinstance(total, bool)):
            raise RuntimeError("cannot list open operations: unexpected response")
        return operations, total
