# spine/ingest.py
from __future__ import annotations

import os
import stat
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import ClassVar, Iterable

from spine.log import EventLog
from spine.normalizer import NORMALIZERS, Normalizer
from spine.schema import Event, NormalizationError, RawEvent, finalize, validate_event


@dataclass
class IngestSummary:
    n_files: int = 0
    n_new: int = 0
    n_duplicate: int = 0
    n_rejected: int = 0
    n_skipped: int = 0  # discovered files a directory scan didn't recognize (not this source)
    n_deleted: int = 0  # events dropped because their chat is on the delete list
    n_removed: int = 0  # files removed once in (a format that consumes its files)
    rejected: list[tuple[str, str]] = field(default_factory=list)
    unremoved: list[tuple[str, str]] = field(default_factory=list)  # (file, why) still there

    COUNTS: ClassVar[tuple[str, ...]] = ("n_files", "n_new", "n_duplicate", "n_deleted",
                                         "n_skipped", "n_rejected", "n_removed")  # as printed

    def add(self, other: IngestSummary) -> None:
        """Add `other`'s counts to these and append its rejected and unremoved files."""
        for name in self.COUNTS:
            setattr(self, name, getattr(self, name) + getattr(other, name))
        self.rejected.extend(other.rejected)
        self.unremoved.extend(other.unremoved)

    def counts_line(self) -> str:
        """`n_files=… n_new=… … n_rejected=…`, the counts in the order of COUNTS; `n_removed`
        only when files were removed (no other format removes any)."""
        return " ".join(f"{name}={getattr(self, name)}" for name in self.COUNTS
                        if name != "n_removed" or self.n_removed)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _iter_files(path: Path,
                normalizer: Normalizer) -> tuple[list[Path], list[tuple[Path, OSError]]]:
    """The regular files of the folder `path` that match the source's `files_glob`, sorted, and
    the places that cannot be read, each with its OSError: `path` itself when it cannot be
    listed; for a recursive `files_glob` (`**`) every folder below it that cannot be listed; every
    match whose `stat` fails, as for a file in a folder that cannot be searched. Path.glob passes
    over all of them in silence. A match that is gone (a dead symlink) is passed over too."""
    try:
        os.scandir(path).close()
    except OSError as exc:
        return [], [(path, exc)]
    unreadable: list[tuple[Path, OSError]] = []
    pattern = normalizer.files_glob
    if "**" in pattern:
        # The folders Path.glob would search; like it, os.walk follows no symlink to a folder.
        for _ in os.walk(path, onerror=lambda exc: unreadable.append((Path(exc.filename), exc))):
            pass
    # A pattern without wildcards names one file (chatgpt's `conversations.json`): Path.glob
    # checks it with `lstat` and drops the error with the file, so the name is the match here.
    matches = path.glob(pattern) if any(c in pattern for c in "*?[") else [path / pattern]
    files = []
    for match in sorted(matches):
        try:
            if stat.S_ISREG(match.stat().st_mode):
                files.append(match)
        except FileNotFoundError:
            pass
        except OSError as exc:
            unreadable.append((match, exc))
    return files, unreadable


def build_events(raws: Iterable[RawEvent], ingested_at: str) -> list[Event]:
    """Resolve a normalizer's RawEvents into canonical Events. Each raw.parent_key is
    translated into the parent's content-hash id (prev_id); roots (parent_key=None) get
    prev_id=None. Parents MUST be emitted before children. Raises NormalizationError on a
    duplicate key, an unseen parent_key, or a child whose document_id differs from its
    parent's. finalize() is called unchanged; key/parent_key are not persisted."""
    events = []
    id_by_key: dict[str, str] = {}
    doc_by_key: dict[str, str] = {}
    for raw in raws:
        if raw.key in id_by_key:
            raise NormalizationError(f"duplicate node key: {raw.key!r}")
        if raw.parent_key is not None:
            if raw.parent_key not in id_by_key:
                raise NormalizationError(
                    f"parent_key {raw.parent_key!r} of {raw.key!r} not seen before it")
            if doc_by_key[raw.parent_key] != raw.document_id:
                raise NormalizationError(
                    f"node {raw.key!r} document_id {raw.document_id!r} differs from parent")
        prev_id = id_by_key.get(raw.parent_key)
        ev = finalize(raw, prev_id, ingested_at)
        validate_event(ev)
        events.append(ev)
        id_by_key[raw.key] = ev.id
        doc_by_key[raw.key] = raw.document_id
    return events


def _read(normalizer: Normalizer, file: Path) -> str:
    """The text of `file` for `detect` and `parse`: the normalizer's `read(file)` when it has
    one (a zip), else the file as UTF-8. An OSError becomes NormalizationError `cannot read
    <file>: <OSError>`."""
    try:
        read = getattr(normalizer, "read", None)
        return read(file) if read is not None else file.read_text(encoding="utf-8")
    except OSError as exc:
        raise NormalizationError(f"cannot read {file}: {exc}") from exc


def _rejection_reason(exc: Exception) -> str:
    """Why a file was rejected: a NormalizationError's text, else `<type>: <message>`, or just
    `<type>` when the exception has no message."""
    if isinstance(exc, NormalizationError):
        return str(exc)
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__


def _reject(summary: IngestSummary, file: Path, exc: Exception, strict: bool) -> None:
    """Count `file` as rejected for `exc`; with `strict`, raise NormalizationError
    `<file>: <reason>` instead of going on."""
    reason = _rejection_reason(exc)
    summary.n_rejected += 1
    summary.rejected.append((str(file), reason))
    if strict:
        raise NormalizationError(f"{file}: {reason}") from exc


def ingest_path(path, *, source: str, log: EventLog,
                strict: bool = False, now: str | None = None) -> IngestSummary:
    """Ingest `path` — one file, or every file of a directory that matches the source's
    `files_glob` — into `log` as `source`. A file that cannot be read or parsed (any exception
    from reading it, `detect`, `parse` or `build_events`) is rejected: `(str(file), reason)` goes
    into `rejected`, nothing of it is appended, and the other files go on; `strict` raises
    NormalizationError `<file>: <reason>` at the first rejection instead. The reason is a
    NormalizationError's text, else `<type>: <message>` (just `<type>` without a message). A
    place that cannot be read counts as a file and is rejected with `cannot read <place>:
    <OSError>`, before the files are read: `path` when not even its kind can be told (it is
    missing, or a folder above it cannot be searched), and in a directory the places
    `_iter_files` finds (the directory or, for a recursive `files_glob`, a folder below it that
    cannot be listed; a file in a folder that cannot be searched). In a directory scan a file the
    source does not recognize is skipped, not rejected. Events of a chat on the delete list are
    dropped (`n_deleted`). For a format that `consume`s its files, each file is removed once its
    events are appended (`n_removed`), even when all were known or dropped; a rejected file
    stays, and so does every file when the append raises. A file that cannot be removed is no
    rejection: `(str(file), reason)` goes into `unremoved`. A database error while appending is
    not caught here: it propagates. One the command cannot use (a plain DatabaseError or
    OperationalError: locked, read-only, not a database, disk I/O) ends it with `cannot use the
    database <db>: <error>` (rc 2); a broken constraint (IntegrityError) is a bug: rc 1 and a
    traceback."""
    path = Path(path)
    normalizer = NORMALIZERS[source]
    consume = getattr(normalizer, "consume", False)
    summary = IngestSummary()
    try:
        is_dir = stat.S_ISDIR(path.stat().st_mode)
    except OSError as exc:                       # missing, or a folder above it cannot be searched
        is_dir, files, unreadable = False, [], [(path, exc)]
    else:
        files, unreadable = _iter_files(path, normalizer) if is_dir else ([path], [])
    for place, exc in unreadable:
        summary.n_files += 1
        _reject(summary, place, NormalizationError(f"cannot read {place}: {exc}"), strict)
    for file in files:
        summary.n_files += 1
        try:
            text = _read(normalizer, file)
            if not normalizer.detect(file, text):
                # In a directory scan a foreign sibling is skipped, not rejected — keeps the
                # report clean (e.g. claude-code subagent files). An explicitly-named single
                # file the caller declared as this source is still a rejection.
                if is_dir:
                    summary.n_skipped += 1
                    continue
                raise NormalizationError(f"not a recognized {source} export")
            ingested_at = now or _now_iso()
            # per-file atomicity: build + validate ALL events before appending any.
            events = build_events(normalizer.parse(file, text), ingested_at)
            if not events:
                raise NormalizationError("no events parsed")
        except Exception as exc:                 # a broken file must not stop the others
            _reject(summary, file, exc, strict)
            continue
        kept = [ev for ev in events if not log.is_deleted(ev.document_id)]
        summary.n_deleted += len(events) - len(kept)
        events = kept
        new = log.append(events)
        summary.n_new += new
        summary.n_duplicate += len(events) - new
        if consume:
            try:
                file.unlink()
            except OSError as exc:               # it is in: no rejection, just a note
                summary.unremoved.append((str(file), _rejection_reason(exc)))
            else:
                summary.n_removed += 1
    return summary
