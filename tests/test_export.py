# tests/test_export.py
import json
from pathlib import Path
from spine.export import export_jsonl
from spine.ingest import ingest_path
from spine.log import EventLog

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md"

def test_export_writes_all_events_ordered_by_offset(tmp_path):
    log = EventLog(tmp_path / "db")
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-05T10:00:00+00:00")
    out = tmp_path / "out.jsonl"
    n = export_jsonl(log, out)
    lines = out.read_text(encoding="utf-8").splitlines()
    assert n == 4 and len(lines) == 4
    rows = [json.loads(l) for l in lines]
    assert [r["offset"] for r in rows] == sorted(r["offset"] for r in rows)
    assert rows[0]["source"] == "perplexity"
    assert isinstance(rows[0]["meta"], dict)
    log.close()
