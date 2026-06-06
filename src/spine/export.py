# src/spine/export.py
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from spine.log import EventLog
from spine.schema import (
    Event,
    NormalizationError,
    RawEvent,
    finalize,
    validate_event,
)


def export_jsonl(log: EventLog, out_path: str | Path) -> int:
    n = 0
    with open(out_path, "w", encoding="utf-8") as fh:
        for offset, ev in _iter_events_with_offset(log):
            row = asdict(ev)
            row["offset"] = offset
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            n += 1
    return n


def _iter_events_with_offset(log: EventLog):
    # read() drops the offset column from Event; re-query to keep it for export
    cur = log._con.execute(
        "SELECT offset, id, source, document_id, prev_id, role, content, ts, ts_source, "
        "ingested_at, meta, schema_version FROM events ORDER BY offset")
    for row in cur:
        ev = Event(id=row[1], source=row[2], document_id=row[3], prev_id=row[4], role=row[5],
                   content=row[6], ts=row[7], ts_source=row[8], ingested_at=row[9],
                   meta=json.loads(row[10]), schema_version=row[11])
        yield row[0], ev


def import_jsonl(log: EventLog, in_path: str | Path) -> int:
    events = []
    with open(in_path, "r", encoding="utf-8") as fh:
        for n, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                raw = RawEvent(
                    source=row["source"], document_id=row["document_id"],
                    role=row["role"], content=row["content"], ts=row["ts"],
                    ts_source=row["ts_source"], meta=row["meta"],
                )
                ev = finalize(raw, prev_id=row["prev_id"], ingested_at=row["ingested_at"])
                validate_event(ev)
                if ev.id != row["id"]:
                    raise NormalizationError(f"id mismatch on restore: {ev.id} != {row['id']}")
            except (json.JSONDecodeError, KeyError, NormalizationError) as exc:
                raise NormalizationError(f"line {n}: {exc}") from exc
            events.append(ev)
    return log.append(events)
