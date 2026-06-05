# src/spine/export.py
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from spine.log import EventLog


def export_jsonl(log: EventLog, out_path: str | Path) -> int:
    n = 0
    with open(out_path, "w", encoding="utf-8") as fh:
        for offset, ev in enumerate_with_offset(log):
            row = asdict(ev)
            row["offset"] = offset
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            n += 1
    return n


def enumerate_with_offset(log: EventLog):
    # read() drops the offset column from Event; re-query to keep it for export
    cur = log._con.execute(
        "SELECT offset, id, source, document_id, seq, role, content, ts, ts_source, "
        "ingested_at, meta, schema_version FROM events ORDER BY offset")
    from spine.schema import Event
    for row in cur:
        offset = row[0]
        ev = Event(id=row[1], source=row[2], document_id=row[3], seq=row[4], role=row[5],
                   content=row[6], ts=row[7], ts_source=row[8], ingested_at=row[9],
                   meta=json.loads(row[10]), schema_version=row[11])
        yield offset, ev
