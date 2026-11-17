# spine/export.py
from __future__ import annotations

import errno
import json
import os
import stat
import tempfile
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict, dataclass
from pathlib import Path

from spine.log import EventLog
from spine.schema import (
    Event,
    NormalizationError,
    RawEvent,
    finalize,
    validate_event,
)
from spine.wiki.repo import _umask

# Dump format (JSONL): first one `{"kind": "deleted", ...}` record per chat on the delete list,
# then the events ordered by offset. Event lines carry no `kind` key, so they are identical to V1
# dump lines and a V1 dump imports as a dump with an empty delete list.
_KIND_DELETED = "deleted"
# What chmod raises on a file system that keeps no Unix modes (a vfat USB stick): there is no
# mode to give the file, so it is written without one.
_NO_MODES = frozenset({errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP})


def export_jsonl(log: EventLog, out_path: str | Path) -> tuple[int, int]:
    """Write the delete list and all events to `out_path`; returns (n_events, n_deleted).

    The dump is written by replace_atomically: an export that fails leaves no partial dump, an
    earlier dump as it was, and no temp file; every failure raises OSError `cannot write
    <out_path>: <OSError>`. (That `out_path` is not the database itself is the CLI's check.)
    """
    counts = None

    def fill(temp: Path) -> None:
        nonlocal counts
        with open(temp, "w", encoding="utf-8") as fh:
            counts = _write_dump(log, fh)

    replace_atomically(out_path, fill)
    return counts


def replace_atomically(out_path: str | Path, fill: Callable[[Path], None]) -> None:
    """Write `out_path` through `fill`, which writes the whole content into the temp file it is
    given (an empty file that already has the mode below; `fill` may close and reopen it).

    The output file is `out_path`, or for a symlink the file it points to, which the content
    replaces (the link stays). The temp file lies next to the output file and replaces it only
    once `fill` returned; an earlier file keeps its mode, a first one gets the mode the umask
    gives a new file, and the temp file has that mode before `fill` writes into it (on a file
    system that keeps no modes, which refuses chmod with EPERM, ENOTSUP or EOPNOTSUPP, the file
    is written without one; any other error of chmod fails). So a write that fails leaves no
    partial file, an earlier file as it was, and no temp file. A folder as `out_path` fails
    before anything is written. Every OSError raises OSError `cannot write <out_path>:
    <OSError>`; any other exception of `fill` goes on as it is (the temp file is removed too).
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
            mode = 0o666 & ~_umask()            # no earlier file: what the umask gives a file
        # mkstemp: O_EXCL and a name nobody can guess, so two writers never share a temp file.
        fd, name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
        temp = Path(name)
        try:
            try:
                os.fchmod(fd, mode)             # before a byte of the private (0600) file
            except OSError as exc:
                if exc.errno not in _NO_MODES:
                    raise
        finally:
            os.close(fd)
        fill(temp)
        os.replace(temp, target)
    except OSError as exc:
        raise OSError(f"cannot write {out_path}: {exc}") from exc
    finally:
        if temp is not None:
            with suppress(OSError):
                temp.unlink(missing_ok=True)    # gone after os.replace


def _write_dump(log: EventLog, fh) -> tuple[int, int]:
    n_events = n_deleted = 0
    for d in log.deleted_documents():
        row = {"kind": _KIND_DELETED, "document_id": d.document_id,
               "branch_ids": list(d.branch_ids), "deleted_at": d.deleted_at}
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        n_deleted += 1
    for offset, ev in log.read_with_offsets():
        row = asdict(ev)
        row["offset"] = offset
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        n_events += 1
    return n_events, n_deleted


@dataclass(frozen=True)
class Dump:
    """A dump as read_dump parsed and checked it: its delete records (document_id, branch_ids,
    deleted_at) and its events, in the order of the file."""
    deleted: list[tuple[str, list[str], str]]
    events: list[Event]


def import_jsonl(log: EventLog, in_path: str | Path) -> tuple[int, int]:
    """Load a V2 or V1 dump into `log` (read_dump, then load_dump); returns (n_events_new,
    n_deleted)."""
    return load_dump(log, read_dump(in_path))


def read_dump(in_path: str | Path) -> Dump:
    """Parse and check a whole V2 or V1 dump, before anything is written, so a bad line aborts
    the import with nothing written. Every broken input raises NormalizationError: `cannot read
    <path>: <OSError>`, or for a bad line `line N: <reason>`. The file is read as bytes and
    decoded line by line, so an encoding error names its line too."""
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
    return Dump(deleted=deleted, events=events)


def load_dump(log: EventLog, dump: Dump) -> tuple[int, int]:
    """Write `dump` into `log`; returns (n_events_new, n_deleted). The delete list is applied
    before the events, so events of a listed chat are skipped by `EventLog.append` wherever they
    appear in the dump. n_deleted counts the delete records in the dump."""
    for document_id, branch_ids, deleted_at in dump.deleted:
        log.mark_deleted(document_id, branch_ids, deleted_at)
    return log.append(dump.events), len(dump.deleted)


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
