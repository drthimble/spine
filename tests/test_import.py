import json
from dataclasses import asdict
from pathlib import Path

import pytest

from spine.export import export_jsonl, import_jsonl
from spine.ingest import ingest_path
from spine.log import EventLog
from spine.schema import NormalizationError, RawEvent, finalize

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
FORK = "Wie kann ich aus Perplexity meine Chats exportiere-3.md"
ING = "2026-06-06T00:00:00+00:00"
DEL_AT = "2026-11-11T00:00:00+00:00"


def _ev(doc, content, prev=None):
    return finalize(RawEvent("perplexity", doc, "user", content, None, "ingest", {}),
                    prev_id=prev, ingested_at="2026-11-11T00:00:00+00:00")


def _event_line(ev, offset):
    row = asdict(ev)
    row["offset"] = offset
    return json.dumps(row)


def _deleted_line(document_id, branch_ids):
    return json.dumps({"kind": "deleted", "document_id": document_id,
                       "branch_ids": branch_ids, "deleted_at": DEL_AT})


def test_export_import_roundtrip_preserves_lineage(tmp_path):
    src = EventLog(tmp_path / "src.db")
    ingest_path(FIX / BASE, source="perplexity", log=src, now=ING)
    ingest_path(FIX / FORK, source="perplexity", log=src, now=ING)
    out = tmp_path / "dump.jsonl"
    n, _ = export_jsonl(src, out)
    assert n > 0                         # an empty database would pass the comparison below
    src_ids = [(e.id, e.prev_id) for e in src.read(0)]
    src.close()

    dst = EventLog(tmp_path / "dst.db")
    imported, _ = import_jsonl(dst, out)
    assert imported == n
    dst_ids = [(e.id, e.prev_id) for e in dst.read(0)]
    assert dst_ids == src_ids            # ids + prev_id chain identical after restore
    dst.close()


def test_v2_roundtrip_carries_delete_list(tmp_path):
    src = EventLog(tmp_path / "src.db")
    src.append([_ev("perplexity:a", "x"), _ev("perplexity:b", "y")])
    src.mark_deleted("perplexity:b", ["perplexity:b"], DEL_AT)
    src.purge_document("perplexity:b")
    assert export_jsonl(src, tmp_path / "d.jsonl") == (1, 1)
    dst = EventLog(tmp_path / "dst.db")
    assert import_jsonl(dst, tmp_path / "d.jsonl") == (1, 1)
    assert dst.is_deleted("perplexity:b")
    assert dst.deleted_documents() == src.deleted_documents()
    assert [e.id for e in dst.read(0)] == [e.id for e in src.read(0)]
    src.close()
    dst.close()


def test_import_rejects_unknown_kind(tmp_path):
    dump = tmp_path / "d.jsonl"
    dump.write_text(_deleted_line("perplexity:b", ["perplexity:b"]) + "\n"
                    + json.dumps({"kind": "tag", "document_id": "perplexity:a"}) + "\n",
                    encoding="utf-8")
    dst = EventLog(tmp_path / "dst.db")
    with pytest.raises(NormalizationError, match=r"line 2: unknown kind 'tag'"):
        import_jsonl(dst, dump)
    assert dst.deleted_documents() == []   # a bad line aborts before anything is written
    dst.close()


def test_import_skips_events_of_a_listed_chat(tmp_path):
    a, b = _ev("perplexity:a", "x"), _ev("perplexity:b", "y")
    dump = tmp_path / "d.jsonl"
    dump.write_text("\n".join([_deleted_line("perplexity:b", ["perplexity:b"]),
                               _event_line(a, 1), _event_line(b, 2)]) + "\n",
                    encoding="utf-8")
    dst = EventLog(tmp_path / "dst.db")
    assert import_jsonl(dst, dump) == (1, 1)
    assert dst.is_deleted("perplexity:b")
    assert dst.events_for_document("perplexity:b") == []
    assert [e.id for e in dst.read(0)] == [a.id]
    dst.close()


@pytest.mark.parametrize("record", [
    {"kind": "deleted", "document_id": "perplexity:b", "deleted_at": DEL_AT},
    {"kind": "deleted", "document_id": "perplexity:b", "branch_ids": "perplexity:b",
     "deleted_at": DEL_AT},
])
def test_import_rejects_malformed_delete_record(tmp_path, record):
    dump = tmp_path / "d.jsonl"
    dump.write_text(json.dumps(record) + "\n", encoding="utf-8")
    dst = EventLog(tmp_path / "dst.db")
    with pytest.raises(NormalizationError, match=r"line 1: "):
        import_jsonl(dst, dump)
    assert dst.deleted_documents() == []
    dst.close()
