# spine — Phase 1 Spine

Deterministic, LLM-free pipeline: normalize source files → append-only SQLite SSOT.

## Usage
    # --db defaults to knowledge/spine.db (gitignored); the parent dir is created if missing.
    python -m spine ingest <file-or-dir> --source perplexity [--db PATH] [--strict] [--error-log errors.log] [--ingested-at WHEN]
    python -m spine export out.jsonl [--db PATH]
    python -m spine import dump.jsonl [--db PATH]
    python -m spine stats [--db PATH]

Input files are never modified. Re-running is safe (content-hash idempotency).

`--ingested-at WHEN` overrides `ingested_at` for the whole run (accepts `YYYY-MM-DD` or
ISO-8601, normalized to tz-aware UTC); for sources without a native timestamp (e.g. Perplexity)
it also sets `ts`. Omit it to use wall-clock time.

The SSOT is append-only and immutable (no in-place edit/delete). To correct or
remove data, use the export/import round-trip: `export` the log to JSONL, edit the
dump, then `import` it into a fresh database. Import recomputes each event's
content-hash id (so edited content stays consistent) and preserves `ts`/`ingested_at`;
it is all-or-nothing (a malformed or invalid line aborts the whole import).

Normalizers live under `spine/normalizer/` — one module per source format
(`perplexity.py`, `chatgpt.py`, `claude_code.py`); add new formats there and register them in
`spine/normalizer/__init__.py`. See `docs/specs/2026-06-05-phase1-spine-design.md`
for the design.
