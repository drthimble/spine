# Claude-Chat-Normalizer + Export Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Import claude.ai web chats into the SSOT via a browser-console export snippet (acquisition) + a new `claude-chat` normalizer (one module + one registry line), purely additive — no change to schema/ingest/sink/cli or `claude_code.py`.

**Architecture:** Acquisition is a DevTools-console JS snippet (`tools/claude_chat_export.js`) that calls claude.ai's internal web-app API from the authenticated, Cloudflare-cleared browser context and downloads one combined `claude-export.json` (array of full conversation trees). The normalizer (`spine/normalizer/claude_chat.py`) parses that array exactly like the ChatGPT one: invert `parent_message_uuid → children`, iterative pre-order DFS, oldest sibling = trunk, `key`/`parent_key` with nearest-kept relink; `content = m.text`; text attachments (`attachments[].extracted_content`) become inline-threaded `user` events; `files[]` (images/binaries) are excluded.

**Tech Stack:** Python 3.11+ stdlib (`json`, `pathlib`), `pytest`; the existing `spine.schema`/`spine.ingest`/`spine.sink` seam; vanilla browser JS (`fetch`) for the export snippet.

**Spec:** [`docs/superpowers/specs/2026-06-11-claude-chat-normalizer-design.md`](../specs/2026-06-11-claude-chat-normalizer-design.md) (ground-truth-verified against 94 conversations / 1333 messages).

---

## File Structure

- **Create** `spine/normalizer/claude_chat.py` — the normalizer (`detect` + `parse` + `_emit` + `_attachment_text`). One responsibility: claude.ai export JSON → ordered `RawEvent`s.
- **Modify** `spine/normalizer/__init__.py` — register `ClaudeChatNormalizer` in `NORMALIZERS` (drives `--source` choices). ~2 lines.
- **Create** `tests/fixtures/claude_chat/{linear,forks,multiroot,attachments}.json` — synthetic, structurally faithful to the real API (invented content).
- **Create** `tests/test_normalizer_claude_chat.py` — `detect`/`parse` unit tests (mirror `tests/test_normalizer_chatgpt.py`).
- **Create** `tests/test_ingest_claude_chat.py` — end-to-end through `build_events`/`enumerate_branches` + CLI (mirror `tests/test_ingest_chatgpt.py`).
- **Create** `tools/claude_chat_export.js` — the browser-console acquisition snippet (rate-limited).
- **Modify** `README.md` — add a "Claude (web)" row to the *Getting the data to import* table.
- **Modify** `spine.toml.example` — add a `[[knowledge]]` block + discovery-glob comment.

The normalizer must **not** touch `schema.py`, `ingest.py`, `sink/`, `cli.py`, or `claude_code.py` (verify with `git diff --stat` at the end — only the files above should change).

---

## Task 1: Normalizer skeleton, registry, and `detect`

**Files:**
- Create: `spine/normalizer/claude_chat.py`
- Modify: `spine/normalizer/__init__.py`
- Create: `tests/fixtures/claude_chat/linear.json`
- Test: `tests/test_normalizer_claude_chat.py`

- [ ] **Step 1: Create the linear fixture** (also used by later tasks)

Create `tests/fixtures/claude_chat/linear.json`:

```json
[
  {
    "uuid": "11111111-1111-1111-1111-111111111111",
    "name": "Linear chat",
    "created_at": "2026-01-01T10:00:00.000Z",
    "project_uuid": null,
    "chat_messages": [
      {"uuid": "m1", "parent_message_uuid": "00000000-0000-4000-8000-000000000000", "sender": "human", "index": 0, "created_at": "2026-01-01T10:00:01.000Z", "text": "First question", "attachments": [], "files": []},
      {"uuid": "m2", "parent_message_uuid": "m1", "sender": "assistant", "index": 1, "created_at": "2026-01-01T10:00:02.000Z", "text": "First answer", "attachments": [], "files": []},
      {"uuid": "m3", "parent_message_uuid": "m2", "sender": "human", "index": 2, "created_at": "2026-01-01T10:00:03.000Z", "text": "Second question", "attachments": [], "files": []},
      {"uuid": "m4", "parent_message_uuid": "m3", "sender": "assistant", "index": 3, "created_at": "2026-01-01T10:00:04.000Z", "text": "Second answer", "attachments": [], "files": []}
    ]
  }
]
```

- [ ] **Step 2: Write the failing tests** (`tests/test_normalizer_claude_chat.py`)

```python
# tests/test_normalizer_claude_chat.py
import json
from pathlib import Path

from spine.normalizer.claude_chat import ClaudeChatNormalizer
from spine.normalizer import NORMALIZERS

FIX = Path(__file__).parent / "fixtures" / "claude_chat"


def _text(name):
    return (FIX / name).read_text(encoding="utf-8")


def test_registered_in_registry():
    assert "claude-chat" in NORMALIZERS
    assert NORMALIZERS["claude-chat"].source == "claude-chat"


def test_detect_true_for_claude_export_array():
    assert ClaudeChatNormalizer().detect(FIX / "linear.json", _text("linear.json"))


def test_detect_true_for_single_conversation_dict():
    one = json.loads(_text("linear.json"))[0]
    assert ClaudeChatNormalizer().detect(None, json.dumps(one))


def test_detect_false_for_chatgpt_export():
    # ChatGPT items have `mapping`, no `chat_messages`
    chatgpt = json.dumps([{"conversation_id": "x", "id": "x", "mapping": {}}])
    assert not ClaudeChatNormalizer().detect(None, chatgpt)


def test_detect_false_for_perplexity_markdown():
    assert not ClaudeChatNormalizer().detect(None, "# Heading\nbody text")


def test_detect_false_for_unrelated_json():
    assert not ClaudeChatNormalizer().detect(None, json.dumps({"foo": "bar"}))
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `python -m pytest tests/test_normalizer_claude_chat.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'spine.normalizer.claude_chat'`.

- [ ] **Step 4: Create the normalizer skeleton** (`spine/normalizer/claude_chat.py`)

```python
# spine/normalizer/claude_chat.py
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from spine.schema import NormalizationError, RawEvent, compute_document_id

SOURCE = "claude-chat"
_ROOT_SENTINEL = "00000000-0000-4000-8000-000000000000"
_SENDER_ROLE = {"human": "user", "assistant": "assistant"}


class ClaudeChatNormalizer:
    source = SOURCE
    files_glob = "claude-export.json"  # the combined file the export snippet downloads

    def detect(self, path: Path | None, text: str) -> bool:
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            return False
        conv = data[0] if isinstance(data, list) and data else data
        if not isinstance(conv, dict) or "uuid" not in conv:
            return False
        msgs = conv.get("chat_messages")
        if not isinstance(msgs, list):
            return False
        return not msgs or (isinstance(msgs[0], dict) and "sender" in msgs[0])

    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]:
        return iter(())  # implemented in Task 2
```

- [ ] **Step 5: Register the normalizer** (`spine/normalizer/__init__.py`)

Add the import and registry entry:

```python
# spine/normalizer/__init__.py
from spine.normalizer.base import Normalizer
from spine.normalizer.chatgpt import ChatGPTNormalizer
from spine.normalizer.claude_chat import ClaudeChatNormalizer
from spine.normalizer.claude_code import ClaudeCodeNormalizer
from spine.normalizer.perplexity import PerplexityNormalizer

NORMALIZERS = {
    "perplexity": PerplexityNormalizer(),
    "chatgpt": ChatGPTNormalizer(),
    "claude-code": ClaudeCodeNormalizer(),
    "claude-chat": ClaudeChatNormalizer(),
}

__all__ = ["Normalizer", "PerplexityNormalizer", "ChatGPTNormalizer",
           "ClaudeCodeNormalizer", "ClaudeChatNormalizer", "NORMALIZERS"]
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `python -m pytest tests/test_normalizer_claude_chat.py -q`
Expected: PASS (6 passed).

- [ ] **Step 7: Commit**

```bash
git add spine/normalizer/claude_chat.py spine/normalizer/__init__.py tests/test_normalizer_claude_chat.py tests/fixtures/claude_chat/linear.json
git commit -m "feat(claude-chat): normalizer skeleton + registry + detect"
```

---

## Task 2: `parse` — linear conversation (tree walk, content, threading, ts, meta)

**Files:**
- Modify: `spine/normalizer/claude_chat.py`
- Test: `tests/test_normalizer_claude_chat.py`

- [ ] **Step 1: Append the failing tests**

```python
from spine.schema import compute_document_id  # add to imports at top of the test file
from spine.normalizer.claude_chat import _ROOT_SENTINEL  # add to imports

U = "11111111-1111-1111-1111-111111111111"


def _parse(name):
    return list(ClaudeChatNormalizer().parse(FIX / name, _text(name)))


def test_linear_role_and_content_sequence():
    evs = _parse("linear.json")
    assert [e.role for e in evs] == ["user", "assistant", "user", "assistant"]
    assert [e.content for e in evs] == [
        "First question", "First answer", "Second question", "Second answer"]


def test_linear_key_and_parent_chain():
    evs = _parse("linear.json")
    keys = [e.key for e in evs]
    assert keys == [f"{U}:m1", f"{U}:m2", f"{U}:m3", f"{U}:m4"]
    assert evs[0].parent_key is None                      # root: parent is the sentinel
    assert [e.parent_key for e in evs] == [None] + keys[:-1]


def test_linear_document_id_anchored_on_conversation_uuid():
    evs = _parse("linear.json")
    expected = compute_document_id("claude-chat", U)
    assert all(e.document_id == expected for e in evs)


def test_linear_timestamps_from_created_at():
    evs = _parse("linear.json")
    assert all(e.ts_source == "original" for e in evs)
    assert evs[0].ts == "2026-01-01T10:00:01.000Z"


def test_linear_meta_fields():
    evs = _parse("linear.json")
    m = evs[0].meta
    assert m["title"] == "Linear chat"
    assert m["conversation_uuid"] == U
    assert m["message_uuid"] == "m1"
    assert m["sender"] == "human"
    assert m["source_file"] == "linear.json"


def test_deep_conversation_does_not_overflow():
    N = 2000  # exceeds Python's default recursion limit (~1000)
    msgs = []
    prev = _ROOT_SENTINEL
    for i in range(N):
        mid = f"n{i}"
        msgs.append({"uuid": mid, "parent_message_uuid": prev,
                     "sender": "human" if i % 2 == 0 else "assistant",
                     "index": i, "created_at": f"2026-01-01T10:00:{i:02d}.000Z" if i < 60 else "2026-01-01T11:00:00.000Z",
                     "text": f"msg {i}", "attachments": [], "files": []})
        prev = mid
    text = json.dumps([{"uuid": "deep", "name": "Deep", "chat_messages": msgs}])
    evs = list(ClaudeChatNormalizer().parse(None, text))
    assert len(evs) == N
    assert evs[0].parent_key is None
    assert all(e.parent_key == evs[i].key for i, e in enumerate(evs[1:]))
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -m pytest tests/test_normalizer_claude_chat.py -q -k "linear or deep"`
Expected: FAIL — empty event list (`parse` is the stub), assertions on `evs[0]` raise `IndexError`.

- [ ] **Step 3: Implement `parse` + `_parse_conversation` + `_emit`**

Replace the `parse` stub in `spine/normalizer/claude_chat.py` with:

```python
    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]:
        data = json.loads(text)
        convs = data if isinstance(data, list) else [data]
        source_file = path.name if path is not None else ""
        for conv in convs:
            if isinstance(conv, dict):
                yield from self._parse_conversation(conv, source_file)

    def _parse_conversation(self, conv: dict, source_file: str) -> Iterator[RawEvent]:
        conv_uuid = conv.get("uuid")
        if not conv_uuid:
            raise NormalizationError("claude-chat conversation missing uuid")
        document_id = compute_document_id(SOURCE, conv_uuid)
        title = conv.get("name") or ""
        project_uuid = conv.get("project_uuid")
        msgs = [m for m in (conv.get("chat_messages") or []) if isinstance(m, dict)]

        by_uuid = {m.get("uuid"): m for m in msgs if isinstance(m.get("uuid"), str)}
        order = {m.get("uuid"): i for i, m in enumerate(msgs)}

        # invert parent -> children; a parent that is the sentinel or otherwise not a
        # real message means "root" (None).
        children: dict[str | None, list[dict]] = {}
        for m in msgs:
            p = m.get("parent_message_uuid")
            parent = p if p in by_uuid else None
            children.setdefault(parent, []).append(m)

        def sort_key(m: dict):
            idx = m.get("index")
            return (m.get("created_at") or "",
                    idx if isinstance(idx, int) else order.get(m.get("uuid"), 0))

        for sibs in children.values():
            sibs.sort(key=sort_key)

        child_anchor: dict[str, str] = {}  # message_uuid -> key descendants attach to

        def nearest_kept(parent_uuid) -> str | None:
            p = parent_uuid if parent_uuid in by_uuid else None
            seen: set[str] = set()
            while isinstance(p, str) and p not in seen:
                seen.add(p)
                if p in child_anchor:
                    return child_anchor[p]
                m = by_uuid.get(p)
                pp = m.get("parent_message_uuid") if m else None
                p = pp if pp in by_uuid else None
            return None

        # iterative pre-order DFS (explicit stack avoids recursion-depth limits); push
        # children reversed so the oldest sibling pops first -> emitted first (the trunk).
        stack = list(reversed(children.get(None, [])))
        while stack:
            m = stack.pop()
            muid = m.get("uuid")
            emitted = self._emit(m)
            if emitted:
                ts = m.get("created_at")
                ts_source = "original" if isinstance(ts, str) and ts else "ingest"
                base = {"conversation_uuid": conv_uuid, "message_uuid": muid,
                        "parent_message_uuid": m.get("parent_message_uuid"),
                        "sender": m.get("sender"), "title": title,
                        "project_uuid": project_uuid, "source_file": source_file}
                prev_key = nearest_kept(m.get("parent_message_uuid"))
                last_key = None
                for sub_key, role, content, extra in emitted:
                    key = f"{conv_uuid}:{muid}{sub_key}"
                    yield RawEvent(
                        source=SOURCE, document_id=document_id, role=role, content=content,
                        ts=ts if ts_source == "original" else None, ts_source=ts_source,
                        meta={**base, **extra}, key=key, parent_key=prev_key,
                    )
                    prev_key = key
                    last_key = key
                child_anchor[muid] = last_key  # descendants attach to the LAST sub-event (inline)
            for child in reversed(children.get(muid, [])):
                stack.append(child)

    def _emit(self, m: dict):
        """(sub_key, role, content, extra_meta) per emitted event for this message.
        v1: the main text turn only (attachments added in Task 3)."""
        out = []
        role = _SENDER_ROLE.get(m.get("sender"))
        text = (m.get("text") or "").strip()
        if role and text:
            out.append(("", role, text, {}))
        return out
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python -m pytest tests/test_normalizer_claude_chat.py -q`
Expected: PASS (all linear + deep + Task 1 tests).

- [ ] **Step 5: Commit**

```bash
git add spine/normalizer/claude_chat.py tests/test_normalizer_claude_chat.py
git commit -m "feat(claude-chat): parse linear conversation (tree, content, threading, ts, meta)"
```

---

## Task 3: `parse` — text attachments (inline-threaded; `files[]` excluded)

**Files:**
- Modify: `spine/normalizer/claude_chat.py`
- Create: `tests/fixtures/claude_chat/attachments.json`
- Test: `tests/test_normalizer_claude_chat.py`

- [ ] **Step 1: Create the attachments fixture** (`tests/fixtures/claude_chat/attachments.json`)

```json
[
  {
    "uuid": "dddddddd-dddd-dddd-dddd-dddddddddddd",
    "name": "With attachment",
    "project_uuid": null,
    "chat_messages": [
      {"uuid": "m1", "parent_message_uuid": "00000000-0000-4000-8000-000000000000", "sender": "human", "index": 0, "created_at": "2026-01-02T09:00:01.000Z", "text": "Please review",
       "attachments": [{"id": "att-1", "file_name": "notes.txt", "file_type": "txt", "file_size": 12, "extracted_content": "ATTACHMENT BODY", "created_at": "2026-01-02T09:00:00.000Z"}],
       "files": [{"file_kind": "image", "file_name": "pic.png", "file_uuid": "f1", "preview_url": "/x"}]},
      {"uuid": "m2", "parent_message_uuid": "m1", "sender": "assistant", "index": 1, "created_at": "2026-01-02T09:00:02.000Z", "text": "Reviewed it", "attachments": [], "files": []},
      {"uuid": "m3", "parent_message_uuid": "m2", "sender": "human", "index": 2, "created_at": "2026-01-02T09:00:03.000Z", "text": "",
       "attachments": [], "files": [{"file_kind": "image", "file_name": "shot.png", "file_uuid": "f2"}]},
      {"uuid": "m4", "parent_message_uuid": "m3", "sender": "assistant", "index": 3, "created_at": "2026-01-02T09:00:04.000Z", "text": "Anything else?", "attachments": [], "files": []}
    ]
  }
]
```

- [ ] **Step 2: Write the failing tests**

```python
ATT = "dddddddd-dddd-dddd-dddd-dddddddddddd"


def test_attachment_emitted_as_user_event_with_meta():
    evs = _parse("attachments.json")
    att = next(e for e in evs if e.meta.get("attachment"))
    assert att.role == "user"
    assert att.content == "ATTACHMENT BODY"
    assert att.meta["file_name"] == "notes.txt"
    assert att.meta["file_type"] == "txt"
    assert att.key == f"{ATT}:m1:att:0"


def test_attachment_is_inline_in_the_trunk():
    # prompt text -> attachment -> the assistant reply follows the ATTACHMENT (child_anchor=last)
    evs = _parse("attachments.json")
    assert [(e.role, e.content) for e in evs] == [
        ("user", "Please review"),
        ("user", "ATTACHMENT BODY"),
        ("assistant", "Reviewed it"),
        ("assistant", "Anything else?"),
    ]
    keys = {e.content: e.key for e in evs}
    pk = {e.content: e.parent_key for e in evs}
    assert pk["Please review"] is None
    assert pk["ATTACHMENT BODY"] == keys["Please review"]          # chained after prompt
    assert pk["Reviewed it"] == keys["ATTACHMENT BODY"]            # reply follows the attachment


def test_image_file_upload_is_excluded():
    evs = _parse("attachments.json")
    assert all("pic.png" not in (e.content or "") for e in evs)
    assert all(e.meta.get("file_name") != "pic.png" for e in evs)


def test_empty_text_files_only_turn_is_dropped_and_relinked():
    evs = _parse("attachments.json")
    # m3 has empty text + only an image file -> dropped; m4 relinks past it to m2
    assert all(e.meta["message_uuid"] != "m3" for e in evs)
    m4 = next(e for e in evs if e.content == "Anything else?")
    m2_key = next(e.key for e in evs if e.content == "Reviewed it")
    assert m4.parent_key == m2_key
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `python -m pytest tests/test_normalizer_claude_chat.py -q -k "attachment or excluded or relinked"`
Expected: FAIL — `_emit` does not yet emit attachments, so the attachment event is missing (sequence mismatch / `StopIteration`).

- [ ] **Step 4: Add attachment emission to `_emit` + the `_attachment_text` helper**

In `spine/normalizer/claude_chat.py`, add the helper (module level, above the class):

```python
def _attachment_text(att) -> tuple[str, str, str] | None:
    """(file_name, file_type, text) for a text attachment, else None.
    Gate: non-empty `extracted_content` string with no NUL byte. Binary/image uploads
    live in `files[]` (no `extracted_content`) and never reach here — so claude-code's
    three-layer binary guard is unnecessary (spec §4.6)."""
    if not isinstance(att, dict):
        return None
    text = att.get("extracted_content")
    if not isinstance(text, str) or not text.strip() or "\x00" in text:
        return None
    return att.get("file_name") or "", att.get("file_type") or "", text
```

Extend `_emit` to append attachment events after the main text:

```python
    def _emit(self, m: dict):
        """(sub_key, role, content, extra_meta) per emitted event for this message:
        the main text turn, then one user event per text attachment (inline-threaded)."""
        out = []
        role = _SENDER_ROLE.get(m.get("sender"))
        text = (m.get("text") or "").strip()
        if role and text:
            out.append(("", role, text, {}))
        for n, att in enumerate(m.get("attachments") or []):
            got = _attachment_text(att)
            if got:
                file_name, file_type, atext = got
                out.append((f":att:{n}", "user", atext,
                            {"attachment": True, "file_name": file_name,
                             "file_type": file_type, "attachment_id": att.get("id")}))
        return out
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `python -m pytest tests/test_normalizer_claude_chat.py -q`
Expected: PASS (all tests so far).

- [ ] **Step 6: Commit**

```bash
git add spine/normalizer/claude_chat.py tests/test_normalizer_claude_chat.py tests/fixtures/claude_chat/attachments.json
git commit -m "feat(claude-chat): text attachments as inline-threaded user events (files[] excluded)"
```

---

## Task 4: `parse` — forks, multi-root, sibling order; reject + rename-stability

**Files:**
- Create: `tests/fixtures/claude_chat/forks.json`, `tests/fixtures/claude_chat/multiroot.json`
- Test: `tests/test_normalizer_claude_chat.py`

> These lock the tree behavior already built in Task 2. If any fails, the bug is in `_parse_conversation` (sibling sort / root detection) — fix it there.

- [ ] **Step 1: Create `tests/fixtures/claude_chat/forks.json`** (conv A = regenerate fork; conv B = 3-way edit fork)

```json
[
  {
    "uuid": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
    "name": "Regenerate fork",
    "chat_messages": [
      {"uuid": "m1", "parent_message_uuid": "00000000-0000-4000-8000-000000000000", "sender": "human", "index": 0, "created_at": "2026-01-03T10:00:01.000Z", "text": "Question A", "attachments": [], "files": []},
      {"uuid": "m2", "parent_message_uuid": "m1", "sender": "assistant", "index": 1, "created_at": "2026-01-03T10:00:02.000Z", "text": "Original answer", "attachments": [], "files": []},
      {"uuid": "m3", "parent_message_uuid": "m1", "sender": "assistant", "index": 2, "created_at": "2026-01-03T10:00:03.000Z", "text": "Regenerated answer", "attachments": [], "files": []}
    ]
  },
  {
    "uuid": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
    "name": "Edit fork",
    "chat_messages": [
      {"uuid": "m1", "parent_message_uuid": "00000000-0000-4000-8000-000000000000", "sender": "human", "index": 0, "created_at": "2026-01-03T11:00:01.000Z", "text": "Question B", "attachments": [], "files": []},
      {"uuid": "m2", "parent_message_uuid": "m1", "sender": "assistant", "index": 1, "created_at": "2026-01-03T11:00:02.000Z", "text": "Answer B", "attachments": [], "files": []},
      {"uuid": "m3", "parent_message_uuid": "m2", "sender": "human", "index": 2, "created_at": "2026-01-03T11:00:03.000Z", "text": "Edit 1", "attachments": [], "files": []},
      {"uuid": "m4", "parent_message_uuid": "m2", "sender": "human", "index": 3, "created_at": "2026-01-03T11:00:04.000Z", "text": "Edit 2", "attachments": [], "files": []},
      {"uuid": "m5", "parent_message_uuid": "m2", "sender": "human", "index": 4, "created_at": "2026-01-03T11:00:05.000Z", "text": "Edit 3", "attachments": [], "files": []}
    ]
  }
]
```

- [ ] **Step 2: Create `tests/fixtures/claude_chat/multiroot.json`** (two messages parented to the sentinel)

```json
[
  {
    "uuid": "cccccccc-cccc-cccc-cccc-cccccccccccc",
    "name": "Multi root",
    "chat_messages": [
      {"uuid": "m1", "parent_message_uuid": "00000000-0000-4000-8000-000000000000", "sender": "human", "index": 0, "created_at": "2026-01-04T10:00:01.000Z", "text": "First version of question", "attachments": [], "files": []},
      {"uuid": "m2", "parent_message_uuid": "m1", "sender": "assistant", "index": 1, "created_at": "2026-01-04T10:00:02.000Z", "text": "Answer to v1", "attachments": [], "files": []},
      {"uuid": "m3", "parent_message_uuid": "00000000-0000-4000-8000-000000000000", "sender": "human", "index": 2, "created_at": "2026-01-04T10:00:03.000Z", "text": "Edited version of question", "attachments": [], "files": []},
      {"uuid": "m4", "parent_message_uuid": "m3", "sender": "assistant", "index": 3, "created_at": "2026-01-04T10:00:04.000Z", "text": "Answer to edited", "attachments": [], "files": []}
    ]
  }
]
```

- [ ] **Step 3: Write the failing tests**

```python
import pytest

A = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
B = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
C = "cccccccc-cccc-cccc-cccc-cccccccccccc"


def test_regenerate_fork_two_children_share_parent_oldest_first():
    evs = [e for e in _parse("forks.json") if e.meta["conversation_uuid"] == A]
    assert [e.content for e in evs] == ["Question A", "Original answer", "Regenerated answer"]
    assert evs[1].parent_key == f"{A}:m1"
    assert evs[2].parent_key == f"{A}:m1"          # both assistant turns fork off m1


def test_edit_fork_three_children_share_parent():
    evs = [e for e in _parse("forks.json") if e.meta["conversation_uuid"] == B]
    edits = [e for e in evs if e.parent_key == f"{B}:m2"]
    assert [e.content for e in edits] == ["Edit 1", "Edit 2", "Edit 3"]


def test_multiroot_two_roots_same_conversation():
    evs = _parse("multiroot.json")
    roots = [e for e in evs if e.parent_key is None]
    assert {r.content for r in roots} == {"First version of question",
                                          "Edited version of question"}
    assert all(e.meta["conversation_uuid"] == C for e in evs)


def test_conversation_without_uuid_is_rejected():
    text = json.dumps([{"name": "no uuid", "chat_messages": [
        {"uuid": "m1", "parent_message_uuid": "00000000-0000-4000-8000-000000000000",
         "sender": "human", "text": "hi", "attachments": [], "files": []}]}])
    with pytest.raises(Exception):
        list(ClaudeChatNormalizer().parse(None, text))


def test_document_id_stable_across_rename(tmp_path):
    base = _parse("linear.json")
    data = json.loads(_text("linear.json"))
    data[0]["name"] = "A completely different title"
    p = tmp_path / "renamed.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    renamed = list(ClaudeChatNormalizer().parse(p, p.read_text(encoding="utf-8")))
    assert base[0].document_id == renamed[0].document_id     # anchor ignores name
    assert base[0].meta["title"] != renamed[0].meta["title"]
```

- [ ] **Step 4: Run the tests**

Run: `python -m pytest tests/test_normalizer_claude_chat.py -q`
Expected: PASS. (If `test_conversation_without_uuid_is_rejected` errors with something other than a raise, confirm `_parse_conversation` raises `NormalizationError` on missing `uuid` — it does, from Task 2.)

- [ ] **Step 5: Commit**

```bash
git add tests/test_normalizer_claude_chat.py tests/fixtures/claude_chat/forks.json tests/fixtures/claude_chat/multiroot.json
git commit -m "test(claude-chat): forks, multi-root, sibling order, reject-no-uuid, rename stability"
```

---

## Task 5: End-to-end through `build_events` / `enumerate_branches`

**Files:**
- Test: `tests/test_ingest_claude_chat.py`

- [ ] **Step 1: Write the failing tests** (`tests/test_ingest_claude_chat.py`)

```python
# tests/test_ingest_claude_chat.py
import json
from collections import Counter
from pathlib import Path

from spine.normalizer.claude_chat import ClaudeChatNormalizer
from spine.ingest import build_events, ingest_path
from spine.log import EventLog
from spine.schema import compute_document_id
from spine.sink.branches import enumerate_branches

FIX = Path(__file__).parent / "fixtures" / "claude_chat"
ING = "2026-06-11T00:00:00+00:00"
DOC_A = compute_document_id("claude-chat", "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
DOC_B = compute_document_id("claude-chat", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
DOC_ATT = compute_document_id("claude-chat", "dddddddd-dddd-dddd-dddd-dddddddddddd")


def _events(name):
    text = (FIX / name).read_text(encoding="utf-8")
    return build_events(ClaudeChatNormalizer().parse(FIX / name, text), ING)


def test_regenerate_fork_two_children_under_shared_parent():
    evs = [e for e in _events("forks.json") if e.document_id == DOC_A]
    by_prev = Counter(e.prev_id for e in evs if e.prev_id is not None)
    assert max(by_prev.values()) == 2


def test_edit_fork_three_children_under_shared_parent():
    evs = [e for e in _events("forks.json") if e.document_id == DOC_B]
    by_prev = Counter(e.prev_id for e in evs if e.prev_id is not None)
    assert max(by_prev.values()) == 3


def test_oldest_sibling_is_trunk():
    evs = [e for e in _events("forks.json") if e.document_id == DOC_A]
    branches = enumerate_branches(evs)
    trunk = [b for b in branches if "#" not in b.fork_doc_id]
    assert len(trunk) == 1
    assert trunk[0].fork_doc_id == DOC_A
    assert trunk[0].turns[-1].content == "Original answer"   # oldest assistant = trunk leaf
    assert len(branches) == 2


def test_multiroot_two_roots_two_branches():
    evs = _events("multiroot.json")
    roots = [e for e in evs if e.prev_id is None]
    assert len(roots) == 2
    assert len({e.document_id for e in evs}) == 1
    branches = enumerate_branches(evs)
    assert {b.turns[-1].content for b in branches} == {"Answer to v1", "Answer to edited"}


def test_attachment_context_is_in_the_conversation_branch():
    evs = _events("attachments.json")
    branches = enumerate_branches([e for e in evs if e.document_id == DOC_ATT])
    assert len(branches) == 1                                # linear, one branch
    contents = [t.content for t in branches[0].turns]
    assert contents == ["Please review", "ATTACHMENT BODY", "Reviewed it", "Anything else?"]


def test_reingest_same_file_is_noop(tmp_path):
    log = EventLog(tmp_path / "t.db")
    s1 = ingest_path(FIX / "linear.json", source="claude-chat", log=log, now=ING)
    s2 = ingest_path(FIX / "linear.json", source="claude-chat", log=log, now=ING)
    assert s1.n_new == 4 and s2.n_new == 0
    log.close()
```

- [ ] **Step 2: Run the tests to verify they pass**

Run: `python -m pytest tests/test_ingest_claude_chat.py -q`
Expected: PASS. (No new product code — these exercise the normalizer through the generic `build_events`/`enumerate_branches`/`ingest_path`. The key assertion is `test_attachment_context_is_in_the_conversation_branch`, which proves the §5.4 inline-threading decision.)

- [ ] **Step 3: Commit**

```bash
git add tests/test_ingest_claude_chat.py
git commit -m "test(claude-chat): e2e forks/multiroot/attachment-in-trunk/idempotency via build_events"
```

---

## Task 6: CLI ingest + stats (registry-driven `--source`)

**Files:**
- Test: `tests/test_ingest_claude_chat.py`

- [ ] **Step 1: Write the failing test**

```python
from spine.cli import main  # add to imports at top of test_ingest_claude_chat.py


def test_cli_ingest_then_stats(tmp_path, capsys):
    db = tmp_path / "db"
    rc = main(["ingest", str(FIX / "linear.json"), "--source", "claude-chat", "--db", str(db)])
    assert rc == 0
    assert "n_new=4" in capsys.readouterr().out
    rc = main(["stats", "--db", str(db)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "count=4" in out and "sources={'claude-chat': 4}" in out
```

- [ ] **Step 2: Run the test to verify it passes**

Run: `python -m pytest tests/test_ingest_claude_chat.py::test_cli_ingest_then_stats -q`
Expected: PASS (`--source claude-chat` comes from the `NORMALIZERS` registry; no `cli.py` edit needed). If it FAILS at argparse with "invalid choice: 'claude-chat'", confirm Task 1 Step 5 registered the normalizer.

- [ ] **Step 3: Run the full suite**

Run: `python -m pytest -q`
Expected: PASS (all prior tests + the new ~20 claude-chat tests; no regressions).

- [ ] **Step 4: Commit**

```bash
git add tests/test_ingest_claude_chat.py
git commit -m "test(claude-chat): CLI ingest + stats via registry-driven --source"
```

---

## Task 7: Browser-console export snippet (acquisition)

**Files:**
- Create: `tools/claude_chat_export.js`

> Not TDD (a browser-only JS snippet). Full code below; verification is manual against a throwaway run. **Rate-limiting is a hard requirement (spec §2):** conservative jittered delay + `429`/5xx backoff respecting `Retry-After`, strictly sequential. A slower export is fine.

- [ ] **Step 1: Create `tools/claude_chat_export.js`**

```javascript
// tools/claude_chat_export.js
// Paste into the DevTools Console on a logged-in claude.ai tab. Pulls every conversation
// (full message tree) via the internal web-app API and downloads ONE combined
// claude-export.json (an array of conversation objects). Runs in the browser context, so
// it passes Cloudflare + auth + any corporate TLS proxy. No sessionKey, no extension.
//
// Rate-limiting is conservative ON PURPOSE: the API has rate limits + security monitoring,
// and bulk reads are not its intended use. A slower export is fine. Tune the constants if
// you must, but err slow. If you have more than one org, set window.CLAUDE_EXPORT_ORG to
// the right uuid (printed in the org list) before running.
(async () => {
  const DELAY_MS = 3000;          // base pause between conversation fetches
  const JITTER_MS = 1500;         // + random 0..JITTER added to each pause
  const MAX_RETRIES = 6;          // retries on 429 / 5xx
  const BACKOFF_BASE_MS = 5000;   // exponential backoff base when no Retry-After

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const pause = () => DELAY_MS + Math.floor(Math.random() * JITTER_MS);

  async function getJSON(path) {
    for (let attempt = 0; ; attempt++) {
      const r = await fetch(path, { headers: { accept: "application/json" }, credentials: "include" });
      if (r.status === 200) return r.json();
      if ((r.status === 429 || r.status >= 500) && attempt < MAX_RETRIES) {
        const ra = parseInt(r.headers.get("retry-after") || "0", 10);
        const wait = ra > 0 ? ra * 1000 : BACKOFF_BASE_MS * Math.pow(2, attempt);
        console.warn(`  ${r.status} on ${path} — backing off ${Math.round(wait / 1000)}s (attempt ${attempt + 1}/${MAX_RETRIES})`);
        await sleep(wait);
        continue;
      }
      throw new Error(`GET ${path} -> ${r.status}`);
    }
  }

  console.log("Fetching organizations…");
  const orgs = await getJSON("/api/organizations");
  if (!Array.isArray(orgs) || !orgs.length) throw new Error("no organizations");
  const ORG = window.CLAUDE_EXPORT_ORG || orgs[0].uuid;
  console.log("orgs:", orgs.map((o) => `${o.name} (${o.uuid})`).join(", "), "-> using", ORG);

  console.log("Listing conversations…");
  const list = await getJSON(`/api/organizations/${ORG}/chat_conversations`);
  const metas = Array.isArray(list) ? list : list.data || list.conversations || [];
  console.log(`conversations: ${metas.length}`);

  const out = [];
  for (let i = 0; i < metas.length; i++) {
    const c = metas[i];
    try {
      const conv = await getJSON(`/api/organizations/${ORG}/chat_conversations/${c.uuid}?tree=True&rendering_mode=raw`);
      if (c.project_uuid && conv && conv.project_uuid === undefined) conv.project_uuid = c.project_uuid;
      out.push(conv);
      console.log(`  [${i + 1}/${metas.length}] ${c.uuid} (${(conv.chat_messages || []).length} msgs)`);
    } catch (e) {
      console.error(`  [${i + 1}/${metas.length}] ${c.uuid} FAILED: ${e.message}`);
    }
    if (i < metas.length - 1) await sleep(pause());
  }

  const blob = new Blob([JSON.stringify(out, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "claude-export.json";
  document.body.appendChild(a);
  a.click();
  a.remove();
  console.log(`Done. Downloaded claude-export.json with ${out.length} conversations.`);
})();
```

- [ ] **Step 2: Manual verification (throwaway run)**

On a logged-in claude.ai tab: DevTools → Console → paste → Enter. Confirm:
- it logs the org, the conversation count, and a paced `[i/N]` progress line per conversation (with visible delays between them);
- it downloads `claude-export.json`;
- the file is a JSON **array** whose items have `uuid` + `chat_messages`.

Then sanity-check it ingests:
```bash
mkdir -p knowledge/claude-chat && mv ~/Downloads/claude-export.json knowledge/claude-chat/
python -m spine ingest knowledge/claude-chat --source claude-chat --db /tmp/claude_chat_smoke.db
python -m spine stats --db /tmp/claude_chat_smoke.db
```
Expected: `n_new=<many>`, `sources={'claude-chat': <many>}`. (Real export data is gitignored under `knowledge/` — never commit it; the smoke DB is in `/tmp`.)

- [ ] **Step 3: Commit (snippet only)**

```bash
git add tools/claude_chat_export.js
git commit -m "feat(claude-chat): browser-console export snippet (internal API, rate-limited)"
```

---

## Task 8: Docs — README + `spine.toml.example`

**Files:**
- Modify: `README.md`
- Modify: `spine.toml.example`

- [ ] **Step 1: Add a "Claude (web)" row to the README *Getting the data to import* table**

In `README.md`, in the table that currently ends with the **Claude Code** row, add:

```markdown
| **Claude (web)** | Paste [`tools/claude_chat_export.js`](tools/claude_chat_export.js) into the DevTools console on a logged-in **claude.ai** tab → it calls the internal API and downloads one `claude-export.json` (all chats, full branch tree). ⚠️ It paces deliberately (the API is rate-limited) — let it finish. No admin/full-export needed. | `--source claude-chat` · `format = "claude-chat"` — point at the folder holding `claude-export.json` |
```

- [ ] **Step 2: Add the `[[knowledge]]` block to `spine.toml.example`**

After the `claude-code` block, add:

```toml
[[knowledge]]
path   = "knowledge/claude-chat"          # folder holding claude-export.json (browser-console export)
format = "claude-chat"
```

And update the discovery-glob comment near the top of the file to include claude-chat:

```toml
# A folder is scanned by the format's discovery glob (perplexity: *.md,
# chatgpt: conversations.json, claude-code: **/*.jsonl, claude-chat: claude-export.json).
```

- [ ] **Step 3: Verify the README links resolve and tests still pass**

Run: `python -m pytest -q`
Expected: PASS (docs-only change; no code impact).

- [ ] **Step 4: Commit**

```bash
git add README.md spine.toml.example
git commit -m "docs(claude-chat): README 'getting the data' row + spine.toml.example block"
```

---

## Task 9: Final verification (additive-only + full suite)

**Files:** none (verification only)

- [ ] **Step 1: Confirm the change is additive (no generic-core edits)**

Run: `git diff --stat main -- spine/ | grep -v 'normalizer/claude_chat.py\|normalizer/__init__.py'`
Expected: **empty output** — i.e. the only `spine/` files changed are `normalizer/claude_chat.py` and `normalizer/__init__.py`. Confirm `spine/normalizer/claude_code.py`, `spine/schema.py`, `spine/ingest.py`, `spine/cli.py`, `spine/sink/*` are untouched.

- [ ] **Step 2: Run the whole suite**

Run: `python -m pytest -q`
Expected: PASS — all prior tests + the new normalizer (~22) and ingest tests, no regressions.

- [ ] **Step 3: Ground-truth note (optional, not committed)**

If a real `claude-export.json` is available (Task 7 Step 2), record a short verification note here (conversation/event/branch counts, attachments kept, images excluded) — mirroring the claude-code discipline of verifying against ground truth. Real data stays gitignored.

---

## Notes for the implementer

- **Python version:** `created_at` strings carry a `Z` suffix (e.g. `2026-01-01T10:00:01.000Z`); `datetime.fromisoformat` accepts `Z` on Python 3.11+. The repo targets 3.11+ (verified on 3.13). Keep the timestamps verbatim (`ts_source="original"`).
- **Why `child_anchor=last` for attachments:** descendants attach to a message's *last* emitted sub-event, so the assistant reply follows the attachment and the attachment stays *inside* the conversation branch (spec §5.4). This is deliberately different from `claude_code.py`, where artifacts hang as a side-leaf (`child_anchor=first`) because they are outputs, not input context.
- **No shared guard:** do **not** factor `_BINARY_EXTS`/`_looks_binary` out of `claude_code.py`. The structural `attachments[]`-vs-`files[]` split means claude-chat needs only the trivial `extracted_content`-present check (spec §4.6). `claude_code.py` stays byte-identical.
- **`detect` accepts both** a top-level array (the export) and a lone conversation dict (robustness), and rejects ChatGPT (which has `mapping`, no `chat_messages`).
