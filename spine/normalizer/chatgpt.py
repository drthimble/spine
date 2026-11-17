# spine/normalizer/chatgpt.py
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from spine.schema import NormalizationError, RawEvent, compute_document_id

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


def _check_orphans(data: list) -> None:
    """Reject a file with a node whose parent is neither None nor a node of its conversation's
    mapping, counted over all conversations before any event: messages are missing, and the
    node's subtree, which the walk from the root never reaches, would be lost with the
    consumed file."""
    n_nodes = n_convs = 0
    for conv in data:
        mapping = conv.get("mapping") or {}
        orphans = sum(1 for node in mapping.values()
                      if node.get("parent") is not None and node.get("parent") not in mapping)
        n_nodes += orphans
        n_convs += bool(orphans)
    if n_nodes:
        raise NormalizationError(
            f"{n_nodes} nodes in {n_convs} conversations have a parent that is not in the "
            f"conversation's mapping (messages are missing): the export is incomplete, or the "
            f"chatgpt normalizer needs an update")


class ChatGPTNormalizer:
    """The `conversations.json` of a ChatGPT data export. Ingest removes each file once its events
    are in the log, so the next run does not read it again (a rejected file stays)."""
    source = "chatgpt"
    files_glob = "conversations.json"
    consume = True  # ingest removes a file once its events are in the log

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
        _check_orphans(data)
        source_file = path.name if path is not None else ""
        for conv in data:
            yield from self._parse_conversation(conv, source_file)

    def _parse_conversation(self, conv: dict, source_file: str) -> Iterator[RawEvent]:
        conv_id = conv.get("conversation_id") or conv.get("id")
        if not conv_id:
            raise NormalizationError("chatgpt conversation missing conversation_id/id")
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

        # iterative pre-order DFS (explicit stack avoids Python's recursion-depth
        # limit on very long conversations); push children reversed so siblings
        # pop in sorted order -> oldest sibling is emitted first (the trunk).
        stack = list(reversed(children.get(None, [])))
        while stack:
            nid = stack.pop()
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
            for child in reversed(children.get(nid, [])):
                stack.append(child)
