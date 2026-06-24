# Extending the Spine

The two extension seams. Both follow the same shape: a small **Protocol** + a concrete
implementation + a one-line **registry** entry; a generic engine does the rest. Keep the
runtime **stdlib-only**.

---

## Adding a Normalizer (a new source format)

A normalizer turns raw source files into ordered `RawEvent`s. The ingest engine adds identity.

**1. Implement the `Normalizer` Protocol** (`spine/normalizer/base.py`):

```python
class Normalizer(Protocol):
    source: str
    files_glob: str
    def detect(self, path: Path | None, text: str) -> bool: ...
    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]: ...
```

- `files_glob` — the glob that finds this format's export files inside a directory; it drives
  directory discovery in `ingest._iter_files`. Use an exact filename (`conversations.json`) to keep
  foreign siblings out, or a pattern (`*.md`) to take all matches. `detect` still guards each
  discovered file.
- `detect` — cheap signature check ("is this my format?"); must reject other formats.
- `parse` — yield `RawEvent`s **in linear order**. `RawEvent` carries content only:
  `source, document_id, role, content, ts, ts_source, meta` — **no `id`/`prev_id`**. The engine
  threads `prev_id` and computes identity (`finalize`). Do *not* set or hash identity yourself.

**2. Set `document_id` correctly — this is the part that matters most.** It's the conversation
anchor: it must be **stable across re-exports of the same conversation** and **distinct across
different conversations**. Use `schema.compute_document_id(source, anchor)`. Perplexity anchors
on the first user question (`normalizer/perplexity.py`). A process-style source with templated
openings may need a different anchor (e.g. a per-run discriminator) — choose deliberately.

**3. Normalize only format/decoration; leave the text alone.** Strip your format's markup/logo/
citation artifacts in `parse` (they can drift across export-format versions). Do **not** casefold
or strip whitespace/punctuation — `finalize` applies Unicode **NFC** and that's it.

**4. Register it** in `spine/normalizer/__init__.py`:

```python
NORMALIZERS = {"perplexity": PerplexityNormalizer(), "yourformat": YourNormalizer()}
```

**⚠️ Gotcha — second edit point:** also add `"yourformat"` to the CLI `--source` `choices` in
`spine/cli.py` (the `ingest` subparser), or `spine ingest --source yourformat` is rejected.

**5. Test** (mirror `tests/test_normalizer_*` + `tests/test_ingest_idempotency.py`): `detect`
true/false; golden `parse` (assert the `(role, content)` sequence); `document_id` stable across
trivial drift; and an end-to-end growth/fork check by ingesting real export fixtures.

> Real example of a JSONL, line-per-record source with defensive parsing and a
> `**/*.jsonl` discovery glob: `spine/normalizer/claude_code.py` (Claude Code sessions).

> Real example of a JSONL, **one-session-per-line**, linear source with a content-prefix
> drop-denylist: `spine/normalizer/hermes.py` (Hermes assistant exports).

---

## Adding a Sink (a new memory provider, e.g. Honcho)

A sink writes one document per conversation branch to a memory provider. The generic engine
(`SinkRunner`, `cursor`, `branches`, `render`) is **provider-agnostic — you don't touch it.**

**1. Implement the `Sink` Protocol** (`spine/sink/base.py`) in a new file `spine/sink/<provider>.py`
(the *only* provider-specific file):

```python
class Sink(Protocol):
    namespace: str
    def upsert(self, doc: SinkDocument) -> None: ...

# SinkDocument(document_id, content, context, timestamp)
```

`upsert` writes/replaces one document keyed by `doc.document_id`. Model it on
`spine/sink/hindsight.py` (`HindsightSink` — a ~20-line `urllib` POST).

`namespace` is the provider's cursor sub-identity — the named sub-target *within* this provider
that the sync cursor is partitioned by, alongside the provider name (`HindsightSink` returns its
**bank**; a future Honcho sink might return its workspace/collection). Return `""` if your
provider has no such sub-target. This is what lets the same provider type sync to two different
targets (e.g. two Hindsight banks) without their offsets colliding — see the `sink_cursors`
table in `spine/sink/cursor.py`.

**2. Register it** in `spine/sink/__init__.py`:

```python
SINK_BUILDERS = {
    "hindsight": lambda args: HindsightSink(args.base_url, args.bank, api_key=args.api_key),
    "honcho":    lambda args: HonchoSink(args.base_url, ...),
}
```

The CLI `--provider` choices come from this dict automatically. If your provider needs CLI args
the others don't, add them to the `sync` subparser in `spine/cli.py`.

**3. Mind the contract the engine assumes:**

- **Replace-on-`document_id`.** Each sync re-emits a conversation under a stable `fork_doc_id`
  and expects the provider to **replace** that document, not append. Verify this against the
  *live* provider before trusting it (Hindsight was — see [`../spike/RESULTS.md`](../spike/RESULTS.md)).
  If your provider can't replace by id, you need delete-then-write or a full rebuild — revisit
  the seam then.
- **Rendering shape.** `render_branch` produces a flat role-labeled transcript as **one document
  per branch** (Hindsight's "whole conversation as one item" model). If your provider wants a
  different shape (per-message ingestion, sessions, …), the seam may need to move from
  `upsert(SinkDocument)` to handing the provider the `Branch` so it renders itself. **Don't
  pre-design this** — wait until the real provider's API tells you. (Today, `render` is generic.)
- **`fork_doc_id` is derived, never stored.** Don't try to persist it; it's recomputed from
  `prev_id` structure each sync.

**4. Test with `FakeSink`** (`spine/sink/base.py`) — the in-memory reference sink with
replace-on-`document_id` semantics. Unit-test your provider's `upsert` (e.g. against a stubbed
`urlopen`), then exercise the engine with a `FakeSink` (mirror `tests/test_sink_runner.py`:
growth replaces the trunk doc, a fork adds a branch doc, `replay()` rebuilds the same state).

**5. Verify on the live brain at ground truth.** When you run the real e2e, check the provider's
own state (document/fact listing, recall results) — **not** an agent's chat answer (agents
rationalize). This is the hardest-won lesson from Phase 0.
