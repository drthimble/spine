# tests/test_import.py
from pathlib import Path
from spine.export import export_jsonl, import_jsonl
from spine.ingest import ingest_path
from spine.log import EventLog

FIX = Path("tests/fixtures/perplexity")
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
FORK = "Wie kann ich aus Perplexity meine Chats exportiere-3.md"
ING = "2026-06-06T00:00:00+00:00"


def test_export_import_roundtrip_preserves_lineage(tmp_path):
    src = EventLog(tmp_path / "src.db")
    ingest_path(FIX / BASE, source="perplexity", log=src, now=ING)
    ingest_path(FIX / FORK, source="perplexity", log=src, now=ING)
    out = tmp_path / "dump.jsonl"
    n = export_jsonl(src, out)
    src_ids = [(e.id, e.prev_id) for e in src.read(0)]
    src.close()

    dst = EventLog(tmp_path / "dst.db")
    imported = import_jsonl(dst, out)
    assert imported == n
    dst_ids = [(e.id, e.prev_id) for e in dst.read(0)]
    assert dst_ids == src_ids            # ids + prev_id chain identical after restore
    dst.close()
