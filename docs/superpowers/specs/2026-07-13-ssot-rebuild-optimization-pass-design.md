# SSOT Rebuild — Schema & Tooling Optimization Pass

**Date:** 2026-07-13
**Status:** Design (approved in brainstorming)

## Context & Goal

The user is doing a **one-time complete rebuild** of the SSOT: a fresh, empty
`knowledge/spine.db`, re-ingested from the original source exports (no
export/import of existing rows). The trigger was deliberately removing some
Hermes data from the originals and worrying whether that would "choke" the sink
cursor on a future incremental sync.

The rebuild is the cheapest possible moment for schema/tooling changes (no
migration, breaking changes acceptable pre-v1). This pass makes a small set of
justified improvements while everything is being rebuilt anyway.

Guiding constraint from the user: the `events` columns were chosen very
deliberately — **extend rather than remove**, and only touch `events` when the
benefit is compelling. No new schema for one-off special cases.

## Scope

**In:**
1. `offset` → `INTEGER PRIMARY KEY AUTOINCREMENT` (events; allocation policy only)
2. `--ingested-at` flag on `spine ingest` (one-off fixed date, e.g. Perplexity)
3. Perplexity ingest test (currently missing)
4. `spine` console-script entry point (for future users)
5. Orphan-tag prune (`spine tag --prune`)

**Out (deliberate non-goals):**
- Sink deletion propagation / tombstones (deleted docs persist in Hindsight).
- A provenance column or any `events` schema *addition* — if provenance is ever
  needed it lives schema-free in the existing `meta` JSON column.
- Rewriting the sink cursor to a timestamp (AUTOINCREMENT removes the reason to).
- Migration shims/comments in-repo — the rebuild is a fresh DB, nothing to migrate.

## Item 1 — `offset` AUTOINCREMENT

**Where:** `spine/log.py` `_DDL`, the `events` table definition
(`offset INTEGER PRIMARY KEY` → `offset INTEGER PRIMARY KEY AUTOINCREMENT`).

**Why:** Without `AUTOINCREMENT`, SQLite reuses the rowid of a deleted top row.
If the highest-offset rows are deleted and new rows appended, the new rows get
offsets ≤ the sink's high-water-mark cursor (`WHERE offset > cursor`) and are
silently skipped. `AUTOINCREMENT` makes offsets strictly monotonic and never
reused → the "cursor choke" failure mode is structurally impossible, regardless
of what is later deleted and re-appended.

**Behavior notes:**
- Only realized on a **freshly created** table (SQLite cannot ALTER a column to
  add AUTOINCREMENT). This matches the fresh rebuild exactly.
- `EventLog.append()` never writes `offset` — unchanged.
- Adds an internal `sqlite_sequence` row and a marginal insert cost. Acceptable.

**Test:** In a temp DB, drop the append-only triggers, delete the max-offset row,
insert a new row, assert its `offset` is greater than the deleted one (i.e. not
reused). Verifies the actual guarantee rather than just the DDL text. Existing
append-only / immutability tests must still pass.

## Item 2 — `--ingested-at` flag on `spine ingest`

**Where:** `spine/cli.py` (ingest subparser + `_cmd_ingest`/`_ingest_entries`);
threads into the existing `ingest.ingest_path(..., now=...)` parameter.

**Why:** Perplexity exports carry no per-message timestamps; the normalizer emits
`ts=None, ts_source="ingest"`, so `ts` falls back to `ingested_at` (wall-clock
now). For a one-time import of old Perplexity chats the user wants a fixed date
(1.1.2025). A CLI flag is strictly better than a temporary code edit: nothing to
remove afterward — omitting the flag on the next run restores wall-clock
behavior automatically. No config field, no schema change.

**Behavior:**
- Accepts either `YYYY-MM-DD` or a full ISO-8601 string.
- Normalizes to a timezone-aware UTC ISO string (naive input assumed UTC), so it
  is consistent with `ingest._now_iso()` and passes `validate_event`'s
  `datetime.fromisoformat` check. `2025-01-01` → `2025-01-01T00:00:00+00:00`.
- Applies to the **entire ingest run**, so the fixed-date import is run as its own
  invocation: `spine ingest <perplexity-dir> --source perplexity --ingested-at 2025-01-01`.
  Help text states this scope.
- Overrides `ingested_at` for every event in the run. For sources with real
  timestamps `ts` stays original (only `ingested_at` is overridden); for
  Perplexity `ts` follows `ingested_at` (= the fixed date).
- Does **not** change event `id`s — `content_hash_id` hashes
  `(source, document_id, role, content, prev_id)`, not `ts`/`ingested_at`. So
  idempotency and lineage are unaffected.

## Item 3 — Perplexity ingest test

**Where:** new `tests/test_ingest_perplexity.py`.

**Why:** `test_ingest_*` covers hermes/claude_chat/claude_code/chatgpt but not
perplexity, and this pass touches the perplexity ingest path.

**Coverage:**
- Synthetic Perplexity `.md` fixture (H1 round + H2 topic round) → ingest.
- Assert events built, `document_id` stable/deterministic, `ts_source == 'ingest'`,
  `ts == ingested_at` (the fallback), and single linear lineage chain.
- Idempotency: re-ingesting the same file appends 0 new events (dedup by `id`).
- `--ingested-at` / `now=` path: assert all Perplexity events get the fixed date
  as both `ingested_at` and `ts`. (Doubles as the test for Item 2's effect.)

## Item 4 — `spine` console-script

**Where:** `pyproject.toml` → `[project.scripts]` `spine = "spine.cli:main"`.

**Why:** Today invocation is `python -m spine`. A console-script lets users run
`spine …` after `pip install -e .`. Not for the current user's own workflow —
included as an affordance for future users. Additive, no behavior change.
`main()` returns an int; console-scripts use the return value as the exit code
(matching `__main__.py`'s `sys.exit(main())`).

## Item 5 — Orphan-tag prune

**Where:** `spine/tagger/store.py` (`TagStore.prune_orphans`) + `spine/cli.py`
(`spine tag --prune`).

**Why:** Tags live in sidecar tables keyed by `document_id` with no FK/cascade.
If a document stops appearing in the log (e.g. after a deletion), its tag rows
linger as harmless-but-permanent orphans. A prune command reclaims them. Not
needed for the current rebuild (fresh DB has no orphans) — this is for future
deletions.

**Behavior:**
- `TagStore.prune_orphans(live_document_ids: set[str]) -> int`: delete rows from
  both `document_tags` and `document_tag_state` whose `document_id` is not in the
  live set; return the number of documents pruned. Implementation: read the
  distinct `document_id`s present in the tag tables, diff against the live set,
  delete the difference (avoids an unbounded `IN (...)` clause).
- `spine tag --prune`: computes the live set from `log.document_ids()`, calls
  `prune_orphans`, and prints the count. **Prune-only** — it does not classify,
  so it requires neither a configured taxonomy nor an LLM classifier.

**Test:** seed tags for documents A, B, C; log only contains A, B; `prune_orphans`
removes C's rows from both tables and returns 1; A/B untouched.

## Recommended rebuild recipe (operational)

1. Fresh empty `knowledge/spine.db` (new DB → AUTOINCREMENT in effect).
2. Re-ingest every source **from its original export files** (not export/import
   of existing rows — that would preserve the old wall-clock dates).
3. Perplexity as its own run with the fixed date:
   `spine ingest <perplexity-dir> --source perplexity --ingested-at 2025-01-01`.
   All other sources provide real `ts`; their `ingested_at` is simply "today"
   (honest — they are being re-ingested today).
4. `spine tag`, then `spine sync` / `spine run`.

Hermes: the deliberately-pruned originals are the source of truth; the fresh
ingest reflects exactly that pruned state.

## Testing summary

- Item 1: rowid-non-reuse test + existing immutability suite green.
- Item 2: covered by Item 3's fixed-date assertions + a CLI arg-parse/normalize test.
- Item 3: new perplexity ingest test module.
- Item 4: smoke — entry point resolves to `spine.cli:main` (config-only; light).
- Item 5: prune unit test in `test_tagger_store.py` (or a new module) + a CLI test.

## Risks / notes

- AUTOINCREMENT only benefits DBs created after the change — intended and aligned
  with the rebuild.
- `--ingested-at` applies per-run; documented so users don't accidentally stamp a
  bulk (config-driven) ingest of all sources with one date.
- No change to the `events` column set or to event identity — the deliberate
  column choices are preserved.
