# SSOT Rebuild — Schema & Tooling Optimization Pass Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Five small, independent improvements landed while the SSOT is being rebuilt from scratch: harden the sink cursor against rowid reuse, add a one-off fixed-date ingest flag, close a test gap, add a console-script, and add an orphan-tag prune.

**Architecture:** Each task is self-contained and touches a different area (`log.py`, `cli.py`+`ingest.py`, tests, `pyproject.toml`, `tagger/store.py`+`cli.py`). No task depends on another; they can be implemented and committed in any order, but the numbering below is the recommended sequence. All changes are additive or non-structural — the `events` column set and event identity are untouched.

**Tech Stack:** Python ≥3.11, SQLite (stdlib `sqlite3`), pytest, argparse. Tests run with `python -m pytest` (pythonpath=["."] via `pyproject.toml`).

**Spec:** `docs/superpowers/specs/2026-07-13-ssot-rebuild-optimization-pass-design.md`

**Conventions:** Commit messages follow the repo's `type(scope): subject` style (e.g. `feat(log):`, `test(ingest):`). Do NOT add migration comments/docs in-repo (this is a fresh rebuild, nothing to migrate).

---

### Task 1: `offset` AUTOINCREMENT (close the cursor rowid-reuse falle)

**Files:**
- Modify: `spine/log.py:13`
- Test: `tests/test_log_autoincrement.py` (create)

- [ ] **Step 1: Write the failing test**

Create `tests/test_log_autoincrement.py`:

```python
# tests/test_log_autoincrement.py
from spine.log import EventLog
from spine.schema import RawEvent, finalize


def _ev(content):
    return finalize(RawEvent("perplexity", "perplexity:abc", "user", content, None, "ingest", {}),
                    prev_id=None, ingested_at="2026-06-05T10:00:00+00:00")


def test_offset_is_not_reused_after_top_row_deletion(tmp_path):
    """AUTOINCREMENT guarantees a deleted top offset is never handed to a later insert, so a
    re-appended row always lands ABOVE the sink cursor's high-water-mark (no silent skip)."""
    log = EventLog(tmp_path / "db")
    log.append([_ev("a"), _ev("b")])
    con = log._con
    # Simulate out-of-band surgery: drop the append-only guard, delete the max-offset row.
    con.execute("DROP TRIGGER events_no_delete")
    (max_before,) = con.execute("SELECT MAX(offset) FROM events").fetchone()
    con.execute("DELETE FROM events WHERE offset = ?", (max_before,))
    con.execute(
        "INSERT INTO events (id, source, document_id, content, ts, ts_source, ingested_at, "
        "schema_version) VALUES (?,?,?,?,?,?,?,?)",
        ("newid", "perplexity", "perplexity:z", "c", "2026-06-05T10:00:00+00:00",
         "ingest", "2026-06-05T10:00:00+00:00", 1))
    con.commit()
    (new_off,) = con.execute("SELECT offset FROM events WHERE id = 'newid'").fetchone()
    assert new_off > max_before          # rowid never reused
    log.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_log_autoincrement.py -v`
Expected: FAIL — `assert 2 > 2` (without AUTOINCREMENT SQLite reuses the freed rowid, so `new_off == max_before`).

- [ ] **Step 3: Add AUTOINCREMENT to the DDL**

In `spine/log.py`, change the `events` table's primary-key line inside `_DDL` (line 13):

```python
  offset         INTEGER PRIMARY KEY AUTOINCREMENT,
```

(Only that one line changes; leave every other column, index, and trigger exactly as-is.)

- [ ] **Step 4: Run the new test + the full log suite**

Run: `python -m pytest tests/test_log_autoincrement.py tests/test_log_append.py tests/test_log_immutability.py tests/test_log_init.py -v`
Expected: PASS (new test green; existing log tests still green — fresh DBs still number offsets 1, 2, 3…).

- [ ] **Step 5: Commit**

```bash
git add spine/log.py tests/test_log_autoincrement.py
git commit -m "feat(log): AUTOINCREMENT offset so rowids are never reused

Closes the sink-cursor choke: after deleting top rows, a re-appended
event now always lands above the high-water-mark cursor instead of
reusing a freed offset and being silently skipped.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 2: Perplexity ingest test (close the coverage gap)

These are characterization tests for existing behavior (`ingest_path` already accepts `now=`), so they PASS on first run — they guard the perplexity ingest path going forward and set up Task 3. Reuses the existing fixture `tests/fixtures/perplexity/`.

**Files:**
- Test: `tests/test_ingest_perplexity.py` (create)

- [ ] **Step 1: Write the tests**

Create `tests/test_ingest_perplexity.py`:

```python
# tests/test_ingest_perplexity.py
from pathlib import Path

from spine.ingest import ingest_path
from spine.log import EventLog

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
FIXED = "2025-01-01T00:00:00+00:00"


def test_perplexity_ingest_uses_now_for_ts_and_ingested_at(tmp_path):
    log = EventLog(tmp_path / "db")
    s = ingest_path(FIX / BASE, source="perplexity", log=log, now=FIXED)
    assert s.n_new > 0 and s.n_rejected == 0
    evs = list(log.read(0))
    assert evs
    for e in evs:
        assert e.ingested_at == FIXED
        assert e.ts == FIXED            # no original ts -> falls back to ingested_at
        assert e.ts_source == "ingest"
    log.close()


def test_perplexity_ingest_is_idempotent_regardless_of_date(tmp_path):
    log = EventLog(tmp_path / "db")
    first = ingest_path(FIX / BASE, source="perplexity", log=log, now=FIXED)
    second = ingest_path(FIX / BASE, source="perplexity", log=log,
                         now="2099-01-01T00:00:00+00:00")
    assert second.n_new == 0                       # ts/ingested_at are NOT in the id hash
    assert second.n_duplicate == first.n_new       # all deduped by content-hash id
    log.close()


def test_perplexity_ingest_single_deterministic_document_id(tmp_path):
    log = EventLog(tmp_path / "db")
    ingest_path(FIX / BASE, source="perplexity", log=log, now=FIXED)
    doc_ids = {e.document_id for e in log.read(0)}
    assert len(doc_ids) == 1
    assert next(iter(doc_ids)).startswith("perplexity:")
    log.close()
```

- [ ] **Step 2: Run the tests**

Run: `python -m pytest tests/test_ingest_perplexity.py -v`
Expected: PASS (characterization of existing behavior — no red phase).

- [ ] **Step 3: Commit**

```bash
git add tests/test_ingest_perplexity.py
git commit -m "test(ingest): perplexity ingest coverage (date fallback, idempotency, document_id)

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 3: `--ingested-at` flag on `spine ingest`

**Files:**
- Modify: `spine/cli.py` (add helper `_parse_ingested_at`, thread into `_ingest_entries`, add the arg to the `ingest` subparser)
- Test: `tests/test_ingest_perplexity.py` (append two CLI tests)

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_ingest_perplexity.py`:

```python
from spine.cli import main


def test_cli_ingest_ingested_at_sets_fixed_date(tmp_path):
    db = tmp_path / "db"
    rc = main(["ingest", str(FIX / BASE), "--source", "perplexity",
               "--ingested-at", "2025-01-01", "--db", str(db)])
    assert rc == 0
    log = EventLog(db)
    evs = list(log.read(0))
    assert evs
    assert all(e.ingested_at == "2025-01-01T00:00:00+00:00" for e in evs)
    assert all(e.ts == "2025-01-01T00:00:00+00:00" for e in evs)
    log.close()


def test_cli_ingest_ingested_at_rejects_bad_value(tmp_path, capsys):
    db = tmp_path / "db"
    rc = main(["ingest", str(FIX / BASE), "--source", "perplexity",
               "--ingested-at", "not-a-date", "--db", str(db)])
    assert rc == 2
    assert "invalid --ingested-at" in capsys.readouterr().out
```

- [ ] **Step 2: Run to verify they fail**

Run: `python -m pytest tests/test_ingest_perplexity.py -k ingested_at -v`
Expected: FAIL — argparse raises `SystemExit` ("unrecognized arguments: --ingested-at") because the flag does not exist yet.

- [ ] **Step 3: Add the normalization helper**

In `spine/cli.py`, add this function near the other module-level helpers (e.g. just below `_resolve_db`). `datetime` and `timezone` are already imported at the top of the file.

```python
def _parse_ingested_at(value: str) -> str:
    """Normalize a --ingested-at value (YYYY-MM-DD or full ISO-8601) to a tz-aware UTC ISO
    string, matching ingest._now_iso(). Naive input is assumed UTC. Raises ValueError on bad
    input (caught by the caller)."""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()
```

- [ ] **Step 4: Thread the override into `_ingest_entries`**

In `spine/cli.py`, in `_ingest_entries`, resolve the override before the loop and pass it to `ingest_path`. Insert the resolution block immediately after `entries` is built (right before `total = IngestSummary()`):

```python
    now = None
    raw_now = getattr(args, "ingested_at", None)
    if raw_now is not None:
        try:
            now = _parse_ingested_at(raw_now)
        except ValueError:
            print(f"ingest: invalid --ingested-at {raw_now!r} (use YYYY-MM-DD or ISO-8601)")
            return 2
```

Then change the `ingest_path(...)` call in the loop to pass `now`:

```python
            s = ingest_path(path, source=source, log=log, strict=args.strict, now=now)
```

(`getattr(..., None)` keeps `run` — which shares `_ingest_entries` but has no `--ingested-at` — on wall-clock behavior.)

- [ ] **Step 5: Add the CLI argument**

In `spine/cli.py`, in `main()`, add the argument to the `ingest` subparser (`pi`), after the `pi.add_argument("--error-log", ...)` line:

```python
    pi.add_argument("--ingested-at", default=None, metavar="WHEN",
                    help="override ingested_at for this whole run (YYYY-MM-DD or ISO-8601); "
                         "sources with no original timestamp (e.g. perplexity) also use it as "
                         "ts. Run the fixed-date source on its own so other sources keep now()")
```

- [ ] **Step 6: Run the tests**

Run: `python -m pytest tests/test_ingest_perplexity.py -v`
Expected: PASS (all five tests, including the two new CLI tests).

- [ ] **Step 7: Commit**

```bash
git add spine/cli.py tests/test_ingest_perplexity.py
git commit -m "feat(cli): --ingested-at flag to fix ingest date for a one-off import

Threads a normalized (tz-aware UTC) value into ingest_path(now=). Lets a
one-off perplexity import be stamped e.g. 2025-01-01; omitting the flag
restores wall-clock. Does not affect event ids (ts/ingested_at aren't hashed).

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 4: `spine` console-script entry point

**Files:**
- Modify: `pyproject.toml`
- Test: `tests/test_packaging.py` (create)

- [ ] **Step 1: Write the failing test**

Create `tests/test_packaging.py`:

```python
# tests/test_packaging.py
import importlib
import tomllib
from pathlib import Path


def test_console_script_declared_and_resolvable():
    root = Path(__file__).parent.parent
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    target = data["project"]["scripts"]["spine"]
    assert target == "spine.cli:main"
    mod_name, func_name = target.split(":")
    func = getattr(importlib.import_module(mod_name), func_name)
    assert callable(func)
```

- [ ] **Step 2: Run to verify it fails**

Run: `python -m pytest tests/test_packaging.py -v`
Expected: FAIL — `KeyError: 'scripts'` (no `[project.scripts]` table yet).

- [ ] **Step 3: Declare the console-script**

In `pyproject.toml`, add this table immediately after the `[project]` block (before `[tool.pytest.ini_options]`):

```toml
[project.scripts]
spine = "spine.cli:main"
```

- [ ] **Step 4: Run the test**

Run: `python -m pytest tests/test_packaging.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml tests/test_packaging.py
git commit -m "feat(cli): declare 'spine' console-script entry point

Lets users run 'spine ...' instead of 'python -m spine' after pip install.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 5: Orphan-tag prune

**Files:**
- Modify: `spine/tagger/store.py` (add `TagStore.prune_orphans`)
- Modify: `spine/cli.py` (add `_prune_tags`, branch in `_cmd_tag`, add `--prune` to the `tag` subparser)
- Test: `tests/test_tagger_store.py` (append), `tests/test_cli_tag_prune.py` (create)

- [ ] **Step 1: Write the failing store test**

Append to `tests/test_tagger_store.py`:

```python
def test_prune_orphans_removes_only_absent_documents(tmp_path):
    s = TagStore(tmp_path / "t.db")
    s.set_tags("s:a", [("IT", 0.9)], "cfp", "tfp", "2026-06-18T00:00:00+00:00")
    s.set_tags("s:b", [("AI", 0.8)], "cfp", "tfp", "2026-06-18T00:00:00+00:00")
    s.set_tags("s:c", [], "cfp", "tfp", "2026-06-18T00:00:00+00:00")   # tagged-empty orphan
    removed = s.prune_orphans({"s:a", "s:b"})
    assert removed == 1                                    # only s:c pruned
    assert s.get_state("s:c") is None and s.get_tags("s:c") == ()
    assert s.get_state("s:a") == ("cfp", "tfp")           # kept
    assert set(s.get_tags("s:b")) == {"AI"}               # kept
    s.close()
```

- [ ] **Step 2: Run to verify it fails**

Run: `python -m pytest tests/test_tagger_store.py::test_prune_orphans_removes_only_absent_documents -v`
Expected: FAIL — `AttributeError: 'TagStore' object has no attribute 'prune_orphans'`.

- [ ] **Step 3: Implement `prune_orphans`**

In `spine/tagger/store.py`, add this method to `TagStore` (e.g. after `get_tags`, before `close`):

```python
    def prune_orphans(self, live_document_ids: set[str]) -> int:
        """Delete tag rows for documents no longer in the log — there is no FK/cascade, so
        deleted conversations leave orphan tag rows behind. Pass the current log.document_ids()
        set; returns the number of documents pruned."""
        known = {r[0] for r in self._con.execute(
            "SELECT document_id FROM document_tag_state "
            "UNION SELECT document_id FROM document_tags")}
        orphans = known - live_document_ids
        with self._con:
            for document_id in orphans:
                self._con.execute("DELETE FROM document_tags WHERE document_id = ?",
                                  (document_id,))
                self._con.execute("DELETE FROM document_tag_state WHERE document_id = ?",
                                  (document_id,))
        return len(orphans)
```

- [ ] **Step 4: Run the store test**

Run: `python -m pytest tests/test_tagger_store.py -v`
Expected: PASS (new test + all existing tagger-store tests).

- [ ] **Step 5: Write the failing CLI test**

Create `tests/test_cli_tag_prune.py`:

```python
# tests/test_cli_tag_prune.py
from spine.cli import main
from spine.tagger.store import TagStore


def test_cli_tag_prune_removes_orphan_tags(tmp_path, capsys):
    db = tmp_path / "db"
    # A document with tags but no events in the log -> an orphan.
    store = TagStore(db)
    store.set_tags("perplexity:ghost", [("IT", 0.9)], "cfp", "tfp",
                   "2026-06-18T00:00:00+00:00")
    store.close()

    rc = main(["tag", "--prune", "--db", str(db)])
    assert rc == 0
    assert "pruned=1" in capsys.readouterr().out

    store = TagStore(db)
    assert store.get_state("perplexity:ghost") is None
    store.close()
```

- [ ] **Step 6: Run to verify it fails**

Run: `python -m pytest tests/test_cli_tag_prune.py -v`
Expected: FAIL — argparse `SystemExit` ("unrecognized arguments: --prune").

- [ ] **Step 7: Wire `--prune` into the CLI**

In `spine/cli.py`, add the prune command function (e.g. just above `_cmd_tag`):

```python
def _prune_tags(args) -> int:
    db = _resolve_db(args)
    log = EventLog(db)
    store = TagStore(db)
    n = store.prune_orphans(set(log.document_ids()))
    store.close()
    log.close()
    print(f"pruned={n}")
    return 0
```

Change `_cmd_tag` to branch on `--prune` (prune-only: no classifier/taxonomy needed):

```python
def _cmd_tag(args) -> int:
    if getattr(args, "prune", False):
        return _prune_tags(args)
    return _run_tagging(args, force=args.all)
```

Add the argument to the `tag` subparser (`pt`) in `main()`, after the `pt.add_argument("--all", ...)` line:

```python
    pt.add_argument("--prune", action="store_true",
                    help="delete tag rows for documents no longer in the log, then exit "
                         "(no classification; needs no taxonomy/LLM)")
```

- [ ] **Step 8: Run both new tests + the tagger suite**

Run: `python -m pytest tests/test_cli_tag_prune.py tests/test_tagger_store.py -v`
Expected: PASS.

- [ ] **Step 9: Commit**

```bash
git add spine/tagger/store.py spine/cli.py tests/test_tagger_store.py tests/test_cli_tag_prune.py
git commit -m "feat(tagger): 'spine tag --prune' to drop orphan tag rows

Tag sidecars have no FK/cascade, so deleted conversations leave orphan
tag rows. prune_orphans() removes rows whose document_id is no longer in
the log; --prune runs it stand-alone (no classifier/taxonomy required).

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Final verification

- [ ] **Run the full test suite**

Run: `python -m pytest -q`
Expected: all tests pass (no regressions from any task).
