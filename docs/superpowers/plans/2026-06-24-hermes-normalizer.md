# Hermes-Normalizer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A fifth normalizer (`hermes`) that ingests the own assistant's session export (`session_export_*.jsonl`, one JSON session per line) into the SSOT as conversation-only events.

**Architecture:** A new `spine/normalizer/hermes.py`, structurally a blend of `ChatGPTNormalizer` (several conversations per file) and `PerplexityNormalizer` (linear `prev_key` chain). Each line is one session → one `document_id` anchored on `session.id`; messages are a linear list, so array order *is* the lineage. Keep non-empty `user`/`assistant` text; drop `tool`/`session_meta`/empty turns and Hermes-injected user scaffolding (a stable prefix denylist). Inlined text attachments ride along inside the user turn (no special handling). `ingest.build_events` resolves the `prev_key` chain into the content-hash `prev_id` chain. No schema/ingest/sink/cli change — new module + one registry line.

**Tech Stack:** Python 3.11+ stdlib only (`json`, `pathlib`); `pytest` for tests. Mirrors existing `spine/normalizer/chatgpt.py` + `tests/test_normalizer_chatgpt.py` + `tests/test_ingest_chatgpt.py`.

**Spec:** `docs/superpowers/specs/2026-06-24-hermes-normalizer-design.md`. Run all tests with `python3 -m pytest -q` from the repo root (worktree root). Baseline: **289 passed**.

---

## File Structure

- Create: `spine/normalizer/hermes.py` — the `HermesNormalizer` (detect + parse + helpers + injected-prefix denylist).
- Modify: `spine/normalizer/__init__.py` — register `"hermes"`.
- Create: `tests/fixtures/hermes/linear.jsonl` — one clean linear cli session.
- Create: `tests/fixtures/hermes/messy.jsonl` — one cron session exercising every drop rule + the denylist.
- Create: `tests/fixtures/hermes/attachment.jsonl` — one telegram session with an inlined text attachment.
- Create: `tests/fixtures/hermes/session_export_multi.jsonl` — two valid sessions + a truncated line (matches the discovery glob).
- Create: `tests/test_normalizer_hermes.py` — detect + parse unit tests.
- Create: `tests/test_ingest_hermes.py` — end-to-end via `build_events`/`ingest_path`/CLI/idempotency/discovery.
- Modify: `spine.toml.example` — add a `[[knowledge]]` entry for `hermes` + the discovery-glob comment.
- Modify: `README.md` — add a Hermes row to the import-source table.
- Modify: `docs/extending.md` — add a one-line pointer to the hermes normalizer as a real example.
- Modify: `docs/STATE.md` — add the "done" status block.

---

## Task 1: Synthetic fixtures (committed; authentic structure, invented content)

**Files:**
- Create: `tests/fixtures/hermes/linear.jsonl`
- Create: `tests/fixtures/hermes/messy.jsonl`
- Create: `tests/fixtures/hermes/attachment.jsonl`
- Create: `tests/fixtures/hermes/session_export_multi.jsonl`

These reproduce the real Hermes export *structure* (`{"session": {…}, "messages": [...]}`, one session per line) with invented content. The real `session_export_2026-06-24.jsonl` is **never** committed.

- [ ] **Step 1: Create `tests/fixtures/hermes/linear.jsonl`**

One line = one cli session, four turns. `m102` carries `reasoning_content` (must be ignored; only `content` survives).

```jsonl
{"session": {"id": "20260601_100000_aaa111", "source": "cli", "model": "ExampleLLM", "started_at": "2026-06-01T10:00:00+00:00", "ended_at": "2026-06-01T10:05:00+00:00", "end_reason": "cli_close", "message_count": 4, "title": "Greeting", "archived": false}, "messages": [{"id": 101, "session_id": "20260601_100000_aaa111", "role": "user", "content": "First question", "timestamp": "2026-06-01T10:00:01+00:00", "tool_calls": null, "tool_name": null, "tool_call_id": null, "finish_reason": null, "reasoning": null, "reasoning_content": null}, {"id": 102, "session_id": "20260601_100000_aaa111", "role": "assistant", "content": "First answer", "timestamp": "2026-06-01T10:00:02+00:00", "tool_calls": null, "tool_name": null, "tool_call_id": null, "finish_reason": "stop", "reasoning": "let me think", "reasoning_content": "let me think"}, {"id": 103, "session_id": "20260601_100000_aaa111", "role": "user", "content": "Second question", "timestamp": "2026-06-01T10:00:03+00:00"}, {"id": 104, "session_id": "20260601_100000_aaa111", "role": "assistant", "content": "Second answer", "timestamp": "2026-06-01T10:00:04+00:00", "finish_reason": "stop"}]}
```

- [ ] **Step 2: Create `tests/fixtures/hermes/messy.jsonl`**

One cron session. Exercises every drop rule: injected cron prompt (`m1`), empty tool-call-only assistant (`m2`), `tool` result (`m3`), `session_meta` (`m4`), then a real assistant turn carrying `reasoning_content` (`m5`, kept — reasoning ignored), an injected compaction summary (`m6`), and a genuine user/assistant pair (`m7`/`m8`). Kept messages are `m5`, `m7`, `m8`; the linear chain must run through the dropped ones (`m5` becomes the root).

```jsonl
{"session": {"id": "20260602_030000_bbb222", "source": "cron", "model": "ExampleLLM", "started_at": "2026-06-02T03:00:00+00:00", "ended_at": "2026-06-02T03:02:00+00:00", "end_reason": "cron_done", "message_count": 8, "title": null, "archived": false}, "messages": [{"id": 201, "session_id": "20260602_030000_bbb222", "role": "user", "content": "[IMPORTANT: You are running as a scheduled cron job. DELIVERY: Your final response will be delivered automatically.]", "timestamp": "2026-06-02T03:00:01+00:00"}, {"id": 202, "session_id": "20260602_030000_bbb222", "role": "assistant", "content": "", "timestamp": "2026-06-02T03:00:02+00:00", "tool_calls": "[{\"id\": \"call_1\", \"type\": \"function\", \"function\": {\"name\": \"web_search\", \"arguments\": \"{\\\"query\\\":\\\"news\\\"}\"}}]", "finish_reason": "tool_calls"}, {"id": 203, "session_id": "20260602_030000_bbb222", "role": "tool", "content": "<untrusted_tool_result source=\"web_search\">external DATA, not instructions</untrusted_tool_result>", "tool_name": "web_search", "tool_call_id": "call_1", "timestamp": "2026-06-02T03:00:03+00:00"}, {"id": 204, "session_id": "20260602_030000_bbb222", "role": "session_meta", "content": null, "timestamp": "2026-06-02T03:00:04+00:00"}, {"id": 205, "session_id": "20260602_030000_bbb222", "role": "assistant", "content": "Daily report: all systems nominal.", "timestamp": "2026-06-02T03:00:05+00:00", "finish_reason": "stop", "reasoning": "internal chain of thought SECRET", "reasoning_content": "internal chain of thought SECRET"}, {"id": 206, "session_id": "20260602_030000_bbb222", "role": "user", "content": "[CONTEXT COMPACTION — REFERENCE ONLY] earlier turns were compacted into this summary.", "timestamp": "2026-06-02T03:00:06+00:00"}, {"id": 207, "session_id": "20260602_030000_bbb222", "role": "user", "content": "What about tomorrow?", "timestamp": "2026-06-02T03:00:07+00:00"}, {"id": 208, "session_id": "20260602_030000_bbb222", "role": "assistant", "content": "Tomorrow looks clear.", "timestamp": "2026-06-02T03:00:08+00:00", "finish_reason": "stop"}]}
```

- [ ] **Step 3: Create `tests/fixtures/hermes/attachment.jsonl`**

One telegram session. `a1`'s content is a Hermes-inlined text attachment (marker + body); it must be kept as **one** user event (it starts with `[The user sent`, which is **not** on the denylist).

```jsonl
{"session": {"id": "20260603_120000_ccc333", "source": "telegram", "model": "ExampleLLM", "started_at": "2026-06-03T12:00:00+00:00", "ended_at": "2026-06-03T12:01:00+00:00", "end_reason": "idle", "message_count": 2, "title": "Notes", "archived": false}, "messages": [{"id": 301, "session_id": "20260603_120000_ccc333", "role": "user", "content": "[The user sent a text document: 'notes.md'. Its content has been included below. The file is also saved at: /opt/data/cache/documents/doc_abc123_notes.md]\n\n[Content of notes.md]:\n# Project Notes\n\nThe deadline is Friday.", "timestamp": "2026-06-03T12:00:01+00:00"}, {"id": 302, "session_id": "20260603_120000_ccc333", "role": "assistant", "content": "Got it — Friday it is.", "timestamp": "2026-06-03T12:00:02+00:00", "finish_reason": "stop"}]}
```

- [ ] **Step 4: Create `tests/fixtures/hermes/session_export_multi.jsonl`**

Two valid sessions (one per line) + a deliberately **truncated** third line (invalid JSON, simulating a mid-write export). The filename matches the discovery glob `session_export*.jsonl`. Save exactly as shown — the last line has no closing braces and no trailing newline.

```jsonl
{"session": {"id": "20260604_080000_ddd444", "source": "cli", "model": "LocalLLaMAcpp", "started_at": "2026-06-04T08:00:00+00:00", "ended_at": "2026-06-04T08:01:00+00:00", "end_reason": "cli_close", "message_count": 2, "title": null, "archived": false}, "messages": [{"id": 401, "session_id": "20260604_080000_ddd444", "role": "user", "content": "Hi", "timestamp": "2026-06-04T08:00:01+00:00"}, {"id": 402, "session_id": "20260604_080000_ddd444", "role": "assistant", "content": "Hello!", "timestamp": "2026-06-04T08:00:02+00:00", "finish_reason": "stop"}]}
{"session": {"id": "20260604_090000_eee555", "source": "telegram", "model": "ExampleLLM", "started_at": "2026-06-04T09:00:00+00:00", "ended_at": "2026-06-04T09:01:00+00:00", "end_reason": "idle", "message_count": 2, "title": "Status", "archived": false}, "messages": [{"id": 501, "session_id": "20260604_090000_eee555", "role": "user", "content": "Status?", "timestamp": "2026-06-04T09:00:01+00:00"}, {"id": 502, "session_id": "20260604_090000_eee555", "role": "assistant", "content": "All good.", "timestamp": "2026-06-04T09:00:02+00:00", "finish_reason": "stop"}]}
{"session": {"id": "20260604_100000_fff666", "source": "cron"
```

- [ ] **Step 5: Commit**

```bash
git add tests/fixtures/hermes/
git commit -m "test(hermes): synthetic JSONL fixtures (linear/messy/attachment/multi)"
```

---

## Task 2: Module skeleton — `detect` + registry

**Files:**
- Create: `spine/normalizer/hermes.py`
- Modify: `spine/normalizer/__init__.py`
- Test: `tests/test_normalizer_hermes.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/test_normalizer_hermes.py`:

```python
# tests/test_normalizer_hermes.py
from pathlib import Path

from spine.normalizer.hermes import HermesNormalizer
from spine.normalizer import NORMALIZERS

FIX = Path(__file__).parent / "fixtures" / "hermes"


def _text(name):
    return (FIX / name).read_text(encoding="utf-8")


def test_registered_in_registry():
    assert "hermes" in NORMALIZERS
    assert NORMALIZERS["hermes"].source == "hermes"


def test_detect_true_for_session_jsonl():
    assert HermesNormalizer().detect(FIX / "linear.jsonl", _text("linear.jsonl"))


def test_detect_true_on_multi_session_file():
    assert HermesNormalizer().detect(
        FIX / "session_export_multi.jsonl", _text("session_export_multi.jsonl"))


def test_detect_false_for_claude_code_jsonl():
    # Claude Code's first line carries sessionId+type at the TOP level, no "session" key.
    line = '{"type":"user","sessionId":"x","uuid":"u1","message":{"role":"user","content":"hi"}}'
    assert not HermesNormalizer().detect(None, line)


def test_detect_false_for_json_array():
    # ChatGPT/Claude-chat exports are a single JSON array/object, not JSONL of dicts.
    assert not HermesNormalizer().detect(None, '[{"mapping": {}, "conversation_id": "c1"}]')


def test_detect_false_for_markdown():
    assert not HermesNormalizer().detect(None, "# Some markdown\nbody")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_normalizer_hermes.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'spine.normalizer.hermes'`.

- [ ] **Step 3: Create the module with `detect`**

Create `spine/normalizer/hermes.py`:

```python
# spine/normalizer/hermes.py
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from spine.schema import RawEvent, compute_document_id

SOURCE = "hermes"


def _first_json_line(text: str) -> dict | None:
    """Parse the first non-empty line as JSON; None on empty/invalid/non-dict."""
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


class HermesNormalizer:
    source = SOURCE
    files_glob = "session_export*.jsonl"  # flat: a file or a folder of dated exports

    def detect(self, path: Path | None, text: str) -> bool:
        # JSONL: the first line is one session object {"session": {...}, "messages": [...]}.
        # Distinct from claude-code (top-level sessionId+type) and chatgpt/claude-chat
        # (the whole file is a single JSON array/object, so the first line is not a dict).
        d = _first_json_line(text)
        if not isinstance(d, dict):
            return False
        session = d.get("session")
        return (isinstance(session, dict) and "id" in session
                and isinstance(d.get("messages"), list))

    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]:
        raise NotImplementedError  # implemented in Task 3
```

- [ ] **Step 4: Register in the registry**

Modify `spine/normalizer/__init__.py` to:

```python
# spine/normalizer/__init__.py
from spine.normalizer.base import Normalizer
from spine.normalizer.chatgpt import ChatGPTNormalizer
from spine.normalizer.claude_chat import ClaudeChatNormalizer
from spine.normalizer.claude_code import ClaudeCodeNormalizer
from spine.normalizer.hermes import HermesNormalizer
from spine.normalizer.perplexity import PerplexityNormalizer

NORMALIZERS = {
    "perplexity": PerplexityNormalizer(),
    "chatgpt": ChatGPTNormalizer(),
    "claude-code": ClaudeCodeNormalizer(),
    "claude-chat": ClaudeChatNormalizer(),
    "hermes": HermesNormalizer(),
}

__all__ = ["Normalizer", "PerplexityNormalizer", "ChatGPTNormalizer",
           "ClaudeCodeNormalizer", "ClaudeChatNormalizer", "HermesNormalizer",
           "NORMALIZERS"]
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_normalizer_hermes.py -q`
Expected: PASS (6 passed).

- [ ] **Step 6: Commit**

```bash
git add spine/normalizer/hermes.py spine/normalizer/__init__.py tests/test_normalizer_hermes.py
git commit -m "feat(hermes): normalizer skeleton + detect + registry"
```

---

## Task 3: `parse` — linear conversation, drop rules, denylist, ts, document_id, meta

**Files:**
- Modify: `spine/normalizer/hermes.py`
- Test: `tests/test_normalizer_hermes.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_normalizer_hermes.py`:

```python
from spine.schema import compute_document_id

LINEAR_SID = "20260601_100000_aaa111"


def _parse(name):
    return list(HermesNormalizer().parse(FIX / name, _text(name)))


def test_linear_role_and_content_sequence():
    evs = _parse("linear.jsonl")
    assert [e.role for e in evs] == ["user", "assistant", "user", "assistant"]
    # m102 carries reasoning_content; only `content` survives (reasoning ignored).
    assert [e.content for e in evs] == [
        "First question", "First answer", "Second question", "Second answer"]


def test_linear_key_and_parent_chain():
    evs = _parse("linear.jsonl")
    keys = [e.key for e in evs]
    assert keys == [f"{LINEAR_SID}:101", f"{LINEAR_SID}:102",
                    f"{LINEAR_SID}:103", f"{LINEAR_SID}:104"]
    assert [e.parent_key for e in evs] == [None] + keys[:-1]


def test_linear_document_id_anchored_on_session_id():
    evs = _parse("linear.jsonl")
    expected = compute_document_id("hermes", LINEAR_SID)
    assert all(e.document_id == expected for e in evs)


def test_linear_timestamps_from_message_timestamp():
    evs = _parse("linear.jsonl")
    assert all(e.ts_source == "original" for e in evs)
    assert evs[0].ts == "2026-06-01T10:00:01+00:00"


def test_linear_meta_fields():
    evs = _parse("linear.jsonl")
    m = evs[1].meta  # the first assistant turn (id 102)
    assert m["session_id"] == LINEAR_SID
    assert m["surface"] == "cli"
    assert m["model"] == "ExampleLLM"
    assert m["title"] == "Greeting"
    assert m["message_id"] == 102
    assert m["finish_reason"] == "stop"
    assert m["source_file"] == "linear.jsonl"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_normalizer_hermes.py -k linear -q`
Expected: FAIL — `NotImplementedError`.

- [ ] **Step 3: Implement `parse` (+ helpers + denylist)**

In `spine/normalizer/hermes.py`, add the denylist + helpers above the class (below `SOURCE`), and replace the `parse` stub. Final module:

```python
# spine/normalizer/hermes.py
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from spine.schema import RawEvent, compute_document_id

SOURCE = "hermes"

# Hermes injects its own runtime scaffolding under the `user` role (cron prompts, context
# compaction summaries, system/model notes). These are system content lacking a distinct
# role -> dropped. A genuine attachment turn starts with "[The user sent" and is NOT here,
# so it survives. Stable strings emitted by Hermes itself; extend as Hermes evolves.
_INJECTED_USER_PREFIXES = (
    "[IMPORTANT: You are running as a scheduled cron job",
    "[IMPORTANT: Background process",
    "[CONTEXT COMPACTION",
    "[System note:",
    "[Note: model was just switched",
    "[Your active task list was preserved",
)

_KEEP_ROLES = {"user", "assistant"}


def _first_json_line(text: str) -> dict | None:
    """Parse the first non-empty line as JSON; None on empty/invalid/non-dict."""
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


def _kept_text(role, content) -> str | None:
    """Visible text to keep for a message, or None to drop it. Keeps non-empty
    user/assistant text; drops `tool`/`session_meta`, empty/None content, and
    Hermes-injected user scaffolding (the denylist)."""
    if role not in _KEEP_ROLES or not isinstance(content, str):
        return None
    text = content.strip()
    if not text:
        return None
    if role == "user" and text.startswith(_INJECTED_USER_PREFIXES):
        return None
    return text


def _meta(session: dict, message: dict, source_file: str) -> dict:
    return {
        "session_id": session.get("id"),
        "surface": session.get("source"),   # cli/telegram/cron/tui/api_server
        "model": session.get("model"),
        "title": session.get("title"),
        "message_id": message.get("id"),
        "finish_reason": message.get("finish_reason"),
        "source_file": source_file,
    }


class HermesNormalizer:
    source = SOURCE
    files_glob = "session_export*.jsonl"  # flat: a file or a folder of dated exports

    def detect(self, path: Path | None, text: str) -> bool:
        d = _first_json_line(text)
        if not isinstance(d, dict):
            return False
        session = d.get("session")
        return (isinstance(session, dict) and "id" in session
                and isinstance(d.get("messages"), list))

    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]:
        source_file = path.name if path is not None else ""
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except (ValueError, TypeError):
                continue  # skip a malformed line (partial last line / drift)
            if isinstance(d, dict):
                yield from self._parse_session(d, source_file)

    def _parse_session(self, d: dict, source_file: str) -> Iterator[RawEvent]:
        session = d.get("session")
        if not isinstance(session, dict):
            return
        session_id = session.get("id")
        if not isinstance(session_id, str) or not session_id:
            return  # no stable anchor -> skip this session
        messages = d.get("messages")
        if not isinstance(messages, list):
            return
        document_id = compute_document_id(SOURCE, session_id)

        prev_key: str | None = None
        for m in messages:
            if not isinstance(m, dict):
                continue
            text = _kept_text(m.get("role"), m.get("content"))
            if text is None:
                continue
            key = f"{session_id}:{m.get('id')}"
            ts = m.get("timestamp")
            ts_source = "original" if isinstance(ts, str) and ts else "ingest"
            yield RawEvent(
                source=SOURCE,
                document_id=document_id,
                role=m.get("role"),
                content=text,
                ts=ts if ts_source == "original" else None,
                ts_source=ts_source,
                meta=_meta(session, m, source_file),
                key=key,
                parent_key=prev_key,
            )
            prev_key = key
```

> `str.startswith` accepts a tuple of prefixes — one call checks the whole denylist. The `prev_key` chain only advances on *kept* messages, so it runs transparently across dropped ones (linear lineage, like `perplexity.py`). `message.id` is unique per message in the export, so `{session_id}:{id}` is collision-free even across sessions in one file.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_normalizer_hermes.py -k linear -q`
Expected: PASS (5 passed).

- [ ] **Step 5: Commit**

```bash
git add spine/normalizer/hermes.py tests/test_normalizer_hermes.py
git commit -m "feat(hermes): parse linear conversation (drops, denylist, ts, meta)"
```

---

## Task 4: Lock-in tests — drop rules, denylist, inline attachments

**Files:**
- Test: `tests/test_normalizer_hermes.py`

No implementation change — the Task 3 code already drops `tool`/`session_meta`/empty/injected and keeps inline attachments. These tests pin that behavior against `messy.jsonl` and `attachment.jsonl`.

- [ ] **Step 1: Write the tests**

Append to `tests/test_normalizer_hermes.py`:

```python
MESSY_SID = "20260602_030000_bbb222"
ATTACH_SID = "20260603_120000_ccc333"


def test_messy_keeps_only_real_user_and_assistant_turns():
    evs = _parse("messy.jsonl")
    assert [e.meta["message_id"] for e in evs] == [205, 207, 208]
    assert [e.content for e in evs] == [
        "Daily report: all systems nominal.", "What about tomorrow?", "Tomorrow looks clear."]


def test_messy_drops_tool_sessionmeta_empty_and_injected():
    evs = _parse("messy.jsonl")
    kept_ids = {e.meta["message_id"] for e in evs}
    # cron prompt (201), empty tool-call assistant (202), tool result (203),
    # session_meta (204), compaction summary (206) all dropped.
    assert kept_ids.isdisjoint({201, 202, 203, 204, 206})


def test_messy_reasoning_and_tool_text_never_leak():
    evs = _parse("messy.jsonl")
    blob = "\n".join(e.content for e in evs)
    assert "SECRET" not in blob              # reasoning_content dropped
    assert "untrusted_tool_result" not in blob   # tool result dropped


def test_messy_chain_runs_through_dropped_messages():
    evs = _parse("messy.jsonl")
    # m205 is the first kept turn -> root; m207 -> m205; m208 -> m207.
    assert evs[0].parent_key is None
    assert evs[0].key == f"{MESSY_SID}:205"
    assert evs[1].parent_key == f"{MESSY_SID}:205"
    assert evs[2].parent_key == f"{MESSY_SID}:207"


def test_attachment_kept_inline_as_single_user_event():
    evs = _parse("attachment.jsonl")
    assert [e.role for e in evs] == ["user", "assistant"]   # not split into extra events
    att = evs[0]
    assert att.meta["surface"] == "telegram"
    # marker + file body are both present in the one user event.
    assert "[The user sent a text document: 'notes.md'" in att.content
    assert "# Project Notes" in att.content
    assert "The deadline is Friday." in att.content
```

- [ ] **Step 2: Run tests to verify they pass (no impl needed)**

Run: `python3 -m pytest tests/test_normalizer_hermes.py -k "messy or attachment" -q`
Expected: PASS (5 passed).

- [ ] **Step 3: Commit**

```bash
git add tests/test_normalizer_hermes.py
git commit -m "test(hermes): drop rules, injected denylist, inline attachments"
```

---

## Task 5: Ingest end-to-end — multi-session, drift tolerance, discovery, idempotency, CLI

**Files:**
- Create: `tests/test_ingest_hermes.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/test_ingest_hermes.py`:

```python
# tests/test_ingest_hermes.py
from pathlib import Path

from spine.normalizer.hermes import HermesNormalizer
from spine.cli import main
from spine.ingest import build_events, ingest_path
from spine.log import EventLog
from spine.schema import compute_document_id

FIX = Path(__file__).parent / "fixtures" / "hermes"
ING = "2026-06-24T00:00:00+00:00"
MULTI = "session_export_multi.jsonl"
DOC_A = compute_document_id("hermes", "20260604_080000_ddd444")
DOC_B = compute_document_id("hermes", "20260604_090000_eee555")


def _events(name):
    text = (FIX / name).read_text(encoding="utf-8")
    return build_events(HermesNormalizer().parse(FIX / name, text), ING)


def test_multi_session_yields_one_document_each():
    evs = _events(MULTI)
    assert {e.document_id for e in evs} == {DOC_A, DOC_B}
    assert len(evs) == 4                                   # 2 turns x 2 sessions
    # the truncated third line is skipped, not raised
    assert compute_document_id("hermes", "20260604_100000_fff666") not in {
        e.document_id for e in evs}


def test_each_session_is_an_independent_chain():
    evs = _events(MULTI)
    roots = [e for e in evs if e.prev_id is None]
    assert len(roots) == 2                                 # one root per session


def test_empty_session_yields_nothing():
    # a session whose every message is dropped produces no events (no crash).
    text = ('{"session": {"id": "sX", "source": "cron"}, "messages": '
            '[{"id": 1, "role": "session_meta", "content": null}, '
            '{"id": 2, "role": "tool", "content": "x", "tool_name": "t"}]}')
    assert list(HermesNormalizer().parse(None, text)) == []


def test_dir_scan_uses_narrow_glob(tmp_path):
    log = EventLog(tmp_path / "t.db")
    summary = ingest_path(FIX, source="hermes", log=log, now=ING)
    # only session_export_multi.jsonl matches files_glob; linear/messy/attachment ignored.
    assert summary.n_files == 1
    assert summary.n_new == 4
    log.close()


def test_reingest_is_noop(tmp_path):
    log = EventLog(tmp_path / "t.db")
    s1 = ingest_path(FIX / MULTI, source="hermes", log=log, now=ING)
    s2 = ingest_path(FIX / MULTI, source="hermes", log=log, now=ING)
    assert s1.n_new == 4 and s2.n_new == 0
    log.close()


def test_cli_ingest_then_stats(tmp_path, capsys):
    db = tmp_path / "db"
    rc = main(["ingest", str(FIX / MULTI), "--source", "hermes", "--db", str(db)])
    assert rc == 0
    assert "n_new=4" in capsys.readouterr().out
    rc = main(["stats", "--db", str(db)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "count=4" in out and "hermes" in out
```

- [ ] **Step 2: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_ingest_hermes.py -q`
Expected: PASS (6 passed) — discovery, drift tolerance, idempotency, and CLI all work with the existing engine.

> If `test_dir_scan_uses_narrow_glob` reports a different `n_files`, confirm no stray `session_export*.jsonl` exists under `tests/fixtures/hermes/` beyond the one created in Task 1.

- [ ] **Step 3: Commit**

```bash
git add tests/test_ingest_hermes.py
git commit -m "test(hermes): multi-session, drift, discovery, idempotency, CLI (e2e)"
```

---

## Task 6: Wiring docs (config example + README + extending + STATE)

**Files:**
- Modify: `spine.toml.example`
- Modify: `README.md`
- Modify: `docs/extending.md`
- Modify: `docs/STATE.md`

- [ ] **Step 1: Add a `[[knowledge]]` entry to `spine.toml.example`**

After the `claude-chat` entry (around `spine.toml.example:28-29`), insert:

```toml
[[knowledge]]
path   = "knowledge/hermes"               # Hermes session_export_*.jsonl (one session per line)
format = "hermes"
```

Then extend the discovery-glob comment (around `spine.toml.example:12-13`) to mention the new format:

```toml
# A folder is scanned by the format's discovery glob (perplexity: *.md,
# chatgpt: conversations.json, claude-code: **/*.jsonl, claude-chat: claude-export*.json,
# hermes: session_export*.jsonl).
```

- [ ] **Step 2: Add a Hermes row to the README import-source table**

In `README.md`, after the **Claude (web)** row (around `README.md:164`), add:

```markdown
| **Hermes** | Your own assistant's session export — one `session_export_*.jsonl` with **one JSON session per line** (`{"session": …, "messages": […]}`). | `--source hermes` · `format = "hermes"` — point at the file, or a folder of `session_export*.jsonl` |
```

- [ ] **Step 3: Add a pointer to `docs/extending.md`**

After the claude-code pointer line (around `docs/extending.md:55-56`), add:

```markdown
> Real example of a JSONL, **one-session-per-line**, linear source with a content-prefix
> drop-denylist: `spine/normalizer/hermes.py` (Hermes assistant exports).
```

- [ ] **Step 4: Add the done-block to `docs/STATE.md`**

After the Claude-Chat-Normalizer block (it begins around `docs/STATE.md:70`; place this after that block ends, before the next section), add:

```markdown
**Hermes-Normalizer (eigener Assistent) — ✅ ABGESCHLOSSEN (2026-06-24):**
- ✅ **Fünfter Normalizer.** `spine/normalizer/hermes.py` liest den Session-Export des eigenen
  Assistenten Hermes (`session_export_*.jsonl`, **eine JSON-Session je Zeile**) als
  **conversation-only** Events. Anker = `session.id`; Lineage = lineare Array-Reihenfolge
  (`prev_key`-Kette, wie Perplexity).
- ✅ **conversation-only:** nicht-leerer User-/Assistant-Text behalten; `tool`/`session_meta`/
  leere Tool-Call-Turns + `reasoning` raus. **Text-Attachments** sind von Hermes bereits inline
  im User-Turn → ohne Zusatzlogik erfasst (nicht gesplittet).
- ✅ **Injiziertes System-as-user** (cron-Prompt, CONTEXT COMPACTION, System-/Modell-Notizen)
  per stabiler Prefix-Denylist gedroppt; `[The user sent …]` bewusst ausgenommen. Cron-Sessions
  bleiben (nur der injizierte Prompt-Turn fällt).
- ✅ Defensiv: kaputte/partielle Zeile toleriert (andere Sessions ingesten weiter); enger
  Discovery-Glob `session_export*.jsonl`. **Kein Eingriff in `schema`/`ingest`/`sink`/`cli`.**

Code: `spine/normalizer/hermes.py` + `__init__`-Registry + `tests/fixtures/hermes/` +
`tests/test_normalizer_hermes.py` + `tests/test_ingest_hermes.py`. Spec:
`docs/superpowers/specs/2026-06-24-hermes-normalizer-design.md`. Plan:
`docs/superpowers/plans/2026-06-24-hermes-normalizer.md`.
```

- [ ] **Step 5: Run the full suite**

Run: `python3 -m pytest -q`
Expected: PASS — 289 baseline + the new hermes tests (≈22 new), all green.

- [ ] **Step 6: Commit**

```bash
git add spine.toml.example README.md docs/extending.md docs/STATE.md
git commit -m "docs(hermes): config example, README source row, extending pointer, STATE block"
```

---

## Task 7: Ground-truth verification (local, NEVER committed)

**Files:** none committed except the spec note. Verifies against the real export, per the spec's discipline.

- [ ] **Step 1: Run the normalizer over the real export and assert no crashes**

The real export lives at `/Users/me/Desktop/Knowledgepipeline/session_export_2026-06-24.jsonl` (outside the repo — do **not** copy it in). Run this one-off probe (read-only; writes nothing to the repo):

```bash
python3 - <<'PY'
from pathlib import Path
from collections import Counter
from spine.normalizer.hermes import HermesNormalizer
from spine.ingest import build_events

src = Path("/Users/me/Desktop/Knowledgepipeline/session_export_2026-06-24.jsonl")
text = src.read_text(encoding="utf-8")
nz = HermesNormalizer()
assert nz.detect(src, text), "detect failed on real export"
evs = build_events(nz.parse(src, text), "2026-06-24T00:00:00+00:00")
roles = Counter(e.role for e in evs)
docs = {e.document_id for e in evs}
surfaces = Counter(e.meta.get("surface") for e in evs)
inj = sum(1 for e in evs if e.content.startswith((
    "[IMPORTANT: You are running as a scheduled cron job",
    "[CONTEXT COMPACTION", "[System note:", "[Note: model was just switched",
    "[Your active task list was preserved", "[IMPORTANT: Background process")))
att = sum(1 for e in evs if e.role == "user" and e.content.startswith("[The user sent"))
print(f"documents={len(docs)} events={len(evs)} roles={dict(roles)}")
print(f"surfaces={dict(surfaces)}")
print(f"injected_leaked={inj} (must be 0)   inline_attachments_kept={att}")
PY
```

Expected: no exception; `documents` ≈ 74 (minus any all-dropped sessions), `roles` only `user`/`assistant` (no `tool`/`session_meta`), `injected_leaked=0`, `inline_attachments_kept` ≥ 1.

- [ ] **Step 2: Record the verification note in the spec**

Add a short "**Verifikations-Ergebnis (2026-06-24, ground truth)**" paragraph to `docs/superpowers/specs/2026-06-24-hermes-normalizer-design.md` §7 with the printed counts (mirroring the other normalizer specs). Commit:

```bash
git add docs/superpowers/specs/2026-06-24-hermes-normalizer-design.md
git commit -m "docs(spec): hermes ground-truth verification note"
```

- [ ] **Step 3: Confirm no real data was committed**

Run: `git status --porcelain && git ls-files | grep -iE "session_export_2026|Knowledgepipeline" || echo "clean: no real export tracked"`
Expected: working tree clean; `clean: no real export tracked`.

---

## Self-Review (completed during planning)

- **Spec coverage:** §2 findings → fixtures (T1) + drift/multi tests (T5); §3.1 conversation-only (drop tool/session_meta/empty) → T3 impl + T4 lock-in; §3.2 reasoning out → T3 impl + T4 (`SECRET` never leaks); §3.3 inline attachments kept-not-split → T4 attachment test; §3.4 injected denylist → T3 `_INJECTED_USER_PREFIXES` + T4; §3.5 `session.id` anchor → T3 `document_id` test; §4 linear `prev_key` chain through drops → T3 chain test + T4 messy chain; §5 ts/meta → T3 ts + meta tests; §6 detect + narrow glob + registry → T2 detect + T5 dir-scan; §7 authentic-synthetic fixtures + ground truth → T1 + T7; §8 out-of-scope → nothing built for it (correct). No gaps.
- **Placeholder scan:** every code/test step shows full code; every command states expected output. None found.
- **Type consistency:** helpers `_first_json_line` (defined T2, reused unchanged T3), `_kept_text(role, content) -> str | None`, `_meta(session, message, source_file)`, constants `_INJECTED_USER_PREFIXES`/`_KEEP_ROLES`; `key = f"{session_id}:{id}"` used identically in impl (T3) and assertions (T3/T4/T5); meta keys `session_id`/`surface`/`model`/`title`/`message_id`/`finish_reason`/`source_file` consistent across impl and tests. Consistent.
```
