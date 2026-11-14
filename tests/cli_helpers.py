# tests/cli_helpers.py
"""Shared helpers for the CLI tests: spine.toml files, an SSOT to work on, its run log and
enrichments, and what a sink built by the CLI receives."""
from __future__ import annotations

from pathlib import Path

from spine import wiring
from spine.ingest import ingest_path
from spine.log import EventLog
from spine.runlog import RunLog
from spine.sink import hindsight
from spine.wiki.chatfile import scan_chats
from tests.enrich_helpers import put_enrichment
from tests.helpers import capture_posts

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md"
LORA = FIX / "How Creating a LoRA for Image Generating AI Works.md"

ONE_SINK = """
[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://x"
bank = "knowledge"
"""

WIKI = """
[[sink]]
name = "wiki"
provider = "wiki"
repo = "wiki"
"""


class NoDeleteSink:
    """A sink without the optional delete hook (like RadarSink)."""
    namespace = "r"

    def upsert(self, doc, *, async_=False):
        pass


def toml(tmp_path, text, name="spine.toml"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def enrich_block(tmp_path, areas="ai\nhomelab\nmedical\ngarden\n"):
    """An [enrich] table whose area list (`areas.txt` in tmp_path) holds `areas`."""
    area_file = tmp_path / "areas.txt"
    area_file.write_text(areas, encoding="utf-8")
    return f'[enrich]\nbase_url = "http://x"\nmodel = "m"\nareas = "{area_file}"\n'


def enrich_now(db, areas, *document_ids):
    """Store a current enrichment with `areas` for each chat of `document_ids` (none given: every
    chat in the SSOT), as `spine enrich` would."""
    log = EventLog(db)
    try:
        for document_id in document_ids or log.document_ids():
            put_enrichment(db, log, document_id, areas=areas)
    finally:
        log.close()


def delete_setup(tmp_path, monkeypatch, sink, sinks_toml=ONE_SINK):
    """An SSOT holding BASE (one chat, 4 events), a spine.toml pointing at it, and every
    sink built as `sink`."""
    db = tmp_path / "d.db"
    log = EventLog(db)
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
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
    calls, items = capture_posts(monkeypatch, hindsight), []
    record = hindsight.urllib.request.urlopen

    def fake_urlopen(req, timeout):
        response = record(req, timeout)
        items.extend(calls[-1]["body"]["items"])
        return response

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    return items


def chat_files(repo) -> dict:
    """The readable chat files of the wiki `repo`: chat id -> path."""
    return {chat.chat_id: repo / chat.path for chat in scan_chats(repo)[0]}


def text(path) -> str:
    return path.read_bytes().decode("utf-8")
