# tests/test_export.py
import json
import os
import stat
from pathlib import Path
from spine.export import export_jsonl
from spine.ingest import ingest_path
from spine.log import EventLog
from spine.schema import RawEvent, finalize
from tests.enrich_helpers import put_enrichment

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md"
DEL_AT = "2026-11-11T00:00:00+00:00"


def _ev(doc, content, prev=None):
    return finalize(RawEvent("perplexity", doc, "user", content, None, "ingest", {}),
                    prev_id=prev, ingested_at="2026-11-11T00:00:00+00:00")


def test_export_writes_all_events_ordered_by_offset(tmp_path):
    log = EventLog(tmp_path / "db")
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-05T10:00:00+00:00")
    out = tmp_path / "out.jsonl"
    n, _ = export_jsonl(log, out)
    lines = out.read_text(encoding="utf-8").splitlines()
    assert n == 4 and len(lines) == 4
    rows = [json.loads(l) for l in lines]
    assert [r["offset"] for r in rows] == sorted(r["offset"] for r in rows)
    assert rows[0]["source"] == "perplexity"
    assert isinstance(rows[0]["meta"], dict)
    log.close()


def test_export_without_deletions_writes_v1_compatible_lines(tmp_path):
    log = EventLog(tmp_path / "db")
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-05T10:00:00+00:00")
    out = tmp_path / "out.jsonl"
    assert export_jsonl(log, out) == (4, 0)
    rows = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 4
    assert all("kind" not in r for r in rows)
    log.close()


def test_export_writes_delete_records_before_events(tmp_path):
    log = EventLog(tmp_path / "db")
    log.append([_ev("perplexity:a", "x"), _ev("perplexity:b", "y")])
    log.mark_deleted("perplexity:b", ["perplexity:b", "perplexity:b#1"], DEL_AT)
    log.purge_document("perplexity:b")
    out = tmp_path / "out.jsonl"
    assert export_jsonl(log, out) == (1, 1)
    first, second = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines()]
    assert first == {"kind": "deleted", "document_id": "perplexity:b",
                     "branch_ids": ["perplexity:b", "perplexity:b#1"], "deleted_at": DEL_AT}
    assert "kind" not in second and second["document_id"] == "perplexity:a"
    log.close()


def test_export_leaves_the_enrichment_out(tmp_path):
    log = EventLog(tmp_path / "db")
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-05T10:00:00+00:00")
    (doc,) = log.document_ids()
    before, after = tmp_path / "before.jsonl", tmp_path / "after.jsonl"
    assert export_jsonl(log, before) == (4, 0)
    put_enrichment(tmp_path / "db", log, doc)
    assert export_jsonl(log, after) == (4, 0)
    assert after.read_bytes() == before.read_bytes()
    log.close()


def test_export_keeps_the_mode_of_an_earlier_dump(tmp_path, monkeypatch):
    """Review Focus 4: the new dump replaces the old one with the old one's mode, which the
    temp file has before anything is written into it (a private dump is never readable)."""
    from spine import export

    log = EventLog(tmp_path / "db")
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-05T10:00:00+00:00")
    out = tmp_path / "out.jsonl"
    export_jsonl(log, out)
    out.chmod(0o600)
    modes = []
    write_dump = export._write_dump

    def noting_the_mode(log, fh):
        modes.append(stat.S_IMODE(os.fstat(fh.fileno()).st_mode))
        return write_dump(log, fh)

    monkeypatch.setattr(export, "_write_dump", noting_the_mode)
    export_jsonl(log, out)
    log.close()
    assert modes == [0o600]
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


def test_export_writes_through_a_symlink(tmp_path):
    """Review Focus 4: the dump replaces the file the link points to; the link stays."""
    log = EventLog(tmp_path / "db")
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-05T10:00:00+00:00")
    real = tmp_path / "keep" / "dump.jsonl"
    real.parent.mkdir()
    real.write_text("old\n", encoding="utf-8")
    link = tmp_path / "latest.jsonl"
    link.symlink_to(real)
    n, n_deleted = export_jsonl(log, link)
    log.close()
    assert n > 0 and n_deleted == 0
    assert link.is_symlink() and link.resolve() == real.resolve()
    assert len(real.read_text(encoding="utf-8").splitlines()) == n
    assert [*tmp_path.glob("*.tmp"), *real.parent.glob("*.tmp")] == []
