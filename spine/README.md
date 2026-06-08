# spine — Phase 1 Spine

Deterministic, LLM-free pipeline: normalize source files → append-only SQLite SSOT.

## Usage
    python -m spine ingest <file-or-dir> --source perplexity [--db spine.db] [--strict] [--error-log errors.log]
    python -m spine export out.jsonl [--db spine.db]
    python -m spine import dump.jsonl [--db spine.db]
    python -m spine stats [--db spine.db]

Input files are never modified. Re-running is safe (content-hash idempotency).

The SSOT is append-only and immutable (no in-place edit/delete). To correct or
remove data, use the export/import round-trip: `export` the log to JSONL, edit the
dump, then `import` it into a fresh database. Import recomputes each event's
content-hash id (so edited content stays consistent) and preserves `ts`/`ingested_at`;
it is all-or-nothing (a malformed or invalid line aborts the whole import).

Normalizers live under `spine/normalizer/` — one module per source format
(`perplexity.py` today); add new formats there and register them in
`spine/normalizer/__init__.py`. See `docs/specs/2026-06-05-phase1-spine-design.md`
for the design.
