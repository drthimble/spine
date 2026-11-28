# Sink Tag-Routing + `require_tags` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a single `[sink]` push only tag-matching conversations and hold a conversation back until its tags are *settled* (tagged AND current), so tag-routing into separate banks can never permanently mis-route a document.

**Architecture:** Pure extension of the output seam (`spine/sink/`). The `SinkRunner` gains a per-document **gate** (`require_tags`: defer until settled) and a **filter** (`tags`: push only on tag overlap), reading the existing `TagStore`. "Settled" reuses the tagger's own staleness definition (a `document_tag_state` row whose `content_fp` AND `taxonomy_fp` still match). Deferred documents reuse the existing `sink_failures` "revisit-next-sync" set, so the cursor still advances. No new table; SSOT schema untouched.

**Tech Stack:** Python 3.11+ stdlib only (`sqlite3`, `dataclasses`, `argparse`, `tomllib`), pytest. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-06-18-sink-tag-routing-design.md` (esp. §4 settled-check, §5 gate+filter loop, §6 persistence).

---

## File Structure

| File | Change | Responsibility |
|---|---|---|
| `spine/tagger/store.py` | modify | Add `TagStore.is_settled(...)` — the single settled/stale predicate the sink reuses. |
| `spine/sink/runner.py` | modify | `SyncSummary` counters/warnings; `SinkRunner` gate + filter + misconfig warnings in `sync()`. |
| `spine/config.py` | modify | `SinkConfig` routing fields; `load_config` type-validation; `resolve_routing()` invariant helper. |
| `spine/cli.py` | modify | Routing CLI flags; `_fill_sink_args` merge+resolve; `_cmd_sync` taxonomy_fp wiring + summary print. |
| `spine.toml.example`, `README.md` | modify | Document the three keys + the multi-run routing workflow + cleanup-only caveat. |
| `tests/test_tagger_store.py` | modify | `is_settled` unit tests. |
| `tests/test_sink_runner.py` | modify | Gate / filter / warning runner tests. |
| `tests/test_config.py` | modify | Routing-key parsing + `resolve_routing` unit tests. |
| `tests/test_cli.py` | modify | End-to-end routing, conflict error, warning print. |

Conventions to follow (from existing tests): build events with `finalize(RawEvent(...), prev, now)` + `log.append([e])`; CLI tests swap the sink/classifier via `monkeypatch.setattr(cli, "_build_sink", ...)` / `"_build_classifier"`; config errors asserted with `pytest.raises(ConfigError, match=...)`.

---

## Task 1: `TagStore.is_settled` — the settled predicate

**Files:**
- Modify: `spine/tagger/store.py` (add a method to `TagStore`, after `get_state` at `store.py:43-47`)
- Test: `tests/test_tagger_store.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_tagger_store.py`:

```python
def test_is_settled_matches_both_fingerprints(tmp_path):
    s = TagStore(tmp_path / "t.db")
    assert s.is_settled("s:x", "cfp", "tfp") is False          # never tagged -> not settled
    s.set_tags("s:x", [("IT", 0.9)], "cfp", "tfp", "2026-06-18T00:00:00+00:00")
    assert s.is_settled("s:x", "cfp", "tfp") is True           # both fingerprints match
    assert s.is_settled("s:x", "OTHER", "tfp") is False        # content drift
    assert s.is_settled("s:x", "cfp", "OTHER") is False        # taxonomy drift
    s.close()


def test_is_settled_true_for_legitimately_empty_tagging(tmp_path):
    s = TagStore(tmp_path / "t.db")
    s.set_tags("s:x", [], "cfp", "tfp", "2026-06-18T00:00:00+00:00")   # tagged, zero tags
    assert s.is_settled("s:x", "cfp", "tfp") is True           # settled even with no tags
    s.close()
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_tagger_store.py -k is_settled -v`
Expected: FAIL with `AttributeError: 'TagStore' object has no attribute 'is_settled'`

- [ ] **Step 3: Implement `is_settled`**

In `spine/tagger/store.py`, add this method to `TagStore` directly after `get_state` (after `store.py:47`):

```python
    def is_settled(self, document_id: str, content_fp: str, taxonomy_fp: str) -> bool:
        """True iff a state row exists whose content_fp AND taxonomy_fp both still match — i.e.
        the tagger would NOT re-tag this document (the inverse of TagRunner's staleness check).
        The sink uses this to gate routing: never push tags that aren't settled. A legitimately
        empty tagging (state row, zero tag rows) is settled."""
        return self.get_state(document_id) == (content_fp, taxonomy_fp)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_tagger_store.py -k is_settled -v`
Expected: PASS (2 tests)

- [ ] **Step 5: Commit**

```bash
git add spine/tagger/store.py tests/test_tagger_store.py
git commit -m "feat(tagger): TagStore.is_settled — settled predicate for sink routing"
```

---

## Task 2: `SinkRunner` `require_tags` gate (defer until settled)

**Files:**
- Modify: `spine/sink/runner.py` (imports; `SyncSummary` at `runner.py:17-23`; `SinkRunner.__init__` at `runner.py:30-43`; `sync()` at `runner.py:45-85`)
- Test: `tests/test_sink_runner.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_sink_runner.py` (top-of-file imports already include `EventLog`, `FakeSink`, `CursorStore`, `SinkRunner`; add the two below alongside them):

```python
from spine.schema import finalize, RawEvent
from spine.tagger.store import TagStore, content_fingerprint


def _one_doc(db):
    """Append one linear conversation (document_id 's:x') and return its EventLog."""
    log = EventLog(db)
    e = finalize(RawEvent(source="s", document_id="s:x", role="user", content="hi",
                          ts="2026-01-01T00:00:00+00:00", ts_source="original",
                          meta={"title": "T"}), None, "2026-01-01T00:00:00+00:00")
    log.append([e])
    return log


def test_require_tags_defers_unsettled_and_advances_cursor(tmp_path):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    tags = TagStore(db)                       # empty -> s:x never tagged -> not settled
    cur = CursorStore(db)
    fake = FakeSink()
    s = SinkRunner(log, cur, fake, sink_name="hindsight", tag_store=tags,
                   require_tags=True, tag_taxonomy_fp="TF").sync()
    assert fake.calls == 0                                 # not pushed
    assert s.n_deferred == 1 and s.n_items == 0
    assert cur.failures_get("hindsight", "") == {"s:x"}   # parked on the revisit set
    # cursor advanced: a second run reads no new events but STILL revisits the deferred doc
    s2 = SinkRunner(log, cur, FakeSink(), sink_name="hindsight", tag_store=tags,
                    require_tags=True, tag_taxonomy_fp="TF").sync()
    assert s2.n_new_events == 0 and s2.n_deferred == 1     # not wedged; still deferred
    log.close(); cur.close()


def test_require_tags_pushes_once_settled_and_clears_revisit(tmp_path):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    cfp = content_fingerprint(log.event_ids_for_document("s:x"))
    tags = TagStore(db)
    tags.set_tags("s:x", [("IT", 0.9)], cfp, "TF", "2026-06-18T00:00:00+00:00")  # settled vs "TF"
    cur = CursorStore(db)
    fake = FakeSink()
    s = SinkRunner(log, cur, fake, sink_name="hindsight", tag_store=tags,
                   require_tags=True, tag_taxonomy_fp="TF").sync()
    assert fake.calls == 1 and s.n_deferred == 0
    assert cur.failures_get("hindsight", "") == set()     # settled -> not pending
    log.close(); cur.close()


def test_require_tags_defers_on_taxonomy_drift(tmp_path):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    cfp = content_fingerprint(log.event_ids_for_document("s:x"))
    tags = TagStore(db)
    tags.set_tags("s:x", [("IT", 0.9)], cfp, "OLD", "2026-06-18T00:00:00+00:00")
    fake = FakeSink()
    s = SinkRunner(log, CursorStore(db), fake, sink_name="hindsight", tag_store=tags,
                   require_tags=True, tag_taxonomy_fp="NEW").sync()      # taxonomy moved on
    assert fake.calls == 0 and s.n_deferred == 1
    log.close()
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_sink_runner.py -k require_tags -v`
Expected: FAIL — `TypeError: __init__() got an unexpected keyword argument 'require_tags'`

- [ ] **Step 3: Add the import and `SyncSummary` counter**

In `spine/sink/runner.py`, add after the existing imports (after `runner.py:11`):

```python
from spine.tagger.store import content_fingerprint
```

Replace the `SyncSummary` dataclass (`runner.py:17-23`) with:

```python
@dataclass
class SyncSummary:
    n_new_events: int = 0
    n_conversations: int = 0      # documents processed this run (new + retried failures)
    n_items: int = 0              # branch documents upserted
    n_failed: int = 0             # documents whose upsert(s) errored this run
    n_deferred: int = 0           # documents held back: require_tags on + tags not yet settled
    failed: list[tuple[str, str]] = field(default_factory=list)  # (document_id, reason)
```

- [ ] **Step 4: Extend `SinkRunner.__init__`**

Replace the constructor signature/body (`runner.py:30-43`) with (adds `require_tags` + `tag_taxonomy_fp`; the filter params come in Task 3):

```python
    def __init__(self, log: EventLog, cursor: CursorStore, sink: Sink,
                 *, sink_name: str = "default", progress: ProgressFn | None = None,
                 async_sources: set[str] | None = None,
                 tag_store=None, tag_min_confidence: float = 0.0,
                 tag_max_tags: int | None = None,
                 require_tags: bool = False, tag_taxonomy_fp: str | None = None):
        self.log = log
        self.cursor = cursor
        self.sink = sink
        self.sink_name = sink_name
        self.progress = progress
        self.async_sources = async_sources or set()   # sources to submit with async_=True
        self.tag_store = tag_store
        self.tag_min_confidence = tag_min_confidence
        self.tag_max_tags = tag_max_tags
        # Routing: defer a document until its tags are SETTLED (the tagger would not re-tag it).
        self.require_tags = require_tags
        self.tag_taxonomy_fp = tag_taxonomy_fp         # current taxonomy fingerprint (or None)
```

- [ ] **Step 5: Insert the gate into `sync()` and add the `_settled` helper**

In `sync()`, immediately after the `async_ = source in self.async_sources` line (`runner.py:59`) and BEFORE `conv_items = 0`, insert:

```python
            # Gate: with require_tags, hold a document back until its tags are SETTLED. Pushing on
            # un-settled tags mis-routes it permanently — the cursor advances unconditionally and
            # tagging appends no events, so an incremental sync never revisits it. Park it on the
            # retry list (revisited every run) instead of pushing.
            if self.require_tags and not self._settled(document_id):
                self.cursor.failures_add(self.sink_name, ns, document_id)
                summary.n_deferred += 1
                if self.progress is not None:
                    self.progress(i, len(ordered), document_id, 0)
                continue
```

Then add this helper method to `SinkRunner` (after `sync()`, before `replay()` at `runner.py:87`):

```python
    def _settled(self, document_id: str) -> bool:
        """True iff the tagger would NOT re-tag this document (a state row whose content_fp AND
        taxonomy_fp still match). False when no TagStore/taxonomy is wired, so an unconfigured
        require_tags defers everything (and Task 4 warns)."""
        if self.tag_store is None or self.tag_taxonomy_fp is None:
            return False
        content_fp = content_fingerprint(self.log.event_ids_for_document(document_id))
        return self.tag_store.is_settled(document_id, content_fp, self.tag_taxonomy_fp)
```

- [ ] **Step 6: Run the new tests and the full runner suite**

Run: `pytest tests/test_sink_runner.py -v`
Expected: PASS — the three `require_tags` tests pass AND every pre-existing test still passes (defaults `require_tags=False` ⇒ gate skipped ⇒ unchanged behavior).

- [ ] **Step 7: Commit**

```bash
git add spine/sink/runner.py tests/test_sink_runner.py
git commit -m "feat(sink): require_tags gate — defer a doc until its tags are settled"
```

---

## Task 3: `SinkRunner` `tags` filter + `include_untagged`

**Files:**
- Modify: `spine/sink/runner.py` (`SyncSummary`; `SinkRunner.__init__`; `sync()`)
- Test: `tests/test_sink_runner.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_sink_runner.py` (reuses `_one_doc` from Task 2; defines a 2-doc helper):

```python
def _two_docs(db):
    """Append two linear conversations 's:med' and 's:gar' and return the EventLog."""
    log = EventLog(db)
    for did, title in (("s:med", "M"), ("s:gar", "G")):
        e = finalize(RawEvent(source="s", document_id=did, role="user", content="hi",
                              ts="2026-01-01T00:00:00+00:00", ts_source="original",
                              meta={"title": title}), None, "2026-01-01T00:00:00+00:00")
        log.append([e])
    return log


def test_tags_filter_pushes_match_excludes_nonmatch(tmp_path):
    db = tmp_path / "t.db"
    log = _two_docs(db)
    tags = TagStore(db)
    tags.set_tags("s:med", [("Medical", 0.9)],
                  content_fingerprint(log.event_ids_for_document("s:med")), "TF", "2026-06-18T00:00:00+00:00")
    tags.set_tags("s:gar", [("Gardening", 0.9)],
                  content_fingerprint(log.event_ids_for_document("s:gar")), "TF", "2026-06-18T00:00:00+00:00")
    cur = CursorStore(db)
    fake = FakeSink()
    s = SinkRunner(log, cur, fake, sink_name="hindsight", tag_store=tags, require_tags=True,
                   tags_filter=("Medical",), tag_taxonomy_fp="TF").sync()
    assert set(fake.docs) == {"s:med"}          # only the Medical doc pushed
    assert s.n_excluded == 1 and s.n_items == 1
    assert cur.failures_get("hindsight", "") == set()   # excluded doc is NOT left pending
    log.close(); cur.close()


def test_include_untagged_routes_zero_tag_settled_docs(tmp_path):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    tags = TagStore(db)
    tags.set_tags("s:x", [], content_fingerprint(log.event_ids_for_document("s:x")),
                  "TF", "2026-06-18T00:00:00+00:00")   # settled, but zero tags
    # without include_untagged: excluded
    f1 = FakeSink()
    s1 = SinkRunner(log, CursorStore(db), f1, sink_name="hindsight", tag_store=tags,
                    require_tags=True, tags_filter=("Medical",), tag_taxonomy_fp="TF").sync()
    assert f1.calls == 0 and s1.n_excluded == 1
    # with include_untagged: pushed (the uncategorized sweep)
    f2 = FakeSink()
    s2 = SinkRunner(log, CursorStore(db), f2, sink_name="hindsight", tag_store=tags,
                    require_tags=True, tags_filter=("Medical",), include_untagged=True,
                    tag_taxonomy_fp="TF").sync()
    assert set(f2.docs) == {"s:x"} and s2.n_excluded == 0
    log.close()


def test_excluded_settled_doc_is_dropped_from_revisit_set(tmp_path):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    cur = CursorStore(db)
    cur.failures_add("hindsight", "", "s:x")    # pretend it was deferred on a prior run
    tags = TagStore(db)
    tags.set_tags("s:x", [("Gardening", 0.9)],
                  content_fingerprint(log.event_ids_for_document("s:x")), "TF", "2026-06-18T00:00:00+00:00")
    s = SinkRunner(log, cur, FakeSink(), sink_name="hindsight", tag_store=tags, require_tags=True,
                   tags_filter=("Medical",), tag_taxonomy_fp="TF").sync()
    assert s.n_excluded == 1
    assert cur.failures_get("hindsight", "") == set()   # settled-but-excluded -> removed
    log.close(); cur.close()
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_sink_runner.py -k "tags_filter or include_untagged or excluded_settled" -v`
Expected: FAIL — `TypeError: __init__() got an unexpected keyword argument 'tags_filter'`

- [ ] **Step 3: Add the `n_excluded` counter**

In `spine/sink/runner.py`, add to `SyncSummary` (directly after the `n_deferred` line):

```python
    n_excluded: int = 0           # documents the [sink] tags filter routed elsewhere (not pushed)
```

- [ ] **Step 4: Add filter params to `SinkRunner.__init__`**

Change the routing-params line of the constructor signature from:

```python
                 require_tags: bool = False, tag_taxonomy_fp: str | None = None):
```

to:

```python
                 require_tags: bool = False, tag_taxonomy_fp: str | None = None,
                 tags_filter: tuple[str, ...] = (), include_untagged: bool = False):
```

And add to the constructor body, after the `self.tag_taxonomy_fp = ...` line:

```python
        self.tags_filter = tags_filter                 # [sink] tags include-filter ((): no filter)
        self.include_untagged = include_untagged        # with a filter: also push untagged docs
```

- [ ] **Step 5: Insert the filter into `sync()` and add the `_matches` helper**

In `sync()`, the tag-fetch block currently reads:

```python
            conv_items = 0
            tags = ()
            if self.tag_store is not None:
                tags = self.tag_store.get_tags(document_id, self.tag_min_confidence,
                                               self.tag_max_tags)
```

Insert, immediately AFTER that block and BEFORE the `try:`:

```python
            # Filter: a [sink] tags include-filter pushes only documents whose (settled, read-time
            # filtered) tags overlap it — or, with include_untagged, documents that ended up with
            # no tags. An excluded document belongs to the catch-all / another run; it will never
            # match here, so drop it from the retry list (resolved for THIS bank, not pending).
            if self.tags_filter and not self._matches(tags):
                self.cursor.failures_remove(self.sink_name, ns, document_id)
                summary.n_excluded += 1
                if self.progress is not None:
                    self.progress(i, len(ordered), document_id, 0)
                continue
```

Add this helper to `SinkRunner` (next to `_settled`):

```python
    def _matches(self, tags: tuple[str, ...]) -> bool:
        """Routing match: any overlap with the include-filter, or (include_untagged) no tags."""
        if set(tags) & set(self.tags_filter):
            return True
        return self.include_untagged and not tags
```

- [ ] **Step 6: Run the new tests and the full runner suite**

Run: `pytest tests/test_sink_runner.py -v`
Expected: PASS — new filter tests pass; all prior tests still pass (`tags_filter=()` ⇒ filter skipped).

- [ ] **Step 7: Commit**

```bash
git add spine/sink/runner.py tests/test_sink_runner.py
git commit -m "feat(sink): [sink] tags include-filter + include_untagged routing"
```

---

## Task 4: `SinkRunner` misconfig warnings

**Files:**
- Modify: `spine/sink/runner.py` (`SyncSummary`; `sync()`)
- Test: `tests/test_sink_runner.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_sink_runner.py`:

```python
def test_warns_when_require_tags_but_no_taxonomy(tmp_path):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    s = SinkRunner(log, CursorStore(db), FakeSink(), sink_name="hindsight",
                   tag_store=TagStore(db), require_tags=True, tag_taxonomy_fp=None).sync()
    assert s.n_deferred == 1                                   # nothing can settle
    assert any("taxonomy" in w.lower() for w in s.warnings)
    log.close()


def test_warns_when_everything_deferred_with_taxonomy(tmp_path):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    s = SinkRunner(log, CursorStore(db), FakeSink(), sink_name="hindsight",
                   tag_store=TagStore(db), require_tags=True, tag_taxonomy_fp="TF").sync()
    assert s.n_deferred == 1 and s.n_items == 0
    assert any("spine tag" in w for w in s.warnings)
    log.close()


def test_no_warning_when_routing_off(tmp_path):
    db = tmp_path / "t.db"
    log = _one_doc(db)
    s = SinkRunner(log, CursorStore(db), FakeSink(), sink_name="hindsight").sync()
    assert s.warnings == []
    log.close()
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_sink_runner.py -k "warns or warning" -v`
Expected: FAIL — `AttributeError: 'SyncSummary' object has no attribute 'warnings'`

- [ ] **Step 3: Add the `warnings` field**

In `spine/sink/runner.py`, add to `SyncSummary` as the last field (after the `failed:` line):

```python
    warnings: list[str] = field(default_factory=list)            # surfaced misconfig notices
```

- [ ] **Step 4: Emit the two warnings in `sync()`**

In `sync()`, immediately AFTER `summary = SyncSummary(...)` is constructed (`runner.py:55`), insert the start-of-run trigger:

```python
        if self.require_tags and self.tag_taxonomy_fp is None:
            summary.warnings.append(
                "require_tags is active but no taxonomy is configured: nothing can be settled, so "
                "every document is deferred. Set [tagger] taxonomy and run `spine tag`.")
```

And immediately BEFORE `return summary` (after `self.cursor.set(...)` at `runner.py:84`), insert the end-of-run trigger:

```python
        if summary.n_deferred and summary.n_items == 0:
            summary.warnings.append(
                f"{summary.n_deferred} conversation(s) deferred awaiting settled tags and none "
                f"were pushed — run `spine tag` (or check [tagger]).")
```

- [ ] **Step 5: Run the new tests and the full runner suite**

Run: `pytest tests/test_sink_runner.py -v`
Expected: PASS (all runner tests, including the three new warning tests).

- [ ] **Step 6: Commit**

```bash
git add spine/sink/runner.py tests/test_sink_runner.py
git commit -m "feat(sink): misconfig warnings when require_tags defers everything"
```

---

## Task 5: Config — routing keys + `resolve_routing` invariant

**Files:**
- Modify: `spine/config.py` (`SinkConfig` at `config.py:21-29`; `load_config` sink block at `config.py:85-105`; add `resolve_routing`)
- Test: `tests/test_config.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_config.py` (the module already imports `ConfigError`, `SinkConfig`, `load_config`, `pytest`, and the `_write` helper):

```python
from spine.config import resolve_routing


def test_sink_routing_keys_parsed(tmp_path):
    p = _write(tmp_path, """
[sink]
provider = "hindsight"
tags = ["Medical", "Legal"]
include_untagged = true
require_tags = true
""")
    cfg = load_config(p)
    assert cfg.sink.tags == ("Medical", "Legal")
    assert cfg.sink.include_untagged is True
    assert cfg.sink.require_tags is True


def test_sink_routing_defaults(tmp_path):
    p = _write(tmp_path, '[sink]\nprovider = "hindsight"\n')
    cfg = load_config(p)
    assert cfg.sink.tags == () and cfg.sink.include_untagged is False
    assert cfg.sink.require_tags is None          # unset in TOML -> None (tri-state)


def test_sink_tags_must_be_list_of_strings(tmp_path):
    p = _write(tmp_path, '[sink]\nprovider = "hindsight"\ntags = "Medical"\n')
    with pytest.raises(ConfigError, match="tags"):
        load_config(p)


def test_sink_require_tags_and_include_untagged_must_be_bool(tmp_path):
    p1 = _write(tmp_path, '[sink]\nprovider = "hindsight"\nrequire_tags = 1\n')
    with pytest.raises(ConfigError, match="require_tags"):
        load_config(p1)
    p2 = _write(tmp_path, '[sink]\nprovider = "hindsight"\ninclude_untagged = "yes"\n')
    with pytest.raises(ConfigError, match="include_untagged"):
        load_config(p2)


def test_resolve_routing_filter_implies_require_tags():
    assert resolve_routing(("Medical",), None, False) == (("Medical",), True, False)


def test_resolve_routing_explicit_standalone_and_off():
    assert resolve_routing((), True, False) == ((), True, False)      # catch-all gate
    assert resolve_routing((), None, False) == ((), False, False)     # nothing on
    assert resolve_routing((), False, False) == ((), False, False)    # explicit off, no filter


def test_resolve_routing_filter_plus_explicit_false_raises():
    with pytest.raises(ConfigError, match="require_tags"):
        resolve_routing(("Medical",), False, False)


def test_resolve_routing_include_untagged_needs_filter():
    with pytest.raises(ConfigError, match="include_untagged"):
        resolve_routing((), None, True)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_config.py -k "routing or resolve_routing or sink_tags or sink_require" -v`
Expected: FAIL — `ImportError: cannot import name 'resolve_routing'` (and parsing assertions fail).

- [ ] **Step 3: Add the routing fields to `SinkConfig`**

Replace the `SinkConfig` dataclass (`config.py:21-29`) with:

```python
@dataclass(frozen=True)
class SinkConfig:
    provider: str | None = None
    base_url: str | None = None
    bank: str | None = None
    api_key: str | None = None
    async_sources: tuple[str, ...] = ()   # source names projected async (e.g. ("claude-code",))
    timeout: float | None = None          # per-upsert HTTP timeout in seconds (default 120)
    tags: tuple[str, ...] = ()            # [sink] include-filter; empty = no filter
    include_untagged: bool = False        # with a filter: also push docs that ended up untagged
    require_tags: bool | None = None      # None = unset in TOML; effective gate resolved at wiring
```

- [ ] **Step 4: Parse + type-validate in `load_config`**

In `load_config`, inside the `if "sink" in data:` block, immediately BEFORE the `sink = SinkConfig(...)` call (`config.py:102`), insert:

```python
        tags = s.get("tags", [])
        if not isinstance(tags, list) or not all(isinstance(x, str) for x in tags):
            raise ConfigError("[sink] tags must be a list of tag names")
        include_untagged = s.get("include_untagged", False)
        if not isinstance(include_untagged, bool):
            raise ConfigError("[sink] include_untagged must be a boolean")
        require_tags = s.get("require_tags")
        if require_tags is not None and not isinstance(require_tags, bool):
            raise ConfigError("[sink] require_tags must be a boolean")
```

Then replace the `sink = SinkConfig(...)` constructor call (`config.py:102-105`) with:

```python
        sink = SinkConfig(provider=s.get("provider"), base_url=s.get("base_url"),
                          bank=s.get("bank"), api_key=s.get("api_key"),
                          async_sources=tuple(async_sources),
                          timeout=float(timeout) if timeout is not None else None,
                          tags=tuple(tags), include_untagged=include_untagged,
                          require_tags=require_tags)
```

- [ ] **Step 5: Add the `resolve_routing` helper**

In `spine/config.py`, add this module-level function (place it directly before `load_config`, after the `SinkConfig`/`TaggerConfig`/`Config` dataclasses):

```python
def resolve_routing(tags: tuple[str, ...], require_tags: bool | None,
                    include_untagged: bool) -> tuple[tuple[str, ...], bool, bool]:
    """Enforce the [sink] routing invariant and return (tags, effective_require_tags,
    include_untagged). `require_tags=None` means unset. A non-empty `tags` filter IMPLIES
    require_tags — pushing on un-settled tags permanently mis-routes documents (the sync cursor
    advances and tagging appends no events). Raises ConfigError on contradictions."""
    if tags and require_tags is False:
        raise ConfigError(
            "[sink] require_tags = false contradicts a non-empty `tags` filter "
            "(filtering on un-settled tags permanently mis-routes documents); remove one")
    if include_untagged and not tags:
        raise ConfigError("[sink] include_untagged = true needs a non-empty `tags` filter")
    return tags, bool(require_tags) or bool(tags), include_untagged
```

- [ ] **Step 6: Run the new tests and the full config suite**

Run: `pytest tests/test_config.py -v`
Expected: PASS (new routing tests + all pre-existing config tests).

- [ ] **Step 7: Commit**

```bash
git add spine/config.py tests/test_config.py
git commit -m "feat(config): [sink] tags/include_untagged/require_tags + resolve_routing invariant"
```

---

## Task 6: CLI wiring — flags, merge+resolve, sync runner + summary

**Files:**
- Modify: `spine/cli.py` (import line `cli.py:8`; `_fill_sink_args` at `cli.py:117-148`; `_cmd_sync` at `cli.py:151-176`; argparse for `sync`/`run` at `cli.py:323-344`; add `add_routing_opts` + `_resolve_taxonomy_fp`)
- Test: `tests/test_cli.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_cli.py` (uses the existing `BASE` and `_toml` helpers):

```python
def test_cli_sync_tags_filter_routes(tmp_path, monkeypatch):
    from spine import cli
    from spine.sink.base import FakeSink
    from spine.tagger.classify import FakeClassifier

    db = tmp_path / "t.db"
    tax = tmp_path / "tags.txt"
    tax.write_text("Medical\nGardening\nIT\n", encoding="utf-8")
    cfg = _toml(tmp_path, f"""
db = "{db}"
[[knowledge]]
path = "{BASE}"
format = "perplexity"
[sink]
provider = "hindsight"
base_url = "http://x"
bank = "knowledge"
[tagger]
taxonomy = "{tax}"
base_url = "http://x"
model = "m"
""")
    monkeypatch.setattr(cli, "_build_classifier",
                        lambda args: FakeClassifier(lambda text, t: [("Medical", 0.9)]))
    assert cli.main(["ingest", "--config", str(cfg)]) == 0
    assert cli.main(["tag", "--config", str(cfg)]) == 0          # doc now settled as Medical

    med = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda args: med)
    rc = cli.main(["sync", "--config", str(cfg), "--bank", "med", "--tags", "Medical"])
    assert rc == 0 and med.calls >= 1                            # matching filter -> pushed

    gard = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda args: gard)
    rc = cli.main(["sync", "--config", str(cfg), "--bank", "garden", "--tags", "Gardening"])
    assert rc == 0 and gard.calls == 0                           # non-match -> excluded


def test_cli_sync_require_tags_false_with_filter_is_error(tmp_path):
    from spine import cli
    cfg = _toml(tmp_path, f"""
db = "{tmp_path / 's.db'}"
[sink]
provider = "hindsight"
base_url = "http://x"
bank = "knowledge"
tags = ["Medical"]
require_tags = false
""")
    assert cli.main(["sync", "--config", str(cfg)]) == 2


def test_cli_sync_warns_when_nothing_tagged_yet(tmp_path, monkeypatch, capsys):
    from spine import cli
    from spine.sink.base import FakeSink
    from spine.ingest import ingest_path
    from spine.log import EventLog

    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    log.close()
    tax = tmp_path / "tags.txt"
    tax.write_text("Medical\n", encoding="utf-8")
    cfg = _toml(tmp_path, f"""
db = "{db}"
[sink]
provider = "hindsight"
base_url = "http://x"
bank = "knowledge"
tags = ["Medical"]
[tagger]
taxonomy = "{tax}"
base_url = "http://x"
model = "m"
""")
    fake = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda args: fake)
    rc = cli.main(["sync", "--config", str(cfg)])
    assert rc == 0                                  # deferral is NOT a failure
    out = capsys.readouterr().out
    assert "WARNING" in out and "spine tag" in out
    assert "deferred=1" in out and fake.calls == 0
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_cli.py -k "tags_filter_routes or require_tags_false or warns_when_nothing_tagged" -v`
Expected: FAIL — `--tags` is an unrecognized argument (argparse `SystemExit`), and the conflict/warning paths don't exist yet.

- [ ] **Step 3: Import `resolve_routing`**

In `spine/cli.py`, change the config import (`cli.py:8`) from:

```python
from spine.config import Config, ConfigError, load_config
```

to:

```python
from spine.config import Config, ConfigError, load_config, resolve_routing
```

- [ ] **Step 4: Resolve routing in `_fill_sink_args`**

In `_fill_sink_args`, replace the final `return None` (`cli.py:148`) with the merge+resolve block:

```python
    # Routing keys (flag > config), then enforce the invariant + compute effective require_tags.
    cfg_tags = tuple(sink.tags) if sink is not None else ()
    tags = tuple(args.tags) if getattr(args, "tags", None) is not None else cfg_tags
    include_untagged = bool(getattr(args, "include_untagged", False)) or (
        sink.include_untagged if sink is not None else False)
    if getattr(args, "require_tags", False):
        merged_require = True                     # --require-tags can only force it ON
    elif sink is not None:
        merged_require = sink.require_tags        # bool | None
    else:
        merged_require = None
    try:
        args.tags, args.require_tags, args.include_untagged = resolve_routing(
            tags, merged_require, include_untagged)
    except ConfigError as exc:
        print(f"sync: {exc}")
        return 2
    return None
```

- [ ] **Step 5: Wire the runner + summary in `_cmd_sync`, add `_resolve_taxonomy_fp`**

Replace the `runner = SinkRunner(...)` construction in `_cmd_sync` (`cli.py:165-167`) with:

```python
    runner = SinkRunner(log, cursor, sink, sink_name=args.provider, progress=_progress,
                        async_sources=set(args.async_sources),
                        tag_store=tag_store, tag_min_confidence=min_conf, tag_max_tags=max_tags,
                        require_tags=args.require_tags, tags_filter=args.tags,
                        include_untagged=args.include_untagged,
                        tag_taxonomy_fp=_resolve_taxonomy_fp(args) if args.require_tags else None)
```

Replace the summary print block (`cli.py:172-176`) with:

```python
    print(f"new_events={summary.n_new_events} conversations={summary.n_conversations} "
          f"items={summary.n_items} deferred={summary.n_deferred} "
          f"excluded={summary.n_excluded} failed={summary.n_failed}")
    for w in summary.warnings:
        print(f"  WARNING: {w}")
    for document_id, reason in summary.failed:
        print(f"  FAILED {document_id}: {reason}")
    return 2 if summary.n_failed else 0
```

Add this helper next to `_resolve_tagger_read_knobs` (after `cli.py:204`):

```python
def _resolve_taxonomy_fp(args) -> str | None:
    """Current taxonomy fingerprint for the sink's settled-check (only consulted when require_tags
    is active). None when no [tagger] taxonomy is configured — the runner then defers everything
    and warns (see SinkRunner)."""
    cfg = getattr(args, "_config", None)
    t = cfg.tagger if cfg is not None else None
    if t is None or t.taxonomy is None:
        return None
    return load_taxonomy(t.taxonomy).fingerprint
```

- [ ] **Step 6: Add the routing CLI flags to `sync` and `run`**

In `main`, add this helper next to `add_common`/`add_tag_optin` (after `cli.py:293`):

```python
    def add_routing_opts(sp):
        sp.add_argument("--tags", action="append", default=None, metavar="TAG",
                        help="push only conversations with this tag (repeatable; implies "
                             "--require-tags)")
        sp.add_argument("--require-tags", action="store_true",
                        help="defer a conversation until its tags are settled (tagged AND current)")
        sp.add_argument("--include-untagged", action="store_true",
                        help="with --tags: also push conversations that ended up untagged")
```

Call it for both the `sync` parser (after `cli.py:329`, the `--replay` line) and the `run` parser (after `cli.py:339`, its `--replay` line):

```python
    add_routing_opts(py)
```
```python
    add_routing_opts(pr)
```

- [ ] **Step 7: Run the new tests and the full CLI suite**

Run: `pytest tests/test_cli.py -v`
Expected: PASS (new routing tests + all pre-existing CLI tests — defaults leave `args.tags=None` ⇒ no filter, `require_tags=False` ⇒ no taxonomy read).

- [ ] **Step 8: Commit**

```bash
git add spine/cli.py tests/test_cli.py
git commit -m "feat(cli): routing flags, merge+resolve invariant, sync taxonomy_fp wiring + summary"
```

---

## Task 7: Documentation — example config + README

**Files:**
- Modify: `spine.toml.example` (`[sink]` block at `spine.toml.example:32-41`)
- Modify: `README.md` (tagging/sync section)

- [ ] **Step 1: Add the routing keys to `spine.toml.example`**

In `spine.toml.example`, insert AFTER the `timeout = 120 ...` line (`spine.toml.example:41`), still inside the `[sink]` block:

```toml
# Tag-routing (optional). A `tags` include-filter pushes only conversations carrying one of
# these tags; it IMPLIES require_tags. `require_tags` alone (no filter) makes a catch-all bank
# accept only already-tagged conversations. A conversation is held back until its tags are
# "settled" (tagged AND current) so the advance-only cursor can't mis-route it permanently.
# tags = ["Medical"]                      # only push Medical conversations (implies require_tags)
# include_untagged = false                # with `tags`: also push conversations that ended up untagged
# require_tags = false                    # standalone: defer until tags are settled (no filter)
#
# Route to separate banks by running sync once per bank with its own --bank + --tags, e.g.:
#   spine sync --bank med --tags Medical    # Medical -> med bank
#   spine sync --bank all                   # everything -> catch-all bank
# Adding a filter does NOT retract already-pushed docs (the sink is cleanup-only) — point a
# filtered run at a FRESH bank (or `sync --replay` into an emptied one) for clean routing.
```

- [ ] **Step 2: Add a routing note to `README.md`**

Run: `grep -n "spine tag\|## .*[Tt]ag\|## .*[Ss]ync" README.md`
Then, in the section that documents `spine tag` / sync, append this paragraph (place it after the tagging description so it reads as the routing follow-on):

```markdown
### Tag-routing into separate banks

Tags also let one SSOT feed several banks. Set `[sink] tags = ["Medical"]` (or pass
`--tags Medical`) and that sink pushes only Medical conversations; an unfiltered sink stays the
full catch-all. A `tags` filter implies `require_tags`: a conversation is **deferred** until its
tags are *settled* (tagged **and** current), because the sync cursor advances unconditionally and
tagging appends no events — pushing un-settled tags would mis-route a conversation permanently.
Route by running `sync` once per bank:

    spine sync --bank med --tags Medical    # Medical conversations -> med bank
    spine sync --bank all                   # everything -> catch-all bank

Each bank keeps its own cursor. If `require_tags` is on but nothing is tagged yet, sync defers
everything and prints a warning telling you to run `spine tag` (it is not treated as a failure).
Adding a filter never retracts already-pushed conversations (the sink is cleanup-only); use a
fresh bank — or `sync --replay` into an emptied one — for clean routing.
```

- [ ] **Step 3: Verify the whole suite is green**

Run: `pytest -q`
Expected: PASS — entire suite, no regressions.

- [ ] **Step 4: Commit**

```bash
git add spine.toml.example README.md
git commit -m "docs: document [sink] tag-routing keys + multi-run routing workflow"
```

---

## Self-Review Notes (spec coverage)

- Spec §3 (three keys + invariant + `include_untagged`-without-`tags` error) → Tasks 5 (parse/validate/`resolve_routing`) + 6 (CLI merge, conflict rc 2).
- Spec §4 (settled = both fingerprints, via `event_ids_for_document`; taxonomy_fp injected; `None` ⇒ nothing settled) → Task 1 (`is_settled`) + Task 2 (`_settled` + import) + Task 6 (`_resolve_taxonomy_fp`).
- Spec §5 (gate before filter, per-document; three `continue` exits with add/remove revisit-set effects; match on read-time-filtered tags) → Tasks 2 (gate, add) + 3 (filter, remove; `include_untagged`).
- Spec §6 (reuse `sink_failures`; distinct in-memory counters; rc unaffected by defer/exclude) → Tasks 2/3 (`n_deferred`/`n_excluded`) + 6 (`return 2 if n_failed`).
- Spec §7 (two misconfig triggers; never fail the run) → Task 4 + Task 6 (print warnings, rc 0).
- Spec §8 (multi-run routing + cleanup-only) → Task 7 docs.
- Spec §9 (`SyncSummary` fields, `SinkRunner` params, `TagStore.is_settled`, CLI helpers/flags) → Tasks 1/2/3/4/6.
- Spec §10 test list → covered across Tasks 1–6 test steps.

**Type consistency:** `is_settled(document_id, content_fp, taxonomy_fp)` (Task 1) is called identically in `_settled` (Task 2). `resolve_routing(tags, require_tags, include_untagged) -> (tags, bool, bool)` (Task 5) matches its call in `_fill_sink_args` (Task 6). `SinkRunner(..., require_tags, tag_taxonomy_fp, tags_filter, include_untagged)` keyword names match between Tasks 2/3 (definition) and Task 6 (call). `SyncSummary.{n_deferred,n_excluded,warnings}` names match between Tasks 2/3/4 (definition) and Task 6 (print).
