"""The fetch of an OpenWebUI source: its key owner's chats from the instance's API, with the text
of each file a message refers to, written into the source's folder as `chat-export-api.json`,
which the openwebui normalizer then reads like a browser export. spine.ingest.IngestRun runs it
(`OpenWebUINormalizer.fetch`) before it reads the folder.

`GET <url>/api/v1/chats/all` answers with NDJSON, one chat per line (older versions: a JSON
array). The browser export and this answer carry no text of an uploaded file, only a reference
in a message's `files`; `GET <url>/api/v1/files/{id}` has the text OpenWebUI extracted, at
`data.content`, which the fetch sets at the same place of the reference
(`files[i].file.data.content`). Images (`type: "image"`) are not requested.

Every failure is a FetchError whose text is safe to print: it names the configured base URL
(config forbids credentials in it), never the key."""
from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path

from spine.errtext import os_reason, typed_text
from spine.fsio import replace_atomically
from spine.request import bearer_request

# The file the fetch writes into the source's folder: on the normalizer's files_glob, and always
# the same name, so a rejected fetch stays there to be looked at until the next one replaces it.
FETCH_FILE = "chat-export-api.json"
# The socket timeout in seconds when the source sets none: the longest wait for one blocking
# step of a request (connecting, a read), not a limit on the whole request.
DEFAULT_TIMEOUT = 300.0
# What /chats/all answers with: NDJSON, or JSON from older versions.
_CHAT_TYPES = frozenset({"application/json", "application/x-ndjson"})
# Appended to a 401 or 403: the instance's settings that let a key read chats and files.
_KEY_HINT = ("; check ENABLE_API_KEYS=true, ENABLE_API_KEYS_ENDPOINT_RESTRICTIONS and "
             "API_KEYS_ALLOWED_ENDPOINTS=/api/v1/chats,/api/v1/files on the instance and that "
             "the key is valid")


class FetchError(Exception):
    """The fetch failed: `cannot fetch <url>: <why>` (or `cannot write <file>: <why>`). Safe to
    print: it never holds the key."""


def fetch(url: str, api_key: str, timeout: float, folder: Path) -> Path | None:
    """Fetch the chats of the OpenWebUI instance at the base URL `url` with `api_key` (a bearer
    token that does not follow a redirect), with `timeout` as each request's socket timeout (the
    longest wait for one blocking step, connecting or a read, not a limit on the whole fetch),
    set the text
    of every referenced file into them, and write them as a JSON array (UTF-8, atomically:
    spine.fsio.replace_atomically) to `folder / FETCH_FILE`, replacing an earlier one; returns
    that path. None, and nothing written, when the instance has no chats for the key (a new
    account is no failure).

    Raises FetchError for: no connection or a timeout; an HTTP status other than 200 (401 and
    403 with a hint to the instance's API-key settings); an answer whose content type is neither
    application/json nor application/x-ndjson (a proxy's login page) or that is no NDJSON of
    JSON objects or JSON array; a file request that fails other than with 404, or whose answer
    is no JSON (a 404 or a record without a text string leaves the reference as it is); a
    write that fails. Then nothing is written and an earlier file stays as it was."""
    base = url.rstrip("/")
    chats = _get(base + "/api/v1/chats/all", api_key, timeout, f"cannot fetch {url}: ", "chat",
                 _CHAT_TYPES, _read_chats)
    if not chats:
        return None
    texts: dict[str, str | None] = {}
    for entry in _file_references(chats):
        file_id = entry["id"]
        if file_id not in texts:
            texts[file_id] = _file_text(base, file_id, api_key, timeout, url)
        if texts[file_id] is None:
            continue
        record = entry.setdefault("file", {})
        data = record.setdefault("data", {}) if isinstance(record, dict) else None
        if isinstance(data, dict):
            data["content"] = texts[file_id]
    target = Path(folder) / FETCH_FILE

    def fill(temp: Path) -> None:
        # ASCII escapes: a lone surrogate (a JSON "\ud800") cannot be written as UTF-8.
        with open(temp, "w", encoding="utf-8") as fh:
            json.dump(chats, fh)

    try:
        # The source's folder may hold a link by that name: replace it, never write through it.
        replace_atomically(target, fill, follow_symlinks=False)
    except OSError as exc:
        raise FetchError(f"cannot write {target}: {os_reason(exc)}") from None
    return target


def _get(target: str, api_key: str, timeout: float, where: str, noun: str,
         types: frozenset[str], read: Callable, *, missing_ok: bool = False):
    """GET `target` (`api_key` as its bearer token, `timeout` its socket timeout) and return
    `read(response,
    failure)`, where `failure(why)` makes the FetchError `<where>not <noun> data (<type>):
    <why>`. Every FetchError starts with `where`: an answer whose content type is outside
    `types` is `not <noun> data (<type>)`, a status other than 200 `HTTP <code> <reason>` (for
    401 and 403 with _KEY_HINT), a failed connection, a timeout or a broken answer its
    exception's type and text. With `missing_ok` a 404 returns None."""
    try:
        with urllib.request.urlopen(bearer_request(target, api_key=api_key),
                                    timeout=timeout) as resp:
            if resp.status != 200:
                raise FetchError(f"{where}HTTP {resp.status} {resp.reason}")
            media = _media_type(resp)
            if media not in types:
                raise FetchError(f"{where}not {noun} data ({media})")
            return read(resp, lambda why: FetchError(f"{where}not {noun} data ({media}): {why}"))
    except urllib.error.HTTPError as exc:
        exc.close()                              # it carries the open response body
        if exc.code == 404 and missing_ok:
            return None
        hint = _KEY_HINT if exc.code in (401, 403) else ""
        raise FetchError(f"{where}HTTP {exc.code} {exc.reason}{hint}") from None
    except urllib.error.URLError as exc:         # no connection: its reason says why
        cause = exc.reason if isinstance(exc.reason, BaseException) else exc
        raise FetchError(f"{where}{typed_text(cause)}") from None
    except (OSError, http.client.HTTPException, ValueError) as exc:   # a timeout, a broken answer
        raise FetchError(f"{where}{typed_text(exc)}") from None


def _media_type(resp) -> str:
    """The response's media type without its parameters, lowercase; `no content type` when it
    sends none."""
    value = resp.headers.get("Content-Type")
    return value.split(";", 1)[0].strip().lower() if value else "no content type"


def _read_chats(resp, failure: Callable[[str], FetchError]) -> list:
    """The chats of a /chats/all answer, read as it streams in: a JSON array when its first
    non-blank character is `[`, else NDJSON, one JSON object per non-blank line. A body that is
    neither raises `failure(why)`."""
    chats = []
    for number, raw in enumerate(resp, start=1):
        line = raw.strip()
        if not line:
            continue
        try:
            if not chats and line.startswith(b"["):
                return json.loads((raw + resp.read()).decode("utf-8"))
            chat = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError) as exc:      # JSON or UTF-8
            raise failure(f"line {number}: {typed_text(exc)}") from None
        if not isinstance(chat, dict):
            raise failure(f"line {number} is no JSON object")
        chats.append(chat)
    return chats


def _file_text(base: str, file_id: str, api_key: str, timeout: float, url: str) -> str | None:
    """The text OpenWebUI extracted from the file `file_id` (its record's `data.content`); None
    for a 404 (a deleted file) or a record without a text string (still in work)."""
    return _get(f"{base}/api/v1/files/{urllib.parse.quote(file_id, safe='')}", api_key, timeout,
                f"cannot fetch {url}: file {file_id!r}: ", "file", frozenset({"application/json"}),
                _read_file, missing_ok=True)


def _read_file(resp, failure: Callable[[str], FetchError]) -> str | None:
    """The `data.content` string of a file record; None when there is none. A body that is no
    JSON raises `failure(why)`."""
    try:
        record = json.loads(resp.read().decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise failure(typed_text(exc)) from None
    data = record.get("data") if isinstance(record, dict) else None
    text = data.get("content") if isinstance(data, dict) else None
    return text if isinstance(text, str) else None


def _file_references(chats: list) -> Iterator[dict]:
    """Each `files` entry of type "file" with a non-empty string id, in every message of the
    chats' `chat.history.messages`; anything shaped otherwise is passed over (the normalizer
    judges the shape)."""
    for chat in chats:
        inner = chat.get("chat") if isinstance(chat, dict) else None
        history = inner.get("history") if isinstance(inner, dict) else None
        messages = history.get("messages") if isinstance(history, dict) else None
        if not isinstance(messages, dict):
            continue
        for message in messages.values():
            files = message.get("files") if isinstance(message, dict) else None
            if not isinstance(files, list):
                continue
            for entry in files:
                if (isinstance(entry, dict) and entry.get("type") == "file"
                        and isinstance(entry.get("id"), str) and entry["id"]):
                    yield entry
