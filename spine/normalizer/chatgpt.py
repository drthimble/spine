# spine/normalizer/chatgpt.py
from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path

from spine.normalizer.base import (epoch_iso, nearest_anchor, source_file, ts_fields,
                                   walk_tree)
from spine.schema import NormalizationError, RawEvent, compute_document_id

_VISIBLE_RECIPIENTS = (None, "all")


# Web-search answers carry markers in private-use characters: U+E200 type U+E202 data U+E201
# (type e.g. `cite`, `entity`, `i`; an `i` marker has several data fields, also split by
# U+E202), U+E203 ... U+E204 around a highlight, U+E206 alone after a paragraph. A marker ends
# before the next U+E200, so an unclosed one keeps its text (only its delimiters go). Only
# U+E200-U+E206 are removed: other private-use characters (the Apple logo, icon-font glyphs)
# are text a user typed.
_MARKER = re.compile("([ \t]*)\ue200([^\ue200-\ue202]*)(?:\ue202([^\ue200\ue201]*))?\ue201")
_MARKER_CHARS = re.compile("[\ue200-\ue206]")
_SOURCE_GROUPS = ("grouped_webpages", "grouped_webpages_model_predicted_fallback")


def _marker(m: re.Match) -> str:
    """An entity marker becomes the entity's name (its data is a JSON list: type, name, ...);
    any other marker, or an entity whose data is not readable, goes with the blanks before it."""
    if m[2] == "entity":
        try:
            data = json.loads(m[3] or "")
        except ValueError:
            data = None
        if isinstance(data, list) and len(data) > 1 and isinstance(data[1], str):
            return m[1] + data[1]
    return ""


def _sources(msg: dict) -> list[tuple[str, str]]:
    """(title, url) of the web-search sources in metadata.content_references: the items of the
    grouped_webpages groups (also model-predicted ones) and the sources of sources_footnote,
    each URL once, in order of first appearance. A source without a title shows its URL."""
    found: dict[str, str] = {}
    for ref in (msg.get("metadata") or {}).get("content_references") or []:
        if not isinstance(ref, dict):
            continue
        if ref.get("type") in _SOURCE_GROUPS:
            entries = ref.get("items")
        elif ref.get("type") == "sources_footnote":
            entries = ref.get("sources")
        else:
            continue
        for entry in entries or []:
            url = entry.get("url") if isinstance(entry, dict) else None
            if isinstance(url, str) and url and url not in found:
                title = entry.get("title")
                found[url] = title if isinstance(title, str) and title else url
    return [(title, url) for url, title in found.items()]


def _text(msg: dict) -> str:
    """Join the str elements of content.parts; skip non-str parts (e.g. image pointers). Strip
    the web-search markers and append the sources as a list of links."""
    parts = (msg.get("content") or {}).get("parts") or []
    text = "\n".join(p for p in parts if isinstance(p, str))
    text = _MARKER_CHARS.sub("", _MARKER.sub(_marker, text)).strip()
    sources = _sources(msg)
    if text and sources:
        text += "\n\nSources:\n" + "\n".join(f"- [{t}]({u})" for t, u in sources)
    return text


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
            f"nodes whose parent is not in their conversation's mapping: {n_nodes} (in "
            f"conversations: {n_convs}; messages are missing): the export is incomplete, or the "
            f"chatgpt normalizer needs an update")


def _check_shape(data) -> None:
    """Reject a file that is no list of ChatGPT conversations (objects with a `mapping`), and
    say so when it is claude.ai's."""
    if not isinstance(data, list) or not all(isinstance(c, dict) for c in data):
        raise NormalizationError("the file is no list of conversations; check that it is the"
                                 " conversations.json of a ChatGPT export")
    if any("chat_messages" in c for c in data):
        raise NormalizationError("this is a claude.ai export: add it to a Claude source")
    n = sum(1 for c in data if "mapping" not in c)
    if n:
        raise NormalizationError(f"{n} conversations have no mapping; check that the file is the"
                                 " conversations.json of a ChatGPT export")


class ChatGPTNormalizer:
    """The `conversations.json` of a ChatGPT data export. Ingest removes each file once its events
    are in the log, so the next run does not read it again (a rejected file stays)."""
    source = "chatgpt"
    files_glob = "conversations.json"
    consume = True  # ingest removes a file once its events are in the log

    def detect(self, path: Path | None, text: str) -> bool:
        """True for any JSON text: claude.ai's export has a `conversations.json` too, and a file
        in this source's folder that is no ChatGPT export must be rejected with the reason, not
        passed over in silence (`parse` does)."""
        try:
            json.loads(text)
        except (ValueError, TypeError):
            return False
        return True

    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]:
        data = json.loads(text)
        _check_shape(data)
        _check_orphans(data)
        walks = [(conv, _walk(conv)) for conv in data]   # a parent cycle rejects before any event
        file_name = source_file(path)
        for conv, order in walks:
            yield from self._parse_conversation(conv, order, file_name)

    def _parse_conversation(self, conv: dict, order: list[str],
                            file_name: str) -> Iterator[RawEvent]:
        conv_id = conv.get("conversation_id") or conv.get("id")
        if not conv_id:
            raise NormalizationError("chatgpt conversation missing conversation_id/id")
        document_id = compute_document_id(self.source, conv_id)
        title = conv.get("title") or ""
        mapping = conv.get("mapping") or {}
        anchors: dict[str, str] = {}  # node id -> key of its event (kept nodes only)

        for nid in order:
            node = mapping[nid]
            if not _keep(node):
                continue
            msg = node["message"]
            ts, ts_source = ts_fields(epoch_iso(msg.get("create_time")))
            key = f"{conv_id}:{nid}"
            yield RawEvent(
                source=self.source,
                document_id=document_id,
                role=(msg.get("author") or {}).get("role"),
                content=_text(msg),
                ts=ts,
                ts_source=ts_source,
                meta={"title": title, "conversation_id": conv_id,
                      "source_file": file_name, "node_id": nid},
                key=key,
                parent_key=nearest_anchor(node.get("parent"),
                                          lambda p: mapping[p].get("parent"), anchors),
            )
            anchors[nid] = key


def _walk(conv: dict) -> list[str]:
    """The node ids of the conversation's mapping in walk order (`walk_tree`): siblings by
    `create_time`, a node without one last, ties in mapping order."""
    mapping = conv.get("mapping") or {}

    def sort_key(nid: str) -> float:
        ct = (mapping[nid].get("message") or {}).get("create_time")
        return ct if isinstance(ct, (int, float)) else float("inf")

    return walk_tree(list(mapping), lambda nid: nid, lambda nid: mapping[nid].get("parent"),
                     sort_key)
