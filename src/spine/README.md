# spine — Phase 1 Spine

Deterministic, LLM-free pipeline: normalize source files → append-only SQLite SSOT.

## Usage
    python -m spine ingest <file-or-dir> --source perplexity [--db spine.db] [--strict] [--error-log errors.log]
    python -m spine export out.jsonl [--db spine.db]
    python -m spine stats [--db spine.db]

Input files are never modified. Re-running is safe (content-hash idempotency). See
`docs/specs/2026-06-05-phase1-spine-design.md` for the design.
