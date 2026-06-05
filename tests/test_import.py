# tests/test_import.py
import json
import pytest
from pathlib import Path
from spine.export import export_jsonl, import_jsonl
from spine.ingest import ingest_path
from spine.log import EventLog
from spine.schema import NormalizationError

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md"
NOW = "2026-06-05T10:00:00+00:00"

def _seed_and_export(tmp_path):
    log = EventLog(tmp_path / "db1")
    ingest_path(BASE, source="perplexity", log=log, now=NOW)
    out = tmp_path / "dump.jsonl"
    export_jsonl(log, out)
    rows1 = [(e.id, e.document_id, e.seq, e.role, e.content, e.ts, e.ts_source,
              e.ingested_at) for e in log.read()]
    log.close()
    return out, rows1

def test_roundtrip_into_fresh_db_reproduces_events(tmp_path):
    out, rows1 = _seed_and_export(tmp_path)
    log2 = EventLog(tmp_path / "db2")
    n = import_jsonl(log2, out)
    rows2 = [(e.id, e.document_id, e.seq, e.role, e.content, e.ts, e.ts_source,
              e.ingested_at) for e in log2.read()]
    assert n == 4
    assert rows2 == rows1          # faithful round-trip (ids, ts, ingested_at preserved)
    log2.close()

def test_reimport_is_idempotent(tmp_path):
    out, _ = _seed_and_export(tmp_path)
    log2 = EventLog(tmp_path / "db2")
    import_jsonl(log2, out)
    assert import_jsonl(log2, out) == 0      # second import adds nothing
    assert log2.stats()["count"] == 4
    log2.close()

def test_edited_content_gets_new_id(tmp_path):
    out, rows1 = _seed_and_export(tmp_path)
    lines = out.read_text(encoding="utf-8").splitlines()
    row0 = json.loads(lines[0])
    original_id = row0["id"]
    row0["content"] = row0["content"] + " REDACTED"
    lines[0] = json.dumps(row0, ensure_ascii=False)
    edited = tmp_path / "edited.jsonl"
    edited.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log2 = EventLog(tmp_path / "db2")
    import_jsonl(log2, edited)
    ids = [e.id for e in log2.read()]
    assert original_id not in ids            # recomputed id differs after edit
    log2.close()

def test_invalid_row_aborts_whole_import(tmp_path):
    out, _ = _seed_and_export(tmp_path)
    lines = out.read_text(encoding="utf-8").splitlines()
    row1 = json.loads(lines[1])
    row1["role"] = "system"                  # invalid role → validate_event rejects
    lines[1] = json.dumps(row1, ensure_ascii=False)
    bad = tmp_path / "bad.jsonl"
    bad.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log2 = EventLog(tmp_path / "db2")
    with pytest.raises(NormalizationError):
        import_jsonl(log2, bad)
    assert log2.stats()["count"] == 0        # all-or-nothing: nothing written
    log2.close()
