# src/spine/schema.py
from __future__ import annotations

import hashlib
import json
import unicodedata
from dataclasses import dataclass, field

SCHEMA_VERSION = 1


class NormalizationError(Exception):
    """Raised when a source file cannot be parsed/validated into canonical events."""


@dataclass(frozen=True)
class RawEvent:
    """What a Normalizer emits — identity (id), ingested_at and offset are added later."""
    source: str
    document_id: str
    seq: int
    role: str | None
    content: str
    ts: str | None            # None → falls back to ingested_at at finalize time
    ts_source: str            # 'original' | 'ingest'
    meta: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Event:
    id: str
    source: str
    document_id: str
    seq: int
    role: str | None
    content: str
    ts: str
    ts_source: str
    ingested_at: str
    meta: dict
    schema_version: int


def content_hash_id(source: str, document_id: str, seq: int,
                    role: str | None, content: str) -> str:
    payload = json.dumps([source, document_id, seq, role, content],
                         ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def normalize_anchor(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).casefold()
    return "".join(ch for ch in folded if ch.isalnum())


def compute_document_id(source: str, anchor: str) -> str:
    h = hashlib.sha256(normalize_anchor(anchor).encode("utf-8")).hexdigest()[:32]
    return f"{source}:{h}"
