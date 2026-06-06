# src/spine/ingest.py
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from spine.log import EventLog
from spine.normalizer import NORMALIZERS
from spine.schema import Event, NormalizationError, RawEvent, finalize, validate_event


@dataclass
class IngestSummary:
    n_files: int = 0
    n_new: int = 0
    n_duplicate: int = 0
    n_rejected: int = 0
    rejected: list[tuple[str, str]] = field(default_factory=list)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _iter_files(path: Path) -> list[Path]:
    if path.is_dir():
        return sorted(p for p in path.glob("*.md") if p.is_file())
    return [path]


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


def ingest_path(path, *, source: str, log: EventLog,
                strict: bool = False, now: str | None = None) -> IngestSummary:
    path = Path(path)
    normalizer = NORMALIZERS[source]
    summary = IngestSummary()
    for file in _iter_files(path):
        summary.n_files += 1
        try:
            text = file.read_text(encoding="utf-8")
            if not normalizer.detect(file, text):
                raise NormalizationError("not a recognized perplexity export")
            ingested_at = now or _now_iso()
            # per-file atomicity: build + validate ALL events before appending any.
            # prev_id is threaded per file (each file = one linear branch; resets to None).
            events = []
            prev_id = None
            for raw in normalizer.parse(file, text):
                ev = finalize(raw, prev_id, ingested_at)
                validate_event(ev)
                events.append(ev)
                prev_id = ev.id
            if not events:
                raise NormalizationError("no events parsed")
        except NormalizationError as exc:
            summary.n_rejected += 1
            summary.rejected.append((str(file), str(exc)))
            if strict:
                raise
            continue
        new = log.append(events)
        summary.n_new += new
        summary.n_duplicate += len(events) - new
    return summary
