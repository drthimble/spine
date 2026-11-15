# spine/sink/hindsight.py
from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import replace
from pathlib import Path

from spine.branches import Branch
from spine.probe import Notice, ProbeError, probe_get
from spine.schema import Event
from spine.sink.base import SinkDocument
from spine.sink.render import author_context, render_branch, summary_context
from spine.wiki.chatfile import chat_file_body, home_chat_file

# Async operations that have not reached a terminal state (completed, failed, cancelled).
_OPEN_STATUSES = ("pending", "processing")
_OPERATIONS_PAGE = 100
_DOCUMENTS_PAGE = 100
# The document id of a chat's summary is the chat's id with this suffix. Like a branch id
# (`<chat id>#<16 hex>`), it leads back to the chat by the part before the first `#`.
SUMMARY_SUFFIX = "#summary"
# The `detail` of Hindsight's 404 for a bank it has not created yet: "Bank '<bank>' not found".
# Any other 404 (e.g. from a wrong base_url) is not that.
_NO_BANK = re.compile(r"Bank (?:'.*' )?not found")


class HindsightSink:
    """Hindsight memory-bank provider. render => render_branch's document; with an `author`
    (a `with_author` sink) only its context changes, to name the author. upsert => POST one item
    (async per the async_ flag: true returns immediately + extracts in the background); Hindsight
    replaces on document_id (verified — see spike/RESULTS.md). delete => the given documents
    and each of their chats' summary documents, in both modes (see delete)."""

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
        req = self._request(self._url, "POST", body)
        req.add_header("Content-Type", "application/json")
        # urllib raises HTTPError for any status outside 2xx that it does not follow.
        with urllib.request.urlopen(req, timeout=self._timeout):
            pass

    def delete(self, document_ids: list[str]) -> None:
        """Remove `document_ids` (a chat's branch ids) and then, for each chat among them (the
        part before the first `#`), its summary document `<chat id>#summary`: each id once, in
        that order. A bank keeps what it got under its other `content` mode, so a chat sink
        removes a summary left from "summary" and a summary sink the transcripts left from
        "chat". Refuses while an async operation for one of them is open; one DELETE per id, a
        404 counts as done."""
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
            req = self._request(self._document_url(document_id), "DELETE")
            try:
                with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                    status = resp.status
            except urllib.error.HTTPError as exc:
                status = exc.code
                exc.close()                # the error carries the open response body
            # 404: already deleted, or a document Hindsight never received -> done either way.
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
        try:
            with urllib.request.urlopen(self._request(url), timeout=self._timeout) as resp:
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

    def probe(self) -> str:
        """The optional probe hook (spine/probe.py): GET .../documents?limit=1&offset=0 with the
        key, once, within PROBE_TIMEOUT. "bank reachable (<total> documents)", or the Notice
        "bank <bank> does not exist yet (the first delivery creates it)" on Hindsight's 404 for
        a missing bank. Raises ProbeError "Hindsight refused the key (HTTP 401|403)", "Hindsight
        answered HTTP <code>" (another 404 included), "Hindsight's answer is no document
        listing", INVALID_URL, or the reason it could not be reached."""
        query = urllib.parse.urlencode({"limit": 1, "offset": 0})
        status, body = probe_get(f"{self._documents_url}?{query}", self._api_key)
        if status == 404 and _NO_BANK.fullmatch(_detail(body)):
            return Notice(f"bank {self.namespace} does not exist yet "
                          f"(the first delivery creates it)")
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

    def _request(self, url: str, method: str = "GET",
                 body: bytes | None = None) -> urllib.request.Request:
        """A request to the bank, with the api key (if any) as its bearer token (which does not
        follow a redirect)."""
        req = urllib.request.Request(url, data=body, method=method)
        if self._api_key:
            req.add_unredirected_header("Authorization", f"Bearer {self._api_key}")
        return req

    def _document_url(self, document_id: str) -> str:
        """The URL of one document of the bank. Branch and summary ids carry ':' and '#': the id
        is encoded whole, so '#' is not read as a fragment."""
        return f"{self._documents_url}/{urllib.parse.quote(document_id, safe='')}"


class HindsightSummarySink(HindsightSink):
    """A Hindsight bank that gets the chat's summary instead of its transcript (content =
    "summary"): one document per chat, the body of the home wiki's chat file (chat_file_body of
    home_chat_file; `home` is the home wiki's working copy), under `<chat id>#summary`
    (SUMMARY_SUFFIX). Like another wiki it waits for the home wiki's file of the chat as it is
    now (wiring.runner_for gives it HomeWikiCurrent for its `home`). delete => HindsightSink's:
    the chat's summary document and its branch documents (transcripts left from content =
    "chat"). `delivered` and `outdated` tell which summary documents the bank holds and
    whether one differs from the home wiki's file."""

    # Needs the enrichment's summary: the home wiki's chat file is made from it.
    requires = frozenset({"summary"})

    def __init__(self, base_url: str, bank: str, *, home: str | Path, **kwargs) -> None:
        super().__init__(base_url, bank, **kwargs)
        self.home = Path(home)

    def render_chat(self, document_id: str, events: list[Event],
                    tags: tuple[str, ...] = ()) -> list[SinkDocument]:
        """The chat's one summary document, [] without events: the body of the home wiki's
        chat file as content, summary_context (with the sink's author, the chat's title) as
        context, the chat's newest turn as timestamp, `tags` (its areas). Raises RuntimeError
        "<document_id>: <reason>" while the home wiki has no readable file of the chat as it
        is now (home_chat_file's reason): the runner counts the chat as failed and retries
        it."""
        if not events:
            return []
        text, reason = home_chat_file(self.home, document_id, events)
        if text is None:
            raise RuntimeError(f"{document_id}: {reason}")
        return [SinkDocument(document_id + SUMMARY_SUFFIX, chat_file_body(text),
                             summary_context(self._author, events[0].meta.get("title")),
                             max(event.ts for event in events), tuple(tags))]

    def delivered(self) -> dict[str, str]:
        """The bank's summary documents as {chat id: content_hash} (SUMMARY_SUFFIX cut off; a
        missing hash is ""); every other document (a transcript, a branch) is left out. Pages
        GET .../documents like _open_operations_for pages the operations. A bank Hindsight has
        not created yet (404: it creates one on its first retain) holds nothing, and so does one
        deleted while it is listed (a 404 on a later page). Raises
        RuntimeError "cannot list the bank's documents: HTTP <code>" on any other HTTP error and
        "…: unexpected response" on anything but the documented shape."""
        found: dict[str, str] = {}
        offset = 0
        while True:
            query = urllib.parse.urlencode({"limit": _DOCUMENTS_PAGE, "offset": offset})
            page = self._documents_page(f"{self._documents_url}?{query}")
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

    def _documents_page(self, url: str) -> tuple[list[dict], int] | None:
        """One page of GET .../documents as (items, total); None for a bank not created yet
        (404). As strict as _operations_page: `items` a list of objects each with a string `id`,
        `total` an int."""
        try:
            with urllib.request.urlopen(self._request(url), timeout=self._timeout) as resp:
                page = json.load(resp)
        except urllib.error.HTTPError as exc:
            exc.close()                    # the error carries the open response body
            if exc.code == 404:
                return None
            raise RuntimeError(f"cannot list the bank's documents: HTTP {exc.code}") from None
        except ValueError:                 # not JSON, e.g. a proxy's error page
            page = None
        items = page.get("items") if isinstance(page, dict) else None
        total = page.get("total") if isinstance(page, dict) else None
        if (not isinstance(items, list)
                or not all(isinstance(item, dict) and isinstance(item.get("id"), str)
                           for item in items)
                or not isinstance(total, int) or isinstance(total, bool)):
            raise RuntimeError("cannot list the bank's documents: unexpected response")
        return items, total

    def outdated(self, doc: SinkDocument, content_hash: str) -> bool:
        """Whether the bank's copy of `doc` (its `content_hash`, from delivered) differs from
        `doc`. The same SHA-256 of the content: False, without a request. Else GET
        .../documents/<id> and compare its `original_text` with the content, both with CRLF made
        LF and trimmed, so a hash Hindsight computes otherwise costs a GET, never a re-send.
        True for a document gone meanwhile (404) and for a JSON object without a string
        `original_text`: sending again is the safe side. Raises RuntimeError "cannot read <id>
        from the bank: HTTP <code>" on any other HTTP error and "…: unexpected response" on a
        body that is not a JSON object (a proxy's page), rather than answer True: the runner
        counts the chat as failed (FAILED, rc 2) and the next run delivers it in full from the
        retry list, so a broken path to Hindsight never re-sends a document silently, run after
        run."""
        if hashlib.sha256(doc.content.encode("utf-8")).hexdigest() == content_hash:
            return False
        req = self._request(self._document_url(doc.document_id))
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
        return not isinstance(text, str) or _normalised(text) != _normalised(doc.content)


def _detail(body: bytes) -> str:
    """The `detail` of an error body like {"detail": "..."}; "" for any other body."""
    try:
        detail = json.loads(body.decode("utf-8")).get("detail")
    except (ValueError, AttributeError):          # not JSON, or JSON but not an object
        return ""
    return detail if isinstance(detail, str) else ""


def _normalised(text: str) -> str:
    """`text` as outdated compares it: CRLF made LF, trimmed at both ends."""
    return text.replace("\r\n", "\n").strip()
