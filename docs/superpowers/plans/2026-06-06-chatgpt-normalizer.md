# ChatGPT-Normalizer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a `chatgpt` normalizer that turns a ChatGPT `conversations.json` export into ordered `RawEvent`s (splitting multiple conversations + preserving fork trees), wired into the existing ingest/sink pipeline with **zero spine changes**.

**Architecture:** New `src/spine/normalizer/chatgpt.py` implementing the `Normalizer` protocol + one registry line in `normalizer/__init__.py`. `parse` walks each conversation's `mapping` graph (invert `parent` pointers → DFS pre-order, siblings ordered by `create_time` so oldest = trunk), keeps user + visible-assistant nodes, re-links each kept node to its nearest kept ancestor, and emits `RawEvent`s with file-local `key`/`parent_key` (`conv_id:node_id`). `build_events` (unchanged) resolves these into the content-hash `prev_id` chain; `enumerate_branches` (unchanged) mints per-branch `fork_doc_id`s at sync.

**Tech Stack:** Python 3.11, stdlib-only runtime (`json`, `datetime`, `hashlib` via `schema`), pytest. Anchor = `conversation_id`; `document_id = compute_document_id("chatgpt", conv_id)`.

**Spec:** `docs/superpowers/specs/2026-06-06-chatgpt-normalizer-design.md`. **Contract:** `docs/superpowers/specs/2026-06-06-basics-normalizer-sink-design.md`. **How-to:** `docs/extending.md`.

**Conventions for every commit:** end the commit message with the trailer
`Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>`.

---

## File Structure

- **Create** `src/spine/normalizer/chatgpt.py` — the entire normalizer (detect + parse + helpers). One responsibility: ChatGPT export → `RawEvent`s.
- **Modify** `src/spine/normalizer/__init__.py` — add `ChatGPTNormalizer()` to `NORMALIZERS` (one line + import).
- **Create** `tests/fixtures/chatgpt/linear.json` — one linear conversation.
- **Create** `tests/fixtures/chatgpt/messy.json` — one conversation with system/tool/hidden/multimodal/image-only nodes (filtering + re-linking).
- **Create** `tests/fixtures/chatgpt/forks.json` — two conversations: regenerated answer + edited follow-up (forks + splitting).
- **Create** `tests/fixtures/chatgpt/multiroot.json` — one conversation with an edited first message (two roots).
- **Create** `tests/test_normalizer_chatgpt.py` — detect + parse (golden, filtering, multimodal, meta, ts).
- **Create** `tests/test_ingest_chatgpt.py` — forks/splitting/multi-root through `build_events` + `enumerate_branches`; CLI e2e + idempotency.
- **Modify** `docs/superpowers/specs/2026-06-06-chatgpt-normalizer-design.md` — append a ground-truth verification note (Task 6).
- **Modify** `docs/STATE.md` — record the normalizer as built (Task 6).

No spine files (`schema.py`, `ingest.py`, `cli.py`, `sink/`) are modified — `--source` choices already derive from `NORMALIZERS`.

---

### Task 1: Module skeleton, `detect`, registry wiring

**Files:**
- Create: `src/spine/normalizer/chatgpt.py`
- Modify: `src/spine/normalizer/__init__.py`
- Test: `tests/test_normalizer_chatgpt.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_normalizer_chatgpt.py`:

```python
# tests/test_normalizer_chatgpt.py
import json
from pathlib import Path

from spine.normalizer.chatgpt import ChatGPTNormalizer
from spine.normalizer import NORMALIZERS

FIX = Path(__file__).parent / "fixtures" / "chatgpt"


def _text(name):
    return (FIX / name).read_text(encoding="utf-8")


def test_registered_in_registry():
    assert "chatgpt" in NORMALIZERS
    assert NORMALIZERS["chatgpt"].source == "chatgpt"


def test_detect_true_for_chatgpt_export():
    assert ChatGPTNormalizer().detect(FIX / "linear.json", _text("linear.json"))


def test_detect_false_for_perplexity_markdown():
    assert not ChatGPTNormalizer().detect(None, "# Some markdown\nbody text")


def test_detect_false_for_unrelated_json():
    assert not ChatGPTNormalizer().detect(None, json.dumps({"foo": "bar"}))
    assert not ChatGPTNormalizer().detect(None, json.dumps([{"no": "mapping"}]))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_normalizer_chatgpt.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'spine.normalizer.chatgpt'`.

- [ ] **Step 3: Write minimal implementation**

Create `src/spine/normalizer/chatgpt.py`:

```python
# src/spine/normalizer/chatgpt.py
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from spine.schema import RawEvent, compute_document_id


class ChatGPTNormalizer:
    source = "chatgpt"

    def detect(self, path: Path | None, text: str) -> bool:
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            return False
        if not isinstance(data, list) or not data:
            return False
        first = data[0]
        return (isinstance(first, dict) and "mapping" in first
                and ("conversation_id" in first or "id" in first))

    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]:
        return iter(())  # implemented in Task 2
```

Modify `src/spine/normalizer/__init__.py` to:

```python
# src/spine/normalizer/__init__.py
from spine.normalizer.base import Normalizer
from spine.normalizer.chatgpt import ChatGPTNormalizer
from spine.normalizer.perplexity import PerplexityNormalizer

NORMALIZERS = {"perplexity": PerplexityNormalizer(), "chatgpt": ChatGPTNormalizer()}

__all__ = ["Normalizer", "PerplexityNormalizer", "ChatGPTNormalizer", "NORMALIZERS"]
```

- [ ] **Step 4: Create the `linear.json` fixture** (needed by `detect` test and Task 2)

Create `tests/fixtures/chatgpt/linear.json`:

```json
[
  {
    "conversation_id": "11111111-1111-1111-1111-111111111111",
    "id": "11111111-1111-1111-1111-111111111111",
    "title": "Linear chat",
    "create_time": 1700000000.0,
    "current_node": "a2",
    "mapping": {
      "root": {"id": "root", "message": null, "parent": null},
      "u1": {"id": "u1", "parent": "root", "message": {"id": "u1", "author": {"role": "user"}, "create_time": 1700000001.0, "recipient": "all", "content": {"content_type": "text", "parts": ["First question"]}}},
      "a1": {"id": "a1", "parent": "u1", "message": {"id": "a1", "author": {"role": "assistant"}, "create_time": 1700000002.0, "recipient": "all", "content": {"content_type": "text", "parts": ["First answer"]}}},
      "u2": {"id": "u2", "parent": "a1", "message": {"id": "u2", "author": {"role": "user"}, "create_time": 1700000003.0, "recipient": "all", "content": {"content_type": "text", "parts": ["Second question"]}}},
      "a2": {"id": "a2", "parent": "u2", "message": {"id": "a2", "author": {"role": "assistant"}, "create_time": 1700000004.0, "recipient": "all", "content": {"content_type": "text", "parts": ["Second answer"]}}}
    }
  }
]
```

- [ ] **Step 5: Run test to verify it passes**

Run: `python -m pytest tests/test_normalizer_chatgpt.py -v`
Expected: PASS (4 tests).

- [ ] **Step 6: Commit**

```bash
git add src/spine/normalizer/chatgpt.py src/spine/normalizer/__init__.py \
        tests/test_normalizer_chatgpt.py tests/fixtures/chatgpt/linear.json
git commit -m "feat(normalizer): chatgpt detect + registry wiring" \
  -m "Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 2: Core parse — linear conversation

Implements the full tree-walk (parent-inversion, sibling sort by `create_time`, DFS pre-order, nearest-kept-ancestor re-linking), the `keep` predicate (role ∈ {user,assistant} + non-empty), `_text` (join `str` parts, skip non-`str`), and `_iso` (epoch → ISO). Verified on the linear fixture; forks/filtering come in Tasks 3–4.

**Files:**
- Modify: `src/spine/normalizer/chatgpt.py`
- Test: `tests/test_normalizer_chatgpt.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_normalizer_chatgpt.py`:

```python
from datetime import datetime, timezone

from spine.schema import compute_document_id

LINEAR_CID = "11111111-1111-1111-1111-111111111111"


def _parse(name):
    return list(ChatGPTNormalizer().parse(FIX / name, _text(name)))


def test_linear_role_and_content_sequence():
    evs = _parse("linear.json")
    assert [e.role for e in evs] == ["user", "assistant", "user", "assistant"]
    assert [e.content for e in evs] == [
        "First question", "First answer", "Second question", "Second answer"]


def test_linear_key_and_parent_chain():
    evs = _parse("linear.json")
    keys = [e.key for e in evs]
    assert keys == [f"{LINEAR_CID}:u1", f"{LINEAR_CID}:a1",
                    f"{LINEAR_CID}:u2", f"{LINEAR_CID}:a2"]
    assert evs[0].parent_key is None                 # root dropped -> first turn is a root
    assert [e.parent_key for e in evs] == [None] + keys[:-1]


def test_linear_document_id_anchored_on_conversation_id():
    evs = _parse("linear.json")
    expected = compute_document_id("chatgpt", LINEAR_CID)
    assert all(e.document_id == expected for e in evs)


def test_linear_timestamps_from_create_time():
    evs = _parse("linear.json")
    assert all(e.ts_source == "original" for e in evs)
    assert evs[0].ts == datetime.fromtimestamp(1700000001.0, tz=timezone.utc).isoformat()


def test_linear_meta_fields():
    evs = _parse("linear.json")
    m = evs[0].meta
    assert m["title"] == "Linear chat"
    assert m["conversation_id"] == LINEAR_CID
    assert m["source_file"] == "linear.json"
    assert m["node_id"] == "u1"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_normalizer_chatgpt.py -k linear -v`
Expected: FAIL — `parse` yields nothing, so `evs` is empty and the sequence asserts fail.

- [ ] **Step 3: Write the implementation**

Replace the `parse` stub in `src/spine/normalizer/chatgpt.py` and add the helpers. The full file body after this step:

```python
# src/spine/normalizer/chatgpt.py
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from spine.schema import RawEvent, compute_document_id

_VISIBLE_RECIPIENTS = (None, "all")


def _text(msg: dict) -> str:
    """Join the str elements of content.parts; skip non-str parts (e.g. image pointers)."""
    parts = (msg.get("content") or {}).get("parts") or []
    return "\n".join(p for p in parts if isinstance(p, str)).strip()


def _keep(node: dict) -> bool:
    """Keep user + visible-assistant nodes with non-empty text. Drop roots (null message),
    system/tool roles, hidden tool-call nodes, and empty content."""
    msg = node.get("message")
    if not msg:
        return False
    role = (msg.get("author") or {}).get("role")
    if role not in ("user", "assistant"):
        return False
    if msg.get("recipient") not in _VISIBLE_RECIPIENTS:
        return False
    if (msg.get("metadata") or {}).get("is_visually_hidden_from_conversation"):
        return False
    return bool(_text(msg))


def _iso(create_time) -> str | None:
    if isinstance(create_time, (int, float)):
        return datetime.fromtimestamp(create_time, tz=timezone.utc).isoformat()
    return None


class ChatGPTNormalizer:
    source = "chatgpt"

    def detect(self, path: Path | None, text: str) -> bool:
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            return False
        if not isinstance(data, list) or not data:
            return False
        first = data[0]
        return (isinstance(first, dict) and "mapping" in first
                and ("conversation_id" in first or "id" in first))

    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]:
        data = json.loads(text)
        source_file = path.name if path is not None else ""
        for conv in data:
            yield from self._parse_conversation(conv, source_file)

    def _parse_conversation(self, conv: dict, source_file: str) -> Iterator[RawEvent]:
        conv_id = conv.get("conversation_id") or conv.get("id")
        document_id = compute_document_id(self.source, conv_id)
        title = conv.get("title") or ""
        mapping = conv.get("mapping") or {}

        # invert parent -> children; root's parent is None
        index = {nid: i for i, nid in enumerate(mapping)}
        children: dict[str | None, list[str]] = {}
        for nid, node in mapping.items():
            children.setdefault(node.get("parent"), []).append(nid)

        def sort_key(nid: str):
            ct = (mapping[nid].get("message") or {}).get("create_time")
            return (ct if isinstance(ct, (int, float)) else float("inf"), index[nid])

        for sibs in children.values():
            sibs.sort(key=sort_key)

        def nearest_kept_key(nid: str) -> str | None:
            p = mapping[nid].get("parent")
            while p is not None:
                if _keep(mapping[p]):
                    return f"{conv_id}:{p}"
                p = mapping[p].get("parent")
            return None

        def visit(nid: str) -> Iterator[RawEvent]:
            node = mapping[nid]
            if _keep(node):
                msg = node["message"]
                ts = _iso(msg.get("create_time"))
                yield RawEvent(
                    source=self.source,
                    document_id=document_id,
                    role=(msg.get("author") or {}).get("role"),
                    content=_text(msg),
                    ts=ts,
                    ts_source="original" if ts else "ingest",
                    meta={"title": title, "conversation_id": conv_id,
                          "source_file": source_file, "node_id": nid},
                    key=f"{conv_id}:{nid}",
                    parent_key=nearest_kept_key(nid),
                )
            for child in children.get(nid, []):
                yield from visit(child)

        for root in children.get(None, []):
            yield from visit(root)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_normalizer_chatgpt.py -v`
Expected: PASS (all linear + detect tests).

- [ ] **Step 5: Commit**

```bash
git add src/spine/normalizer/chatgpt.py tests/test_normalizer_chatgpt.py
git commit -m "feat(normalizer): chatgpt linear parse (tree-walk, anchor, ts, meta)" \
  -m "Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 3: Filtering, multimodal, and skip-to-kept-ancestor re-linking

Exercises the `keep` filter (system/tool/hidden) and `_text` image-skip with a messy conversation, and proves a kept node whose raw parent is dropped re-links to the nearest kept ancestor.

**Files:**
- Create: `tests/fixtures/chatgpt/messy.json`
- Test: `tests/test_normalizer_chatgpt.py`

- [ ] **Step 1: Create the fixture**

Create `tests/fixtures/chatgpt/messy.json`:

```json
[
  {
    "conversation_id": "22222222-2222-2222-2222-222222222222",
    "id": "22222222-2222-2222-2222-222222222222",
    "title": "Tools and images",
    "create_time": 1700001000.0,
    "current_node": "a2",
    "mapping": {
      "root": {"id": "root", "message": null, "parent": null},
      "sys": {"id": "sys", "parent": "root", "message": {"id": "sys", "author": {"role": "system"}, "create_time": 1700001000.0, "content": {"content_type": "text", "parts": ["You are a helpful assistant."]}}},
      "u1": {"id": "u1", "parent": "root", "message": {"id": "u1", "author": {"role": "user"}, "create_time": 1700001001.0, "recipient": "all", "content": {"content_type": "text", "parts": ["Use python to compute 2+2"]}}},
      "tcall": {"id": "tcall", "parent": "u1", "message": {"id": "tcall", "author": {"role": "assistant"}, "recipient": "python", "create_time": 1700001002.0, "content": {"content_type": "code", "text": "print(2+2)"}}},
      "tresult": {"id": "tresult", "parent": "tcall", "message": {"id": "tresult", "author": {"role": "tool"}, "create_time": 1700001003.0, "content": {"content_type": "text", "parts": ["4"]}}},
      "a1": {"id": "a1", "parent": "tresult", "message": {"id": "a1", "author": {"role": "assistant"}, "recipient": "all", "create_time": 1700001004.0, "content": {"content_type": "text", "parts": ["The result is 4.\n```python\nprint(2+2)\n```"]}}},
      "u2": {"id": "u2", "parent": "a1", "message": {"id": "u2", "author": {"role": "user"}, "recipient": "all", "create_time": 1700001005.0, "content": {"content_type": "multimodal_text", "parts": ["Describe this image", {"content_type": "image_asset_pointer", "asset_pointer": "file-service://file-ABC", "width": 64, "height": 64}]}}},
      "a2": {"id": "a2", "parent": "u2", "message": {"id": "a2", "author": {"role": "assistant"}, "recipient": "all", "create_time": 1700001006.0, "content": {"content_type": "text", "parts": ["It shows a cat."]}}},
      "a3": {"id": "a3", "parent": "a2", "message": {"id": "a3", "author": {"role": "assistant"}, "recipient": "all", "create_time": 1700001007.0, "content": {"content_type": "multimodal_text", "parts": [{"content_type": "image_asset_pointer", "asset_pointer": "file-service://file-DEF", "width": 64, "height": 64}]}}}
    }
  }
]
```

- [ ] **Step 2: Write the failing tests**

Append to `tests/test_normalizer_chatgpt.py`:

```python
MESSY_CID = "22222222-2222-2222-2222-222222222222"


def test_messy_only_user_and_visible_assistant_kept():
    evs = _parse("messy.json")
    assert [e.role for e in evs] == ["user", "assistant", "user", "assistant"]
    node_ids = [e.meta["node_id"] for e in evs]
    assert node_ids == ["u1", "a1", "u2", "a2"]        # sys, tcall, tresult, a3 dropped


def test_messy_code_in_answer_is_kept_verbatim():
    evs = _parse("messy.json")
    a1 = next(e for e in evs if e.meta["node_id"] == "a1")
    assert "```python" in a1.content and "print(2+2)" in a1.content


def test_messy_multimodal_keeps_text_drops_image():
    evs = _parse("messy.json")
    u2 = next(e for e in evs if e.meta["node_id"] == "u2")
    assert u2.content == "Describe this image"


def test_messy_relinks_across_dropped_tool_nodes():
    evs = _parse("messy.json")
    a1 = next(e for e in evs if e.meta["node_id"] == "a1")
    u1 = next(e for e in evs if e.meta["node_id"] == "u1")
    # a1's raw parent chain is tresult -> tcall -> u1 (two dropped nodes); it re-links to u1
    assert a1.parent_key == f"{MESSY_CID}:u1"
    assert u1.parent_key is None
```

- [ ] **Step 3: Run tests to verify they fail or pass**

Run: `python -m pytest tests/test_normalizer_chatgpt.py -k messy -v`
Expected: PASS — the `keep` predicate (recipient/role/hidden) and `_text` image-skip implemented in Task 2 already cover this; these tests **characterize** that behavior. If any fail, fix `_keep`/`_text` in `chatgpt.py` until they pass (do not weaken the tests).

- [ ] **Step 4: Commit**

```bash
git add tests/fixtures/chatgpt/messy.json tests/test_normalizer_chatgpt.py
git commit -m "test(normalizer): chatgpt filtering, multimodal, ancestor re-linking" \
  -m "Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 4: Forks, splitting, and multi-root through `build_events` + `enumerate_branches`

Proves the emitted `key`/`parent_key` resolve into the correct `prev_id` tree: regenerated-answer fork (oldest = trunk), edited-follow-up fork, two conversations split into two `document_id`s, and an edited-first-message multi-root.

**Files:**
- Create: `tests/fixtures/chatgpt/forks.json`
- Create: `tests/fixtures/chatgpt/multiroot.json`
- Test: `tests/test_ingest_chatgpt.py`

- [ ] **Step 1: Create the fixtures**

Create `tests/fixtures/chatgpt/forks.json` (two conversations):

```json
[
  {
    "conversation_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
    "id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
    "title": "Regenerated answer",
    "create_time": 1700002000.0,
    "current_node": "a_new",
    "mapping": {
      "root": {"id": "root", "message": null, "parent": null},
      "u1": {"id": "u1", "parent": "root", "message": {"id": "u1", "author": {"role": "user"}, "recipient": "all", "create_time": 1700002001.0, "content": {"content_type": "text", "parts": ["Question A"]}}},
      "a_old": {"id": "a_old", "parent": "u1", "message": {"id": "a_old", "author": {"role": "assistant"}, "recipient": "all", "create_time": 1700002002.0, "content": {"content_type": "text", "parts": ["Original answer"]}}},
      "a_new": {"id": "a_new", "parent": "u1", "message": {"id": "a_new", "author": {"role": "assistant"}, "recipient": "all", "create_time": 1700002003.0, "content": {"content_type": "text", "parts": ["Regenerated answer"]}}}
    }
  },
  {
    "conversation_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
    "id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
    "title": "Edited follow-up",
    "create_time": 1700003000.0,
    "current_node": "q3",
    "mapping": {
      "root": {"id": "root", "message": null, "parent": null},
      "u1": {"id": "u1", "parent": "root", "message": {"id": "u1", "author": {"role": "user"}, "recipient": "all", "create_time": 1700003001.0, "content": {"content_type": "text", "parts": ["Opening question"]}}},
      "a1": {"id": "a1", "parent": "u1", "message": {"id": "a1", "author": {"role": "assistant"}, "recipient": "all", "create_time": 1700003002.0, "content": {"content_type": "text", "parts": ["Opening answer"]}}},
      "q1": {"id": "q1", "parent": "a1", "message": {"id": "q1", "author": {"role": "user"}, "recipient": "all", "create_time": 1700003003.0, "content": {"content_type": "text", "parts": ["Follow-up v1"]}}},
      "q2": {"id": "q2", "parent": "a1", "message": {"id": "q2", "author": {"role": "user"}, "recipient": "all", "create_time": 1700003004.0, "content": {"content_type": "text", "parts": ["Follow-up v2"]}}},
      "q3": {"id": "q3", "parent": "a1", "message": {"id": "q3", "author": {"role": "user"}, "recipient": "all", "create_time": 1700003005.0, "content": {"content_type": "text", "parts": ["Follow-up v3"]}}}
    }
  }
]
```

Create `tests/fixtures/chatgpt/multiroot.json` (edited first message → two roots):

```json
[
  {
    "conversation_id": "cccccccc-cccc-cccc-cccc-cccccccccccc",
    "id": "cccccccc-cccc-cccc-cccc-cccccccccccc",
    "title": "Edited first message",
    "create_time": 1700004000.0,
    "current_node": "a_b",
    "mapping": {
      "root": {"id": "root", "message": null, "parent": null},
      "u_a": {"id": "u_a", "parent": "root", "message": {"id": "u_a", "author": {"role": "user"}, "recipient": "all", "create_time": 1700004001.0, "content": {"content_type": "text", "parts": ["First version of question"]}}},
      "a_a": {"id": "a_a", "parent": "u_a", "message": {"id": "a_a", "author": {"role": "assistant"}, "recipient": "all", "create_time": 1700004002.0, "content": {"content_type": "text", "parts": ["Answer to v1"]}}},
      "u_b": {"id": "u_b", "parent": "root", "message": {"id": "u_b", "author": {"role": "user"}, "recipient": "all", "create_time": 1700004003.0, "content": {"content_type": "text", "parts": ["Edited version of question"]}}},
      "a_b": {"id": "a_b", "parent": "u_b", "message": {"id": "a_b", "author": {"role": "assistant"}, "recipient": "all", "create_time": 1700004004.0, "content": {"content_type": "text", "parts": ["Answer to edited"]}}}
    }
  }
]
```

- [ ] **Step 2: Write the failing tests**

Create `tests/test_ingest_chatgpt.py`:

```python
# tests/test_ingest_chatgpt.py
from collections import Counter
from pathlib import Path

from spine.normalizer.chatgpt import ChatGPTNormalizer
from spine.ingest import build_events
from spine.schema import compute_document_id
from spine.sink.branches import enumerate_branches

FIX = Path(__file__).parent / "fixtures" / "chatgpt"
ING = "2026-06-06T00:00:00+00:00"
DOC_A = compute_document_id("chatgpt", "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
DOC_B = compute_document_id("chatgpt", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")


def _events(name):
    text = (FIX / name).read_text(encoding="utf-8")
    raws = ChatGPTNormalizer().parse(FIX / name, text)
    return build_events(raws, ING)


def test_forks_split_into_two_document_ids():
    evs = _events("forks.json")
    assert {e.document_id for e in evs} == {DOC_A, DOC_B}


def test_regenerated_answer_is_a_fork_under_shared_parent():
    evs = [e for e in _events("forks.json") if e.document_id == DOC_A]
    by_prev = Counter(e.prev_id for e in evs if e.prev_id is not None)
    assert max(by_prev.values()) == 2          # the user turn has two assistant children


def test_edited_followup_has_three_children():
    evs = [e for e in _events("forks.json") if e.document_id == DOC_B]
    by_prev = Counter(e.prev_id for e in evs if e.prev_id is not None)
    assert max(by_prev.values()) == 3          # the assistant turn has three user children


def test_oldest_sibling_is_trunk():
    evs = [e for e in _events("forks.json") if e.document_id == DOC_A]
    branches = enumerate_branches(evs)
    trunk = [b for b in branches if "#" not in b.fork_doc_id]
    assert len(trunk) == 1
    assert trunk[0].fork_doc_id == DOC_A                      # clean anchor, no suffix
    assert trunk[0].turns[-1].content == "Original answer"   # oldest assistant = trunk leaf
    assert len(branches) == 2                                # one trunk + one fork branch


def test_multiroot_two_roots_same_document_id():
    evs = _events("multiroot.json")
    roots = [e for e in evs if e.prev_id is None]
    assert len(roots) == 2
    assert len({e.document_id for e in evs}) == 1
    # both roots are the two first-message versions
    assert {r.content for r in roots} == {"First version of question",
                                          "Edited version of question"}
```

- [ ] **Step 3: Run tests**

Run: `python -m pytest tests/test_ingest_chatgpt.py -v`
Expected: PASS — `build_events` and `enumerate_branches` (unchanged) resolve the emitted lineage. If a test fails, the bug is in `chatgpt.py`'s `key`/`parent_key`/sibling-ordering (not in the spine) — fix it there.

- [ ] **Step 4: Commit**

```bash
git add tests/fixtures/chatgpt/forks.json tests/fixtures/chatgpt/multiroot.json \
        tests/test_ingest_chatgpt.py
git commit -m "test(ingest): chatgpt forks, splitting, multi-root via build_events" \
  -m "Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 5: `document_id` stability + CLI end-to-end + idempotency

Proves the anchor is stable across trivial drift (retitling), and that ingesting through the real CLI path is idempotent and grows correctly.

**Files:**
- Test: `tests/test_normalizer_chatgpt.py` (stability), `tests/test_ingest_chatgpt.py` (CLI + idempotency)

- [ ] **Step 1: Write the stability test**

Append to `tests/test_normalizer_chatgpt.py`:

```python
import json as _json


def test_document_id_stable_across_retitle(tmp_path):
    base = _parse("linear.json")
    data = _json.loads(_text("linear.json"))
    data[0]["title"] = "A completely different title"
    p = tmp_path / "retitled.json"
    p.write_text(_json.dumps(data), encoding="utf-8")
    retitled = list(ChatGPTNormalizer().parse(p, p.read_text(encoding="utf-8")))
    assert base[0].document_id == retitled[0].document_id   # anchor ignores title
    assert base[0].meta["title"] != retitled[0].meta["title"]
```

- [ ] **Step 2: Write the CLI + idempotency tests**

Append to `tests/test_ingest_chatgpt.py`:

```python
import json
from spine.cli import main
from spine.ingest import ingest_path
from spine.log import EventLog


def test_cli_ingest_then_stats(tmp_path, capsys):
    db = tmp_path / "db"
    rc = main(["ingest", str(FIX / "linear.json"), "--source", "chatgpt", "--db", str(db)])
    assert rc == 0
    assert "n_new=4" in capsys.readouterr().out
    rc = main(["stats", "--db", str(db)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "count=4" in out and "chatgpt" in out


def test_reingest_same_file_is_noop(tmp_path):
    log = EventLog(tmp_path / "t.db")
    s1 = ingest_path(FIX / "linear.json", source="chatgpt", log=log, now=ING)
    s2 = ingest_path(FIX / "linear.json", source="chatgpt", log=log, now=ING)
    assert s1.n_new == 4 and s2.n_new == 0
    log.close()


def test_growth_appends_only_new_turns(tmp_path):
    # base = linear.json (4 turns); grown = same conversation + one extra Q/A round
    base = json.loads((FIX / "linear.json").read_text(encoding="utf-8"))
    grown = json.loads((FIX / "linear.json").read_text(encoding="utf-8"))
    grown[0]["mapping"]["u3"] = {"id": "u3", "parent": "a2", "message": {
        "id": "u3", "author": {"role": "user"}, "recipient": "all",
        "create_time": 1700000005.0,
        "content": {"content_type": "text", "parts": ["Third question"]}}}
    grown[0]["mapping"]["a3"] = {"id": "a3", "parent": "u3", "message": {
        "id": "a3", "author": {"role": "assistant"}, "recipient": "all",
        "create_time": 1700000006.0,
        "content": {"content_type": "text", "parts": ["Third answer"]}}}
    grown_path = tmp_path / "linear_grown.json"
    grown_path.write_text(json.dumps(grown), encoding="utf-8")

    log = EventLog(tmp_path / "t.db")
    b = ingest_path(FIX / "linear.json", source="chatgpt", log=log, now=ING)
    g = ingest_path(grown_path, source="chatgpt", log=log, now=ING)
    assert b.n_new == 4
    assert g.n_new == 2                       # only the two new turns
    assert g.n_duplicate == 4                 # unchanged prefix deduped
    roots = [e for e in log.read(0) if e.prev_id is None]
    assert len(roots) == 1                    # still one root
    log.close()
```

- [ ] **Step 3: Run tests**

Run: `python -m pytest tests/test_normalizer_chatgpt.py tests/test_ingest_chatgpt.py -v`
Expected: PASS (all). The growth test confirms content-hash idempotency: the unchanged 4-turn prefix hashes identically, only the 2 new turns append.

- [ ] **Step 4: Commit**

```bash
git add tests/test_normalizer_chatgpt.py tests/test_ingest_chatgpt.py
git commit -m "test: chatgpt document_id stability + CLI e2e + idempotency/growth" \
  -m "Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 6: Ground-truth verification on the real export + docs

Run the normalizer over the **real** (gitignored, never-committed) export, assert the structural facts from the spec, record the result in the spec, update STATE.md, and run the full suite.

**Files:**
- Modify: `docs/superpowers/specs/2026-06-06-chatgpt-normalizer-design.md` (verification note)
- Modify: `docs/STATE.md`
- Temp (NOT committed): `/tmp/verify_chatgpt_real.py`

- [ ] **Step 1: Write the verification script to /tmp (not committed)**

Create `/tmp/verify_chatgpt_real.py`:

```python
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, "src")
from spine.normalizer.chatgpt import ChatGPTNormalizer
from spine.ingest import build_events
from spine.sink.branches import enumerate_branches

P = Path("examples/local-only-OpenAI/conversations.json")
text = P.read_text(encoding="utf-8")
norm = ChatGPTNormalizer()
assert norm.detect(P, text), "detect failed on real export"
raws = list(norm.parse(P, text))
evs = build_events(raws, "2026-06-06T00:00:00+00:00")

docs = {e.document_id for e in evs}
ts_sources = Counter(e.ts_source for e in evs)
branches = []
by_doc = {}
for e in evs:
    by_doc.setdefault(e.document_id, []).append(e)
for d, group in by_doc.items():
    branches.extend(enumerate_branches(group))
trunk = [b for b in branches if "#" not in b.fork_doc_id]
forks = [b for b in branches if "#" in b.fork_doc_id]
fork_points = sum(1 for c in Counter(e.prev_id for e in evs if e.prev_id).values() if c > 1)

print(f"conversations (document_ids): {len(docs)}")
print(f"events: {len(evs)}  ts_source: {dict(ts_sources)}")
print(f"branches total: {len(branches)}  trunk: {len(trunk)}  fork: {len(forks)}")
print(f"fork points (prev_id with >1 child): {fork_points}")

assert len(docs) == 40, f"expected 40 conversations, got {len(docs)}"
assert len(trunk) == 40, f"expected 40 trunk branches, got {len(trunk)}"
assert len(branches) == 44, f"expected 44 total branches, got {len(branches)}"
assert ts_sources.get("ingest", 0) == 0, "all real messages have create_time -> original"
print("OK: real-export ground truth verified")
```

- [ ] **Step 2: Run it (from the repo root, real export present)**

Run: `python /tmp/verify_chatgpt_real.py`
Expected output ends with `OK: real-export ground truth verified`, showing `conversations: 40`, `trunk: 40`, `branches total: 44`, `fork: 4`, `ts_source: {'original': 297}`.

If counts differ, the export contents may differ from the introspected sample — record the **actual** numbers in Step 3 and reconcile with the spec rather than forcing the asserts.

- [ ] **Step 3: Record the verification note in the spec**

In `docs/superpowers/specs/2026-06-06-chatgpt-normalizer-design.md`, append to the end of §7 (after the "Ground-Truth-Verifikation" paragraph):

```markdown

**Verifikations-Ergebnis (2026-06-06):** Normalizer lokal über den realen Export
(`examples/local-only-OpenAI/conversations.json`, gitignored, nie committet) gelaufen:
**40 Konversationen**, 297 Events (alle `ts_source=original`), **44 Branches** (40 Trunk + 4 Fork),
3 Fork-Punkte — wie introspiziert. Keine Crashes, Bild-Part übersprungen. Export danach gelöscht.
```

(Replace the numbers with the actual output from Step 2 if they differ.)

- [ ] **Step 4: Update STATE.md**

In `docs/STATE.md`, under "## Nächste Schritte", change item 1 from a recommendation to a done-marker. Replace the line that begins `1. **ChatGPT-Normalizer (Bulk-Import)** — *empfohlen.*` with:

```markdown
1. ~~**ChatGPT-Normalizer (Bulk-Import)**~~ — ✅ **ABGESCHLOSSEN (2026-06-06):** `src/spine/normalizer/chatgpt.py` + Registry-Zeile; Anker=`conversation_id`, Filter user+sichtbare-Assistant, Trunk=ältester (`create_time`), Splitting/Forks/Multi-Root an synthetischen Fixtures + **realem Export ground-truth-verifiziert** (40 Konversationen / 44 Branches / 3 Fork-Punkte). Keine Spine-Änderung. Spec `docs/superpowers/specs/2026-06-06-chatgpt-normalizer-design.md`, Plan `docs/superpowers/plans/2026-06-06-chatgpt-normalizer.md`.
```

- [ ] **Step 5: Run the full test suite**

Run: `python -m pytest -q`
Expected: all tests pass (the prior 80 + the new chatgpt tests), 0 failures.

- [ ] **Step 6: Commit**

```bash
git add docs/superpowers/specs/2026-06-06-chatgpt-normalizer-design.md docs/STATE.md
git commit -m "docs: chatgpt normalizer ground-truth verification + STATE update" \
  -m "Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

(Do **not** commit `/tmp/verify_chatgpt_real.py` or anything under `examples/local-only-*`.)

---

## Self-Review

**Spec coverage:**
- Anchor = `conversation_id` (→ `id`) → Task 2 (`_parse_conversation`), test `test_linear_document_id_anchored_on_conversation_id`. ✓
- Node filter (user + visible assistant; drop root/system/tool/hidden/empty) → Task 2 `_keep` + Task 3 tests. ✓
- Code in answers kept → Task 3 `test_messy_code_in_answer_is_kept_verbatim`. ✓
- Parent-inversion, DFS pre-order, nearest-kept-ancestor, namespaced `key`/`parent_key` → Task 2 + Task 3 re-linking test. ✓
- Sibling order `create_time` asc, oldest = trunk → Task 4 `test_oldest_sibling_is_trunk`. ✓
- Multi-root supported → Task 4 `test_multiroot_two_roots_same_document_id`. ✓
- Content: join str parts, drop image → Task 3 `test_messy_multimodal_keeps_text_drops_image`. ✓
- ts from `create_time`, `ts_source=original` → Task 2 `test_linear_timestamps_from_create_time`. ✓
- meta `{title, conversation_id, source_file, node_id}` → Task 2 `test_linear_meta_fields`. ✓
- `detect` (JSON shape; rejects markdown/other JSON) → Task 1. ✓
- Registry + `--source` auto-derivation → Task 1 + Task 5 CLI test. ✓
- Splitting (multiple conversations/file) → Task 4 `test_forks_split_into_two_document_ids`. ✓
- Idempotency/growth → Task 5. ✓
- Authentic-synthetic fixtures + real-export ground-truth (never committed) → Tasks 1–5 fixtures + Task 6. ✓
- No spine changes → no task modifies `schema.py`/`ingest.py`/`cli.py`/`sink/`. ✓

**Placeholder scan:** No TBD/TODO; every code and test step shows complete content. ✓

**Type consistency:** `ChatGPTNormalizer`, `source="chatgpt"`, helpers `_text`/`_keep`/`_iso`, `_parse_conversation`, `RawEvent(... key=, parent_key=)`, `compute_document_id("chatgpt", conv_id)`, `enumerate_branches(...).fork_doc_id`/`.turns` — names match across tasks and the existing codebase signatures. ✓
