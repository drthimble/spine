import json
import re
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


def _event_line(ev, offset, **changes):
    """The dump line of `ev`, with the fields in `changes` set to other values."""
    row = asdict(ev)
    row["offset"] = offset
    row.update(changes)
    return json.dumps(row)


def _deleted_line(document_id, branch_ids):
    return json.dumps({"kind": "deleted", "document_id": document_id,
                       "branch_ids": branch_ids, "deleted_at": DEL_AT})


def _dump(tmp_path, *lines):
    dump = tmp_path / "d.jsonl"
    dump.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    return dump


def _import_error(tmp_path, dump):
    """Import `dump` into a fresh database, which must fail with nothing written; returns the
    error's text."""
    dst = EventLog(tmp_path / "dst.db")
    with pytest.raises(NormalizationError) as info:
        import_jsonl(dst, dump)
    assert list(dst.read(0)) == []
    assert dst.deleted_documents() == []
    dst.close()
    return str(info.value)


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


def test_import_rejects_an_edited_event(tmp_path):
    dump = _dump(tmp_path, _event_line(_ev("perplexity:a", "x"), 1, content="edited"))
    assert re.match(r"^line 1: id mismatch on restore: ", _import_error(tmp_path, dump))


@pytest.mark.parametrize("line", ["[1, 2]", "5", '"text"', "null"])
def test_import_rejects_a_line_that_is_not_an_object(tmp_path, line):
    assert _import_error(tmp_path, _dump(tmp_path, line)) == "line 1: not a JSON object"


def test_import_names_a_missing_key(tmp_path):
    row = json.loads(_event_line(_ev("perplexity:a", "x"), 1))
    del row["content"]
    dump = _dump(tmp_path, json.dumps(row))
    assert _import_error(tmp_path, dump) == "line 1: missing key 'content'"


def test_import_rejects_a_field_of_the_wrong_type(tmp_path):
    dump = _dump(tmp_path, _event_line(_ev("perplexity:a", "x"), 1, content=5))
    assert (_import_error(tmp_path, dump)
            == "line 1: TypeError: normalize() argument 2 must be str, not int")


@pytest.mark.parametrize("change, message", [
    ({"meta": None}, "line 1: meta is not an object: NoneType"),
    ({"ingested_at": "later"}, "line 1: ingested_at not ISO8601: 'later'"),
])
def test_import_checks_the_fields_outside_the_id(tmp_path, change, message):
    # Neither field is part of the id, so the id check alone would let the line through.
    dump = _dump(tmp_path, _event_line(_ev("perplexity:a", "x"), 1, **change))
    assert _import_error(tmp_path, dump) == message


def test_import_of_a_file_that_is_not_utf8(tmp_path):
    dump = tmp_path / "d.jsonl"
    dump.write_bytes((_event_line(_ev("perplexity:a", "x"), 1) + "\n").encode("utf-8")
                     + b"\xc4\n")
    assert re.match(r"^line 2: UnicodeDecodeError: ", _import_error(tmp_path, dump))


def test_import_of_a_missing_file(tmp_path):
    path = tmp_path / "nope.jsonl"
    assert re.match(rf"^cannot read {re.escape(str(path))}: ", _import_error(tmp_path, path))
