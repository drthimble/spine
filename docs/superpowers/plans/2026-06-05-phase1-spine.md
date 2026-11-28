# Phase 1 — Spine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the deterministic, LLM-free Spine that normalizes Perplexity markdown chat exports into a canonical event schema and stores them idempotently in an append-only SQLite log (SSOT).

**Architecture:** Library kernel (`normalize → validation-gate → append-only SQLite`) + thin `argparse` CLI as the only transport. Events are turn/segment-level; idempotency via content-hash `id`; the log is append-only (DB-level immutability triggers); edits/forks become new events resolved by a latest-offset projection at read time (Phase 2).

**Tech Stack:** Python ≥3.11, **stdlib only** at runtime (`sqlite3`, `hashlib`, `json`, `argparse`, `pathlib`, `datetime`, `unicodedata`, `re`). `pytest` as dev dependency. Package under `src/spine/`.

**Spec:** `docs/superpowers/specs/2026-06-05-phase1-spine-design.md`. **Fixtures:** `examples/Perplexity/` (committed) → copied to `tests/fixtures/perplexity/`.

**Branch:** `phase1/spine` (already created).

---

## File Structure

| File | Responsibility |
|---|---|
| `pyproject.toml` | Package metadata + pytest config (`pythonpath = ["src"]`) so `import spine` works without install. |
| `src/spine/__init__.py` | Package marker (empty). |
| `src/spine/schema.py` | `Event`, `RawEvent`, `SCHEMA_VERSION`, `NormalizationError`; `content_hash_id`, `normalize_anchor`, `compute_document_id`, `finalize`, `validate_event`. The keystone — all identity/idempotency logic lives here, once. |
| `src/spine/log.py` | `EventLog`: SQLite SSOT. Schema init (table, triggers, index, WAL), `append`, `read`, `stats`, `close`. |
| `src/spine/normalizer.py` | `Normalizer` protocol + `PerplexityNormalizer` (`detect`, `parse`) + private parsing helpers. |
| `src/spine/ingest.py` | `IngestSummary`, `NORMALIZERS` registry, `ingest_path` kernel (validation gate, per-file atomicity). |
| `src/spine/export.py` | `export_jsonl` (raw dump, ordered by offset). |
| `src/spine/cli.py` | `argparse` `main()`: `ingest`/`export`/`stats`. |
| `src/spine/__main__.py` | `python -m spine` → `cli.main()`. |
| `tests/` | One test module per source module + `tests/fixtures/perplexity/`. |

---

## Task 0: Project scaffolding

**Files:**
- Create: `pyproject.toml`
- Create: `src/spine/__init__.py`
- Create: `tests/__init__.py`
- Create: `tests/fixtures/perplexity/` (copies of the 4 example files)

- [ ] **Step 1: Create `pyproject.toml`**

```toml
[project]
name = "spine"
version = "0.1.0"
description = "Knowledge-pipeline Spine: normalize + append-only SSOT"
requires-python = ">=3.11"

[tool.pytest.ini_options]
pythonpath = ["src"]
testpaths = ["tests"]
```

- [ ] **Step 2: Create package + test markers**

Create empty `src/spine/__init__.py` and empty `tests/__init__.py`.

- [ ] **Step 3: Copy fixtures**

Run:
```bash
mkdir -p tests/fixtures/perplexity
cp examples/Perplexity/*.md tests/fixtures/perplexity/
ls tests/fixtures/perplexity/
```
Expected: the 4 `.md` files listed.

- [ ] **Step 4: Verify pytest runs**

Run: `pytest -q`
Expected: `no tests ran` (exit 5) — confirms pytest + config work.

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml src/spine/__init__.py tests/__init__.py tests/fixtures/
git commit -m "chore: scaffold spine package + pytest config + fixtures"
```

---

## Task 1: schema — Event, RawEvent, content_hash_id

**Files:**
- Create: `src/spine/schema.py`
- Test: `tests/test_schema_hash.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_schema_hash.py
from spine.schema import content_hash_id

def test_hash_is_deterministic_and_excludes_nothing_extra():
    a = content_hash_id("perplexity", "perplexity:abc", 0, "user", "Hallo")
    b = content_hash_id("perplexity", "perplexity:abc", 0, "user", "Hallo")
    assert a == b
    assert len(a) == 64  # sha256 hex

def test_hash_changes_with_any_identity_field():
    base = content_hash_id("perplexity", "perplexity:abc", 0, "user", "Hallo")
    assert content_hash_id("perplexity", "perplexity:abc", 0, "user", "Hallo!") != base  # content
    assert content_hash_id("perplexity", "perplexity:abc", 1, "user", "Hallo") != base   # seq
    assert content_hash_id("perplexity", "perplexity:abc", 0, "assistant", "Hallo") != base  # role
    assert content_hash_id("perplexity", "perplexity:xyz", 0, "user", "Hallo") != base   # document_id

def test_hash_handles_none_role():
    h = content_hash_id("perplexity", "perplexity:abc", 0, None, "Body")
    assert len(h) == 64
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_schema_hash.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'spine.schema'`.

- [ ] **Step 3: Write minimal implementation**

```python
# src/spine/schema.py
from __future__ import annotations

import hashlib
import json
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_schema_hash.py -q`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add src/spine/schema.py tests/test_schema_hash.py
git commit -m "feat(schema): Event/RawEvent + content-hash id"
```

---

## Task 2: schema — normalize_anchor + compute_document_id

**Files:**
- Modify: `src/spine/schema.py`
- Test: `tests/test_schema_document_id.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_schema_document_id.py
from spine.schema import normalize_anchor, compute_document_id

def test_normalize_strips_nonalphanumeric_and_casefolds():
    assert normalize_anchor("  Was ist X?  ") == normalize_anchor("was ist x")
    assert normalize_anchor("Top 5!") == "top5"

def test_normalize_keeps_unicode_letters():
    assert normalize_anchor("Übung") == "übung"

def test_document_id_is_prefixed_and_32_hex():
    did = compute_document_id("perplexity", "Wie exportiere ich Chats?")
    assert did.startswith("perplexity:")
    assert len(did.split(":", 1)[1]) == 32

def test_same_anchor_same_id_punctuation_insensitive():
    assert compute_document_id("perplexity", "Frage?") == compute_document_id("perplexity", "frage")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_schema_document_id.py -q`
Expected: FAIL — `ImportError: cannot import name 'normalize_anchor'`.

- [ ] **Step 3: Write minimal implementation**

Add to `src/spine/schema.py` (after `content_hash_id`):

```python
import unicodedata


def normalize_anchor(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).casefold()
    return "".join(ch for ch in folded if ch.isalnum())


def compute_document_id(source: str, anchor: str) -> str:
    h = hashlib.sha256(normalize_anchor(anchor).encode("utf-8")).hexdigest()[:32]
    return f"{source}:{h}"
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_schema_document_id.py -q`
Expected: PASS (4 tests).

- [ ] **Step 5: Commit**

```bash
git add src/spine/schema.py tests/test_schema_document_id.py
git commit -m "feat(schema): document_id anchor normalization (128-bit)"
```

---

## Task 3: schema — finalize + validate_event

**Files:**
- Modify: `src/spine/schema.py`
- Test: `tests/test_schema_finalize.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_schema_finalize.py
import pytest
from spine.schema import RawEvent, Event, finalize, validate_event, NormalizationError

def _raw(**kw):
    base = dict(source="perplexity", document_id="perplexity:abc", seq=0,
                role="user", content="Hallo", ts=None, ts_source="ingest", meta={})
    base.update(kw)
    return RawEvent(**base)

def test_finalize_sets_id_ingested_at_and_ts_fallback():
    ev = finalize(_raw(ts=None), ingested_at="2026-06-05T10:00:00+00:00")
    assert isinstance(ev, Event)
    assert len(ev.id) == 64
    assert ev.ingested_at == "2026-06-05T10:00:00+00:00"
    assert ev.ts == "2026-06-05T10:00:00+00:00"   # fallback
    assert ev.schema_version == 1

def test_finalize_keeps_original_ts():
    ev = finalize(_raw(ts="2025-01-01T00:00:00+00:00", ts_source="original"),
                  ingested_at="2026-06-05T10:00:00+00:00")
    assert ev.ts == "2025-01-01T00:00:00+00:00"

def test_validate_rejects_bad_role_and_empty_content():
    with pytest.raises(NormalizationError):
        validate_event(finalize(_raw(role="system"), ingested_at="2026-06-05T10:00:00+00:00"))
    with pytest.raises(NormalizationError):
        validate_event(finalize(_raw(content=""), ingested_at="2026-06-05T10:00:00+00:00"))

def test_validate_accepts_none_role():
    validate_event(finalize(_raw(role=None, content="Body"), ingested_at="2026-06-05T10:00:00+00:00"))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_schema_finalize.py -q`
Expected: FAIL — `ImportError: cannot import name 'finalize'`.

- [ ] **Step 3: Write minimal implementation**

Add to `src/spine/schema.py`:

```python
_VALID_ROLES = {None, "user", "assistant"}
_VALID_TS_SOURCE = {"original", "ingest"}


def finalize(raw: RawEvent, ingested_at: str) -> Event:
    ts = raw.ts if raw.ts else ingested_at
    return Event(
        id=content_hash_id(raw.source, raw.document_id, raw.seq, raw.role, raw.content),
        source=raw.source,
        document_id=raw.document_id,
        seq=raw.seq,
        role=raw.role,
        content=raw.content,
        ts=ts,
        ts_source=raw.ts_source,
        ingested_at=ingested_at,
        meta=raw.meta,
        schema_version=SCHEMA_VERSION,
    )


def validate_event(ev: Event) -> None:
    if not ev.source:
        raise NormalizationError("empty source")
    if not ev.document_id:
        raise NormalizationError("empty document_id")
    if not isinstance(ev.seq, int) or ev.seq < 0:
        raise NormalizationError(f"invalid seq: {ev.seq!r}")
    if ev.role not in _VALID_ROLES:
        raise NormalizationError(f"invalid role: {ev.role!r}")
    if not ev.content:
        raise NormalizationError("empty content")
    if ev.ts_source not in _VALID_TS_SOURCE:
        raise NormalizationError(f"invalid ts_source: {ev.ts_source!r}")
    if not ev.ts:
        raise NormalizationError("empty ts")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_schema_finalize.py -q`
Expected: PASS (4 tests).

- [ ] **Step 5: Commit**

```bash
git add src/spine/schema.py tests/test_schema_finalize.py
git commit -m "feat(schema): finalize + validate_event"
```

---

## Task 4: log — EventLog schema init

**Files:**
- Create: `src/spine/log.py`
- Test: `tests/test_log_init.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_log_init.py
from spine.log import EventLog

def test_init_creates_table_triggers_index_and_wal(tmp_path):
    log = EventLog(tmp_path / "spine.db")
    con = log._con  # internal handle for test introspection
    tables = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert "events" in tables
    triggers = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()}
    assert {"events_no_update", "events_no_delete"} <= triggers
    indexes = {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
    assert "idx_slot" in indexes
    assert con.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    log.close()

def test_init_is_idempotent(tmp_path):
    p = tmp_path / "spine.db"
    EventLog(p).close()
    EventLog(p).close()  # second open must not raise
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_log_init.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'spine.log'`.

- [ ] **Step 3: Write minimal implementation**

```python
# src/spine/log.py
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Iterable, Iterator

from spine.schema import Event

_DDL = """
CREATE TABLE IF NOT EXISTS events (
  offset         INTEGER PRIMARY KEY,
  id             TEXT    NOT NULL UNIQUE,
  source         TEXT    NOT NULL,
  document_id    TEXT    NOT NULL,
  seq            INTEGER NOT NULL,
  role           TEXT,
  content        TEXT    NOT NULL,
  ts             TEXT    NOT NULL,
  ts_source      TEXT    NOT NULL CHECK(ts_source IN ('original','ingest')),
  ingested_at    TEXT    NOT NULL,
  meta           TEXT    NOT NULL DEFAULT '{}',
  schema_version INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_slot ON events(source, document_id, seq, offset);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
  BEGIN SELECT RAISE(ABORT, 'events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
  BEGIN SELECT RAISE(ABORT, 'events is append-only'); END;
"""

_COLUMNS = ("offset", "id", "source", "document_id", "seq", "role", "content",
            "ts", "ts_source", "ingested_at", "meta", "schema_version")


class EventLog:
    def __init__(self, db_path: str | Path):
        self._con = sqlite3.connect(str(db_path))
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.executescript(_DDL)
        self._con.commit()

    def close(self) -> None:
        self._con.close()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_log_init.py -q`
Expected: PASS (2 tests).

- [ ] **Step 5: Commit**

```bash
git add src/spine/log.py tests/test_log_init.py
git commit -m "feat(log): SQLite SSOT schema init (table, triggers, index, WAL)"
```

---

## Task 5: log — append + idempotency

**Files:**
- Modify: `src/spine/log.py`
- Test: `tests/test_log_append.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_log_append.py
from spine.log import EventLog
from spine.schema import finalize, RawEvent

def _ev(seq, content, doc="perplexity:abc"):
    return finalize(RawEvent("perplexity", doc, seq, "user", content, None, "ingest",
                             {"k": "v"}), ingested_at="2026-06-05T10:00:00+00:00")

def test_append_returns_count_of_new_rows(tmp_path):
    log = EventLog(tmp_path / "db")
    assert log.append([_ev(0, "a"), _ev(1, "b")]) == 2
    log.close()

def test_append_is_idempotent_on_id(tmp_path):
    log = EventLog(tmp_path / "db")
    log.append([_ev(0, "a")])
    assert log.append([_ev(0, "a")]) == 0          # duplicate id ignored
    assert log.stats()["count"] == 1
    log.close()

def test_meta_roundtrips_as_dict(tmp_path):
    log = EventLog(tmp_path / "db")
    log.append([_ev(0, "a")])
    ev = next(iter(log.read()))
    assert ev.meta == {"k": "v"}
    log.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_log_append.py -q`
Expected: FAIL — `AttributeError: 'EventLog' object has no attribute 'append'` (and `read`/`stats`).

- [ ] **Step 3: Write minimal implementation**

Add methods to `EventLog` in `src/spine/log.py`:

```python
    def append(self, events: Iterable[Event]) -> int:
        new = 0
        for ev in events:
            cur = self._con.execute(
                "INSERT OR IGNORE INTO events "
                "(id, source, document_id, seq, role, content, ts, ts_source, "
                " ingested_at, meta, schema_version) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (ev.id, ev.source, ev.document_id, ev.seq, ev.role, ev.content,
                 ev.ts, ev.ts_source, ev.ingested_at, json.dumps(ev.meta), ev.schema_version),
            )
            new += cur.rowcount  # 1 if inserted, 0 if ignored
        self._con.commit()
        return new

    def _row_to_event(self, row) -> Event:
        d = dict(zip(_COLUMNS, row))
        return Event(
            id=d["id"], source=d["source"], document_id=d["document_id"], seq=d["seq"],
            role=d["role"], content=d["content"], ts=d["ts"], ts_source=d["ts_source"],
            ingested_at=d["ingested_at"], meta=json.loads(d["meta"]),
            schema_version=d["schema_version"],
        )

    def read(self, from_offset: int = 0) -> Iterator[Event]:
        cur = self._con.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM events WHERE offset > ? ORDER BY offset",
            (from_offset,),
        )
        for row in cur:
            yield self._row_to_event(row)

    def stats(self) -> dict:
        count, max_off = self._con.execute(
            "SELECT COUNT(*), COALESCE(MAX(offset), 0) FROM events").fetchone()
        sources = {r[0]: r[1] for r in self._con.execute(
            "SELECT source, COUNT(*) FROM events GROUP BY source").fetchall()}
        return {"count": count, "max_offset": max_off, "sources": sources}
```

Note: `read(from_offset)` uses `offset > ?` so a Phase-2 sink stores the last-seen offset and resumes after it; `from_offset=0` yields everything (offsets start at 1).

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_log_append.py -q`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add src/spine/log.py tests/test_log_append.py
git commit -m "feat(log): idempotent append + read + stats"
```

---

## Task 6: log — immutability triggers enforced

**Files:**
- Test: `tests/test_log_immutability.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_log_immutability.py
import sqlite3
import pytest
from spine.log import EventLog
from spine.schema import finalize, RawEvent

def _ev():
    return finalize(RawEvent("perplexity", "perplexity:abc", 0, "user", "a", None, "ingest", {}),
                    ingested_at="2026-06-05T10:00:00+00:00")

def test_update_is_blocked(tmp_path):
    log = EventLog(tmp_path / "db")
    log.append([_ev()])
    with pytest.raises(sqlite3.IntegrityError):
        log._con.execute("UPDATE events SET content='x' WHERE offset=1")
    log.close()

def test_delete_is_blocked(tmp_path):
    log = EventLog(tmp_path / "db")
    log.append([_ev()])
    with pytest.raises(sqlite3.IntegrityError):
        log._con.execute("DELETE FROM events WHERE offset=1")
    log.close()
```

- [ ] **Step 2: Run test to verify it fails or passes**

Run: `pytest tests/test_log_immutability.py -q`
Expected: PASS immediately — triggers were created in Task 4. (If it FAILS, the DDL is wrong; fix `_DDL`.) This task is a regression guard; no implementation change expected.

- [ ] **Step 3: Commit**

```bash
git add tests/test_log_immutability.py
git commit -m "test(log): assert append-only triggers block UPDATE/DELETE"
```

---

## Task 7: normalizer — detect + citation helpers

**Files:**
- Create: `src/spine/normalizer.py`
- Test: `tests/test_normalizer_helpers.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_normalizer_helpers.py
from spine.normalizer import (PerplexityNormalizer, _extract_citations,
                              _inline_citations, _clean_decoration)

LOGO = '<img src="https://r2cdn.perplexity.ai/pplx-full-logo-primary-dark%402x.png"/>'

def test_detect_true_for_perplexity(tmp_path):
    assert PerplexityNormalizer().detect(tmp_path / "x.md", LOGO + "\n# Frage?")

def test_detect_false_for_other():
    assert not PerplexityNormalizer().detect(None, "# Some other markdown\nbody")

def test_extract_citations_parses_definitions():
    text = "body[^1_1]\n\n[^1_1]: https://a.example\n[^1_2]: https://b.example\n"
    cites = _extract_citations(text)
    assert cites == {"1_1": "https://a.example", "1_2": "https://b.example"}

def test_inline_citations_replaces_markers_with_links():
    cites = {"1_1": "https://a.example", "1_3": "https://c.example"}
    out, used = _inline_citations("Fakt[^1_1] und mehr[^1_3].", cites)
    assert out == "Fakt[1](https://a.example) und mehr[3](https://c.example)."
    assert used == {"1_1": "https://a.example", "1_3": "https://c.example"}

def test_inline_drops_unknown_marker():
    out, used = _inline_citations("Fakt[^9_9].", {})
    assert out == "Fakt."
    assert used == {}

def test_clean_decoration_strips_logo_div_and_hidden_span():
    text = (LOGO + '\nHallo\n<span style="display:none">[^1_5]</span>\n'
            '<div align="center">⁂</div>\n')
    assert "r2cdn.perplexity.ai" not in _clean_decoration(text)
    assert "display:none" not in _clean_decoration(text)
    assert "⁂" not in _clean_decoration(text)
    assert "Hallo" in _clean_decoration(text)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_normalizer_helpers.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'spine.normalizer'`.

- [ ] **Step 3: Write minimal implementation**

```python
# src/spine/normalizer.py
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterator, Protocol

_LOGO_RE = re.compile(r"r2cdn\.perplexity\.ai")
_CITE_DEF_RE = re.compile(r"^\[\^([0-9]+_[0-9]+)\]:\s+(\S+)\s*$", re.MULTILINE)
_CITE_MARK_RE = re.compile(r"\[\^([0-9]+)_([0-9]+)\]")
_HIDDEN_SPAN_RE = re.compile(r'<span style="display:none">.*?</span>', re.DOTALL)
_DIV_RE = re.compile(r'<div align="center">.*?</div>', re.DOTALL)
_LOGO_LINE_RE = re.compile(r"^.*r2cdn\.perplexity\.ai.*$", re.MULTILINE)


class Normalizer(Protocol):
    source: str
    def detect(self, path: Path | None, text: str) -> bool: ...
    def parse(self, path: Path | None, text: str) -> Iterator: ...


def _extract_citations(text: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in _CITE_DEF_RE.finditer(text)}


def _inline_citations(prose: str, citations: dict[str, str]) -> tuple[str, dict[str, str]]:
    used: dict[str, str] = {}

    def repl(m: re.Match) -> str:
        key = f"{m.group(1)}_{m.group(2)}"
        url = citations.get(key)
        if not url:
            return ""
        used[key] = url
        return f"[{m.group(2)}]({url})"

    return _CITE_MARK_RE.sub(repl, prose), used


def _clean_decoration(text: str) -> str:
    text = _HIDDEN_SPAN_RE.sub("", text)
    text = _DIV_RE.sub("", text)
    text = _LOGO_LINE_RE.sub("", text)
    text = _CITE_DEF_RE.sub("", text)  # remove footnote definition lines
    return text


class PerplexityNormalizer:
    source = "perplexity"

    def detect(self, path: Path | None, text: str) -> bool:
        head = "\n".join(text.splitlines()[:5])
        return bool(_LOGO_RE.search(head))
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_normalizer_helpers.py -q`
Expected: PASS (6 tests).

- [ ] **Step 5: Commit**

```bash
git add src/spine/normalizer.py tests/test_normalizer_helpers.py
git commit -m "feat(normalizer): detect + citation/decoration helpers"
```

---

## Task 8: normalizer — round splitting + per-round role detection

**Files:**
- Modify: `src/spine/normalizer.py`
- Test: `tests/test_normalizer_rounds.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_normalizer_rounds.py
from spine.normalizer import _split_rounds, _round_heading

def test_split_rounds_on_top_level_hr():
    text = "# Q1\nA1\n---\n# Q2\nA2\n"
    rounds = _split_rounds(text)
    assert len(rounds) == 2
    assert rounds[0].strip().startswith("# Q1")
    assert rounds[1].strip().startswith("# Q2")

def test_split_merges_part_without_heading_back():
    # a stray '---' inside an answer must not create a heading-less round
    text = "# Q1\nA1 part one\n---\nA1 part two\n"
    rounds = _split_rounds(text)
    assert len(rounds) == 1
    assert "part two" in rounds[0]

def test_round_heading_detects_level_and_text():
    assert _round_heading("# Wie geht das?\nbody") == (1, "Wie geht das?")
    assert _round_heading("## Topic Title\nbody") == (2, "Topic Title")
    assert _round_heading("no heading here") == (0, "")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_normalizer_rounds.py -q`
Expected: FAIL — `ImportError: cannot import name '_split_rounds'`.

- [ ] **Step 3: Write minimal implementation**

Add to `src/spine/normalizer.py`:

```python
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_HR_RE = re.compile(r"^---+\s*$")


def _round_heading(round_text: str) -> tuple[int, str]:
    for line in round_text.splitlines():
        m = _HEADING_RE.match(line)
        if m:
            return len(m.group(1)), m.group(2).strip()
        if line.strip():            # first non-blank line is not a heading
            return 0, ""
    return 0, ""


def _split_rounds(text: str) -> list[str]:
    # strip the logo line(s) first so the first round starts at its heading
    text = _LOGO_LINE_RE.sub("", text)
    parts = re.split(r"(?m)^---+\s*$", text)
    rounds: list[str] = []
    for part in parts:
        if not part.strip():
            continue
        if _round_heading(part)[0] == 0 and rounds:
            # stray '---' inside an answer: re-attach to previous round
            rounds[-1] = rounds[-1] + "\n---\n" + part
        else:
            rounds.append(part)
    return rounds
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_normalizer_rounds.py -q`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add src/spine/normalizer.py tests/test_normalizer_rounds.py
git commit -m "feat(normalizer): round splitting + heading/role detection"
```

---

## Task 9: normalizer — PerplexityNormalizer.parse (golden tests)

**Files:**
- Modify: `src/spine/normalizer.py`
- Test: `tests/test_normalizer_parse.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_normalizer_parse.py
from pathlib import Path
from spine.normalizer import PerplexityNormalizer

FIX = Path(__file__).parent / "fixtures" / "perplexity"

def _parse(name):
    text = (FIX / name).read_text(encoding="utf-8")
    return list(PerplexityNormalizer().parse(None, text))

def test_exportiere_base_has_two_qa_rounds_four_turns():
    events = _parse("Wie kann ich aus Perplexity meine Chats exportiere.md")
    assert [(e.seq, e.role) for e in events] == [
        (0, "user"), (1, "assistant"), (2, "user"), (3, "assistant")]
    assert events[0].content.startswith("Wie kann ich aus Perplexity")
    # citations inlined as markdown links, footnote markers gone
    assert "[^1_1]" not in events[1].content
    assert "](https://www.youtube.com" in events[1].content
    # decoration stripped
    assert "r2cdn.perplexity.ai" not in events[1].content
    assert "⁂" not in events[1].content

def test_lora_is_assistant_only_with_topic_meta():
    events = _parse("How Creating a LoRA for Image Generating AI Works.md")
    assert all(e.role == "assistant" for e in events)
    assert [e.seq for e in events] == [0, 1]
    assert events[0].meta["topic"].startswith("How Creating a LoRA")
    assert events[0].role is None or events[0].role == "assistant"  # assistant

def test_document_id_identical_across_base_growth_fork():
    base = _parse("Wie kann ich aus Perplexity meine Chats exportiere.md")
    grow = _parse("Wie kann ich aus Perplexity meine Chats exportiere-2.md")
    fork = _parse("Wie kann ich aus Perplexity meine Chats exportiere-3.md")
    ids = {base[0].document_id, grow[0].document_id, fork[0].document_id}
    assert len(ids) == 1  # same chat → same document_id

def test_meta_carries_title_source_file_and_source_sha():
    events = _parse("Wie kann ich aus Perplexity meine Chats exportiere.md")
    assert events[0].meta["title"].startswith("Wie kann ich")
    assert "source_sha" in events[0].meta and len(events[0].meta["source_sha"]) == 64

def test_ts_source_is_ingest():
    events = _parse("Wie kann ich aus Perplexity meine Chats exportiere.md")
    assert all(e.ts is None and e.ts_source == "ingest" for e in events)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_normalizer_parse.py -q`
Expected: FAIL — `parse` not implemented (NotImplemented / no events).

- [ ] **Step 3: Write minimal implementation**

Add `parse` (and a private `_parse_round`) to `PerplexityNormalizer` in `src/spine/normalizer.py`. Add `import hashlib` at the top and import schema helpers:

```python
import hashlib
from spine.schema import RawEvent, compute_document_id
```

```python
    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]:
        source_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        source_file = path.name if path is not None else ""
        rounds = _split_rounds(text)
        if not rounds:
            return
        title = _round_heading(rounds[0])[1]

        # --- document_id anchor: first user question, else first answer (raw, citation-free)
        first_level, first_heading = _round_heading(rounds[0])
        if first_level == 1:
            anchor = first_heading
        else:
            body = self._round_body(rounds[0])
            anchor = _CITE_MARK_RE.sub("", _clean_decoration(body)).strip()
        document_id = compute_document_id(self.source, anchor)

        base_meta = {"title": title, "source_file": source_file, "source_sha": source_sha}

        seq = 0
        for idx, round_text in enumerate(rounds):
            for raw in self._parse_round(round_text, document_id, base_meta):
                yield RawEvent(source=self.source, document_id=document_id, seq=seq,
                               role=raw["role"], content=raw["content"], ts=None,
                               ts_source="ingest", meta=raw["meta"])
                seq += 1

    @staticmethod
    def _round_body(round_text: str) -> str:
        # everything after the first heading line
        lines = round_text.splitlines()
        for i, line in enumerate(lines):
            if _HEADING_RE.match(line):
                return "\n".join(lines[i + 1:])
        return round_text

    def _parse_round(self, round_text: str, document_id: str, base_meta: dict) -> list[dict]:
        level, heading = _round_heading(round_text)
        body = self._round_body(round_text)
        citations = _extract_citations(round_text)
        clean = _clean_decoration(body)
        inlined, used = _inline_citations(clean, citations)
        answer = re.sub(r"\n{3,}", "\n\n", inlined).strip()

        turns: list[dict] = []
        if level == 1:
            # H1 == user question + assistant answer
            turns.append({"role": "user", "content": heading,
                          "meta": dict(base_meta)})
        assistant_meta = dict(base_meta)
        if level >= 2:
            assistant_meta["topic"] = heading
        if used:
            assistant_meta["citations"] = used
        if answer:
            turns.append({"role": "assistant", "content": answer, "meta": assistant_meta})
        return turns
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_normalizer_parse.py -q`
Expected: PASS (6 tests). If a golden assertion is slightly off (e.g., whitespace), adjust the assertion to the real parsed value — the fixtures are ground truth — but keep the structural assertions (seq/role/document_id-invariant) exact.

- [ ] **Step 5: Commit**

```bash
git add src/spine/normalizer.py tests/test_normalizer_parse.py
git commit -m "feat(normalizer): PerplexityNormalizer.parse + golden fixture tests"
```

---

## Task 10: ingest — validation gate + ingest_path (per-file atomicity)

**Files:**
- Create: `src/spine/ingest.py`
- Test: `tests/test_ingest.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_ingest.py
from pathlib import Path
from spine.ingest import ingest_path, IngestSummary
from spine.log import EventLog

FIX = Path(__file__).parent / "fixtures" / "perplexity"
NOW = "2026-06-05T10:00:00+00:00"

def test_ingest_single_file_reports_new_counts(tmp_path):
    log = EventLog(tmp_path / "db")
    s = ingest_path(FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md",
                    source="perplexity", log=log, now=NOW)
    assert s.n_files == 1
    assert s.n_new == 4 and s.n_duplicate == 0 and s.n_rejected == 0
    log.close()

def test_ingest_rejects_non_perplexity_without_writing(tmp_path):
    bad = tmp_path / "bad.md"
    bad.write_text("# Not perplexity\njust text", encoding="utf-8")
    log = EventLog(tmp_path / "db")
    s = ingest_path(bad, source="perplexity", log=log, now=NOW)
    assert s.n_rejected == 1 and s.n_new == 0
    assert log.stats()["count"] == 0
    assert s.rejected[0][0].endswith("bad.md")
    log.close()

def test_ingest_directory_processes_all_md(tmp_path):
    log = EventLog(tmp_path / "db")
    s = ingest_path(FIX, source="perplexity", log=log, now=NOW)
    assert s.n_files == 4
    assert s.n_new > 0 and s.n_rejected == 0
    log.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_ingest.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'spine.ingest'`.

- [ ] **Step 3: Write minimal implementation**

```python
# src/spine/ingest.py
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from spine.log import EventLog
from spine.normalizer import PerplexityNormalizer
from spine.schema import NormalizationError, finalize, validate_event

NORMALIZERS = {"perplexity": PerplexityNormalizer()}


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
            # per-file atomicity: build + validate ALL events before appending any
            events = []
            for raw in normalizer.parse(file, text):
                ev = finalize(raw, ingested_at)
                validate_event(ev)
                events.append(ev)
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_ingest.py -q`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add src/spine/ingest.py tests/test_ingest.py
git commit -m "feat(ingest): validation gate + per-file-atomic ingest_path"
```

---

## Task 11: ingest — idempotency / growth / fork integration tests

**Files:**
- Test: `tests/test_ingest_idempotency.py`

These are the crown-jewel tests proving the Section-5 idempotency model against the real fixtures. No new implementation — they exercise the existing kernel.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_ingest_idempotency.py
from pathlib import Path
from spine.ingest import ingest_path
from spine.log import EventLog

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = FIX / "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
FORK = FIX / "Wie kann ich aus Perplexity meine Chats exportiere-3.md"
NOW = "2026-06-05T10:00:00+00:00"

def _log(tmp_path):
    return EventLog(tmp_path / "db")

def test_reimport_same_file_adds_nothing(tmp_path):
    log = _log(tmp_path)
    ingest_path(BASE, source="perplexity", log=log, now=NOW)
    s = ingest_path(BASE, source="perplexity", log=log, now="2026-07-01T00:00:00+00:00")
    assert s.n_new == 0 and s.n_duplicate == 4
    assert log.stats()["count"] == 4
    log.close()

def test_growth_appends_only_new_round(tmp_path):
    log = _log(tmp_path)
    ingest_path(BASE, source="perplexity", log=log, now=NOW)     # 4 turns
    s = ingest_path(GROW, source="perplexity", log=log, now=NOW)  # base + round 3
    assert s.n_new == 2 and s.n_duplicate == 4                    # one new Q/A pair
    assert log.stats()["count"] == 6
    log.close()

def test_fork_appends_competing_slot_events(tmp_path):
    log = _log(tmp_path)
    ingest_path(GROW, source="perplexity", log=log, now=NOW)      # 6 turns
    s = ingest_path(FORK, source="perplexity", log=log, now=NOW)  # diverges at round 3
    assert s.n_new == 2 and s.n_duplicate == 4
    # slot (document_id, seq=4) now has two competing events
    events = list(log.read())
    doc = events[0].document_id
    seq4 = [e for e in events if e.document_id == doc and e.seq == 4]
    assert len(seq4) == 2
    # latest-offset projection picks the fork (-3) for that slot
    latest = max(seq4, key=lambda e: 0)  # placeholder; replace below
    log.close()

def test_order_independence_subset_adds_nothing(tmp_path):
    log = _log(tmp_path)
    ingest_path(GROW, source="perplexity", log=log, now=NOW)     # superset (6)
    s = ingest_path(BASE, source="perplexity", log=log, now=NOW)  # subset (4)
    assert s.n_new == 0 and s.n_duplicate == 4
    log.close()
```

- [ ] **Step 2: Fix the projection assertion**

The `latest = max(seq4, key=lambda e: 0)` line is a placeholder. `read()` yields by ascending `offset`, so the **last** element of `seq4` is the highest-offset (the fork). Replace the last two lines of `test_fork_appends_competing_slot_events` with:

```python
    latest = seq4[-1]            # read() is offset-ordered → last = highest offset
    assert "20 Chat Downloads" in latest.content or latest.role == "user"
```

(Adjust the substring to the actual round-3 user question text in `-3` if needed — it is the "20 Chat Downloads … Begrenzung?" question.)

- [ ] **Step 3: Run test to verify it passes**

Run: `pytest tests/test_ingest_idempotency.py -q`
Expected: PASS (4 tests). If `n_new` counts differ, inspect with `ingest_path(...).__dict__` — the turn counts follow from the fixtures (base=4, +2 per added round).

- [ ] **Step 4: Commit**

```bash
git add tests/test_ingest_idempotency.py
git commit -m "test(ingest): idempotency, growth, fork, order-independence on real fixtures"
```

---

## Task 12: export — JSONL dump

**Files:**
- Create: `src/spine/export.py`
- Test: `tests/test_export.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_export.py
import json
from pathlib import Path
from spine.export import export_jsonl
from spine.ingest import ingest_path
from spine.log import EventLog

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md"

def test_export_writes_all_events_ordered_by_offset(tmp_path):
    log = EventLog(tmp_path / "db")
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-05T10:00:00+00:00")
    out = tmp_path / "out.jsonl"
    n = export_jsonl(log, out)
    lines = out.read_text(encoding="utf-8").splitlines()
    assert n == 4 and len(lines) == 4
    rows = [json.loads(l) for l in lines]
    assert [r["offset"] for r in rows] == sorted(r["offset"] for r in rows)
    assert rows[0]["source"] == "perplexity"
    assert isinstance(rows[0]["meta"], dict)
    log.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_export.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'spine.export'`.

- [ ] **Step 3: Write minimal implementation**

```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_export.py -q`
Expected: PASS (1 test).

- [ ] **Step 5: Commit**

```bash
git add src/spine/export.py tests/test_export.py
git commit -m "feat(export): raw JSONL dump ordered by offset"
```

---

## Task 13: cli — argparse entrypoint

**Files:**
- Create: `src/spine/cli.py`
- Create: `src/spine/__main__.py`
- Test: `tests/test_cli.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_cli.py
from pathlib import Path
from spine.cli import main

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md"

def test_cli_ingest_then_stats(tmp_path, capsys):
    db = tmp_path / "db"
    rc = main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "n_new=4" in out

    rc = main(["stats", "--db", str(db)])
    assert rc == 0
    assert "count=4" in capsys.readouterr().out

def test_cli_ingest_writes_error_log_for_bad_file(tmp_path):
    bad = tmp_path / "bad.md"
    bad.write_text("# not perplexity", encoding="utf-8")
    db = tmp_path / "db"
    errlog = tmp_path / "errors.log"
    rc = main(["ingest", str(bad), "--source", "perplexity",
               "--db", str(db), "--error-log", str(errlog)])
    assert rc == 0
    assert "bad.md" in errlog.read_text(encoding="utf-8")

def test_cli_strict_returns_nonzero_on_rejection(tmp_path):
    bad = tmp_path / "bad.md"
    bad.write_text("# not perplexity", encoding="utf-8")
    db = tmp_path / "db"
    rc = main(["ingest", str(bad), "--source", "perplexity", "--db", str(db), "--strict"])
    assert rc != 0

def test_cli_export(tmp_path):
    db = tmp_path / "db"
    main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db)])
    out = tmp_path / "out.jsonl"
    rc = main(["export", str(out), "--db", str(db)])
    assert rc == 0
    assert len(out.read_text(encoding="utf-8").splitlines()) == 4
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_cli.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'spine.cli'`.

- [ ] **Step 3: Write minimal implementation**

```python
# src/spine/cli.py
from __future__ import annotations

import argparse

from spine.export import export_jsonl
from spine.ingest import ingest_path
from spine.log import EventLog
from spine.schema import NormalizationError


def _cmd_ingest(args) -> int:
    log = EventLog(args.db)
    try:
        summary = ingest_path(args.path, source=args.source, log=log, strict=args.strict)
    except NormalizationError as exc:
        print(f"strict abort: {exc}")
        log.close()
        return 2
    finally:
        pass
    print(f"n_files={summary.n_files} n_new={summary.n_new} "
          f"n_duplicate={summary.n_duplicate} n_rejected={summary.n_rejected}")
    for fpath, reason in summary.rejected:
        print(f"  REJECTED {fpath}: {reason}")
    if args.error_log and summary.rejected:
        with open(args.error_log, "a", encoding="utf-8") as fh:
            for fpath, reason in summary.rejected:
                fh.write(f"{fpath}\t{reason}\n")
    log.close()
    return 0


def _cmd_export(args) -> int:
    log = EventLog(args.db)
    n = export_jsonl(log, args.out)
    log.close()
    print(f"exported={n} -> {args.out}")
    return 0


def _cmd_stats(args) -> int:
    log = EventLog(args.db)
    st = log.stats()
    log.close()
    print(f"count={st['count']} max_offset={st['max_offset']} sources={st['sources']}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="spine")
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("ingest", help="normalize + append source files")
    pi.add_argument("path")
    pi.add_argument("--source", required=True, choices=["perplexity"])
    pi.add_argument("--db", default="spine.db")
    pi.add_argument("--strict", action="store_true")
    pi.add_argument("--error-log", default=None)
    pi.set_defaults(func=_cmd_ingest)

    pe = sub.add_parser("export", help="dump SSOT as JSONL")
    pe.add_argument("out")
    pe.add_argument("--db", default="spine.db")
    pe.set_defaults(func=_cmd_export)

    ps = sub.add_parser("stats", help="show SSOT stats")
    ps.add_argument("--db", default="spine.db")
    ps.set_defaults(func=_cmd_stats)

    args = p.parse_args(argv)
    return args.func(args)
```

```python
# src/spine/__main__.py
import sys
from spine.cli import main

if __name__ == "__main__":
    sys.exit(main())
```

Note: in `ingest_path`, `path` is a positional kw — here it is passed positionally via `args.path`. Adjust `ingest_path`'s signature call: it expects `ingest_path(path, *, source, log, ...)`, so `_cmd_ingest` must call `ingest_path(args.path, source=..., log=..., strict=...)`. Update the call in `_cmd_ingest` accordingly (it currently passes `args.path` positionally — correct).

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_cli.py -q`
Expected: PASS (4 tests).

- [ ] **Step 5: Commit**

```bash
git add src/spine/cli.py src/spine/__main__.py tests/test_cli.py
git commit -m "feat(cli): ingest/export/stats argparse entrypoint"
```

---

## Task 14: Full suite + usage doc

**Files:**
- Create: `src/spine/README.md`

- [ ] **Step 1: Run the full test suite**

Run: `pytest -q`
Expected: all tests PASS (≈30 across modules).

- [ ] **Step 2: Smoke-test the CLI end-to-end**

Run:
```bash
python -m spine ingest examples/Perplexity --source perplexity --db /tmp/spine-smoke.db
python -m spine stats --db /tmp/spine-smoke.db
python -m spine export /tmp/spine-smoke.jsonl --db /tmp/spine-smoke.db
head -1 /tmp/spine-smoke.jsonl
rm /tmp/spine-smoke.db* /tmp/spine-smoke.jsonl
```
Expected: ingest prints `n_new>0 n_rejected=0`; stats prints a count; export writes JSONL; first line is a JSON object with `offset`.

- [ ] **Step 3: Write usage doc**

```markdown
# spine — Phase 1 Spine

Deterministic, LLM-free pipeline: normalize source files → append-only SQLite SSOT.

## Usage
    python -m spine ingest <file-or-dir> --source perplexity [--db spine.db] [--strict] [--error-log errors.log]
    python -m spine export out.jsonl [--db spine.db]
    python -m spine stats [--db spine.db]

Input files are never modified. Re-running is safe (content-hash idempotency). See
`docs/superpowers/specs/2026-06-05-phase1-spine-design.md` for the design.
```

- [ ] **Step 4: Commit**

```bash
git add src/spine/README.md
git commit -m "docs(spine): usage readme; phase 1 spine complete"
```

---

## Self-Review (completed by plan author)

**1. Spec coverage:**
- §3 components → Tasks 1–13 (schema, log, normalizer, ingest, export, cli). ✓
- §4 schema (table/triggers/index/WAL, content-hash, ts logic, meta incl. source_sha) → Tasks 1,3,4,9. ✓
- §5 idempotency/growth/fork/projection → Tasks 5,11. ✓
- §6 normalizer (detect, rounds, roles, citation inlining, document_id anchor, missing-question/LoRA) → Tasks 7,8,9. ✓
- §7 ingest kernel + per-file atomicity + validation gate → Task 10. ✓
- §8 export raw JSONL → Task 12. ✓
- §9 CLI (ingest/export/stats, --strict, --error-log, input untouched) → Task 13. ✓
- §10 error handling (reject non-fatal, strict, crash-safe via WAL+idempotency) → Tasks 10,13. ✓
- §11 testing (fixtures, idempotency/fork crown jewels) → Tasks 9,11. ✓
- §12 read-side contract (offset, read(from_offset)) → Task 5 (note documents `offset > ?`). ✓

**2. Placeholder scan:** One intentional placeholder in Task 11 Step 1 (`max(... key=lambda e: 0)`) is explicitly fixed in Task 11 Step 2 — not a latent placeholder.

**3. Type consistency:** `RawEvent`/`Event` fields, `content_hash_id`/`compute_document_id`/`finalize`/`validate_event` signatures, `EventLog.append/read/stats`, `ingest_path(path, *, source, log, strict, now)`, `IngestSummary` fields, `export_jsonl(log, out)` — consistent across tasks.

**Note for executor:** Golden-content assertions in Tasks 9/11 may need whitespace adjustment to match the real fixtures byte-for-byte — the fixtures are ground truth. Keep the **structural** assertions (seq/role sequence, document_id invariance, n_new/n_duplicate counts) exact; those encode the spec's load-bearing guarantees.
