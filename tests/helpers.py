# tests/helpers.py
"""Shared helpers for the tests of several modules."""
from __future__ import annotations

import http.server
import io
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import warnings
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Self

import pytest

from spine.ingest import IngestSummary, ingest_path
from spine.log import EventLog, document_title
from spine.schema import Event, RawEvent, finalize

_FIXTURES = Path(__file__).parent / "fixtures"
# spine.toml's author, which a wiki sink needs (config.author_missing): the chat files of a
# wiki carry `author: "spine:<AUTHOR>"`. AUTHOR_LINE is the top-level line that sets it.
AUTHOR = "Ada Example"
AUTHOR_LINE = f'author = "{AUTHOR}"\n'

# Per source, a fixture file that ingests to 4 events (hermes, hermes-legacy: two sessions of two
# turns).
FOUR_EVENT_FILES = {
    "perplexity": (_FIXTURES / "perplexity"
                   / "Wie kann ich aus Perplexity meine Chats exportiere.md"),
    "chatgpt": _FIXTURES / "chatgpt" / "linear.json",
    "claude-chat": _FIXTURES / "claude_chat" / "linear.json",
    "claude-code": _FIXTURES / "claude_code" / "linear.jsonl",
    "hermes": _FIXTURES / "hermes" / "session_export_multi.jsonl",
    "hermes-legacy": _FIXTURES / "hermes_legacy" / "session_export_multi.jsonl",
}

# What Claude Code puts in front of an operator's first message: injected notices (one with an
# attribute) before the text the operator typed.
REMINDERS = ("<system-reminder>\nYou are operating in a git worktree.\n</system-reminder>\n\n"
             '<system-reminder origin="app">\nLinked sessions now: …\n</system-reminder>\n')

# The rejection reason of `latin1.md` from dir_with_a_latin1_file.
LATIN1_REASON = "UnicodeDecodeError: 'utf-8' codec can't decode byte 0xc4 in position 2: invalid continuation byte"

# The texts of spine.enrich.llm, spelled out once so a change of them fails the tests.
REPAIR = "Your reply was not valid: {error}. Reply with the corrected JSON object only."
# `limit` is " (8192)" for a client that names its max_output_tokens, "" for one that does not.
LENGTH_ERROR = ("output cut off at max_output_tokens{limit}: run spine check --enrich (it finds "
                "what turns the model's thinking off, or says what is left), or raise [enrich] "
                "max_output_tokens")

# Marks a test that needs a folder its user cannot list (root lists any folder).
needs_an_unlistable_folder = pytest.mark.skipif(
    os.name != "posix" or os.geteuid() == 0, reason="needs a folder the user cannot list")

# Marks a test (or, as `pytestmark`, a module) that runs the git command.
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs the git command")


def chat_title(db, document_id: str) -> str:
    """The title of the chat `document_id` of the SSOT `db`, as spine.log.document_title
    gives it from its first event."""
    log = EventLog(db)
    try:
        first = log.events_for_document(document_id)[0]
        return document_title(first.meta, first.content)
    finally:
        log.close()


def table_names(db) -> set[str]:
    """The names of the tables of the SQLite file `db`, read-only."""
    con = sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        con.close()


def alive(pid: int) -> bool:
    """Whether the process `pid` still runs."""
    if sys.platform == "win32":          # os.kill(pid, 0) sends Ctrl+C there
        listed = subprocess.run(["tasklist", "/NH", "/FI", f"PID eq {pid}"], capture_output=True,
                                text=True, check=True).stdout
        return str(pid) in listed.split()
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def raising(exc: BaseException):
    """A function that takes any arguments and raises `exc`: a stand-in to monkeypatch."""
    def fail(*args, **kwargs):
        raise exc
    return fail


def read_events(log) -> list[Event]:
    """Every event of the EventLog `log`, in offset order."""
    return [ev for _, ev in log.read_with_offsets()]


def make_event(document_id: str, content: str, prev: str | None = None, *,
               role: str | None = "user", ts: str | None = None, meta: dict | None = None,
               source: str = "perplexity", ingested_at: str = "2026-11-11T00:00:00+00:00") -> Event:
    """An event as a normalizer would give it, finalized: ts_source "original" with a ts,
    "ingest" without; meta {} by default."""
    raw = RawEvent(source, document_id, role, content, ts,
                   "ingest" if ts is None else "original", {} if meta is None else meta)
    return finalize(raw, prev_id=prev, ingested_at=ingested_at)


class FakeResponse:
    """What urlopen returns in a test: `status` (200), usable in `with`, `read()` -> `body`."""

    def __init__(self, status: int = 200, body: bytes = b"") -> None:
        self.status = status
        self.body = body

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def read(self) -> bytes:
        return self.body


def auth_follows_redirect(req: urllib.request.Request) -> bool:
    """Whether urllib's redirect handler would copy the Authorization header of `req` (a GET or
    a POST) into the request it sends after a redirect to another host."""
    new = urllib.request.HTTPRedirectHandler().redirect_request(
        req, io.BytesIO(), 302, "Found", {}, "http://elsewhere.invalid/")
    return new.has_header("Authorization")


def capture_posts(monkeypatch) -> list[dict]:
    """Patch `urllib.request.urlopen`; every request is recorded as {"url", "method",
    "auth", "ctype", "body" (the parsed JSON), "timeout"} and answered with FakeResponse()."""
    calls = []

    def fake_urlopen(req, timeout):
        calls.append({"url": req.full_url, "method": req.get_method(),
                      "auth": req.get_header("Authorization"),
                      "ctype": req.get_header("Content-type"),
                      "body": json.loads(req.data), "timeout": timeout})
        return FakeResponse()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return calls


def answer_probes(monkeypatch, status: int, body: bytes = b"") -> list[dict]:
    """Patch `urllib.request.urlopen` to answer every request with `status` and `body`: a 2xx as
    a FakeResponse, any other status raised as an HTTPError carrying `body`. Every request is
    recorded as {"url", "method", "auth", "timeout", "error" (the HTTPError raised, or None)}."""
    calls = []

    def fake_urlopen(req, timeout):
        call = {"url": req.full_url, "method": req.get_method(),
                "auth": req.get_header("Authorization"), "timeout": timeout, "error": None}
        calls.append(call)
        if 200 <= status < 300:
            return FakeResponse(status, body)
        call["error"] = urllib.error.HTTPError(req.full_url, status, "status", {},
                                               io.BytesIO(body))
        raise call["error"]

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return calls


@contextmanager
def silent_endpoint() -> Iterator[str]:
    """An HTTP endpoint that accepts every connection and never answers: a socket on 127.0.0.1
    whose thread accepts and holds the connections. Yields its base URL
    ("http://127.0.0.1:<port>"); afterwards the thread ends and every socket is closed."""
    server = socket.create_server(("127.0.0.1", 0))
    address = server.getsockname()
    held: list[socket.socket] = []
    stop = threading.Event()

    def accept() -> None:
        while not stop.is_set():
            held.append(server.accept()[0])

    thread = threading.Thread(target=accept, daemon=True)
    thread.start()
    try:
        yield f"http://{address[0]}:{address[1]}"
    finally:
        stop.set()
        socket.create_connection(address).close()    # wakes the accept, so the thread ends
        thread.join(timeout=5)
        for conn in held:
            conn.close()
        server.close()


def text(path: Path) -> str:
    """The file at `path` decoded as UTF-8, its line ends as they are (CRLF stays CRLF)."""
    return path.read_bytes().decode("utf-8")


def copy_to(tmp_path: Path, src: Path, name: str | None = None) -> Path:
    """A copy of the file or folder `src` in `tmp_path`, under `name` (default: its own name);
    returns the copy's path. Ingest a fixture of a format that consumes its files (claude-chat,
    chatgpt, perplexity, hermes) only through a copy: ingest removes a file once it is in."""
    dest = tmp_path / (name or src.name)
    if src.is_dir():
        return Path(shutil.copytree(src, dest))
    return Path(shutil.copy(src, dest))


def ingest_copy(src: Path, **kwargs) -> IngestSummary:
    """`ingest_path(…, **kwargs)` on a copy of the fixture file or folder `src`, made under its
    own name in a temporary folder: a format that consumes its files removes the copy, never the
    fixture."""
    with tempfile.TemporaryDirectory() as tmp:
        return ingest_path(copy_to(Path(tmp), src), **kwargs)


def export_zip(folder: Path, *entries: tuple[str, bytes],
               name: str = "conversations-000.zip") -> Path:
    """A zip `folder / name` as claude.ai's official export gives it, holding the `entries`
    (name, data) in order, a name twice if given twice; without `entries`, the one entry
    `conversations.json` with the fixture claude_chat/blocks_export.json. Returns its path."""
    if not entries:
        entries = (("conversations.json",
                    (_FIXTURES / "claude_chat" / "blocks_export.json").read_bytes()),)
    path = folder / name
    with zipfile.ZipFile(path, "w") as zf, warnings.catch_warnings():
        warnings.simplefilter("ignore")          # zipfile warns of a duplicate name
        for entry, data in entries:
            zf.writestr(entry, data)
    return path


def dir_with_a_latin1_file(tmp_path: Path, *good: Path) -> tuple[Path, Path]:
    """A folder `tmp_path / "in"` holding a copy of each `good` file and `latin1.md`, a Markdown
    file that is not UTF-8 (`# Ärger` in Latin-1); returns (folder, latin1.md)."""
    folder = tmp_path / "in"
    folder.mkdir()
    for path in good:
        shutil.copy(path, folder)
    latin1 = folder / "latin1.md"
    latin1.write_bytes("# Ärger\n".encode("latin-1"))
    return folder, latin1


def unlistable_folder(parent: Path, *files: Path, name: str = "locked"):
    """A folder `parent / name` holding a copy of each of `files`, which cannot be listed
    (mode 000) while the block runs; its mode is restored afterwards, so the test's tmp_path can
    be removed. Use with @needs_an_unlistable_folder."""
    return _folder_with_mode(parent, files, name, 0)


def unsearchable_folder(parent: Path, *files: Path, name: str = "unsearchable"):
    """Like unlistable_folder, but with mode 444: the folder can be listed, yet its files
    cannot be reached (no `stat`, no `open`)."""
    return _folder_with_mode(parent, files, name, 0o444)


@contextmanager
def _folder_with_mode(parent: Path, files: tuple[Path, ...], name: str,
                      mode: int) -> Iterator[Path]:
    folder = parent / name
    folder.mkdir()
    for path in files:
        shutil.copy(path, folder)
    folder.chmod(mode)
    try:
        yield folder
    finally:
        folder.chmod(0o755)


def scripted_reply(status: int, body: bytes | str | object = "",
                   ctype: str | None = "application/json", delay: float = 0.0):
    """A ScriptedServer answer: after `delay` seconds, HTTP `status` with `body` (bytes, text,
    or a value sent as JSON) as `ctype` (no Content-Type when None)."""
    if not isinstance(body, bytes):
        body = (body if isinstance(body, str) else json.dumps(body)).encode("utf-8")

    def answer(handler) -> None:
        time.sleep(delay)
        handler.send_response(status)
        if ctype is not None:
            handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
    return answer


class ScriptedServer:
    """A local HTTP server on 127.0.0.1 (`url`) answering a GET of each path of `routes` with
    its scripted_reply (404 for any other path), recording every request as (path, its
    Authorization header) in `requests`. `close` stops it."""

    def __init__(self, routes: dict) -> None:
        self.routes = routes
        self.requests: list[tuple[str, str | None]] = []
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                server.requests.append((self.path, self.headers.get("Authorization")))
                server.routes.get(self.path, scripted_reply(404, {"detail": "Not Found"}))(self)

            def log_message(self, *args) -> None:
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01},
                         daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
