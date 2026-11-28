# tests/cli_helpers.py
"""Shared helpers for the CLI tests: spine.toml files, an SSOT to work on, its run log and
enrichments, what a sink built by the CLI receives, and a Hindsight to send to (FakeBank)."""
from __future__ import annotations

import hashlib
import io
import json
import urllib.error
import urllib.parse
from pathlib import Path

from spine import wiring
from spine.log import EventLog
from spine.messages import parse_line
from spine.runlog import RunLog
from spine.sink import hindsight
from spine.wiki.chatfile import scan_chats
from tests.enrich_helpers import put_enrichment
from tests.helpers import FakeResponse, capture_posts, ingest_copy

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md"
LORA = FIX / "How Creating a LoRA for Image Generating AI Works.md"


def hindsight_sink(name: str = "main", bank: str = "knowledge", conn: str = "") -> str:
    """The Hindsight sink `name` on `bank` with a connection [hindsight.<name>] of its own at
    http://x (`conn`: more keys of it, such as its token), the sink's table last."""
    return (f'\n[hindsight.{name}]\nurl = "http://x"\n{conn}'
            f'[sinks.{name}]\nprovider = "hindsight"\nhindsight = "{name}"\nbank = "{bank}"\n')


ONE_SINK = hindsight_sink()

WIKI = """
[sinks.wiki]
provider = "wiki"
repo = "wiki"
"""


def assert_said(out: str, code: str, line: str) -> None:
    """`out`, printed with SPINE_MESSAGES=json, has `line` right after the JSON line of a coded
    message with `code` whose English text the line holds (spine.messages.say)."""
    lines = out.splitlines()
    assert line in lines, (line, lines)
    message = parse_line(lines[lines.index(line) - 1])
    assert message is not None and message.code == code, (code, lines)
    assert message.text in line


def toml(tmp_path, content, name="spine.toml"):
    p = tmp_path / name
    p.write_text(content, encoding="utf-8")
    return p


def enrich_block(tmp_path, tags="ai\nhomelab\nmedical\ngarden\n"):
    """An [enrich] table whose tag list (`tags.txt` in tmp_path) holds `tags`."""
    tag_file = tmp_path / "tags.txt"
    tag_file.write_text(tags, encoding="utf-8")
    return f'[enrich]\nbase_url = "http://x"\nmodel = "m"\ntags = "{tag_file}"\n'


def enrich_beside(tmp_path, tags="ai\nmedical\ngarden\n"):
    """An [enrich] table to append (it starts with a line break) whose tag list `tags.txt`
    sits next to the spine.toml in tmp_path, named relative to it, and holds `tags`."""
    (tmp_path / "tags.txt").write_text(tags, encoding="utf-8")
    return '\n[enrich]\nbase_url = "http://x"\nmodel = "m"\ntags = "tags.txt"\n'


def enrich_now(db, tags, *document_ids):
    """Store a current enrichment with `tags` for each chat of `document_ids` (none given: every
    chat in the SSOT), as `spine enrich` would."""
    log = EventLog(db)
    try:
        for document_id in document_ids or log.document_ids():
            put_enrichment(db, log, document_id, tags=tags)
    finally:
        log.close()


def delete_setup(tmp_path, monkeypatch, sink, sinks_toml=ONE_SINK):
    """An SSOT holding BASE (one chat, 4 events), a spine.toml pointing at it, and every
    sink built as `sink`."""
    db = tmp_path / "d.db"
    log = EventLog(db)
    ingest_copy(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    (doc,) = log.document_ids()
    log.close()
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: sink)
    cfg = toml(tmp_path, f'db = "{db}"\n' + sinks_toml)
    return db, doc, cfg


def log_state(db, doc):
    log = EventLog(db)
    try:
        return len(log.events_for_document(doc)), log.is_deleted(doc)
    finally:
        log.close()


def runs(db, n=10):
    rl = RunLog(db)
    try:
        return rl.last(n)
    finally:
        rl.close()


def hindsight_posts(monkeypatch) -> list[dict]:
    """Let the real HindsightSink (built by the CLI) post into capture_posts; returns the list
    the items of all posts land in, as they are posted."""
    calls, items = capture_posts(monkeypatch), []
    record = hindsight.urllib.request.urlopen

    def fake_urlopen(req, timeout):
        response = record(req, timeout)
        items.extend(calls[-1]["body"]["items"])
        return response

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    return items


class FakeBank:
    """An in-memory Hindsight that answers every request a HindsightSink (a summary sink too)
    sends, per bank (the path segment after `/banks/`), as Hindsight does. Install it with
    fake_bank(monkeypatch).
    - POST …/memories stores each item's `content` under its `document_id` (replacing one there)
      and records the item in `posts[bank]`;
    - GET …/documents?limit=&offset= answers with that page of the documents, in the order they
      came, as {"items": [{"id", "content_hash"}], "total"} (content_hash: the SHA-256 of the
      content as stored; None while a test has set `hashes` to False);
    - GET …/documents/<id> answers {"id", "original_text"}, or 404;
    - DELETE …/documents/<id> removes the document (404 when there is none) and records the id
      in `deletes[bank]`;
    - GET …/operations answers with an empty page (nothing extracting);
    - a bank without any POST yet answers 404 to every GET (Hindsight creates a bank on its
      first retain).
    `docs[bank]` is {document_id: content}: a test may change it to stand for a change made in
    Hindsight. `requests` holds every request as (method, url), in order."""

    def __init__(self) -> None:
        self.docs: dict[str, dict[str, str]] = {}
        self.posts: dict[str, list[dict]] = {}
        self.deletes: dict[str, list[str]] = {}
        self.requests: list[tuple[str, str]] = []
        self.hashes = True                 # False: the listing gives no content_hash (None)

    def urlopen(self, req, timeout):
        method, url = req.get_method(), urllib.parse.urlsplit(req.full_url)
        self.requests.append((method, req.full_url))
        _, rest = url.path.split("/banks/", 1)
        bank, _, endpoint = rest.partition("/")
        if method == "POST" and endpoint == "memories":
            for item in json.loads(req.data)["items"]:
                self.docs.setdefault(bank, {})[item["document_id"]] = item["content"]
                self.posts.setdefault(bank, []).append(item)
            return FakeResponse()
        docs = self.docs.get(bank)
        if method == "DELETE" and endpoint.startswith("documents/"):
            document_id = urllib.parse.unquote(endpoint.removeprefix("documents/"))
            self.deletes.setdefault(bank, []).append(document_id)
            if docs is None or docs.pop(document_id, None) is None:
                raise _http_error(req, 404, {"detail": "Document not found"})
            return FakeResponse()
        assert method == "GET", req.full_url
        if docs is None:
            raise _http_error(req, 404, {"detail": f"Bank '{bank}' not found"})
        if endpoint == "operations":
            return _json_response({"bank_id": bank, "total": 0, "limit": 100, "offset": 0,
                                   "operations": []})
        if endpoint == "documents":
            query = urllib.parse.parse_qs(url.query)
            limit, offset = int(query["limit"][0]), int(query["offset"][0])
            items = [{"id": document_id,
                      "content_hash": (hashlib.sha256(content.encode("utf-8")).hexdigest()
                                       if self.hashes else None)}
                     for document_id, content in docs.items()]
            return _json_response({"items": items[offset:offset + limit], "total": len(items)})
        document_id = urllib.parse.unquote(endpoint.removeprefix("documents/"))
        if document_id not in docs:
            raise _http_error(req, 404, {"detail": "Document not found"})
        return _json_response({"id": document_id, "original_text": docs[document_id]})


def _json_response(value) -> FakeResponse:
    return FakeResponse(body=json.dumps(value).encode("utf-8"))


def _http_error(req, code: int, body: dict) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(req.full_url, code, "error", {},
                                  io.BytesIO(json.dumps(body).encode("utf-8")))


def fake_bank(monkeypatch) -> FakeBank:
    """A FakeBank that answers every request of the real Hindsight sinks the CLI builds."""
    bank = FakeBank()
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", bank.urlopen)
    return bank


def chat_files(repo) -> dict:
    """The readable chat files of the wiki `repo`: chat id -> path."""
    return {chat.chat_id: repo / chat.path for chat in scan_chats(repo)[0]}
