# spine/ingest.py
from __future__ import annotations

import lzma
import os
import stat
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar

from spine.archive import Archive, MirrorResult
from spine.errtext import typed_text
from spine.log import EventLog
from spine.normalizer import NORMALIZERS, Normalizer
from spine.normalizer.base import FetchError, file_patterns
from spine.schema import Event, NormalizationError, RawEvent, finalize, validate_event
from spine.secret import read_secret


@dataclass
class IngestSummary:
    """What ingesting did, per entry or added up over a run (`add`). With an archive
    ([archive]), `n_archived` counts the files packed into it — the uploads `ingest_path` kept
    before removing them and, added by IngestRun.mirror, the files of folders mirrored in
    place — and `unarchived` names each file that could not be archived, with why (an upload
    among them was not removed)."""
    n_files: int = 0
    n_new: int = 0
    n_duplicate: int = 0
    n_rejected: int = 0
    n_skipped: int = 0  # discovered files a directory scan didn't recognize (not this source)
    n_deleted: int = 0  # events dropped because their chat is on the delete list
    n_removed: int = 0  # files removed once in (a format that consumes its files)
    n_archived: int = 0  # files packed into the archive (or found there already)
    rejected: list[tuple[str, str]] = field(default_factory=list)
    unremoved: list[tuple[str, str]] = field(default_factory=list)  # (file, why) still there
    unarchived: list[tuple[str, str]] = field(default_factory=list)  # (file, why) not archived

    COUNTS: ClassVar[tuple[str, ...]] = ("n_files", "n_new", "n_duplicate", "n_deleted",
                                         "n_skipped", "n_rejected", "n_removed",
                                         "n_archived")  # as printed
    _ONLY_WHEN_SOME: ClassVar[tuple[str, ...]] = ("n_removed", "n_archived")

    def add(self, other: IngestSummary) -> None:
        """Add `other`'s counts to these and append its rejected, unremoved and unarchived
        files."""
        for name in self.COUNTS:
            setattr(self, name, getattr(self, name) + getattr(other, name))
        self.rejected.extend(other.rejected)
        self.unremoved.extend(other.unremoved)
        self.unarchived.extend(other.unarchived)

    def counts_line(self) -> str:
        """`n_files=… n_new=… … n_rejected=…`, the counts in the order of COUNTS; `n_removed`
        and `n_archived` only when files were removed or archived."""
        return " ".join(f"{name}={getattr(self, name)}" for name in self.COUNTS
                        if name not in self._ONLY_WHEN_SOME or getattr(self, name))


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def iter_files(path: Path,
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
    patterns = file_patterns(normalizer)
    if any("**" in pattern for pattern in patterns):
        # The folders Path.glob would search; like it, os.walk follows no symlink to a folder.
        for _ in os.walk(path, onerror=lambda exc: unreadable.append((Path(exc.filename), exc))):
            pass
    # A pattern without wildcards names one file (chatgpt's `conversations.json`): Path.glob
    # checks it with `lstat` and drops the error with the file, so the name is the match here.
    matches = {match for pattern in patterns
               for match in (path.glob(pattern) if any(c in pattern for c in "*?[")
                             else [path / pattern])}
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
    return str(exc) if isinstance(exc, NormalizationError) else typed_text(exc)


def _reject(summary: IngestSummary, file: Path, exc: Exception, strict: bool) -> None:
    """Count `file` as rejected for `exc`; with `strict`, raise NormalizationError
    `<file>: <reason>` instead of going on."""
    reason = _rejection_reason(exc)
    summary.n_rejected += 1
    summary.rejected.append((str(file), reason))
    if strict:
        raise NormalizationError(f"{file}: {reason}") from exc


def ingest_path(path, *, source: str, name: str | None = None, log: EventLog,
                strict: bool = False, now: str | None = None,
                archive: Archive | None = None) -> IngestSummary:
    """Ingest `path` — one file, or every file of a directory that matches the source's
    `files_glob` — into `log` as `source` (the format), each event with the source name `name`
    (default: `source`) as `meta["source_name"]` (not part of its id: a known event keeps the
    meta of its first import). A file that cannot be read or parsed (any exception
    from reading it, `detect`, `parse` or `build_events`) is rejected: `(str(file), reason)` goes
    into `rejected`, nothing of it is appended, and the other files go on; `strict` raises
    NormalizationError `<file>: <reason>` at the first rejection instead. The reason is a
    NormalizationError's text, else `<type>: <message>` (just `<type>` without a message). A
    place that cannot be read counts as a file and is rejected with `cannot read <place>:
    <OSError>`, before the files are read: `path` when not even its kind can be told (it is
    missing, or a folder above it cannot be searched), and in a directory the places
    `iter_files` finds (the directory or, for a recursive `files_glob`, a folder below it that
    cannot be listed; a file in a folder that cannot be searched). In a directory scan a file the
    source does not recognize is skipped, not rejected. Events of a chat on the delete list are
    dropped (`n_deleted`). For a format with `versions`, the state of each fetched chat is noted
    (EventLog.note_fetched), of one on the delete list and one without a text too, so a file of
    such chats alone is no rejection. For a format that `consume`s its files, each file is
    removed once its events are appended (`n_removed`), even when all were known or dropped; a
    rejected file stays, and so does every file when the append raises. A file that cannot be
    removed is no rejection: `(str(file), reason)` goes into `unremoved`. With an `archive`, such
    a file is first kept in it (`Archive.keep`, under `source`/`name`) and counts in
    `n_archived`, also when the same content lay there already; a format whose normalizer has
    `covers` (each download holds the whole account) is kept as the newest download of the source
    name instead
    (`Archive.keep_latest`, under `source`/`name`), with a backup of the one before when the new
    one lost something of it. When that fails (OSError, lzma.LZMAError) the file is not
    removed — its events are in, so it is no rejection either: `(str(file), reason)` goes into
    `unarchived`, and the other files go on (the next run finds it again, a duplicate, and
    archives it then). A format that does not consume its files is not archived here: the caller
    mirrors its folder (`Archive.mirror`). A database error while appending is
    not caught here: it propagates. One the command cannot use (a plain DatabaseError or
    OperationalError: locked, read-only, not a database, disk I/O) ends it with `cannot use the
    database <db>: <error>` (rc 2); a broken constraint (IntegrityError) is a bug: rc 1 and a
    traceback."""
    path = Path(path)
    name = source if name is None else name
    normalizer = NORMALIZERS[source]
    consume = getattr(normalizer, "consume", False)
    summary = IngestSummary()
    try:
        is_dir = stat.S_ISDIR(path.stat().st_mode)
    except OSError as exc:                       # missing, or a folder above it cannot be searched
        is_dir, files, unreadable = False, [], [(path, exc)]
    else:
        files, unreadable = iter_files(path, normalizer) if is_dir else ([path], [])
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
            events = build_events((replace(raw, meta={**raw.meta, "source_name": name})
                                   for raw in normalizer.parse(file, text)), ingested_at)
            versions = normalizer.versions(text) if hasattr(normalizer, "versions") else {}
            if not events and not versions:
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
        # After the events and before the file goes: a crash in between fetches a chat once more.
        log.note_fetched(normalizer.source, versions)
        if consume:
            if archive is not None:
                try:
                    if hasattr(normalizer, "covers"):    # each download holds it all
                        archive.keep_latest(source, name, file, normalizer.covers)
                    else:
                        archive.keep(source, name, file)
                except (OSError, lzma.LZMAError) as exc:    # never remove what is not kept
                    summary.unarchived.append((str(file), _rejection_reason(exc)))
                    continue
                summary.n_archived += 1
            try:
                file.unlink()
            except OSError as exc:               # it is in: no rejection, just a note
                summary.unremoved.append((str(file), _rejection_reason(exc)))
            else:
                summary.n_removed += 1
    return summary


@dataclass(frozen=True)
class FetchSettings:
    """Where a source that fetches its exports reads them from: the base `url`, where its API
    key is (`api_key_env` or `api_key_file`, never the key itself) and the socket `timeout` in
    seconds (None: the default)."""
    url: str
    api_key_env: str | None
    api_key_file: str | None
    timeout: float | None


@dataclass(frozen=True)
class IngestEntry:
    """One thing an IngestRun ingests: `path` (as ingest reads it) in `format` (a key of
    NORMALIZERS, ingest_path's `source`), under the source name `name` that its lines print and
    its events carry; `fetch` when the source fetches its exports first."""
    path: str
    format: str
    name: str
    fetch: FetchSettings | None = None


class StrictAbort(Exception):
    """`strict` stopped an IngestRun at the first rejection: the message names the entry
    (`strict abort [<name> <path>]: <file>: <reason>`); `error` is ingest_path's
    NormalizationError."""

    def __init__(self, entry: IngestEntry, error: NormalizationError) -> None:
        super().__init__(f"strict abort [{entry.name} {entry.path}]: {error}")
        self.error = error


class IngestRun:
    """One ingest of several entries (IngestEntry, in order) into `log`, as `spine ingest` and
    `spine run` do it: `ingest` takes the entries one by one (an entry's fetch first, then
    ingest_path, with `strict`, `now` and `archive`), then `mirror` mirrors into the archive the
    entries it does not take file by file. `total` adds up what both did. The caller prints:
    both yield each entry's result as soon as it is done, and a caller that stops iterating
    stops the run there."""

    def __init__(self, entries: Sequence[IngestEntry], *, log: EventLog,
                 strict: bool = False, now: str | None = None,
                 archive: Archive | None = None) -> None:
        self.entries = list(entries)
        self.log = log
        self.strict = strict
        self.now = now
        self.archive = archive
        self.total = IngestSummary()

    def ingest(self) -> Iterator[tuple[IngestEntry, IngestSummary]]:
        """Ingest each entry (its fetch, then ingest_path) and yield `(entry, its summary)`,
        added to `total` already. With `strict`, the first rejection, a failed fetch among them,
        raises StrictAbort from here; `total` then holds the entries before it."""
        for entry in self.entries:
            summary = self._fetch(entry)
            try:
                summary.add(ingest_path(entry.path, source=entry.format, name=entry.name,
                                        log=self.log, strict=self.strict, now=self.now,
                                        archive=self.archive))
            except NormalizationError as exc:
                raise StrictAbort(entry, exc) from exc
            self.total.add(summary)
            yield entry, summary

    def _fetch(self, entry: IngestEntry) -> IngestSummary:
        """Fetch the exports of an entry with `fetch` into its folder (its normalizer's `fetch`,
        with the key read_secret reads, within its timeout or else the fetch's own), before its
        folder is read: a source may hold uploads beside the fetch, so a failed fetch stops
        nothing. A key that cannot be read (read_secret's ValueError, which names where it is)
        or a failed fetch (FetchError) is one rejection of the place `url`, counted as one file;
        with `strict` it raises StrictAbort `<url>: <reason>` instead. Neither reason holds the
        key; any other error of the fetch goes on as it is. A path that is there but no folder
        is such a rejection, too (`url` needs a folder to fetch into; the file itself is still
        read). An empty summary for an entry without `fetch`, one whose path is not there
        (nothing is fetched: ingest_path rejects the path once, as for any source) or a fetch
        that went through."""
        summary = IngestSummary()
        settings = entry.fetch
        if settings is None or not os.path.exists(entry.path):
            return summary
        try:
            if not os.path.isdir(entry.path):
                raise FetchError(f"`url` needs a folder; {entry.path} is a file")
            try:
                key = read_secret("api_key", settings.api_key_env, settings.api_key_file)
                if key is None:
                    raise ValueError("no api_key_env or api_key_file")
            except ValueError as exc:
                raise FetchError(str(exc)) from exc
            NORMALIZERS[entry.format].fetch(settings.url, key, settings.timeout,
                                            Path(entry.path))
        except FetchError as exc:
            if self.strict:
                raise StrictAbort(entry, NormalizationError(f"{settings.url}: {exc}")) from exc
            summary.n_files = summary.n_rejected = 1
            summary.rejected.append((settings.url, str(exc)))
        return summary

    def mirrored(self) -> list[IngestEntry]:
        """The entries `mirror` mirrors: with an archive, those whose format does not consume
        its files (a format that does keeps each upload in ingest_path) and whose path is a
        folder (Claude Code; a single file given as a path is not mirrored), in order."""
        if self.archive is None:
            return []
        return [entry for entry in self.entries
                if not getattr(NORMALIZERS[entry.format], "consume", False)
                and os.path.isdir(entry.path)]

    def mirror(self, progress: Callable[[int, int, str], None] | None = None
               ) -> Iterator[tuple[IngestEntry, MirrorResult]]:
        """Mirror each entry of `mirrored` in place (Archive.mirror, which calls `progress(i, n,
        anchor path)` per file written) and yield `(entry, its result)`; its n_archived and
        failed files are added to `total` (its n_files are not: they are no files ingested)."""
        for entry in self.mirrored():
            result = self.archive.mirror(entry.format, Path(entry.path), progress)
            self.total.n_archived += result.n_archived
            self.total.unarchived.extend(result.failed)
            yield entry, result
