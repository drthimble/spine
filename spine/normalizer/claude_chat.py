# spine/normalizer/claude_chat.py
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from spine.schema import NormalizationError, RawEvent, compute_document_id

SOURCE = "claude-chat"
_ROOT_SENTINEL = "00000000-0000-4000-8000-000000000000"
_SENDER_ROLE = {"human": "user", "assistant": "assistant"}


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


class ClaudeChatNormalizer:
    source = SOURCE
    files_glob = "claude-export*.json"  # combined baseline + dated weekly deltas (claude-export-YYYY-MM-DD.json)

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
