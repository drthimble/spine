# spine/schema.py
from __future__ import annotations

import hashlib
import json
import unicodedata
from datetime import date, datetime
from dataclasses import dataclass, field

SCHEMA_VERSION = 1


class NormalizationError(Exception):
    """Raised when a source file cannot be parsed/validated into canonical events."""


@dataclass(frozen=True)
class RawEvent:
    """What a Normalizer emits at the ingestion seam: content fields + lineage *intent*.
    key/parent_key are file-local, temporary handles the normalizer uses to express
    structure (chains, forks, splits); ingest translates parent_key into the parent's
    content-hash prev_id and then discards them — they are NOT persisted. key must be unique
    within the file (the default "" only serves a file with a single event). Identity
    (id, prev_id), ingested_at and the offset are added later (finalize / log).
    Constructors outside the normalizer path (export/import, test helpers) leave
    key/parent_key at their defaults — they are only read by ingest.build_events()."""
    source: str
    document_id: str
    role: str | None
    content: str
    ts: str | None
    ts_source: str
    meta: dict = field(default_factory=dict)
    key: str = ""
    parent_key: str | None = None


@dataclass(frozen=True)
class Event:
    id: str
    source: str
    document_id: str
    prev_id: str | None
    role: str | None
    content: str
    ts: str
    ts_source: str
    ingested_at: str
    meta: dict
    schema_version: int


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def content_hash_id(source: str, document_id: str, role: str | None,
                    content: str, prev_id: str | None) -> str:
    payload = json.dumps([source, document_id, role, content, prev_id],
                         ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def normalize_anchor(text: str) -> str:
    # Decoration-stripping is a parser concern (done before this is called). Here we
    # only canonicalize Unicode representation (NFC). We deliberately do NOT casefold /
    # strip whitespace / strip punctuation: case, spacing and operators are
    # meaning-bearing (esp. German). See phase2-lineage-sink-design §3.4.
    return nfc(text)


def compute_document_id(source: str, anchor: str) -> str:
    h = hashlib.sha256(normalize_anchor(anchor).encode("utf-8")).hexdigest()[:32]
    return f"{source}:{h}"


# Tuples, not sets: the membership test must not hash the value, which may be any JSON value
# (a list, from an edited dump).
_VALID_ROLES = (None, "user", "assistant")
_VALID_TS_SOURCE = ("original", "ingest")


def finalize(raw: RawEvent, prev_id: str | None, ingested_at: str) -> Event:
    # NFC-canonicalize, then drop NUL bytes: a NUL is never meaningful text, and a downstream
    # store may reject it (Hindsight's Postgres backend raises asyncpg
    # UntranslatableCharacterError). Strip it at this single ingest seam so the SSOT never holds
    # one; the id below is hashed from the cleaned content.
    content = nfc(raw.content).replace("\x00", "")
    ts = raw.ts if raw.ts else ingested_at
    return Event(
        id=content_hash_id(raw.source, raw.document_id, raw.role, content, prev_id),
        source=raw.source,
        document_id=raw.document_id,
        prev_id=prev_id,
        role=raw.role,
        content=content,
        ts=ts,
        ts_source=raw.ts_source,
        ingested_at=ingested_at,
        meta=raw.meta,
        schema_version=SCHEMA_VERSION,
    )


def iso_day(text: str) -> date:
    """The day of an ISO date or timestamp: date.fromisoformat of its date part, the text before
    a T, at most ten characters (`2026-05-15`, `20260515`, `2026-W20-5`). Raises ValueError when
    that is no ISO date. Cutting at the T matters: Python 3.14.11 no longer reads the first ten
    characters of a compact timestamp (`20260515T0` of `20260515T09:30:00Z`)."""
    return date.fromisoformat(text.split("T", 1)[0][:10])


def _is_iso8601(value: object) -> bool:
    try:
        datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return False
    return True


def validate_event(ev: Event) -> None:
    """Raise NormalizationError naming the first bad field. Also checks the fields outside the
    id hash (ts_source, ts, ingested_at, meta), whose change the id check of an import cannot
    see."""
    if not ev.source:
        raise NormalizationError("empty source")
    if not ev.document_id:
        raise NormalizationError("empty document_id")
    if ev.prev_id is not None and (not isinstance(ev.prev_id, str) or len(ev.prev_id) != 64):
        raise NormalizationError(f"invalid prev_id: {ev.prev_id!r}")
    if ev.role not in _VALID_ROLES:
        raise NormalizationError(f"invalid role: {ev.role!r}")
    if not ev.content:
        raise NormalizationError("empty content")
    if ev.ts_source not in _VALID_TS_SOURCE:
        raise NormalizationError(f"invalid ts_source: {ev.ts_source!r}")
    if not ev.ts:
        raise NormalizationError("empty ts")
    if not _is_iso8601(ev.ts):
        raise NormalizationError(f"ts not ISO8601: {ev.ts!r}")
    if not _is_iso8601(ev.ingested_at):
        raise NormalizationError(f"ingested_at not ISO8601: {ev.ingested_at!r}")
    if not isinstance(ev.meta, dict):
        raise NormalizationError(f"meta is not an object: {type(ev.meta).__name__}")
