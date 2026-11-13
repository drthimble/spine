# Phase 2 — Lineage Rework + HindsightSink Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Per project convention (Auto-Memory `feedback_subagent_model_and_review`): dispatch each task to an **Opus** subagent and run a **reviewer** before proceeding.

**Goal:** Replace the Phase-1 `seq`-slot identity with a **lineage hash-chain** (`prev_id`) so the SSOT preserves *every* fork (every-fork-wins), then build a `HindsightSink` that replays the lineage tree into Hindsight as one replace-upserted document per branch.

**Architecture:** Two parts. **Part A** reworks the Phase-1 spine: event identity becomes `sha256(source, document_id, role, content, prev_id)` (a chain), `seq` is removed, normalization shrinks to decoration-strip (already in the parser) + NFC. **Part B** adds a sink that reads new events past a per-sink offset cursor, enumerates branches (root→leaf paths) of each touched conversation, and replace-upserts each branch under a growth-stable `fork-doc-id`. Replay = the same sink from offset 0 into an empty bank.

**Tech Stack:** Python ≥3.11, **stdlib-only runtime** (`sqlite3`, `hashlib`, `json`, `unicodedata`, `urllib`), `pytest` (dev, `pythonpath=["src"]`). No new runtime dependencies — the Hindsight HTTP client uses `urllib.request`.

**Spec:** `docs/superpowers/specs/2026-06-06-phase2-lineage-sink-design.md` (amends `docs/superpowers/specs/2026-06-05-phase1-spine-design.md` §4/§5/§6/§12).

**Commit convention:** every commit message ends with the trailer:
```
Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
```

---

## File Structure

**Part A — modified (Phase-1 rework):**
- `src/spine/schema.py` — `nfc()` helper; `content_hash_id(source, document_id, role, content, prev_id)` (chain, no `seq`); `RawEvent` drops `seq`; `Event` drops `seq`, adds `prev_id`; `finalize(raw, prev_id, ingested_at)` (NFCs content); `validate_event` checks `prev_id`; `normalize_anchor` → NFC-only.
- `src/spine/log.py` — DDL: `prev_id TEXT` replaces `seq INTEGER`; indexes `idx_lineage(document_id, prev_id)` + `idx_document(document_id, offset)`; `_COLUMNS`, `append`, `_row_to_event` updated; new `events_for_document(document_id)`.
- `src/spine/normalizer/perplexity.py` — drop the `seq` counter; yield `RawEvent`s in linear order (no `seq`).
- `src/spine/ingest.py` — thread `prev_id` per file (reset to `None` each file).
- `src/spine/export.py` — export/import carry `prev_id` instead of `seq`; import re-finalizes with the row's `prev_id` and asserts the id matches.
- `tests/conftest.py` — **new** test helper for building expected lineage chains.
- `tests/test_*.py` — migrate every `seq` reference to `prev_id` (per-task).

**Part B — new sink package:**
- `src/spine/sink/__init__.py` — exports.
- `src/spine/sink/cursor.py` — `CursorStore` (`sink_cursors` table, mutable, separate from `events`).
- `src/spine/sink/branches.py` — `Branch` dataclass + `enumerate_branches(events)`.
- `src/spine/sink/render.py` — `RetainItem` + `render_branch(branch)`.
- `src/spine/sink/client.py` — `HindsightClient` protocol + `FakeHindsightClient` + `HttpHindsightClient`.
- `src/spine/sink/hindsight.py` — `HindsightSink` orchestrator + `SyncSummary`.
- `src/spine/cli.py` — add `sync` (and `--replay`) command.
- `tests/test_sink_*.py` — new tests.

---

## Test helper (do this first)

- [ ] **Step 1: Create the chain helper**

Create `tests/conftest.py`:

```python
# tests/conftest.py
from spine.schema import content_hash_id


def chain_ids(source, document_id, turns):
    """turns: list of (role, content). Returns list of (prev_id, expected_id) per turn,
    threading prev_id like the ingest loop (root prev_id=None)."""
    out = []
    prev = None
    for role, content in turns:
        cur = content_hash_id(source, document_id, role, content, prev)
        out.append((prev, cur))
        prev = cur
    return out
```

- [ ] **Step 2: Commit**

```bash
git add tests/conftest.py
git commit -m "test: add lineage chain helper for prev_id assertions

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

# PART A — Lineage Rework

### Task A1: Hash-chain identity + NFC

**Files:**
- Modify: `src/spine/schema.py` (`content_hash_id`, add `nfc`)
- Test: `tests/test_schema_hash.py` (replace)

- [ ] **Step 1: Write the failing test**

Replace `tests/test_schema_hash.py`:

```python
# tests/test_schema_hash.py
from spine.schema import content_hash_id, nfc


def test_hash_is_deterministic_and_64_hex():
    a = content_hash_id("perplexity", "perplexity:abc", "user", "Hallo", None)
    b = content_hash_id("perplexity", "perplexity:abc", "user", "Hallo", None)
    assert a == b and len(a) == 64


def test_hash_changes_with_content():
    a = content_hash_id("perplexity", "perplexity:abc", "user", "Hallo", None)
    b = content_hash_id("perplexity", "perplexity:abc", "user", "Hallo!", None)
    assert a != b


def test_hash_changes_with_ancestry_diamond_case():
    # SAME content/role/document_id, DIFFERENT prev_id -> different id.
    # This is the every-fork-wins correctness guarantee (no tree corruption).
    a = content_hash_id("perplexity", "perplexity:abc", "user", "Danke", "parentA")
    b = content_hash_id("perplexity", "perplexity:abc", "user", "Danke", "parentB")
    assert a != b


def test_root_prev_id_none_is_stable():
    a = content_hash_id("perplexity", "perplexity:abc", "user", "Q1", None)
    b = content_hash_id("perplexity", "perplexity:abc", "user", "Q1", None)
    assert a == b


def test_nfc_unifies_precomposed_and_decomposed():
    precomposed = "Lösung"      # ö = U+00F6
    decomposed = "Lösung"      # o + combining diaeresis U+0308
    assert precomposed != decomposed
    assert nfc(precomposed) == nfc(decomposed)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_schema_hash.py -v`
Expected: FAIL — `content_hash_id()` takes the old `(source, document_id, seq, role, content)` signature / `nfc` not defined.

- [ ] **Step 3: Implement**

In `src/spine/schema.py`, replace `content_hash_id` and add `nfc` near the top (after imports):

```python
def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def content_hash_id(source: str, document_id: str, role: str | None,
                    content: str, prev_id: str | None) -> str:
    payload = json.dumps([source, document_id, role, content, prev_id],
                         ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_schema_hash.py -v`
Expected: PASS (other modules may still be red — fixed in later tasks).

- [ ] **Step 5: Commit**

```bash
git add src/spine/schema.py tests/test_schema_hash.py
git commit -m "feat(schema): hash-chain identity via prev_id, drop seq from id

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task A2: `RawEvent`/`Event`/`finalize`/`validate_event`

**Files:**
- Modify: `src/spine/schema.py`
- Test: `tests/test_schema_finalize.py` (replace)

- [ ] **Step 1: Write the failing test**

Replace `tests/test_schema_finalize.py`:

```python
# tests/test_schema_finalize.py
import pytest
from spine.schema import (
    Event, RawEvent, NormalizationError, content_hash_id, finalize, validate_event,
)

ING = "2026-06-06T00:00:00+00:00"


def _raw(content, ts=None):
    return RawEvent(source="perplexity", document_id="perplexity:abc",
                    role="user", content=content, ts=ts, ts_source="ingest", meta={})


def test_finalize_sets_id_from_chain_and_prev_id():
    ev = finalize(_raw("Q1"), prev_id=None, ingested_at=ING)
    assert ev.prev_id is None
    assert ev.id == content_hash_id("perplexity", "perplexity:abc", "user", "Q1", None)
    assert not hasattr(ev, "seq")


def test_finalize_threads_prev_id():
    root = finalize(_raw("Q1"), prev_id=None, ingested_at=ING)
    child = finalize(_raw("A1"), prev_id=root.id, ingested_at=ING)
    assert child.prev_id == root.id
    assert child.id == content_hash_id("perplexity", "perplexity:abc", "user", "A1", root.id)


def test_finalize_nfc_normalizes_content():
    decomposed = finalize(_raw("Lösung"), prev_id=None, ingested_at=ING)
    precomposed = finalize(_raw("Lösung"), prev_id=None, ingested_at=ING)
    assert decomposed.content == "Lösung"   # stored NFC
    assert decomposed.id == precomposed.id        # and hashed equal


def test_finalize_ts_falls_back_to_ingested_at():
    ev = finalize(_raw("Q1", ts=None), prev_id=None, ingested_at=ING)
    assert ev.ts == ING and ev.ts_source == "ingest"


def test_validate_rejects_bad_prev_id():
    ev = Event(id="x", source="perplexity", document_id="perplexity:abc", prev_id="too-short",
               role="user", content="Q1", ts=ING, ts_source="ingest", ingested_at=ING,
               meta={}, schema_version=1)
    with pytest.raises(NormalizationError):
        validate_event(ev)


def test_validate_accepts_none_prev_id_root():
    ev = finalize(_raw("Q1"), prev_id=None, ingested_at=ING)
    validate_event(ev)  # no raise
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_schema_finalize.py -v`
Expected: FAIL — `RawEvent`/`Event` still have `seq`; `finalize` takes `(raw, ingested_at)`.

- [ ] **Step 3: Implement**

In `src/spine/schema.py` replace the `RawEvent`, `Event`, `finalize`, and `validate_event` definitions:

```python
@dataclass(frozen=True)
class RawEvent:
    """What a Normalizer emits — id, prev_id, ingested_at and offset are added later."""
    source: str
    document_id: str
    role: str | None
    content: str
    ts: str | None
    ts_source: str
    meta: dict = field(default_factory=dict)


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


def finalize(raw: RawEvent, prev_id: str | None, ingested_at: str) -> Event:
    content = nfc(raw.content)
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


def validate_event(ev: Event) -> None:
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
    try:
        datetime.fromisoformat(ev.ts)
    except ValueError:
        raise NormalizationError(f"ts not ISO8601: {ev.ts!r}")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_schema_finalize.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/spine/schema.py tests/test_schema_finalize.py
git commit -m "feat(schema): prev_id on Event/RawEvent; finalize threads prev_id + NFCs content

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task A3: Minimal anchor normalization (NFC only)

**Files:**
- Modify: `src/spine/schema.py` (`normalize_anchor`)
- Test: `tests/test_schema_document_id.py` (replace)

- [ ] **Step 1: Write the failing test**

Replace `tests/test_schema_document_id.py`:

```python
# tests/test_schema_document_id.py
from spine.schema import compute_document_id, normalize_anchor


def test_operators_are_preserved():
    # the old alnum-strip collapsed 2+3 == 2-3; the new NFC-only must NOT.
    assert compute_document_id("perplexity", "2+3") != compute_document_id("perplexity", "2-3")


def test_case_is_preserved():
    assert compute_document_id("perplexity", "Wandern") != compute_document_id("perplexity", "wandern")


def test_whitespace_is_preserved():
    assert compute_document_id("perplexity", "2 + 3") != compute_document_id("perplexity", "2+3")


def test_nfc_unifies_umlaut_representations():
    a = compute_document_id("perplexity", "Lösung")       # precomposed ö
    b = compute_document_id("perplexity", "Lösung")      # decomposed
    assert a == b


def test_transliteration_is_not_unified():
    assert compute_document_id("perplexity", "Lösung") != compute_document_id("perplexity", "Loesung")


def test_document_id_shape():
    did = compute_document_id("perplexity", "Was ist X?")
    assert did.startswith("perplexity:") and len(did) == len("perplexity:") + 32


def test_normalize_anchor_is_nfc_only():
    assert normalize_anchor("Lösung") == "Lösung"
    assert normalize_anchor("2+3") == "2+3"        # nothing stripped
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_schema_document_id.py -v`
Expected: FAIL — current `normalize_anchor` casefolds + strips non-alnum (so `2+3`==`2-3`, case lost).

- [ ] **Step 3: Implement**

In `src/spine/schema.py` replace `normalize_anchor` (leave `compute_document_id` body as-is — it calls `normalize_anchor` then truncates to 32 hex):

```python
def normalize_anchor(text: str) -> str:
    # Strip-decoration is a parser concern (already done before this is called).
    # Here we only canonicalize Unicode representation (NFC). We deliberately do
    # NOT casefold / strip whitespace / strip punctuation: case, spacing and
    # operators are meaning-bearing (esp. German). See spec §3.4.
    return nfc(text)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_schema_document_id.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/spine/schema.py tests/test_schema_document_id.py
git commit -m "feat(schema): minimal anchor normalization (NFC only), drop casefold/alnum-strip

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task A4: Log schema — `prev_id` column, indexes, `events_for_document`

**Files:**
- Modify: `src/spine/log.py`
- Test: `tests/test_log_append.py` (replace), `tests/test_log_init.py` + `tests/test_log_immutability.py` (migrate `seq` refs)

- [ ] **Step 1: Write the failing test**

Replace `tests/test_log_append.py`:

```python
# tests/test_log_append.py
from spine.log import EventLog
from spine.schema import RawEvent, finalize, validate_event

ING = "2026-06-06T00:00:00+00:00"


def _chain(*contents):
    """Build a linear chain of user/assistant turns under one document_id."""
    evs, prev = [], None
    for i, c in enumerate(contents):
        raw = RawEvent(source="perplexity", document_id="perplexity:abc",
                       role="user" if i % 2 == 0 else "assistant",
                       content=c, ts=None, ts_source="ingest", meta={})
        ev = finalize(raw, prev_id=prev, ingested_at=ING)
        validate_event(ev)
        evs.append(ev)
        prev = ev.id
    return evs


def test_append_and_read_roundtrip(tmp_path):
    log = EventLog(tmp_path / "t.db")
    evs = _chain("Q1", "A1")
    assert log.append(evs) == 2
    read = list(log.read(0))
    assert [e.id for e in read] == [e.id for e in evs]
    assert read[1].prev_id == read[0].id
    assert read[0].prev_id is None
    log.close()


def test_append_is_idempotent_on_id(tmp_path):
    log = EventLog(tmp_path / "t.db")
    evs = _chain("Q1", "A1")
    assert log.append(evs) == 2
    assert log.append(evs) == 0          # re-append = no-op
    log.close()


def test_fork_siblings_coexist_under_same_prev(tmp_path):
    log = EventLog(tmp_path / "t.db")
    base = _chain("Q1", "A1")            # root Q1, child A1
    log.append(base)
    # a sibling of A1: same prev_id (Q1.id), different content
    sib = finalize(RawEvent(source="perplexity", document_id="perplexity:abc",
                            role="assistant", content="A1-fork", ts=None,
                            ts_source="ingest", meta={}),
                   prev_id=base[0].id, ingested_at=ING)
    assert log.append([sib]) == 1
    kids = [e for e in log.read(0) if e.prev_id == base[0].id]
    assert len(kids) == 2                # both children of Q1 present
    log.close()


def test_events_for_document_ordered_by_offset(tmp_path):
    log = EventLog(tmp_path / "t.db")
    evs = _chain("Q1", "A1", "Q2")
    log.append(evs)
    got = log.events_for_document("perplexity:abc")
    assert [e.id for e in got] == [e.id for e in evs]
    log.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_log_append.py -v`
Expected: FAIL — DDL has `seq`, `append`/`_row_to_event` reference `seq`, `events_for_document` missing.

- [ ] **Step 3: Implement**

In `src/spine/log.py`: update `_DDL`, `_COLUMNS`, `append`, `_row_to_event`, and add `events_for_document`:

```python
_DDL = """
CREATE TABLE IF NOT EXISTS events (
  offset         INTEGER PRIMARY KEY,
  id             TEXT    NOT NULL UNIQUE,
  source         TEXT    NOT NULL,
  document_id    TEXT    NOT NULL,
  prev_id        TEXT,
  role           TEXT,
  content        TEXT    NOT NULL,
  ts             TEXT    NOT NULL,
  ts_source      TEXT    NOT NULL CHECK(ts_source IN ('original','ingest')),
  ingested_at    TEXT    NOT NULL,
  meta           TEXT    NOT NULL DEFAULT '{}',
  schema_version INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lineage ON events(document_id, prev_id);
CREATE INDEX IF NOT EXISTS idx_document ON events(document_id, offset);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
  BEGIN SELECT RAISE(ABORT, 'events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
  BEGIN SELECT RAISE(ABORT, 'events is append-only'); END;
"""

_COLUMNS = ("offset", "id", "source", "document_id", "prev_id", "role", "content",
            "ts", "ts_source", "ingested_at", "meta", "schema_version")
```

Replace `append`'s INSERT and `_row_to_event`, and add `events_for_document`:

```python
    def append(self, events: Iterable[Event]) -> int:
        new = 0
        for ev in events:
            cur = self._con.execute(
                "INSERT OR IGNORE INTO events "
                "(id, source, document_id, prev_id, role, content, ts, ts_source, "
                " ingested_at, meta, schema_version) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (ev.id, ev.source, ev.document_id, ev.prev_id, ev.role, ev.content,
                 ev.ts, ev.ts_source, ev.ingested_at, json.dumps(ev.meta), ev.schema_version),
            )
            new += cur.rowcount
        self._con.commit()
        return new

    def _row_to_event(self, row) -> Event:
        d = dict(zip(_COLUMNS, row))
        return Event(
            id=d["id"], source=d["source"], document_id=d["document_id"],
            prev_id=d["prev_id"], role=d["role"], content=d["content"], ts=d["ts"],
            ts_source=d["ts_source"], ingested_at=d["ingested_at"],
            meta=json.loads(d["meta"]), schema_version=d["schema_version"],
        )

    def events_for_document(self, document_id: str) -> list[Event]:
        cur = self._con.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM events WHERE document_id = ? ORDER BY offset",
            (document_id,),
        )
        return [self._row_to_event(row) for row in cur]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_log_append.py -v`
Expected: PASS

- [ ] **Step 5: Migrate the other log tests**

Run: `grep -ln "seq" tests/test_log_init.py tests/test_log_immutability.py`
For each hit: the immutability test (UPDATE/DELETE raises) needs no `seq` — just build events via the `_chain` pattern above instead of `seq=`. The init test asserting columns/index: assert the `prev_id` column exists and `idx_lineage` is present (`PRAGMA index_list(events)` / `PRAGMA table_info(events)`). Run `python -m pytest tests/test_log_init.py tests/test_log_immutability.py -v` until green.

- [ ] **Step 6: Commit**

```bash
git add src/spine/log.py tests/test_log_append.py tests/test_log_init.py tests/test_log_immutability.py
git commit -m "feat(log): prev_id column + lineage indexes + events_for_document; drop seq/idx_slot

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task A5: Perplexity normalizer — drop `seq`, emit ordered turns

**Files:**
- Modify: `src/spine/normalizer/perplexity.py`
- Test: `tests/test_normalizer_parse.py`, `tests/test_normalizer_rounds.py`, `tests/test_normalizer_helpers.py` (migrate)

- [ ] **Step 1: Write the failing test**

Append to `tests/test_normalizer_parse.py` (and remove any `seq`-based assertions in that file):

```python
from pathlib import Path

FIX = Path("tests/fixtures/perplexity")
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"      # base (rounds 1-2)
GROW = "Wie kann ich aus Perplexity meine Chats exportiere-2.md"    # growth (+round 3)
FORK = "Wie kann ich aus Perplexity meine Chats exportiere-3.md"    # fork (round-3 diverges)
LORA = "How Creating a LoRA for Image Generating AI Works.md"       # H2-only (no user Q1)


def test_parse_emits_ordered_rawevents_without_seq():
    from spine.normalizer import NORMALIZERS
    text = (FIX / BASE).read_text(encoding="utf-8")
    norm = NORMALIZERS["perplexity"]
    raws = list(norm.parse(None, text))
    assert raws
    assert all(not hasattr(r, "seq") for r in raws)
    assert raws[0].role == "user"                       # base starts with a user question
    assert len({r.document_id for r in raws}) == 1
```

> Note: fixtures are the real Perplexity exports under `tests/fixtures/perplexity/` — file names per the constants above (`BASE`/`GROW`/`FORK`/`LORA`). If a test references `seq` values for golden events, replace those assertions with role/content order checks (order is now implicit in emission order; lineage is asserted via the ingest tests in A6).

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_normalizer_parse.py -v`
Expected: FAIL — `RawEvent(... seq=seq ...)` raises `TypeError` (no such field).

- [ ] **Step 3: Implement**

In `src/spine/normalizer/perplexity.py`, `parse()`: remove the `seq` counter and emit `RawEvent`s without `seq`:

```python
        base_meta = {"title": title, "source_file": source_file, "source_sha": source_sha}

        for round_text in rounds:
            for raw in self._parse_round(round_text, document_id, base_meta):
                yield RawEvent(source=self.source, document_id=document_id,
                               role=raw["role"], content=raw["content"], ts=None,
                               ts_source="ingest", meta=raw["meta"])
```

(Delete the `seq = 0` line and the `seq += 1` increment.)

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_normalizer_parse.py tests/test_normalizer_rounds.py tests/test_normalizer_helpers.py -v`
Expected: PASS (migrate any remaining `seq` assertions in those files to order/role/content checks until green).

- [ ] **Step 5: Commit**

```bash
git add src/spine/normalizer/perplexity.py tests/test_normalizer_parse.py tests/test_normalizer_rounds.py tests/test_normalizer_helpers.py
git commit -m "feat(normalizer): emit ordered RawEvents without seq

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task A6: Ingest — thread `prev_id` per file

**Files:**
- Modify: `src/spine/ingest.py:32-61` (`ingest_path` inner loop)
- Test: `tests/test_ingest.py`, `tests/test_ingest_idempotency.py` (migrate + add lineage/fork assertions)

- [ ] **Step 1: Write the failing test**

Replace `tests/test_ingest_idempotency.py` with the lineage-model version (uses the real base/-2/-3 fixtures):

```python
# tests/test_ingest_idempotency.py
from pathlib import Path
from spine.ingest import ingest_path
from spine.log import EventLog

FIX = Path("tests/fixtures/perplexity")
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
FORK = "Wie kann ich aus Perplexity meine Chats exportiere-3.md"
ING = "2026-06-06T00:00:00+00:00"


def _ingest(log, name):
    return ingest_path(FIX / name, source="perplexity", log=log, now=ING)


def test_reingest_same_file_is_noop(tmp_path):
    log = EventLog(tmp_path / "t.db")
    s1 = _ingest(log, BASE)
    s2 = _ingest(log, BASE)
    assert s1.n_new > 0 and s2.n_new == 0
    log.close()


def test_growth_appends_only_new_turns(tmp_path):
    log = EventLog(tmp_path / "t.db")
    base = _ingest(log, BASE)
    grow = _ingest(log, GROW)                    # base + extra round
    assert grow.n_new > 0
    assert grow.n_duplicate >= base.n_new        # shared prefix deduped
    docs = {e.document_id for e in log.read(0)}
    assert len(docs) == 1
    roots = [e for e in log.read(0) if e.prev_id is None]
    assert len(roots) == 1                       # exactly one root
    log.close()


def test_fork_creates_sibling_under_shared_parent(tmp_path):
    log = EventLog(tmp_path / "t.db")
    _ingest(log, BASE)
    _ingest(log, GROW)
    _ingest(log, FORK)                           # round-3 diverges from GROW
    evs = list(log.read(0))
    from collections import Counter
    by_prev = Counter(e.prev_id for e in evs if e.prev_id is not None)
    assert max(by_prev.values()) >= 2            # some parent has >= 2 children = fork
    log.close()


def test_document_id_invariant_across_variants(tmp_path):
    log = EventLog(tmp_path / "t.db")
    _ingest(log, BASE); _ingest(log, GROW); _ingest(log, FORK)
    assert len({e.document_id for e in log.read(0)}) == 1
    log.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_ingest_idempotency.py -v`
Expected: FAIL — `finalize(raw, ingested_at)` called without `prev_id`.

- [ ] **Step 3: Implement**

In `src/spine/ingest.py`, the per-file build loop (replace the `events = []` block):

```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_ingest_idempotency.py tests/test_ingest.py -v`
Expected: PASS (migrate any `seq` references in `test_ingest.py` to the lineage assertions above until green).

- [ ] **Step 5: Commit**

```bash
git add src/spine/ingest.py tests/test_ingest_idempotency.py tests/test_ingest.py
git commit -m "feat(ingest): thread prev_id per file (lineage chain); verify growth/fork on fixtures

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task A7: Export/Import carry `prev_id`

**Files:**
- Modify: `src/spine/export.py`
- Test: `tests/test_export.py`, `tests/test_import.py` (migrate)

- [ ] **Step 1: Write the failing test**

Replace `tests/test_import.py`:

```python
# tests/test_import.py
from pathlib import Path
from spine.export import export_jsonl, import_jsonl
from spine.ingest import ingest_path
from spine.log import EventLog

FIX = Path("tests/fixtures/perplexity")
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
FORK = "Wie kann ich aus Perplexity meine Chats exportiere-3.md"
ING = "2026-06-06T00:00:00+00:00"


def test_export_import_roundtrip_preserves_lineage(tmp_path):
    src = EventLog(tmp_path / "src.db")
    ingest_path(FIX / BASE, source="perplexity", log=src, now=ING)
    ingest_path(FIX / FORK, source="perplexity", log=src, now=ING)
    out = tmp_path / "dump.jsonl"
    n = export_jsonl(src, out)
    src_ids = [(e.id, e.prev_id) for e in src.read(0)]
    src.close()

    dst = EventLog(tmp_path / "dst.db")
    imported = import_jsonl(dst, out)
    assert imported == n
    dst_ids = [(e.id, e.prev_id) for e in dst.read(0)]
    assert dst_ids == src_ids            # ids + prev_id chain identical after restore
    dst.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_import.py -v`
Expected: FAIL — export/import still select/build `seq`.

- [ ] **Step 3: Implement**

In `src/spine/export.py`, update `_iter_events_with_offset` SELECT + `Event(...)` and the `import_jsonl` reconstruction:

```python
def _iter_events_with_offset(log: EventLog):
    cur = log._con.execute(
        "SELECT offset, id, source, document_id, prev_id, role, content, ts, ts_source, "
        "ingested_at, meta, schema_version FROM events ORDER BY offset")
    for row in cur:
        ev = Event(id=row[1], source=row[2], document_id=row[3], prev_id=row[4], role=row[5],
                   content=row[6], ts=row[7], ts_source=row[8], ingested_at=row[9],
                   meta=json.loads(row[10]), schema_version=row[11])
        yield row[0], ev


def import_jsonl(log: EventLog, in_path: str | Path) -> int:
    events = []
    with open(in_path, "r", encoding="utf-8") as fh:
        for n, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                raw = RawEvent(
                    source=row["source"], document_id=row["document_id"],
                    role=row["role"], content=row["content"], ts=row["ts"],
                    ts_source=row["ts_source"], meta=row["meta"],
                )
                ev = finalize(raw, prev_id=row["prev_id"], ingested_at=row["ingested_at"])
                validate_event(ev)
                if ev.id != row["id"]:
                    raise NormalizationError(f"id mismatch on restore: {ev.id} != {row['id']}")
            except (json.JSONDecodeError, KeyError, NormalizationError) as exc:
                raise NormalizationError(f"line {n}: {exc}") from exc
            events.append(ev)
    return log.append(events)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_import.py tests/test_export.py -v`
Expected: PASS (migrate `seq` refs in `test_export.py` to `prev_id`).

- [ ] **Step 5: Commit**

```bash
git add src/spine/export.py tests/test_import.py tests/test_export.py
git commit -m "feat(export): JSONL carries prev_id; import re-finalizes + verifies id

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task A8: Full suite green + sweep for stray `seq`

- [ ] **Step 1: Sweep**

Run: `grep -rn "\bseq\b" src/ tests/`
Expected: no matches in `src/`; in `tests/` only intentional (none). Fix any stragglers (e.g., `test_cli.py`).

- [ ] **Step 2: Run the whole suite**

Run: `python -m pytest -q`
Expected: PASS, all tests green.

- [ ] **Step 3: Commit**

```bash
git add -A
git commit -m "test: migrate remaining seq references to lineage model; full suite green

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

# PART B — HindsightSink

### Task B1: Per-sink offset cursor

**Files:**
- Create: `src/spine/sink/__init__.py`, `src/spine/sink/cursor.py`
- Test: `tests/test_sink_cursor.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_sink_cursor.py`:

```python
# tests/test_sink_cursor.py
from spine.sink.cursor import CursorStore


def test_default_offset_is_zero(tmp_path):
    c = CursorStore(tmp_path / "t.db")
    assert c.get("hindsight") == 0
    c.close()


def test_set_and_get(tmp_path):
    c = CursorStore(tmp_path / "t.db")
    c.set("hindsight", 42)
    assert c.get("hindsight") == 42
    c.set("hindsight", 99)              # upsert
    assert c.get("hindsight") == 99
    assert c.get("other") == 0          # independent per sink
    c.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_sink_cursor.py -v`
Expected: FAIL — module missing.

- [ ] **Step 3: Implement**

Create `src/spine/sink/__init__.py`:

```python
# src/spine/sink/__init__.py
```

Create `src/spine/sink/cursor.py`:

```python
# src/spine/sink/cursor.py
from __future__ import annotations

import sqlite3
from pathlib import Path

_DDL = """
CREATE TABLE IF NOT EXISTS sink_cursors (
  sink   TEXT PRIMARY KEY,
  offset INTEGER NOT NULL
);
"""


class CursorStore:
    """Per-sink offset cursor. A separate, MUTABLE table (the events table is
    append-only); never store derived sink state in events."""

    def __init__(self, db_path: str | Path):
        self._con = sqlite3.connect(str(db_path))
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.executescript(_DDL)
        self._con.commit()

    def get(self, sink: str) -> int:
        row = self._con.execute("SELECT offset FROM sink_cursors WHERE sink = ?", (sink,)).fetchone()
        return row[0] if row else 0

    def set(self, sink: str, offset: int) -> None:
        self._con.execute(
            "INSERT INTO sink_cursors (sink, offset) VALUES (?, ?) "
            "ON CONFLICT(sink) DO UPDATE SET offset = excluded.offset",
            (sink, offset))
        self._con.commit()

    def close(self) -> None:
        self._con.close()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_sink_cursor.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/spine/sink/__init__.py src/spine/sink/cursor.py tests/test_sink_cursor.py
git commit -m "feat(sink): per-sink offset cursor (separate mutable table)

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task B2: Branch enumeration + fork-doc-id

**Files:**
- Create: `src/spine/sink/branches.py`
- Test: `tests/test_sink_branches.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_sink_branches.py`:

```python
# tests/test_sink_branches.py
from spine.sink.branches import enumerate_branches
from spine.schema import RawEvent, finalize

ING = "2026-06-06T00:00:00+00:00"
DOC = "perplexity:abc"


def _ev(content, prev_id, role="user"):
    return finalize(RawEvent(source="perplexity", document_id=DOC, role=role,
                             content=content, ts=None, ts_source="ingest", meta={"title": "T"}),
                    prev_id=prev_id, ingested_at=ING)


def _linear(*contents):
    evs, prev = [], None
    for c in contents:
        e = _ev(c, prev); evs.append(e); prev = e.id
    return evs


def test_linear_conversation_is_one_branch_with_base_doc_id():
    evs = _linear("Q1", "A1", "Q2")
    branches = enumerate_branches(evs)
    assert len(branches) == 1
    assert branches[0].fork_doc_id == DOC
    assert [t.content for t in branches[0].turns] == ["Q1", "A1", "Q2"]


def test_fork_yields_two_branches_trunk_keeps_base_id():
    evs = _linear("Q1", "A1")            # root Q1 -> A1
    fork = _ev("A1-fork", evs[0].id, role="assistant")   # sibling of A1
    branches = enumerate_branches(evs + [fork])
    ids = {b.fork_doc_id for b in branches}
    assert DOC in ids                    # trunk (first-seen A1) keeps base id
    assert len(branches) == 2
    other = [b for b in branches if b.fork_doc_id != DOC][0]
    assert other.fork_doc_id.startswith(DOC + "#")
    # both branches share the Q1 prefix
    assert all(b.turns[0].content == "Q1" for b in branches)


def test_fork_doc_id_is_growth_stable():
    evs = _linear("Q1", "A1")
    fork = _ev("A1-fork", evs[0].id, role="assistant")
    before = {b.fork_doc_id for b in enumerate_branches(evs + [fork])}
    # grow the fork branch by appending a turn to its leaf
    grow = _ev("Q2-on-fork", fork.id)
    after = {b.fork_doc_id for b in enumerate_branches(evs + [fork, grow])}
    assert before == after               # appending a leaf does not change any fork-doc-id
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_sink_branches.py -v`
Expected: FAIL — module missing.

- [ ] **Step 3: Implement**

Create `src/spine/sink/branches.py`:

```python
# src/spine/sink/branches.py
from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass

from spine.schema import Event


@dataclass(frozen=True)
class Branch:
    fork_doc_id: str
    turns: list[Event]          # root -> leaf order


def enumerate_branches(events: list[Event]) -> list[Branch]:
    """events: all events of ONE document_id, in offset (ascending) order.
    Returns one Branch per leaf (root->leaf path). The first-seen child at each
    fork point keeps the base document_id (the 'trunk'); every other branch gets a
    suffix derived from the lineage ids of the turns where it diverged."""
    if not events:
        return []
    base_doc_id = events[0].document_id
    by_id = {e.id: e for e in events}

    children: dict[str | None, list[Event]] = defaultdict(list)
    for e in events:                       # preserve offset order -> children[..][0] = first-seen
        children[e.prev_id].append(e)

    # a turn is "divergent" if it is NOT the first-seen child of its parent
    divergent: set[str] = set()
    for sibs in children.values():
        for e in sibs[1:]:
            divergent.add(e.id)

    has_children = {pid for pid in children if pid is not None}
    branches: list[Branch] = []
    for e in events:
        if e.id in has_children:
            continue                       # not a leaf
        path: list[Event] = []
        cur: Event | None = e
        while cur is not None:
            path.append(cur)
            cur = by_id.get(cur.prev_id) if cur.prev_id is not None else None
        path.reverse()
        fork_ids = [t.id for t in path if t.id in divergent]
        if fork_ids:
            suffix = hashlib.sha256("".join(fork_ids).encode("utf-8")).hexdigest()[:16]
            fork_doc_id = f"{base_doc_id}#{suffix}"
        else:
            fork_doc_id = base_doc_id
        branches.append(Branch(fork_doc_id=fork_doc_id, turns=path))
    return branches
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_sink_branches.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/spine/sink/branches.py tests/test_sink_branches.py
git commit -m "feat(sink): branch enumeration + growth-stable fork-doc-id (first-seen=trunk)

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task B3: Render a branch to a retain item

**Files:**
- Create: `src/spine/sink/render.py`
- Test: `tests/test_sink_render.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_sink_render.py`:

```python
# tests/test_sink_render.py
from spine.sink.branches import Branch
from spine.sink.render import render_branch
from spine.schema import RawEvent, finalize

ING = "2026-06-06T00:00:00+00:00"


def _ev(content, prev_id, role):
    return finalize(RawEvent(source="perplexity", document_id="perplexity:abc", role=role,
                             content=content, ts=None, ts_source="ingest",
                             meta={"title": "My Chat"}),
                    prev_id=prev_id, ingested_at=ING)


def test_render_produces_role_labeled_transcript():
    q = _ev("Was ist X?", None, "user")
    a = _ev("X ist Y.", q.id, "assistant")
    item = render_branch(Branch(fork_doc_id="perplexity:abc", turns=[q, a]))
    assert item.document_id == "perplexity:abc"
    assert item.content == "User: Was ist X?\n\nAssistant: X ist Y."
    assert item.context == "My Chat"
    assert item.timestamp == a.ts
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_sink_render.py -v`
Expected: FAIL — module missing.

- [ ] **Step 3: Implement**

Create `src/spine/sink/render.py`:

```python
# src/spine/sink/render.py
from __future__ import annotations

from dataclasses import dataclass

from spine.sink.branches import Branch

_LABEL = {"user": "User", "assistant": "Assistant", None: "Note"}


@dataclass(frozen=True)
class RetainItem:
    document_id: str
    content: str
    context: str | None
    timestamp: str | None


def render_branch(branch: Branch) -> RetainItem:
    parts = [f"{_LABEL.get(t.role, 'Note')}: {t.content}" for t in branch.turns]
    title = branch.turns[0].meta.get("title") if branch.turns else None
    timestamp = branch.turns[-1].ts if branch.turns else None
    return RetainItem(
        document_id=branch.fork_doc_id,
        content="\n\n".join(parts),
        context=title,
        timestamp=timestamp,
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_sink_render.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/spine/sink/render.py tests/test_sink_render.py
git commit -m "feat(sink): render a branch to a role-labeled retain item

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task B4: Hindsight client (protocol + fake + HTTP)

**Files:**
- Create: `src/spine/sink/client.py`
- Test: `tests/test_sink_client.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_sink_client.py`:

```python
# tests/test_sink_client.py
from spine.sink.client import FakeHindsightClient
from spine.sink.render import RetainItem


def test_fake_client_has_replace_semantics():
    c = FakeHindsightClient()
    c.retain(RetainItem("doc1", "v1", None, None))
    c.retain(RetainItem("doc2", "other", None, None))
    c.retain(RetainItem("doc1", "v2", None, None))   # replace doc1
    assert c.docs == {"doc1": "v2", "doc2": "other"}
    assert c.calls == 3
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_sink_client.py -v`
Expected: FAIL — module missing.

- [ ] **Step 3: Implement**

Create `src/spine/sink/client.py`:

```python
# src/spine/sink/client.py
from __future__ import annotations

import json
import urllib.request
from typing import Protocol

from spine.sink.render import RetainItem


class HindsightClient(Protocol):
    def retain(self, item: RetainItem) -> None: ...


class FakeHindsightClient:
    """In-memory stand-in for tests. Mirrors Hindsight's document_id replace
    semantics: re-retaining a document_id overwrites it."""

    def __init__(self) -> None:
        self.docs: dict[str, str] = {}
        self.calls = 0

    def retain(self, item: RetainItem) -> None:
        self.docs[item.document_id] = item.content
        self.calls += 1


class HttpHindsightClient:
    """Real client. POST /v1/default/banks/{bank}/memories with one item,
    async=false (wait for extraction). document_id => replace upsert (Hindsight default)."""

    def __init__(self, base_url: str, bank: str, api_key: str | None = None,
                 timeout: float = 120.0) -> None:
        self._url = f"{base_url.rstrip('/')}/v1/default/banks/{bank}/memories"
        self._api_key = api_key
        self._timeout = timeout

    def retain(self, item: RetainItem) -> None:
        entry: dict = {"content": item.content, "document_id": item.document_id}
        if item.context:
            entry["context"] = item.context
        if item.timestamp:
            entry["timestamp"] = item.timestamp
        body = json.dumps({"async": False, "items": [entry]}).encode("utf-8")
        req = urllib.request.Request(self._url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        if self._api_key:
            req.add_header("Authorization", f"Bearer {self._api_key}")
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:
            if resp.status >= 300:
                raise RuntimeError(f"retain failed: HTTP {resp.status}")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_sink_client.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/spine/sink/client.py tests/test_sink_client.py
git commit -m "feat(sink): HindsightClient protocol + fake (replace semantics) + urllib HTTP client

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task B5: `HindsightSink` orchestrator + replay

**Files:**
- Create: `src/spine/sink/hindsight.py`
- Test: `tests/test_sink_hindsight.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_sink_hindsight.py`:

```python
# tests/test_sink_hindsight.py
from pathlib import Path
from spine.ingest import ingest_path
from spine.log import EventLog
from spine.sink.client import FakeHindsightClient
from spine.sink.cursor import CursorStore
from spine.sink.hindsight import HindsightSink

FIX = Path("tests/fixtures/perplexity")
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
FORK = "Wie kann ich aus Perplexity meine Chats exportiere-3.md"
ING = "2026-06-06T00:00:00+00:00"


def _sink(tmp_path):
    db = tmp_path / "t.db"
    log = EventLog(db)
    cur = CursorStore(db)
    client = FakeHindsightClient()
    return log, HindsightSink(log, cur, client, sink_name="hindsight"), client


def test_sync_upserts_one_document_for_linear_chat(tmp_path):
    log, sink, client = _sink(tmp_path)
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)
    summary = sink.sync()
    assert summary.n_documents == 1 and client.calls == 1
    (doc_id,) = client.docs.keys()
    assert ":" in doc_id and "#" not in doc_id        # trunk keeps base id
    log.close()


def test_second_sync_is_noop_when_nothing_changed(tmp_path):
    log, sink, client = _sink(tmp_path)
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)
    sink.sync()
    s2 = sink.sync()
    assert s2.n_new_events == 0 and s2.n_documents == 0
    log.close()


def test_growth_replaces_same_document(tmp_path):
    log, sink, client = _sink(tmp_path)
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)
    sink.sync()
    keys_before = set(client.docs)
    ingest_path(FIX / GROW, source="perplexity", log=log, now=ING)   # growth
    sink.sync()
    assert set(client.docs) == keys_before            # same document_id replaced, not added
    log.close()


def test_fork_adds_a_second_document(tmp_path):
    log, sink, client = _sink(tmp_path)
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)
    ingest_path(FIX / GROW, source="perplexity", log=log, now=ING)
    sink.sync()
    n_before = len(client.docs)
    ingest_path(FIX / FORK, source="perplexity", log=log, now=ING)   # fork
    sink.sync()
    assert len(client.docs) == n_before + 1           # one extra branch document
    log.close()


def test_replay_from_zero_rebuilds_into_empty_bank(tmp_path):
    log, sink, client = _sink(tmp_path)
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)
    ingest_path(FIX / FORK, source="perplexity", log=log, now=ING)
    sink.sync()
    snapshot = dict(client.docs)
    fresh = FakeHindsightClient()
    replay = HindsightSink(log, sink.cursor, fresh, sink_name="hindsight")
    replay.replay()
    assert fresh.docs == snapshot                     # same end-state from offset 0
    log.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_sink_hindsight.py -v`
Expected: FAIL — module missing.

- [ ] **Step 3: Implement**

Create `src/spine/sink/hindsight.py`:

```python
# src/spine/sink/hindsight.py
from __future__ import annotations

from dataclasses import dataclass

from spine.log import EventLog
from spine.sink.branches import enumerate_branches
from spine.sink.client import HindsightClient
from spine.sink.cursor import CursorStore
from spine.sink.render import render_branch


@dataclass
class SyncSummary:
    n_new_events: int = 0
    n_documents: int = 0
    n_items: int = 0


class HindsightSink:
    def __init__(self, log: EventLog, cursor: CursorStore, client: HindsightClient,
                 *, sink_name: str = "hindsight"):
        self.log = log
        self.cursor = cursor
        self.client = client
        self.sink_name = sink_name

    def sync(self) -> SyncSummary:
        from_offset = self.cursor.get(self.sink_name)
        head = self.log.stats()["max_offset"]
        new_events = list(self.log.read(from_offset))
        touched = {e.document_id for e in new_events}
        summary = SyncSummary(n_new_events=len(new_events), n_documents=len(touched))
        for document_id in touched:
            events = self.log.events_for_document(document_id)
            for branch in enumerate_branches(events):
                self.client.retain(render_branch(branch))
                summary.n_items += 1
        self.cursor.set(self.sink_name, head)
        return summary

    def replay(self) -> SyncSummary:
        """Rebuild the bank from offset 0 (e.g. into a fresh/empty bank)."""
        self.cursor.set(self.sink_name, 0)
        return self.sync()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_sink_hindsight.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/spine/sink/hindsight.py tests/test_sink_hindsight.py
git commit -m "feat(sink): HindsightSink sync (cursor->branches->replace-upsert) + replay

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task B6: CLI `sync` command

**Files:**
- Modify: `src/spine/cli.py`
- Test: `tests/test_cli.py` (add a sync case)

- [ ] **Step 1: Write the failing test**

Add to `tests/test_cli.py`:

```python
def test_cli_sync_against_fake(tmp_path, monkeypatch):
    from pathlib import Path
    from spine import cli
    from spine.ingest import ingest_path
    from spine.log import EventLog
    import spine.sink.client as client_mod

    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_path(Path("tests/fixtures/perplexity/Wie kann ich aus Perplexity meine Chats exportiere.md"),
                source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    log.close()

    fake = client_mod.FakeHindsightClient()
    monkeypatch.setattr(cli, "_build_hindsight_client", lambda args: fake)
    rc = cli.main(["sync", "--db", str(db), "--bank", "knowledge",
                   "--base-url", "http://x", "--sink", "hindsight"])
    assert rc == 0 and fake.calls == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_cli.py::test_cli_sync_against_fake -v`
Expected: FAIL — no `sync` subcommand / no `_build_hindsight_client`.

- [ ] **Step 3: Implement**

In `src/spine/cli.py`, add imports and the command (and register the subparser in `main`):

```python
from spine.sink.client import HttpHindsightClient
from spine.sink.cursor import CursorStore
from spine.sink.hindsight import HindsightSink


def _build_hindsight_client(args):
    return HttpHindsightClient(args.base_url, args.bank, api_key=args.api_key)


def _cmd_sync(args) -> int:
    log = EventLog(args.db)
    cursor = CursorStore(args.db)
    client = _build_hindsight_client(args)
    sink = HindsightSink(log, cursor, client, sink_name=args.sink)
    summary = sink.replay() if args.replay else sink.sync()
    cursor.close()
    log.close()
    print(f"new_events={summary.n_new_events} documents={summary.n_documents} "
          f"items={summary.n_items}")
    return 0
```

Register in `main` (after the `import` subparser):

```python
    py = sub.add_parser("sync", help="project the SSOT into a Hindsight bank")
    py.add_argument("--db", default="spine.db")
    py.add_argument("--bank", required=True)
    py.add_argument("--base-url", required=True)
    py.add_argument("--api-key", default=None)
    py.add_argument("--sink", default="hindsight")
    py.add_argument("--replay", action="store_true", help="rebuild from offset 0")
    py.set_defaults(func=_cmd_sync)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_cli.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/spine/cli.py tests/test_cli.py
git commit -m "feat(cli): spine sync (--replay) projects SSOT into a Hindsight bank

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task B7: Replace-mode probe + e2e on the Mini (manual verification)

> Not a code task. Ground-truth verification per the Phase-0 lesson: **verify at Hindsight's logs / `fact_count`, never at a chat answer.** Requires the Mini's Hindsight at `http://192.0.2.10:8989`, bank e.g. `kp_e2e` (a throwaway bank — do NOT pollute `knowledge`).

- [ ] **Step 1: Replace-mode probe**

```bash
export HB=http://192.0.2.10:8989/v1/default/banks/kp_e2e/memories
# retain v1 under a document_id
curl -s -X POST "$HB" -H 'Content-Type: application/json' \
  -d '{"async":false,"items":[{"content":"Projektdeadline: 31. März","document_id":"probe1"}]}'
curl -s "$HB/stats"        # note fact_count
# re-retain SAME document_id with changed content
curl -s -X POST "$HB" -H 'Content-Type: application/json' \
  -d '{"async":false,"items":[{"content":"Projektdeadline: 15. April (verschoben)","document_id":"probe1"}]}'
curl -s "$HB/stats"        # fact_count must NOT have grown by a full second set
curl -s -X POST "$HB/recall" -H 'Content-Type: application/json' \
  -d '{"query":"Projektdeadline","budget":"mid"}'   # expect 15. April, NOT 31. März
```
Expected: recall returns the **April** deadline only → replace confirmed. If both appear → this pinned image does NOT replace on `document_id`; STOP and revisit (fallback: per-document `DELETE` before retain, or full-bank rebuild). Record the result in `spike/RESULTS.md`.

- [ ] **Step 2: Full e2e — replay the fixtures into the throwaway bank**

```bash
# fresh DB from the fixtures (incl. a fork)
F="tests/fixtures/perplexity"
python -m spine ingest "$F/Wie kann ich aus Perplexity meine Chats exportiere.md"   --source perplexity --db /tmp/e2e.db
python -m spine ingest "$F/Wie kann ich aus Perplexity meine Chats exportiere-2.md" --source perplexity --db /tmp/e2e.db
python -m spine ingest "$F/Wie kann ich aus Perplexity meine Chats exportiere-3.md" --source perplexity --db /tmp/e2e.db
python -m spine sync --db /tmp/e2e.db --bank kp_e2e --base-url http://192.0.2.10:8989 --replay
curl -s "$HB/list"   # expect base-doc-id + one fork doc (#suffix); the fork branch preserved
```
Expected: the linear branch lands under the base `document_id`; the fork lands under a `#suffix` document → **both** branches present (every-fork-wins verified end-to-end).

- [ ] **Step 3: Clean up + record**

```bash
curl -s -X DELETE http://192.0.2.10:8989/v1/default/banks/kp_e2e
```
Append the verified outcome (replace-mode yes/no, e2e branch counts) to `spike/RESULTS.md`. No git commit needed unless `spike/RESULTS.md` changed:

```bash
git add spike/RESULTS.md && git commit -m "docs(spike): record Phase-2 replace-mode + e2e verification

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task B8: Docs + final green

**Files:**
- Modify: `docs/STATE.md` (mark Phase 2 built), `docs/superpowers/specs/2026-06-06-phase2-lineage-sink-design.md` (mark implemented)

- [ ] **Step 1: Full suite**

Run: `python -m pytest -q`
Expected: PASS (all Part A + Part B tests green).

- [ ] **Step 2: Update STATE.md**

In `docs/STATE.md`, change the Phase-2 block heading from "DESIGN ENTSCHIEDEN … Bau als Nächstes" to "✅ ABGESCHLOSSEN", add a one-line result (replace-mode verified, every-fork-wins live), and move per-step-LLM-tuning + deploy-versioning to "Nächste Schritte".

- [ ] **Step 3: Commit**

```bash
git add docs/STATE.md docs/superpowers/specs/2026-06-06-phase2-lineage-sink-design.md
git commit -m "docs: Phase 2 (lineage + HindsightSink) complete; replace-mode verified

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Self-Review (completed during authoring)

- **Spec coverage:** every-fork-wins storage (A1–A6) ✓; replace-mode is exploited by the sink's one-doc-per-branch upsert (B5) and verified (B7) ✓; `seq`→`prev_id` hash-chain incl. diamond correctness (A1) ✓; minimal NFC normalization, anchor+content unified (A2/A3) ✓; fork-doc-id at-sink, fork-point-anchored via lineage ids, growth-stable, not stored in `events` (B2) ✓; per-sink offset cursor in a separate mutable table (B1) ✓; replay = sync from 0 (B5) ✓; e2e on the Mini with ground-truth checks (B7) ✓; per-step-LLM-tuning / deploy-versioning explicitly deferred (spec §7) — not in plan ✓.
- **Placeholder scan:** existing-test migration uses an explicit `grep` + named transform (`seq`→`prev_id` via the `_chain`/`conftest` helper), not "update the above" — actionable. No TBD/TODO.
- **Type consistency:** `finalize(raw, prev_id, ingested_at)`, `content_hash_id(source, document_id, role, content, prev_id)`, `Event.prev_id`, `events_for_document`, `Branch.fork_doc_id`/`.turns`, `RetainItem(document_id, content, context, timestamp)`, `HindsightSink(log, cursor, client, sink_name=)`, `SyncSummary.{n_new_events,n_documents,n_items}` — names consistent across all tasks.

## Risks / Notes for the executor
- **Prefix duplication (accepted):** each branch's Hindsight document includes the shared prefix → prefix facts are extracted once per sibling branch. Forks are rare; accepted (spec). If it ever bites, revisit at the sink (no schema change).
- **`head` capture in `sync`:** single-process CLI, so reading `stats()["max_offset"]` then `read(from_offset)` is race-free. Do not add concurrency without revisiting the cursor advance.
- **e2e needs the Mini reachable** at `192.0.2.10:8989`; if developing off-LAN, run B7 on the Mini and paste outputs back (Phase-0 workflow).
