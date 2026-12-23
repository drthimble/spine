# spine/sink/hindsight.py
from __future__ import annotations

import hashlib
import http.client
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from spine.branches import enumerate_branches
from spine.probe import Notice, ProbeError, probe_get
from spine.request import bearer_request, post_json
from spine.schema import Event
from spine.sink.base import SinkDocument
from spine.sink.render import author_context, render_branch, summary_context
from spine.wiki.chatfile import (ChatNotDeliverable, ChatNotRendered, chat_file_body,
                                 home_chat_file, not_deliverable)

# Async operations that have not reached a terminal state (completed, failed, cancelled).
_OPEN_STATUSES = ("pending", "processing")
_OPERATIONS_PAGE = 100
_DOCUMENTS_PAGE = 100
# The document id of a chat's summary is the chat's id with this suffix. Like a branch id
# (`<chat id>#<16 hex>`), it leads back to the chat by the part before the first `#`.
SUMMARY_SUFFIX = "#summary"
# The `detail` of Hindsight's 404 for a bank it has not created yet: "Bank '<bank>' not found"
# (its _require_bank_exists, which the documents and the operations listing call first). Any
# other 404 is not that, e.g. FastAPI's {"detail": "Not Found"} for a wrong base_url.
_NO_BANK = re.compile(r"Bank (?:'.*' )?not found")
# The most of an error's body read to find that detail.
_ERROR_BODY_LIMIT = 64 * 1024
# What Hindsight removes from a document's text before it stores and hashes it (its
# sanitize_text, hindsight_api/engine/llm_wrapper.py, 1.2.3): the C0 control characters but tab,
# LF and CR, DEL, and lone UTF-16 surrogates. A summary that quotes a form feed comes back
# without it, so a comparison must drop them too (_stored).
_DROPPED_BY_HINDSIGHT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]")


class BankMissing(RuntimeError):
    """The bank of a sink that may not create it (create_bank = false) does not exist: Hindsight
    would create it with its default settings on the first retain. Raised by HindsightSink.ready
    before a sync writes; wiring.ready makes it the sink's setup error, so the sync skips the
    sink and its cursor stays."""


class HindsightSink:
    """Hindsight memory-bank provider. render_chat => render_branch's documents; with an `author`
    (a `with_author` sink) only its context changes, to name the author. upsert => POST one item
    (async per the async_ flag: true returns immediately + extracts in the background); Hindsight
    replaces on document_id (verified, see docs/architecture.md). delete => the given documents
    and each of their chats' summary documents, in both modes (see delete). The API takes the
    bare `bank`; `namespace` keys the sync cursor (spine.config.cursor_namespace:
    `<connection>/<bank>`, so the same bank name on two servers keeps two cursors). Hindsight
    creates a missing bank on its first retain, with its default settings; with create_bank =
    False the sink refuses that (ready, before a sync writes; probe fails)."""

    # Uses the conversation's tags when they exist: with [enrich] configured it waits
    # for a current enrichment, so a new chat is not sent first without tags and again right
    # after with them.
    enrichment = "used"

    def __init__(self, base_url: str, bank: str, api_key: str | None = None,
                 timeout: float = 120.0, author: str | None = None, *, namespace: str,
                 create_bank: bool = True) -> None:
        self._url = f"{base_url.rstrip('/')}/v1/default/banks/{bank}/memories"
        self._documents_url = f"{base_url.rstrip('/')}/v1/default/banks/{bank}/documents"
        self._operations_url = f"{base_url.rstrip('/')}/v1/default/banks/{bank}/operations"
        self._bank = bank
        self.namespace = namespace
        self._api_key = api_key
        self._timeout = timeout
        self._author = author
        self._create_bank = create_bank

    def ready(self) -> None:
        """The optional `ready` hook (spine/sink/base.py), before a sync writes into the bank.
        A sink that may create its bank (the default) asks nothing. With create_bank = False one
        GET .../documents?limit=1&offset=0 (_page) tells whether the bank exists: raises
        BankMissing on Hindsight's 404 for a missing bank, and _page's RuntimeError when the
        bank cannot be listed (a refused key, another 404, an unexpected answer); an unreachable
        server raises its OSError."""
        if self._create_bank:
            return
        query = urllib.parse.urlencode({"limit": 1, "offset": 0})
        if self._page(f"{self._documents_url}?{query}", "items", "the bank's documents") is None:
            raise BankMissing(f"bank {self._bank} does not exist (create_bank = false): create "
                              f"it in Hindsight first, e.g. import its template")

    def render_chat(self, document_id: str, events: list[Event],
                    tags: tuple[str, ...] = ()) -> list[SinkDocument]:
        """render_branch's document per branch; with an author only its context changes."""
        docs = [render_branch(branch, tags) for branch in enumerate_branches(events)]
        if self._author is None:
            return docs                    # exactly render_branch's documents, context included
        return [replace(doc, context=author_context(self._author, doc.context)) for doc in docs]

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
        post_json(self._url, {"async": async_, "items": [entry]}, api_key=self._api_key,
                  timeout=self._timeout)

    def delete(self, document_ids: list[str]) -> None:
        """Remove `document_ids` (a chat's branch ids) and then, for each chat among them (the
        part before the first `#`), its summary document `<chat id>#summary`: each id once, in
        that order. A bank keeps what it got under its other `content` mode, so a chat sink
        removes a summary left from "summary" and a summary sink the transcripts left from
        "chat". Refuses while an async operation for one of them is open; one DELETE per id, a
        404 counts as done. A bank Hindsight has not created yet has no open operation (_page),
        so its DELETEs run and their 404s count as done; any other 404 of the listing raises,
        so a wrong base_url never passes for a bank without anything to delete."""
        chats = dict.fromkeys(document_id.split("#", 1)[0] for document_id in document_ids)
        targets = list(dict.fromkeys([*document_ids, *(chat + SUMMARY_SUFFIX for chat in chats)]))
        # An async retain still pending or running would re-create a document deleted now (the
        # DELETE answers 404 and the extraction writes it afterwards). Refuse instead: the chat
        # stays on the delete list and a re-run deletes once Hindsight has finished.
        blocking = self._open_operations_for(set(targets))
        if blocking:
            ids = ", ".join(sorted({op["document_id"] for op in blocking}))
            ops = ", ".join(f"{op.get('task_type')} {op.get('id')} {op.get('status')}"
                            for op in blocking)
            raise RuntimeError(f"Hindsight still has open operations for {ids} ({ops}); "
                               f"re-run the delete once they have finished")
        for document_id in targets:
            req = bearer_request(self._document_url(document_id), "DELETE", api_key=self._api_key)
            try:
                with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                    status = resp.status
            except urllib.error.HTTPError as exc:
                status = exc.code
                exc.close()                # the error carries the open response body
            # 404: already deleted, or a document Hindsight never received -> done either way.
            if status != 404 and not 200 <= status < 300:
                raise RuntimeError(f"delete failed for {document_id}: HTTP {status}")

    def extracting(self) -> set[str]:
        """The ids of the documents an open (pending or processing) async operation will still
        (re)write, from _open_operations; set() for a bank Hindsight has not created yet. The
        correction pass (SinkRunner._sync_delivered) leaves them alone: while Hindsight extracts
        a document sent async, the listing still shows its old hash. Raises _page's
        RuntimeError "cannot list open operations: …"."""
        return {op["document_id"] for op in self._open_operations()
                if isinstance(op.get("document_id"), str)}

    def _open_operations_for(self, document_ids: set[str]) -> list[dict]:
        """The open operations (_open_operations) that will (re)write one of `document_ids`."""
        return [op for op in self._open_operations() if op.get("document_id") in document_ids]

    def _open_operations(self) -> list[dict]:
        """The pending or processing async operations of the bank. Pending is read before
        processing, so an operation that starts between the two reads is still seen. The status
        is checked here too: a server that ignored the filter cannot let a finished operation
        block a delete. A bank Hindsight has not created yet has none."""
        found: dict[str, dict] = {}
        for status in _OPEN_STATUSES:
            offset = 0
            while True:
                query = urllib.parse.urlencode({"status": status, "limit": _OPERATIONS_PAGE,
                                                "offset": offset})
                page = self._page(f"{self._operations_url}?{query}", "operations",
                                  "open operations")
                if page is None:
                    return []
                operations, total = page
                for op in operations:
                    if op.get("status") in _OPEN_STATUSES:
                        found[op.get("id")] = op
                offset += len(operations)
                if not operations or offset >= total:   # an empty page ends a stale `total`
                    break
        return list(found.values())

    def _page(self, url: str, key: str, what: str, *,
              item_ok: Callable[[dict], bool] = lambda item: True
              ) -> tuple[list[dict], int] | None:
        """One page of a listing (GET .../operations, .../documents) as (the list under `key`,
        `total`); None for Hindsight's 404 of a bank it has not created yet (_NO_BANK; its
        first retain creates it). Anything else than the documented shape — a JSON object whose
        `key` is a list of objects that `item_ok` accepts, and an int `total` — raises
        RuntimeError "cannot list <what>: unexpected response": read as an empty listing, it
        would let the delete run blind. Any other HTTP error, every other 404 included (a wrong
        base_url), raises "cannot list <what>: HTTP <code>"."""
        try:
            req = bearer_request(url, api_key=self._api_key)
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                page = json.load(resp)
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and _NO_BANK.fullmatch(_detail(_error_body(exc))):
                return None
            exc.close()                    # the error carries the open response body
            raise RuntimeError(f"cannot list {what}: HTTP {exc.code}") from None
        except ValueError:                 # not JSON, e.g. a proxy's error page
            page = None
        items = page.get(key) if isinstance(page, dict) else None
        total = page.get("total") if isinstance(page, dict) else None
        if (not isinstance(items, list)
                or not all(isinstance(item, dict) and item_ok(item) for item in items)
                or not isinstance(total, int) or isinstance(total, bool)):
            raise RuntimeError(f"cannot list {what}: unexpected response")
        return items, total

    def probe(self) -> str:
        """The optional probe hook (spine/probe.py): GET .../documents?limit=1&offset=0 with the
        key, once, within PROBE_TIMEOUT. "bank reachable (<total> documents)", or on Hindsight's
        404 for a missing bank the Notice "bank <bank> does not exist yet: the first delivery
        creates it with Hindsight's default settings …" (with create_bank = False the ProbeError
        "bank <bank> does not exist (create_bank = false): every sync skips this sink until it
        is created"). Raises ProbeError "Hindsight refused the key (HTTP 401|403)", "Hindsight
        answered HTTP <code>" (another 404 included), "Hindsight's answer is no document
        listing", INVALID_URL, or the reason it could not be reached."""
        query = urllib.parse.urlencode({"limit": 1, "offset": 0})
        status, body = probe_get(f"{self._documents_url}?{query}", self._api_key)
        if status == 404 and _NO_BANK.fullmatch(_detail(body)):
            if not self._create_bank:
                raise ProbeError(f"bank {self._bank} does not exist (create_bank = false): "
                                 f"every sync skips this sink until it is created")
            return Notice(f"bank {self._bank} does not exist yet: the first delivery creates it "
                          f"with Hindsight's default settings (no missions, entity labels or "
                          f"directives); import its template first, or set create_bank = false")
        if status in (401, 403):
            raise ProbeError(f"Hindsight refused the key (HTTP {status})")
        if not 200 <= status < 300:
            raise ProbeError(f"Hindsight answered HTTP {status}")
        try:
            total = json.loads(body.decode("utf-8")).get("total")
        except (ValueError, AttributeError):          # not JSON, or JSON but not an object
            total = None
        if not isinstance(total, int) or isinstance(total, bool):
            raise ProbeError("Hindsight's answer is no document listing")
        return f"bank reachable ({total} documents)"

    def _document_url(self, document_id: str) -> str:
        """The URL of one document of the bank. Branch and summary ids carry ':' and '#': the id
        is encoded whole, so '#' is not read as a fragment."""
        return f"{self._documents_url}/{urllib.parse.quote(document_id, safe='')}"


class HindsightSummarySink(HindsightSink):
    """A Hindsight bank that gets the chat's summary instead of its transcript (content =
    "summary"): one document per chat, the body of the home wiki's chat file (chat_file_body of
    home_chat_file; `home` is the home wiki's working copy), under `<chat id>#summary`
    (SUMMARY_SUFFIX). Like another wiki it waits for the home wiki's file of the chat as it is
    now (wiring.gate_for gives it HomeWikiCurrent for its `home`). delete => HindsightSink's:
    the chat's summary document and its branch documents (transcripts left from content =
    "chat"). `delivered` and `outdated` tell which summary documents the bank holds and
    whether one differs from the home wiki's file."""

    # Needs the enrichment's summary: the home wiki's chat file is made from it.
    enrichment = "required"

    def __init__(self, base_url: str, bank: str, *, home: str | Path, **kwargs) -> None:
        super().__init__(base_url, bank, **kwargs)
        self.home = Path(home)

    def render_chat(self, document_id: str, events: list[Event],
                    tags: tuple[str, ...] = ()) -> list[SinkDocument]:
        """The chat's one summary document, [] without events: the body of the home wiki's
        chat file as content, summary_context (with the sink's author, the chat's title) as
        context, the chat's newest turn as timestamp, `tags`. Raises ChatNotRendered (a
        RuntimeError "<document_id>: <reason>", the reason's code kept) while the home wiki has
        no readable file of the chat as it is now (home_chat_file's reason): the runner counts
        the chat as failed and retries it. ChatNotDeliverable when that file is not spine's (a
        person adopted it, or it has no `author`): the runner names it once."""
        if not events:
            return []
        text, reason = home_chat_file(self.home, document_id, events)
        if text is None:
            raise (ChatNotDeliverable if not_deliverable(reason) else ChatNotRendered)(
                document_id, reason)
        return [SinkDocument(document_id + SUMMARY_SUFFIX, chat_file_body(text),
                             summary_context(self._author, events[0].meta.get("title")),
                             max(event.ts for event in events), tuple(tags))]

    def delivered(self) -> dict[str, str]:
        """The bank's summary documents as {chat id: content_hash} (SUMMARY_SUFFIX cut off; a
        missing hash is ""); every other document (a transcript, a branch) is left out. Pages
        GET .../documents like _open_operations_for pages the operations (_page). A bank
        Hindsight has not created yet (its 404 "Bank … not found": it creates one on its first
        retain) holds nothing, and so does one deleted while it is listed (that 404 on a later
        page). Raises RuntimeError "cannot list the bank's documents: HTTP <code>" on any other
        HTTP error, another 404 included, and "…: unexpected response" on anything but the
        documented shape (items with a string `id`)."""
        found: dict[str, str] = {}
        offset = 0
        while True:
            query = urllib.parse.urlencode({"limit": _DOCUMENTS_PAGE, "offset": offset})
            page = self._page(f"{self._documents_url}?{query}", "items",
                              "the bank's documents",
                              item_ok=lambda item: isinstance(item.get("id"), str))
            if page is None:
                return {}
            items, total = page
            for item in items:
                if item["id"].endswith(SUMMARY_SUFFIX):
                    content_hash = item.get("content_hash")
                    found[item["id"].removesuffix(SUMMARY_SUFFIX)] = (
                        content_hash if isinstance(content_hash, str) else "")
            offset += len(items)
            if not items or offset >= total:    # an empty page ends a stale `total`
                break
        return found

    def outdated(self, doc: SinkDocument, content_hash: str) -> bool:
        """Whether the bank's copy of `doc` (its `content_hash`, from delivered) differs from
        `doc`, taken as Hindsight stores it (_stored: without the characters it drops). The same
        SHA-256 of that text: False, without a request. Else GET .../documents/<id> and compare
        its `original_text` with it, both _normalised, so a hash Hindsight computes otherwise
        costs a GET, never a re-send.
        True for a document gone meanwhile (404) and for a JSON object without a string
        `original_text`: sending again is the safe side. Raises RuntimeError "cannot read <id>
        from the bank: HTTP <code>" on any other HTTP error and "…: unexpected response" on a
        body that is not a JSON object (a proxy's page), rather than answer True: the runner
        counts the chat as failed (FAILED, rc 2) and the next run delivers it in full from the
        retry list, so a broken path to Hindsight never re-sends a document silently, run after
        run."""
        content = _stored(doc.content)
        if hashlib.sha256(content.encode("utf-8")).hexdigest() == content_hash:
            return False
        req = bearer_request(self._document_url(doc.document_id), api_key=self._api_key)
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                document = json.load(resp)
        except urllib.error.HTTPError as exc:
            exc.close()                    # the error carries the open response body
            if exc.code == 404:
                return True
            raise RuntimeError(f"cannot read {doc.document_id} from the bank: "
                               f"HTTP {exc.code}") from None
        except ValueError:                 # not JSON, e.g. a proxy's error page
            document = None
        if not isinstance(document, dict):
            raise RuntimeError(f"cannot read {doc.document_id} from the bank: unexpected response")
        text = document.get("original_text")
        return not isinstance(text, str) or _normalised(text) != _normalised(content)


def _error_body(exc: urllib.error.HTTPError) -> bytes:
    """The start of the body of an HTTP error (at most _ERROR_BODY_LIMIT bytes: enough for
    Hindsight's `detail`, while a proxy's error page in front of a wrong base_url may be
    large), b"" without one or when it cannot be read; the error's open response is closed
    either way."""
    try:
        return exc.read(_ERROR_BODY_LIMIT) if exc.fp is not None else b""
    except (OSError, http.client.HTTPException):
        return b""
    finally:
        exc.close()


def _detail(body: bytes) -> str:
    """The `detail` of an error body like {"detail": "..."}; "" for any other body."""
    try:
        detail = json.loads(body.decode("utf-8")).get("detail")
    except (ValueError, AttributeError):          # not JSON, or JSON but not an object
        return ""
    return detail if isinstance(detail, str) else ""


def _stored(text: str) -> str:
    """`text` as Hindsight stores it: without the characters it drops (_DROPPED_BY_HINDSIGHT)."""
    return _DROPPED_BY_HINDSIGHT.sub("", text)


def _normalised(text: str) -> str:
    """`text` as outdated compares it: as Hindsight stores it (_stored), CRLF made LF, trimmed
    at both ends."""
    return _stored(text).replace("\r\n", "\n").strip()
