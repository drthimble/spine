# Claude-Code-Normalizer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A third normalizer (`claude-code`) that ingests Claude Code session JSONL logs into the SSOT as conversation-only events plus generated `.md` artifacts.

**Architecture:** A new `spine/normalizer/claude_code.py` mirroring `ChatGPTNormalizer`: parse JSONL line-by-line, keep only human prompts + assistant text (+ `Write`-`.md` artifacts + `attachment type:file`), thread via the nearest *kept* `parentUuid` ancestor, express the tree as `key`/`parent_key`. `ingest.build_events` resolves that into the content-hash `prev_id` chain. No schema/ingest/sink change — new module + one registry line.

**Tech Stack:** Python 3.11+ stdlib only (`json`, `pathlib`); `pytest` for tests. Mirrors existing `spine/normalizer/chatgpt.py` + `tests/test_normalizer_chatgpt.py` + `tests/test_ingest_chatgpt.py`.

**Spec:** `docs/superpowers/specs/2026-06-10-claude-code-normalizer-design.md`. Run all tests with `python3 -m pytest -q` from the repo root (worktree root). Baseline: **130 passed**.

---

## File Structure

- Create: `spine/normalizer/claude_code.py` — the `ClaudeCodeNormalizer` (detect + parse + helpers).
- Modify: `spine/normalizer/__init__.py` — register `"claude-code"`.
- Create: `tests/fixtures/claude_code/linear.jsonl` — linear chat, thinking dropped.
- Create: `tests/fixtures/claude_code/messy.jsonl` — drop/relink/artifact/attachment/guard/drift.
- Create: `tests/fixtures/claude_code/forks.jsonl` — regenerated answer = fork.
- Create: `tests/fixtures/claude_code/subagents/agent-deadbeef.jsonl` — must be rejected by detect.
- Create: `tests/test_normalizer_claude_code.py` — detect + parse unit tests.
- Create: `tests/test_ingest_claude_code.py` — end-to-end via `build_events`/CLI/idempotency/discovery.
- Modify: `spine.toml.example` — add a `[[knowledge]]` entry for `claude-code`.
- Modify: `docs/extending.md` — add `"claude-code"` to the `NORMALIZERS` example line.
- Modify: `docs/STATE.md` — add the "done" status block.

---

## Task 1: Synthetic fixtures (committed; authentic structure, invented content)

**Files:**
- Create: `tests/fixtures/claude_code/linear.jsonl`
- Create: `tests/fixtures/claude_code/messy.jsonl`
- Create: `tests/fixtures/claude_code/forks.jsonl`
- Create: `tests/fixtures/claude_code/subagents/agent-deadbeef.jsonl`

These are real Claude-Code *structures* (v2.1.x) with invented content. One JSON object per line.

- [ ] **Step 1: Create `tests/fixtures/claude_code/linear.jsonl`**

Each line is one record. `a1` carries a `thinking` block (must be dropped) before its `text`.

```jsonl
{"type":"user","sessionId":"55555555-5555-5555-5555-555555555555","uuid":"u1","parentUuid":null,"timestamp":"2026-06-05T10:00:00.000Z","version":"2.1.161","cwd":"/Users/me/proj","gitBranch":"main","isSidechain":false,"entrypoint":"cli","userType":"external","message":{"role":"user","content":"First question"}}
{"type":"assistant","sessionId":"55555555-5555-5555-5555-555555555555","uuid":"a1","parentUuid":"u1","timestamp":"2026-06-05T10:00:01.000Z","version":"2.1.161","cwd":"/Users/me/proj","gitBranch":"main","isSidechain":false,"entrypoint":"cli","userType":"external","message":{"role":"assistant","model":"claude-opus-4-8","content":[{"type":"thinking","thinking":"secret reasoning sk-abc123","signature":"xx"},{"type":"text","text":"First answer"}]}}
{"type":"user","sessionId":"55555555-5555-5555-5555-555555555555","uuid":"u2","parentUuid":"a1","timestamp":"2026-06-05T10:00:02.000Z","version":"2.1.161","cwd":"/Users/me/proj","gitBranch":"main","isSidechain":false,"entrypoint":"cli","userType":"external","message":{"role":"user","content":"Second question"}}
{"type":"assistant","sessionId":"55555555-5555-5555-5555-555555555555","uuid":"a2","parentUuid":"u2","timestamp":"2026-06-05T10:00:03.000Z","version":"2.1.161","cwd":"/Users/me/proj","gitBranch":"main","isSidechain":false,"entrypoint":"cli","userType":"external","message":{"role":"assistant","content":[{"type":"text","text":"Second answer"}]}}
```

- [ ] **Step 2: Create `tests/fixtures/claude_code/messy.jsonl`**

Exercises: drop `system`; drop `thinking`; `Write`-`.md` artifact; drop `tool_result`-user; `attachment type:file` kept; image attachment dropped by guard; drop unknown type; relink `a1` across dropped `s1`; skip the partial final line. The last line is intentionally truncated invalid JSON.

```jsonl
{"type":"user","sessionId":"66666666-6666-6666-6666-666666666666","uuid":"u1","parentUuid":null,"timestamp":"2026-06-05T11:00:00.000Z","version":"2.1.161","cwd":"/Users/me/proj","gitBranch":"main","isSidechain":false,"entrypoint":"cli","userType":"external","message":{"role":"user","content":"Real prompt"}}
{"type":"system","sessionId":"66666666-6666-6666-6666-666666666666","uuid":"s1","parentUuid":"u1","timestamp":"2026-06-05T11:00:00.500Z","version":"2.1.161","cwd":"/Users/me/proj","gitBranch":"main","isSidechain":false,"subtype":"hook","content":"hook fired"}
{"type":"assistant","sessionId":"66666666-6666-6666-6666-666666666666","uuid":"a1","parentUuid":"s1","timestamp":"2026-06-05T11:00:01.000Z","version":"2.1.161","cwd":"/Users/me/proj","gitBranch":"main","isSidechain":false,"entrypoint":"cli","userType":"external","message":{"role":"assistant","content":[{"type":"thinking","thinking":"hidden","signature":"yy"},{"type":"text","text":"Answer with code"},{"type":"tool_use","id":"toolu_1","name":"Write","input":{"file_path":"/Users/me/proj/docs/spec.md","content":"# Spec\n\nbody of the spec"}}]}}
{"type":"user","sessionId":"66666666-6666-6666-6666-666666666666","uuid":"t1","parentUuid":"a1","timestamp":"2026-06-05T11:00:02.000Z","version":"2.1.161","cwd":"/Users/me/proj","gitBranch":"main","isSidechain":false,"toolUseResult":{"ok":true},"message":{"role":"user","content":[{"type":"tool_result","tool_use_id":"toolu_1","content":"File written"}]}}
{"type":"user","sessionId":"66666666-6666-6666-6666-666666666666","uuid":"u2","parentUuid":"a1","timestamp":"2026-06-05T11:00:03.000Z","version":"2.1.161","cwd":"/Users/me/proj","gitBranch":"main","isSidechain":false,"entrypoint":"cli","userType":"external","message":{"role":"user","content":"Here is a doc"}}
{"type":"attachment","sessionId":"66666666-6666-6666-6666-666666666666","uuid":"att1","parentUuid":"u2","timestamp":"2026-06-05T11:00:03.100Z","version":"2.1.161","cwd":"/Users/me/proj","gitBranch":"main","isSidechain":false,"attachment":{"type":"file","filename":"notes.md","displayPath":"notes.md","content":{"type":"text","file":{"filePath":"/Users/me/Desktop/notes.md","content":"# Attached\n\nuser supplied content","numLines":3,"startLine":1,"totalLines":3}}}}
{"type":"attachment","sessionId":"66666666-6666-6666-6666-666666666666","uuid":"att2","parentUuid":"att1","timestamp":"2026-06-05T11:00:03.200Z","version":"2.1.161","cwd":"/Users/me/proj","gitBranch":"main","isSidechain":false,"attachment":{"type":"file","filename":"diagram.png","displayPath":"diagram.png","content":{"type":"text","file":{"filePath":"/Users/me/Desktop/diagram.png","content":"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="}}}}
{"type":"assistant","sessionId":"66666666-6666-6666-6666-666666666666","uuid":"a2","parentUuid":"att1","timestamp":"2026-06-05T11:00:04.000Z","version":"2.1.161","cwd":"/Users/me/proj","gitBranch":"main","isSidechain":false,"entrypoint":"cli","userType":"external","message":{"role":"assistant","content":[{"type":"text","text":"Thanks"}]}}
{"type":"queue-operation","sessionId":"66666666-6666-6666-6666-666666666666","uuid":"qo1","parentUuid":"a2","timestamp":"2026-06-05T11:00:05.000Z","operation":"flush"}
{"type":"user","sessionId":"66666666-6666-6666-6666-666666666666","uuid":"u3","parentUuid":"a2","timestamp":"2026-06-05T11:00:06.000Z","message":{"role":"user","content":"truncat
```

> Note: the final line is deliberately incomplete (no closing braces, no newline) to simulate a session file mid-write. Save the file exactly as shown.

- [ ] **Step 3: Create `tests/fixtures/claude_code/forks.jsonl`**

`u1` has two assistant children (`a1`, `a2`) = a regenerated answer = a fork under a shared parent.

```jsonl
{"type":"user","sessionId":"77777777-7777-7777-7777-777777777777","uuid":"u1","parentUuid":null,"timestamp":"2026-06-05T12:00:00.000Z","version":"2.1.161","cwd":"/Users/me/proj","gitBranch":"main","isSidechain":false,"entrypoint":"cli","userType":"external","message":{"role":"user","content":"Question"}}
{"type":"assistant","sessionId":"77777777-7777-7777-7777-777777777777","uuid":"a1","parentUuid":"u1","timestamp":"2026-06-05T12:00:01.000Z","version":"2.1.161","cwd":"/Users/me/proj","gitBranch":"main","isSidechain":false,"entrypoint":"cli","userType":"external","message":{"role":"assistant","content":[{"type":"text","text":"Answer A"}]}}
{"type":"assistant","sessionId":"77777777-7777-7777-7777-777777777777","uuid":"a2","parentUuid":"u1","timestamp":"2026-06-05T12:00:02.000Z","version":"2.1.161","cwd":"/Users/me/proj","gitBranch":"main","isSidechain":false,"entrypoint":"cli","userType":"external","message":{"role":"assistant","content":[{"type":"text","text":"Answer B"}]}}
```

- [ ] **Step 4: Create `tests/fixtures/claude_code/subagents/agent-deadbeef.jsonl`**

A real-looking subagent transcript (`isSidechain:true`) that `detect` must reject by path.

```jsonl
{"type":"user","sessionId":"77777777-7777-7777-7777-777777777777","agentId":"deadbeef","uuid":"sg1","parentUuid":null,"timestamp":"2026-06-05T12:30:00.000Z","version":"2.1.161","cwd":"/Users/me/proj","gitBranch":"main","isSidechain":true,"message":{"role":"user","content":"Explore the repo"}}
{"type":"assistant","sessionId":"77777777-7777-7777-7777-777777777777","agentId":"deadbeef","uuid":"sg2","parentUuid":"sg1","timestamp":"2026-06-05T12:30:01.000Z","version":"2.1.161","cwd":"/Users/me/proj","gitBranch":"main","isSidechain":true,"message":{"role":"assistant","content":[{"type":"text","text":"Found three modules"}]}}
```

- [ ] **Step 5: Commit**

```bash
git add tests/fixtures/claude_code/
git commit -m "test(claude-code): synthetic JSONL fixtures (linear/messy/forks/subagent)"
```

---

## Task 2: Module skeleton — `detect` + registry

**Files:**
- Create: `spine/normalizer/claude_code.py`
- Modify: `spine/normalizer/__init__.py`
- Test: `tests/test_normalizer_claude_code.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/test_normalizer_claude_code.py`:

```python
# tests/test_normalizer_claude_code.py
from pathlib import Path

from spine.normalizer.claude_code import ClaudeCodeNormalizer
from spine.normalizer import NORMALIZERS

FIX = Path(__file__).parent / "fixtures" / "claude_code"


def _text(name):
    return (FIX / name).read_text(encoding="utf-8")


def test_registered_in_registry():
    assert "claude-code" in NORMALIZERS
    assert NORMALIZERS["claude-code"].source == "claude-code"


def test_detect_true_for_session_jsonl():
    assert ClaudeCodeNormalizer().detect(FIX / "linear.jsonl", _text("linear.jsonl"))


def test_detect_false_for_subagent_path():
    p = FIX / "subagents" / "agent-deadbeef.jsonl"
    assert not ClaudeCodeNormalizer().detect(p, p.read_text(encoding="utf-8"))


def test_detect_false_for_markdown():
    assert not ClaudeCodeNormalizer().detect(None, "# Some markdown\nbody")


def test_detect_false_for_unrelated_json():
    assert not ClaudeCodeNormalizer().detect(None, '{"foo": "bar"}')
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_normalizer_claude_code.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'spine.normalizer.claude_code'`.

- [ ] **Step 3: Create the module with `detect`**

Create `spine/normalizer/claude_code.py`:

```python
# spine/normalizer/claude_code.py
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from spine.schema import NormalizationError, RawEvent, compute_document_id

SOURCE = "claude-code"


def _first_json_line(text: str) -> dict | None:
    """Parse the first non-empty line as JSON; None on empty/invalid."""
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except (ValueError, TypeError):
            return None
        return d if isinstance(d, dict) else None
    return None


class ClaudeCodeNormalizer:
    source = SOURCE
    files_glob = "**/*.jsonl"  # recursive: finds <id>.jsonl under a project dir or the root

    def detect(self, path: Path | None, text: str) -> bool:
        # Subagent transcripts live in <id>/subagents/agent-*.jsonl — reject by path.
        if path is not None:
            if "subagents" in path.parts or path.name.startswith("agent-"):
                return False
        d = _first_json_line(text)
        if d is None:
            return False
        return ("sessionId" in d and "uuid" in d and "type" in d
                and ("message" in d or "isSidechain" in d))

    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]:
        raise NotImplementedError  # implemented in Task 3
```

- [ ] **Step 4: Register in the registry**

Modify `spine/normalizer/__init__.py` to:

```python
# spine/normalizer/__init__.py
from spine.normalizer.base import Normalizer
from spine.normalizer.chatgpt import ChatGPTNormalizer
from spine.normalizer.claude_code import ClaudeCodeNormalizer
from spine.normalizer.perplexity import PerplexityNormalizer

NORMALIZERS = {
    "perplexity": PerplexityNormalizer(),
    "chatgpt": ChatGPTNormalizer(),
    "claude-code": ClaudeCodeNormalizer(),
}

__all__ = ["Normalizer", "PerplexityNormalizer", "ChatGPTNormalizer",
           "ClaudeCodeNormalizer", "NORMALIZERS"]
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_normalizer_claude_code.py -q`
Expected: PASS (5 passed).

- [ ] **Step 6: Commit**

```bash
git add spine/normalizer/claude_code.py spine/normalizer/__init__.py tests/test_normalizer_claude_code.py
git commit -m "feat(claude-code): normalizer skeleton + detect + registry"
```

---

## Task 3: `parse` — linear conversation (text, threading, ts, document_id, meta)

**Files:**
- Modify: `spine/normalizer/claude_code.py`
- Test: `tests/test_normalizer_claude_code.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_normalizer_claude_code.py`:

```python
from spine.schema import compute_document_id

LINEAR_SID = "55555555-5555-5555-5555-555555555555"


def _parse(name):
    return list(ClaudeCodeNormalizer().parse(FIX / name, _text(name)))


def test_linear_role_and_content_sequence():
    evs = _parse("linear.jsonl")
    assert [e.role for e in evs] == ["user", "assistant", "user", "assistant"]
    # the thinking block on a1 is dropped; only the text survives
    assert [e.content for e in evs] == [
        "First question", "First answer", "Second question", "Second answer"]


def test_linear_key_and_parent_chain():
    evs = _parse("linear.jsonl")
    keys = [e.key for e in evs]
    assert keys == [f"{LINEAR_SID}:u1", f"{LINEAR_SID}:a1",
                    f"{LINEAR_SID}:u2", f"{LINEAR_SID}:a2"]
    assert [e.parent_key for e in evs] == [None] + keys[:-1]


def test_linear_document_id_anchored_on_session_id():
    evs = _parse("linear.jsonl")
    expected = compute_document_id("claude-code", LINEAR_SID)
    assert all(e.document_id == expected for e in evs)


def test_linear_timestamps_from_record_timestamp():
    evs = _parse("linear.jsonl")
    assert all(e.ts_source == "original" for e in evs)
    assert evs[0].ts == "2026-06-05T10:00:00.000Z"


def test_linear_meta_fields():
    evs = _parse("linear.jsonl")
    m = evs[1].meta  # a1
    assert m["sessionId"] == LINEAR_SID
    assert m["uuid"] == "a1"
    assert m["parentUuid"] == "u1"
    assert m["version"] == "2.1.161"
    assert m["cwd"] == "/Users/me/proj"
    assert m["gitBranch"] == "main"
    assert m["source_file"] == "linear.jsonl"
    assert m["record_type"] == "assistant"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_normalizer_claude_code.py -k linear -q`
Expected: FAIL — `NotImplementedError`.

- [ ] **Step 3: Implement `parse` (text-only kept records + nearest-kept threading)**

Replace the `parse` stub in `spine/normalizer/claude_code.py` and add the helpers above the class:

```python
def _text_from_content(content) -> str:
    """Human/assistant visible text. String content -> itself; list -> its text blocks
    joined (thinking/tool_use/tool_result blocks ignored). Anything else -> ''."""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [b.get("text", "") for b in content
                 if isinstance(b, dict) and b.get("type") == "text"]
        return "\n".join(p for p in parts if p).strip()
    return ""


def _base_meta(d: dict, source_file: str) -> dict:
    return {
        "sessionId": d.get("sessionId"),
        "uuid": d.get("uuid"),
        "parentUuid": d.get("parentUuid"),
        "version": d.get("version"),
        "cwd": d.get("cwd"),
        "gitBranch": d.get("gitBranch"),
        "isSidechain": d.get("isSidechain"),
        "entrypoint": d.get("entrypoint"),
        "source_file": source_file,
        "record_type": d.get("type"),
    }
```

Then the class method (this version handles `user`/`assistant` text only; artifacts and attachments are added in Tasks 6 & 7):

```python
    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]:
        source_file = path.name if path is not None else ""
        records: list[dict] = []
        by_uuid: dict[str, dict] = {}
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except (ValueError, TypeError):
                continue  # skip a malformed line (partial last line / version drift)
            if not isinstance(d, dict):
                continue
            records.append(d)
            u = d.get("uuid")
            if isinstance(u, str):
                by_uuid[u] = d

        session_id = next((r.get("sessionId") for r in records
                           if isinstance(r.get("sessionId"), str)), None)
        if not session_id:
            raise NormalizationError("claude-code session missing sessionId")
        document_id = compute_document_id(SOURCE, session_id)

        child_anchor: dict[str, str] = {}  # uuid -> key that descendants attach to

        def nearest_kept(parent_uuid) -> str | None:
            p = parent_uuid
            while isinstance(p, str):
                if p in child_anchor:
                    return child_anchor[p]
                rec = by_uuid.get(p)
                p = rec.get("parentUuid") if rec else None
            return None

        for d in records:
            u = d.get("uuid")
            if not isinstance(u, str):
                continue
            emitted = self._emit(d)  # list of (sub_key, role, content, extra_meta)
            if not emitted:
                continue
            ts = d.get("timestamp")
            ts_source = "original" if isinstance(ts, str) and ts else "ingest"
            base = _base_meta(d, source_file)
            prev_key = nearest_kept(d.get("parentUuid"))
            first_key = None
            for sub_key, role, content, extra in emitted:
                key = f"{session_id}:{u}{sub_key}"
                yield RawEvent(
                    source=SOURCE,
                    document_id=document_id,
                    role=role,
                    content=content,
                    ts=ts if ts_source == "original" else None,
                    ts_source=ts_source,
                    meta={**base, **extra},
                    key=key,
                    parent_key=prev_key,
                )
                if first_key is None:
                    first_key = key
                prev_key = key
            child_anchor[u] = first_key

    def _emit(self, d: dict):
        """(sub_key, role, content, extra_meta) per emitted event for this record.
        Artifacts (Task 6) and attachments (Task 7) extend this."""
        t = d.get("type")
        msg = d.get("message") or {}
        out = []
        if t in ("user", "assistant"):
            text = _text_from_content(msg.get("content"))
            if text:
                out.append(("", msg.get("role") or t, text, {}))
        return out
```

> Note on `ts`: Claude timestamps are ISO-8601 with a trailing `Z` (e.g. `2026-06-05T10:00:00.000Z`). `validate_event` calls `datetime.fromisoformat`, which accepts `Z` on Python 3.11+. The raw string is preserved as provenance.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_normalizer_claude_code.py -k linear -q`
Expected: PASS (5 passed).

- [ ] **Step 5: Commit**

```bash
git add spine/normalizer/claude_code.py tests/test_normalizer_claude_code.py
git commit -m "feat(claude-code): parse linear conversation (text, threading, ts, meta)"
```

---

## Task 4: `parse` — drop rules, nearest-kept relink, drift tolerance

**Files:**
- Test: `tests/test_normalizer_claude_code.py`

No implementation change is expected — the Task 3 code already drops `thinking`/`tool_use`/`tool_result`/`system`/unknown types (they yield no text) and relinks via `nearest_kept`. These tests lock that behavior in against the `messy.jsonl` fixture. (Artifact `a1:art:0` and attachment `att1` events also exist after Tasks 6–7; these tests assert on the *conversational* nodes only, so they pass at this task and keep passing later.)

- [ ] **Step 1: Write the tests**

Append to `tests/test_normalizer_claude_code.py`:

```python
MESSY_SID = "66666666-6666-6666-6666-666666666666"


def test_messy_drops_thinking_system_toolresult_and_unknown():
    evs = _parse("messy.jsonl")
    kept_uuids = {e.meta["uuid"] for e in evs}
    # s1 (system), t1 (tool_result user), qo1 (queue-operation) never produce events
    assert "s1" not in kept_uuids
    assert "t1" not in kept_uuids
    assert "qo1" not in kept_uuids


def test_messy_assistant_text_excludes_thinking_and_tooluse():
    evs = _parse("messy.jsonl")
    a1 = next(e for e in evs if e.meta["uuid"] == "a1" and not e.meta.get("artifact"))
    assert a1.content == "Answer with code"


def test_messy_relinks_assistant_across_dropped_system():
    evs = _parse("messy.jsonl")
    a1 = next(e for e in evs if e.meta["uuid"] == "a1" and not e.meta.get("artifact"))
    # a1.parentUuid is s1 (dropped); it relinks to the nearest kept ancestor u1
    assert a1.parent_key == f"{MESSY_SID}:u1"


def test_messy_partial_last_line_is_skipped():
    evs = _parse("messy.jsonl")
    assert all(e.meta["uuid"] != "u3" for e in evs)
    assert all("truncat" not in e.content for e in evs)
```

- [ ] **Step 2: Run tests to verify they pass (no impl needed)**

Run: `python3 -m pytest tests/test_normalizer_claude_code.py -k messy -q`
Expected: PASS for these four. (Other `messy` tests for artifact/attachment come in Tasks 6–7.)

- [ ] **Step 3: Commit**

```bash
git add tests/test_normalizer_claude_code.py
git commit -m "test(claude-code): drop rules, nearest-kept relink, drift tolerance"
```

---

## Task 5: End-to-end forks — every-fork-wins via `build_events`

**Files:**
- Create: `tests/test_ingest_claude_code.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/test_ingest_claude_code.py`:

```python
# tests/test_ingest_claude_code.py
from collections import Counter
from pathlib import Path

from spine.normalizer.claude_code import ClaudeCodeNormalizer
from spine.cli import main
from spine.ingest import build_events, ingest_path
from spine.log import EventLog
from spine.schema import compute_document_id
from spine.sink.branches import enumerate_branches

FIX = Path(__file__).parent / "fixtures" / "claude_code"
ING = "2026-06-10T00:00:00+00:00"
FORKS_SID = "77777777-7777-7777-7777-777777777777"
DOC_FORKS = compute_document_id("claude-code", FORKS_SID)


def _events(name):
    text = (FIX / name).read_text(encoding="utf-8")
    raws = ClaudeCodeNormalizer().parse(FIX / name, text)
    return build_events(raws, ING)


def test_forks_one_document_two_branches():
    evs = _events("forks.jsonl")
    assert {e.document_id for e in evs} == {DOC_FORKS}
    roots = [e for e in evs if e.prev_id is None]
    assert len(roots) == 1                                  # single user root
    by_prev = Counter(e.prev_id for e in evs if e.prev_id is not None)
    assert max(by_prev.values()) == 2                       # u1 has two assistant children


def test_forks_enumerate_two_branches():
    evs = _events("forks.jsonl")
    branches = enumerate_branches(evs)
    assert len(branches) == 2
    assert {b.turns[-1].content for b in branches} == {"Answer A", "Answer B"}
```

- [ ] **Step 2: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_ingest_claude_code.py -k forks -q`
Expected: PASS (2 passed) — the Task 3 parser already produces the fork structure.

- [ ] **Step 3: Commit**

```bash
git add tests/test_ingest_claude_code.py
git commit -m "test(claude-code): forks -> every-fork-wins branches (e2e)"
```

---

## Task 6: `.md` Write artifacts as assistant events

**Files:**
- Modify: `spine/normalizer/claude_code.py`
- Test: `tests/test_normalizer_claude_code.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_normalizer_claude_code.py`:

```python
def test_messy_write_md_becomes_artifact_event():
    evs = _parse("messy.jsonl")
    art = next(e for e in evs if e.meta.get("artifact"))
    assert art.role == "assistant"
    assert art.content == "# Spec\n\nbody of the spec"
    assert art.meta["tool"] == "Write"
    assert art.meta["file_path"] == "/Users/me/proj/docs/spec.md"


def test_messy_artifact_threads_after_its_assistant_event():
    evs = _parse("messy.jsonl")
    a1_main = next(e for e in evs if e.meta["uuid"] == "a1" and not e.meta.get("artifact"))
    art = next(e for e in evs if e.meta.get("artifact"))
    assert art.key == f"{MESSY_SID}:a1:art:0"
    assert art.parent_key == a1_main.key          # artifact hangs off its own assistant turn


def test_messy_followup_user_threads_to_assistant_not_artifact():
    evs = _parse("messy.jsonl")
    a1_main = next(e for e in evs if e.meta["uuid"] == "a1" and not e.meta.get("artifact"))
    u2 = next(e for e in evs if e.meta["uuid"] == "u2")
    assert u2.parent_key == a1_main.key           # descendants attach to the main turn
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_normalizer_claude_code.py -k "artifact or followup_user" -q`
Expected: FAIL — no event has `meta["artifact"]`.

- [ ] **Step 3: Implement artifact extraction**

Add the helper above the class in `spine/normalizer/claude_code.py`:

```python
_ARTIFACT_EXTS = (".md",)


def _write_artifacts(content) -> list[tuple[str, str]]:
    """(file_path, markdown) for each Write tool_use producing an artifact extension."""
    out = []
    if not isinstance(content, list):
        return out
    for b in content:
        if not isinstance(b, dict) or b.get("type") != "tool_use" or b.get("name") != "Write":
            continue
        inp = b.get("input") or {}
        fp = inp.get("file_path")
        md = inp.get("content")
        if (isinstance(fp, str) and fp.lower().endswith(_ARTIFACT_EXTS)
                and isinstance(md, str) and md.strip()):
            out.append((fp, md))
    return out
```

Extend `_emit` so an assistant record also yields its artifacts after the main text event:

```python
    def _emit(self, d: dict):
        t = d.get("type")
        msg = d.get("message") or {}
        out = []
        if t in ("user", "assistant"):
            text = _text_from_content(msg.get("content"))
            if text:
                out.append(("", msg.get("role") or t, text, {}))
        if t == "assistant":
            for n, (fp, md) in enumerate(_write_artifacts(msg.get("content"))):
                out.append((f":art:{n}", "assistant", md,
                            {"artifact": True, "tool": "Write", "file_path": fp}))
        return out
```

> The main event's `sub_key` is `""` (key = `{sid}:{uuid}`); artifacts use `:art:{n}` (key = `{sid}:{uuid}:art:{n}`). Because `parse` chains `prev_key` through the emitted list, the first artifact hangs off the main event (or, for a text-less tool-only turn, off the nearest-kept ancestor), and `child_anchor[uuid]` is the main event's key — so descendants attach to the conversational turn, not the artifact.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_normalizer_claude_code.py -k "artifact or followup_user" -q`
Expected: PASS (3 passed).

- [ ] **Step 5: Commit**

```bash
git add spine/normalizer/claude_code.py tests/test_normalizer_claude_code.py
git commit -m "feat(claude-code): .md Write tool_use -> assistant artifact events"
```

---

## Task 7: `attachment type:file` (role=user) + image/binary guard

**Files:**
- Modify: `spine/normalizer/claude_code.py`
- Test: `tests/test_normalizer_claude_code.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_normalizer_claude_code.py`:

```python
def test_messy_file_attachment_becomes_user_event():
    evs = _parse("messy.jsonl")
    att = next(e for e in evs if e.meta.get("attachment"))
    assert att.role == "user"
    assert att.content == "# Attached\n\nuser supplied content"
    assert att.meta["filename"] == "notes.md"
    assert att.meta["file_path"] == "/Users/me/Desktop/notes.md"
    assert att.key == f"{MESSY_SID}:att1"
    assert att.parent_key == f"{MESSY_SID}:u2"


def test_messy_image_attachment_is_dropped_by_guard():
    evs = _parse("messy.jsonl")
    # att2 is a .png with a base64 payload -> no event, content never leaks
    assert all(e.meta["uuid"] != "att2" for e in evs)
    assert all("iVBORw0KGgo" not in e.content for e in evs)


def test_attachment_guard_unit():
    from spine.normalizer.claude_code import _attachment_text
    ok = {"type": "file", "filename": "a.md",
          "content": {"type": "text", "file": {"filePath": "/x/a.md", "content": "hello"}}}
    assert _attachment_text(ok) == ("/x/a.md", "hello")
    png = {"type": "file", "filename": "a.png",
           "content": {"type": "text", "file": {"filePath": "/x/a.png", "content": "data"}}}
    assert _attachment_text(png) is None                       # extension blocklist
    nul = {"type": "file", "filename": "a.bin",
           "content": {"type": "text", "file": {"filePath": "/x/a.bin", "content": "a\x00b"}}}
    assert _attachment_text(nul) is None                       # NUL sniff
    b64 = {"type": "file", "filename": "noext",
           "content": {"type": "text", "file": {"filePath": "/x/noext",
                                                "content": "QUJD" * 1000}}}
    assert _attachment_text(b64) is None                       # whitespace-free sniff
    assert _attachment_text({"type": "image"}) is None         # not a file
    assert _attachment_text({"type": "file", "content": 123}) is None  # weird shape
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_normalizer_claude_code.py -k "attachment or guard" -q`
Expected: FAIL — `_attachment_text` does not exist / no attachment events.

- [ ] **Step 3: Implement the guard + extend `_emit`**

Add the helpers above the class in `spine/normalizer/claude_code.py`:

```python
_BINARY_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico",
    ".pdf", ".zip", ".gz", ".tar", ".tgz", ".bz2", ".7z",
    ".mp4", ".mov", ".mp3", ".wav", ".avi", ".bin", ".exe", ".dylib", ".so",
    ".woff", ".woff2", ".ttf", ".otf",
}


def _looks_binary(s: str) -> bool:
    """Cheap binary/base64 sniff: a NUL byte, or long text with ~no whitespace."""
    if "\x00" in s:
        return True
    if len(s) >= 2000:
        sample = s[:4000]
        ws = sum(1 for c in sample if c.isspace())
        if ws < len(sample) * 0.005:
            return True
    return False


def _ext(path: str) -> str:
    base = path.rsplit("/", 1)[-1]
    return ("." + base.rsplit(".", 1)[-1].lower()) if "." in base else ""


def _attachment_text(att) -> tuple[str, str] | None:
    """Extract (file_path, text) from a `type:file` attachment, or None if not usable
    text. Three-layer guard: try-exemption, extension blocklist, content sniff."""
    try:
        if not isinstance(att, dict) or att.get("type") != "file":
            return None
        content = att.get("content")
        if isinstance(content, dict) and isinstance(content.get("file"), dict):
            fobj = content["file"]
            file_path = fobj.get("filePath") or att.get("filename") or ""
            text = fobj.get("content")
        elif isinstance(content, str):
            file_path = att.get("filename") or att.get("displayPath") or ""
            text = content
        else:
            return None
        if not isinstance(text, str) or not text.strip():
            return None
        if _ext(file_path) in _BINARY_EXTS:
            return None
        if _looks_binary(text):
            return None
        return file_path, text
    except Exception:
        return None
```

Extend `_emit` to handle `attachment` records:

```python
    def _emit(self, d: dict):
        t = d.get("type")
        msg = d.get("message") or {}
        out = []
        if t in ("user", "assistant"):
            text = _text_from_content(msg.get("content"))
            if text:
                out.append(("", msg.get("role") or t, text, {}))
        if t == "assistant":
            for n, (fp, md) in enumerate(_write_artifacts(msg.get("content"))):
                out.append((f":art:{n}", "assistant", md,
                            {"artifact": True, "tool": "Write", "file_path": fp}))
        if t == "attachment":
            got = _attachment_text(d.get("attachment"))
            if got:
                fp, atext = got
                filename = (d.get("attachment") or {}).get("filename")
                out.append(("", "user", atext,
                            {"attachment": True, "file_path": fp, "filename": filename}))
        return out
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_normalizer_claude_code.py -k "attachment or guard" -q`
Expected: PASS (3 passed).

- [ ] **Step 5: Run the full normalizer + ingest suites**

Run: `python3 -m pytest tests/test_normalizer_claude_code.py tests/test_ingest_claude_code.py -q`
Expected: PASS (all green).

- [ ] **Step 6: Commit**

```bash
git add spine/normalizer/claude_code.py tests/test_normalizer_claude_code.py
git commit -m "feat(claude-code): file attachments as user events + image/binary guard"
```

---

## Task 8: Discovery + idempotency end-to-end (glob, subagent rejection, CLI)

**Files:**
- Test: `tests/test_ingest_claude_code.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_ingest_claude_code.py`:

```python
def test_dir_ingest_finds_sessions_and_rejects_subagents(tmp_path):
    log = EventLog(tmp_path / "t.db")
    summary = ingest_path(FIX, source="claude-code", log=log, now=ING)
    # linear.jsonl, messy.jsonl, forks.jsonl are accepted; subagents/agent-*.jsonl rejected
    assert summary.n_files == 4
    assert summary.n_rejected == 1
    assert any("subagents" in path or "agent-" in path for path, _ in summary.rejected)
    assert summary.n_new > 0
    log.close()


def test_reingest_is_noop(tmp_path):
    log = EventLog(tmp_path / "t.db")
    s1 = ingest_path(FIX / "linear.jsonl", source="claude-code", log=log, now=ING)
    s2 = ingest_path(FIX / "linear.jsonl", source="claude-code", log=log, now=ING)
    assert s1.n_new == 4 and s2.n_new == 0
    log.close()


def test_cli_ingest_then_stats(tmp_path, capsys):
    db = tmp_path / "db"
    rc = main(["ingest", str(FIX / "linear.jsonl"), "--source", "claude-code", "--db", str(db)])
    assert rc == 0
    assert "n_new=4" in capsys.readouterr().out
    rc = main(["stats", "--db", str(db)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "count=4" in out and "claude-code" in out
```

- [ ] **Step 2: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_ingest_claude_code.py -q`
Expected: PASS — discovery, rejection, idempotency, and CLI all work with the existing engine.

> If `test_dir_ingest_finds_sessions_and_rejects_subagents` reports a different `n_files`, confirm no stray `.jsonl` exists under `tests/fixtures/claude_code/` beyond the four created in Task 1.

- [ ] **Step 3: Commit**

```bash
git add tests/test_ingest_claude_code.py
git commit -m "test(claude-code): dir discovery, subagent rejection, idempotency, CLI"
```

---

## Task 9: Wiring docs (config example + extending + STATE)

**Files:**
- Modify: `spine.toml.example`
- Modify: `docs/extending.md`
- Modify: `docs/STATE.md`

- [ ] **Step 1: Add a `[[knowledge]]` entry to `spine.toml.example`**

After the `chatgpt` entry, insert:

```toml
[[knowledge]]
path   = "/Users/me/.claude/projects"     # a project folder, or the whole projects root
format = "claude-code"                     # main session <id>.jsonl; subagents skipped
```

Also update the discovery-glob comment near the top to mention the new format:

```toml
# A folder is scanned by the format's discovery glob (perplexity: *.md,
# chatgpt: conversations.json, claude-code: **/*.jsonl).
```

- [ ] **Step 2: Add `claude-code` to the `NORMALIZERS` example in `docs/extending.md`**

Find the line (around `docs/extending.md:45`):

```python
NORMALIZERS = {"perplexity": PerplexityNormalizer(), "yourformat": YourNormalizer()}
```

Leave that illustrative line as-is (it shows the *pattern*), but add one sentence after the numbered steps in the "Adding a Normalizer" section:

```markdown
> Real example of a JSONL, line-per-record source with defensive parsing and a
> `**/*.jsonl` discovery glob: `spine/normalizer/claude_code.py` (Claude Code sessions).
```

- [ ] **Step 3: Add the done-block to `docs/STATE.md`**

Under the section listing completed normalizers (after the ChatGPT block), add:

```markdown
**Claude-Code-Normalizer (Bulk-Import) — ✅ ABGESCHLOSSEN (2026-06-10):**
- ✅ **Dritter Normalizer.** `spine/normalizer/claude_code.py` liest Claude-Code-Session-JSONL
  (`~/.claude/projects/<encoded>/<id>.jsonl`) als **conversation-only** Events + generierte
  `.md`-Artefakte. Threading via nächstem behaltenem `parentUuid`-Vorfahr; Anker = `sessionId`.
- ✅ **Empirisch fundiert** (597 reale Sessions, v2.1.119–2.1.165): separate Subagent-Dateien
  (per `detect` abgewiesen), keine `summary`-Records, kein Offset-Tailing.
- ✅ **conversation-only:** User-Prompts + Assistant-Text; `thinking`/`tool_use`/`tool_result`/
  System raus (kein Secret-Scan nötig). `.md`-`Write` → Artefakt-Event. `attachment type:file`
  → User-Event mit dreischichtigem Bild-/Binär-Guard. Pastes implizit über den User-String.
- ✅ Defensiv: unbekannte `type`s + partielle letzte Zeile toleriert; Forks = every-fork-wins.

Code: `spine/normalizer/claude_code.py` + `__init__`-Registry + `tests/fixtures/claude_code/` +
`tests/test_normalizer_claude_code.py` + `tests/test_ingest_claude_code.py`. Spec:
`docs/superpowers/specs/2026-06-10-claude-code-normalizer-design.md`. Plan:
`docs/superpowers/plans/2026-06-10-claude-code-normalizer.md`.
```

- [ ] **Step 4: Run the full suite**

Run: `python3 -m pytest -q`
Expected: PASS — 130 baseline + the new tests, all green.

- [ ] **Step 5: Commit**

```bash
git add spine.toml.example docs/extending.md docs/STATE.md
git commit -m "docs(claude-code): config example, extending pointer, STATE done-block"
```

---

## Task 10: Ground-truth verification (local, NEVER committed)

**Files:** none committed. Verifies against real sessions, per the spec's discipline.

- [ ] **Step 1: Run the normalizer over real sessions and assert no crashes**

Run this one-off probe (reads real data read-only; writes nothing to the repo):

```bash
python3 - <<'PY'
import glob, os
from spine.normalizer.claude_code import ClaudeCodeNormalizer
from spine.ingest import build_events

nz = ClaudeCodeNormalizer()
base = os.path.expanduser("~/.claude/projects")
files = [f for f in glob.glob(base + "/**/*.jsonl", recursive=True) if "subagents" not in f]
ok = crashes = ev_total = art = att = 0
from pathlib import Path
for f in files:
    text = Path(f).read_text(encoding="utf-8", errors="replace")
    if not nz.detect(Path(f), text):
        continue
    try:
        evs = build_events(nz.parse(Path(f), text), "2026-06-10T00:00:00+00:00")
        ok += 1; ev_total += len(evs)
        art += sum(1 for e in evs if e.meta.get("artifact"))
        att += sum(1 for e in evs if e.meta.get("attachment"))
    except Exception as e:
        crashes += 1
        print("CRASH", f, type(e).__name__, e)
print(f"files_ok={ok} crashes={crashes} events={ev_total} artifacts={art} attachments={att}")
# also confirm subagent files are rejected by detect
sub = [f for f in glob.glob(base + "/**/*.jsonl", recursive=True) if "subagents" in f]
rejected = sum(1 for f in sub if not nz.detect(Path(f), Path(f).read_text(encoding="utf-8", errors="replace")))
print(f"subagent_files={len(sub)} rejected_by_detect={rejected}")
PY
```

Expected: `crashes=0`, a plausible `events=` count, `artifacts>0`, and `rejected_by_detect == subagent_files`.

- [ ] **Step 2: Record the verification note in the spec**

Add a short "**Verifikations-Ergebnis (2026-06-10, ground truth)**" paragraph to `docs/superpowers/specs/2026-06-10-claude-code-normalizer-design.md` §7 with the printed counts (mirroring the ChatGPT spec's note). Commit:

```bash
git add docs/superpowers/specs/2026-06-10-claude-code-normalizer-design.md
git commit -m "docs(spec): claude-code ground-truth verification note"
```

- [ ] **Step 3: Confirm no real data was committed**

Run: `git status --porcelain && git ls-files | grep -E "examples/-Users-" || echo "clean: no real sessions tracked"`
Expected: working tree clean; `clean: no real sessions tracked`.

---

## Self-Review (completed during planning)

- **Spec coverage:** §2 findings → fixtures + drift test (T1/T4); §3.1 conversation-only → T3/T4; §3.2 thinking drop → T3/T4; §3.3 artifacts → T6; §3.4 subagents out → T2 detect + T8 rejection; §3.5 attachments + guard → T7; §3.6 sessionId anchor → T3; §4 threading/nearest-kept → T3/T4/T6; §6 detect+glob → T2/T8; §7 fixtures + ground truth → T1/T10; §8 out-of-scope → nothing built for it (correct). No gaps.
- **Placeholder scan:** every code/test step shows full code; commands have expected output. None found.
- **Type consistency:** helpers `_text_from_content`, `_base_meta`, `_write_artifacts`, `_attachment_text`, `_looks_binary`, `_ext`, `_first_json_line`; `_emit` returns `(sub_key, role, content, extra)` consistently across T3/T6/T7; keys `{sid}:{uuid}` (main) / `{sid}:{uuid}:art:{n}` (artifact) used identically in impl and tests. Consistent.
