# src/spine/ingest.py
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from spine.log import EventLog
from spine.normalizer import NORMALIZERS
from spine.schema import NormalizationError, finalize, validate_event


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
