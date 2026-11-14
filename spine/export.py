# spine/export.py
from __future__ import annotations

import errno
import json
import os
import stat
from contextlib import suppress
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

# Dump format (JSONL): first one `{"kind": "deleted", ...}` record per chat on the delete list,
# then the events ordered by offset. Event lines carry no `kind` key, so they are identical to V1
# dump lines and a V1 dump imports as a dump with an empty delete list.
_KIND_DELETED = "deleted"


def export_jsonl(log: EventLog, out_path: str | Path) -> tuple[int, int]:
    """Write the delete list and all events to `out_path`; returns (n_events, n_deleted).

    The output file is `out_path`, or for a symlink the file it points to, which the dump
    replaces (the link stays). The dump goes into a temp file next to the output file, which
    replaces it only once the whole dump is written; an earlier dump keeps its mode, which the
    temp file has before anything is written into it. So an export that fails leaves no partial
    dump, an earlier dump as it was, and no temp file. A folder as `out_path` fails before
    anything is written. Every failure raises OSError `cannot write <out_path>: <OSError>`.
    """
    out_path = Path(out_path)
    temp = None
    try:
        # Through a symlink: the file it points to. Not Path.resolve, which raises RuntimeError
        # for a symlink loop before Python 3.13; realpath leaves the loop to fail below.
        target = Path(os.path.realpath(out_path))
        if target.is_dir():                     # `.`, `/`, `""`: before anything is written
            raise OSError(errno.EISDIR, os.strerror(errno.EISDIR), str(out_path))
        try:
            mode = stat.S_IMODE(target.stat().st_mode)
        except FileNotFoundError:
            mode = None                         # no earlier dump
        # Not mkstemp, which makes the file private: open() gives a first dump the umask's mode.
        # The pid keeps two exports to the same path apart.
        temp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        with open(temp, "w", encoding="utf-8") as fh:
            if mode is not None:                # before a byte of a private dump is written
                os.chmod(temp, mode)
            counts = _write_dump(log, fh)
        os.replace(temp, target)
    except OSError as exc:
        raise OSError(f"cannot write {out_path}: {exc}") from exc
    finally:
        if temp is not None:
            with suppress(OSError):
                temp.unlink(missing_ok=True)    # gone after os.replace
    return counts


def _write_dump(log: EventLog, fh) -> tuple[int, int]:
    n_events = n_deleted = 0
    for d in log.deleted_documents():
        row = {"kind": _KIND_DELETED, "document_id": d.document_id,
               "branch_ids": list(d.branch_ids), "deleted_at": d.deleted_at}
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        n_deleted += 1
    for offset, ev in _iter_events_with_offset(log):
        row = asdict(ev)
        row["offset"] = offset
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        n_events += 1
    return n_events, n_deleted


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


def import_jsonl(log: EventLog, in_path: str | Path) -> tuple[int, int]:
    """Load a V2 or V1 dump; returns (n_events_new, n_deleted).

    The whole file is parsed and checked before anything is written, so a bad line aborts the
    import with nothing written. Every broken input raises NormalizationError: `cannot read
    <path>: <OSError>`, or for a bad line `line N: <reason>`. The file is read as bytes and
    decoded line by line, so an encoding error names its line too. The delete list is applied
    before the events, so events of a listed chat are skipped by `EventLog.append` wherever they
    appear in the dump. n_deleted counts the delete records in the dump."""
    deleted: list[tuple[str, list[str], str]] = []
    events = []
    try:
        with open(in_path, "rb") as fh:
            for n, line in enumerate(fh, start=1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line.decode("utf-8"))
                    if not isinstance(row, dict):
                        raise NormalizationError("not a JSON object")
                    if "kind" not in row:
                        events.append(_parse_event(row))
                    elif row["kind"] == _KIND_DELETED:
                        deleted.append(_parse_deleted(row))
                    else:
                        raise NormalizationError(f"unknown kind {row['kind']!r}")
                except NormalizationError as exc:
                    raise NormalizationError(f"line {n}: {exc}") from exc
                except KeyError as exc:
                    raise NormalizationError(f"line {n}: missing key {exc}") from exc
                except Exception as exc:             # a wrong type, bad JSON, bad UTF-8, ...
                    raise NormalizationError(f"line {n}: {type(exc).__name__}: {exc}") from exc
    except OSError as exc:
        raise NormalizationError(f"cannot read {in_path}: {exc}") from exc
    for document_id, branch_ids, deleted_at in deleted:
        log.mark_deleted(document_id, branch_ids, deleted_at)
    return log.append(events), len(deleted)


def _parse_event(row: dict) -> Event:
    raw = RawEvent(
        source=row["source"], document_id=row["document_id"],
        role=row["role"], content=row["content"], ts=row["ts"],
        ts_source=row["ts_source"], meta=row["meta"],
    )
    ev = finalize(raw, prev_id=row["prev_id"], ingested_at=row["ingested_at"])
    validate_event(ev)
    if ev.id != row["id"]:
        raise NormalizationError(f"id mismatch on restore: {ev.id} != {row['id']}")
    return ev


def _parse_deleted(row: dict) -> tuple[str, list[str], str]:
    document_id, branch_ids, deleted_at = row["document_id"], row["branch_ids"], row["deleted_at"]
    if not (isinstance(document_id, str) and isinstance(deleted_at, str)
            and isinstance(branch_ids, list) and all(isinstance(b, str) for b in branch_ids)):
        raise NormalizationError(f"malformed delete record for {document_id!r}")
    return document_id, branch_ids, deleted_at
