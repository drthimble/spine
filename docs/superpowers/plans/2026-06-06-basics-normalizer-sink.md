# Basics: Normalizer Ingestion-Contract + Sink Cleanup — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let normalizers express conversation structure (splitting, trees/forks, full documents) via two lineage fields on the existing `RawEvent`; `ingest` translates them into the canonical append-only log. No SSOT/DB schema change.

**Architecture:** Add `key`/`parent_key` to `RawEvent` (it is already "what a normalizer emits"). A pure resolver `build_events(raws, ingested_at)` in `ingest.py` translates each `parent_key` into the parent's content-hash `prev_id` (`RawEvent → finalize → Event`), with validation. `finalize` is **unchanged**. No new type. The sink side is untouched; sink work is a docs honesty-fix only.

**Tech Stack:** Python 3.11+, stdlib-only runtime, pytest (`pythonpath=["src"]`, `testpaths=["tests"]`). Run all commands from the repo/worktree root.

**Design reference:** spec [`docs/superpowers/specs/2026-06-06-basics-normalizer-sink-design.md`](../specs/2026-06-06-basics-normalizer-sink-design.md). Pre-v1: **no backwards-compat constraint** — do not add "same ids as before" guards.

---

## File Structure

**Modify (source):**
- `src/spine/schema.py` — add `key`/`parent_key` fields (with defaults) + docstring to the `RawEvent` DTO. Nothing else in this file changes.
- `src/spine/ingest.py` — add `build_events()`; rewrite `ingest_path` to use it; generic detect-error string (N3).
- `src/spine/normalizer/perplexity.py` — set `key`/`parent_key` on the emitted `RawEvent` (linear chain). No import/type change.
- `src/spine/cli.py` — `--source` choices from `NORMALIZERS` (N2).

**Unchanged (confirm not touched):** `RawEvent.finalize`/`Event`/`content_hash_id`/`validate_event` in `schema.py`, `src/spine/normalizer/base.py`, `src/spine/export.py`, all of `src/spine/sink/`.

**Modify (tests):**
- `tests/test_normalizer_parse.py` — add `key`/`parent_key` chain assertions.

**Create (tests):**
- `tests/test_schema_rawevent.py` — `RawEvent` lineage-field defaults + construction.
- `tests/test_ingest_lineage.py` — `build_events` linear/tree/split/full-doc/validation.

**Modify (docs):**
- `docs/STATE.md` — correct the sink "verifiziert generic" overclaim.

---

### Task 1: Add `key`/`parent_key` to `RawEvent`

**Files:**
- Modify: `src/spine/schema.py` (the `RawEvent` dataclass only)
- Test: `tests/test_schema_rawevent.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_schema_rawevent.py`:

```python
# tests/test_schema_rawevent.py
from spine.schema import RawEvent


def test_rawevent_lineage_fields_default_when_omitted():
    r = RawEvent(source="perplexity", document_id="perplexity:abc", role="user",
                 content="Q", ts=None, ts_source="ingest")
    assert r.key == "" and r.parent_key is None and r.meta == {}


def test_rawevent_carries_key_and_parent():
    r = RawEvent(source="perplexity", document_id="perplexity:abc", role="assistant",
                 content="A", ts=None, ts_source="ingest", meta={}, key="1", parent_key="0")
    assert r.key == "1" and r.parent_key == "0"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_schema_rawevent.py -v`
Expected: FAIL with `TypeError: __init__() got an unexpected keyword argument 'key'`.

- [ ] **Step 3: Add the two fields**

In `src/spine/schema.py`, replace the `RawEvent` dataclass (currently lines 17–26) with:

```python
@dataclass(frozen=True)
class RawEvent:
    """What a Normalizer emits at the ingestion seam: content fields + lineage *intent*.
    key/parent_key are file-local, temporary handles the normalizer uses to express
    structure (chains, forks, splits); ingest translates parent_key into the parent's
    content-hash prev_id and then discards them — they are NOT persisted. Identity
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_schema_rawevent.py -v`
Expected: PASS (2 passed).

- [ ] **Step 5: Run the full suite (nothing else should break)**

Run: `python -m pytest -q`
Expected: all PASS. The new fields have defaults, so `export.py` and the 5 test helpers that build `RawEvent(...)` are unaffected; `finalize` ignores `key`/`parent_key`.

- [ ] **Step 6: Commit**

```bash
git add src/spine/schema.py tests/test_schema_rawevent.py
git commit -m "feat(schema): add key/parent_key lineage fields to RawEvent DTO"
```

---

### Task 2: `build_events` resolver (parent_key → prev_id) + validation

**Files:**
- Modify: `src/spine/ingest.py`
- Test: `tests/test_ingest_lineage.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/test_ingest_lineage.py`:

```python
# tests/test_ingest_lineage.py
import pytest
from spine.schema import RawEvent, NormalizationError
from spine.ingest import build_events

ING = "2026-06-06T00:00:00+00:00"


def _raw(key, parent_key, content, document_id="perplexity:abc", role="user"):
    return RawEvent(source="perplexity", document_id=document_id, role=role, content=content,
                    ts=None, ts_source="ingest", meta={}, key=key, parent_key=parent_key)


def test_linear_chain_threads_prev_id():
    evs = build_events([_raw("0", None, "Q"), _raw("1", "0", "A", role="assistant")], ING)
    assert evs[0].prev_id is None
    assert evs[1].prev_id == evs[0].id


def test_tree_two_children_share_parent():
    nodes = [_raw("0", None, "Q"),
             _raw("1", "0", "A1", role="assistant"),
             _raw("2", "0", "A2", role="assistant")]
    evs = build_events(nodes, ING)
    assert evs[1].prev_id == evs[0].id and evs[2].prev_id == evs[0].id
    assert evs[1].id != evs[2].id            # different content -> different identity


def test_split_two_conversations_have_independent_roots():
    nodes = [_raw("a", None, "Q1", document_id="perplexity:d1"),
             _raw("b", None, "Q2", document_id="perplexity:d2")]
    evs = build_events(nodes, ING)
    assert evs[0].prev_id is None and evs[1].prev_id is None
    assert evs[0].document_id == "perplexity:d1" and evs[1].document_id == "perplexity:d2"


def test_full_document_is_single_role_none_node():
    evs = build_events([_raw("0", None, "A whole document.", role=None)], ING)
    assert len(evs) == 1 and evs[0].role is None and evs[0].prev_id is None


def test_dangling_parent_key_raises():
    with pytest.raises(NormalizationError):
        build_events([_raw("1", "0", "orphan")], ING)


def test_duplicate_key_raises():
    with pytest.raises(NormalizationError):
        build_events([_raw("0", None, "Q"), _raw("0", None, "dup")], ING)


def test_child_document_id_must_match_parent():
    nodes = [_raw("0", None, "Q", document_id="perplexity:d1"),
             _raw("1", "0", "A", document_id="perplexity:d2")]
    with pytest.raises(NormalizationError):
        build_events(nodes, ING)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_ingest_lineage.py -v`
Expected: FAIL with `ImportError: cannot import name 'build_events' from 'spine.ingest'`.

- [ ] **Step 3: Implement `build_events`**

In `src/spine/ingest.py`, update the imports block (top of file) to add `Iterable` and `RawEvent`:

```python
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from spine.log import EventLog
from spine.normalizer import NORMALIZERS
from spine.schema import NormalizationError, RawEvent, finalize, validate_event
```

Then add this function above `ingest_path`:

```python
def build_events(raws: Iterable[RawEvent], ingested_at: str) -> list:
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_ingest_lineage.py -v`
Expected: PASS (7 passed).

- [ ] **Step 5: Run the full suite**

Run: `python -m pytest -q`
Expected: all PASS (`build_events` is new, not yet wired into `ingest_path`).

- [ ] **Step 6: Commit**

```bash
git add src/spine/ingest.py tests/test_ingest_lineage.py
git commit -m "feat(ingest): add build_events resolver (parent_key -> prev_id) with validation"
```

---

### Task 3: Perplexity sets `key`/`parent_key` + wire `ingest_path` to `build_events`

**Files:**
- Modify: `src/spine/normalizer/perplexity.py` (the `parse` loop)
- Modify: `src/spine/ingest.py` (`ingest_path`)
- Modify: `tests/test_normalizer_parse.py`

This task is atomic: once Perplexity sets `key`/`parent_key`, `ingest_path` should resolve them via `build_events` (instead of the old linearization) so the lineage comes from the normalizer.

- [ ] **Step 1: Write the failing test (parent chain assertions)**

Add to `tests/test_normalizer_parse.py`:

```python
def test_parse_emits_linear_parent_chain():
    events = _parse(BASE)
    keys = [e.key for e in events]
    parents = [e.parent_key for e in events]
    assert events[0].parent_key is None           # first turn is a root
    assert parents == [None] + keys[:-1]          # each node's parent is the previous node
    assert len(set(keys)) == len(keys)            # keys are unique within the file
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python -m pytest tests/test_normalizer_parse.py::test_parse_emits_linear_parent_chain -v`
Expected: FAIL — currently every emitted `RawEvent` has `key=""` / `parent_key=None`, so `parents == [None]*n != [None] + keys[:-1]`, and `len(set(keys)) == 1`.

- [ ] **Step 3: Set `key`/`parent_key` in `perplexity.py`**

In `src/spine/normalizer/perplexity.py`, replace the emission loop at the end of `parse` (currently lines 104–108) with:

```python
        # Perplexity = one linear conversation per file: each turn's parent is the previous.
        prev_key: str | None = None
        i = 0
        for round_text in rounds:
            for raw in self._parse_round(round_text, document_id, base_meta):
                key = str(i)
                yield RawEvent(source=self.source, document_id=document_id,
                               role=raw["role"], content=raw["content"], ts=None,
                               ts_source="ingest", meta=raw["meta"],
                               key=key, parent_key=prev_key)
                prev_key = key
                i += 1
```

(No import or return-type change — `parse` still yields `RawEvent`.)

- [ ] **Step 4: Wire `ingest_path` to `build_events`**

In `src/spine/ingest.py`, rewrite `ingest_path` so the per-file `try` block uses `build_events` and the detect-error string is generic (N3):

```python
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
                raise NormalizationError(f"not a recognized {source} export")
            ingested_at = now or _now_iso()
            # per-file atomicity: build + validate ALL events before appending any.
            events = build_events(normalizer.parse(file, text), ingested_at)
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

- [ ] **Step 5: Run the focused tests**

Run: `python -m pytest tests/test_normalizer_parse.py tests/test_ingest.py tests/test_ingest_idempotency.py -v`
Expected: PASS — including the new chain test, and the idempotency/growth/fork tests (a linear `parent_key` chain resolves to the same `prev_id` chain the old linearizer produced, so the behavioral invariants — one root, fork has a parent with ≥2 children, dedup — still hold).

- [ ] **Step 6: Run the full suite**

Run: `python -m pytest -q`
Expected: all PASS (export/import round-trip and sink tests unaffected).

- [ ] **Step 7: Commit**

```bash
git add src/spine/normalizer/perplexity.py src/spine/ingest.py tests/test_normalizer_parse.py
git commit -m "feat(ingest): normalizer expresses lineage via key/parent_key; ingest resolves it"
```

---

### Task 4: CLI `--source` choices from the registry (N2)

**Files:**
- Modify: `src/spine/cli.py`
- Test: `tests/test_cli.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_cli.py`:

```python
def test_cli_rejects_unknown_source(capsys):
    import pytest
    with pytest.raises(SystemExit):              # argparse exits on an invalid choice
        main(["ingest", "x.md", "--source", "nope", "--db", "y"])
    assert "invalid choice" in capsys.readouterr().err
```

- [ ] **Step 2: Run it**

Run: `python -m pytest tests/test_cli.py::test_cli_rejects_unknown_source -v`
Expected: PASS (the current hardcoded `choices=["perplexity"]` already rejects `nope`). This test guards behavior; Step 3 changes *how* choices are sourced so adding a normalizer no longer requires editing `cli.py`.

- [ ] **Step 3: Derive choices from `NORMALIZERS`**

In `src/spine/cli.py`, add to the imports near the top:

```python
from spine.normalizer import NORMALIZERS
```

Change the `--source` argument in the `ingest` subparser (currently `choices=["perplexity"]`) to:

```python
    pi.add_argument("--source", required=True, choices=sorted(NORMALIZERS))
```

- [ ] **Step 4: Run the CLI tests**

Run: `python -m pytest tests/test_cli.py -v`
Expected: PASS (all CLI tests, including `--source perplexity` and the unknown-source rejection).

- [ ] **Step 5: Run the full suite**

Run: `python -m pytest -q`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add src/spine/cli.py tests/test_cli.py
git commit -m "refactor(cli): derive --source choices from the normalizer registry"
```

---

### Task 5: Correct the sink overclaim in STATE.md (S)

**Files:**
- Modify: `docs/STATE.md`

No code change. Fixes the only misleading claim the review found.

- [ ] **Step 1: Edit the claim**

In `docs/STATE.md`, find the Phase-2 sink-refactor bullet containing:

> Zweiter Sink (Honcho) = neue `sink/<provider>.py` + 1 Registry-Zeile, **kein** Eingriff in Generisches (verifiziert).

Replace that clause with:

> Ein **gleich-geformter** zweiter Sink (replace-on-`document_id`) = neue `sink/<provider>.py` + 1 Registry-Zeile, kein Eingriff in Generisches — *verifiziert nur gegen `FakeSink`* (selbst replace-on-`document_id`). Ein **anderes Memory-Modell** (Honcho: Sessions/Messages) wird den render→ein-Blob→replace-Seam verschieben (s. `docs/extending.md`); nicht „generisch verifiziert".

- [ ] **Step 2: Verify the doc diff**

Run: `git diff docs/STATE.md`
Expected: only the sink-claim clause changed.

- [ ] **Step 3: Commit**

```bash
git add docs/STATE.md
git commit -m "docs(state): correct sink genericity overclaim (verified only vs FakeSink)"
```

---

## Final verification

- [ ] **Run the whole suite**

Run: `python -m pytest -q`
Expected: all tests PASS (original count + `test_schema_rawevent.py`, `test_ingest_lineage.py`, and the added cases).

- [ ] **Confirm the SSOT schema and sink were untouched**

Run: `git diff main -- src/spine/log.py src/spine/export.py src/spine/sink/`
Expected: **empty**.
Run: `git diff main -- src/spine/schema.py`
Expected: only the `RawEvent` dataclass gained `key`/`parent_key` + docstring — `Event`, `finalize`, `content_hash_id`, `normalize_anchor`, `compute_document_id`, `validate_event` unchanged.

---

## Self-Review (completed by author)

- **Spec coverage:** lineage contract → Tasks 1–3; validation (§4) → Task 2; splitting/trees/full-document/one-sided → `build_events` tests (Task 2); idempotency/growth/fork preserved → Task 3 Step 5; N2 → Task 4; N3 → Task 3 Step 4; S → Task 5. Out-of-scope (schema/Event, render-seam, images, detect-routing) → not touched (Final verification).
- **Placeholders:** none — every code/edit step has concrete content.
- **Type consistency:** `RawEvent(..., key="", parent_key=None)` used identically in Tasks 1–3; `build_events(raws, ingested_at)` signature matches its call in `ingest_path`; `finalize(raw, prev_id, ingested_at)` used unchanged.
