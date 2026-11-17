# spine/normalizer/claude_chat.py
"""claude.ai chats, which arrive two ways and project to the same events:

- the console fetch: `tools/claude_chat_export.js` in the browser writes `claude-export*.json`, a
  JSON array of conversations whose messages carry `attachments`, `files` and `index`;
- the official export: claude.ai's data export, zips with a `conversations.json` of the same
  conversations, without `attachments`, `files` and `index` but with `injected_prompt_block`s.

A message's content comes only from its `content` blocks of type `text`, joined with a blank line
and stripped. Its `text` field is never read: it mixes thinking and "This block is not supported
on your current device yet." placeholders into the answer. `thinking`, `tool_use`, `tool_result`
and `injected_prompt_block` are dropped. A message without text gives no main event; its
children hang on the nearest kept ancestor.

Each text attachment (console only) becomes a user event of its own, a leaf under the message's
main event (or, without one, under the nearest kept ancestor). Children never hang on an
attachment, so the main chain is the same both ways and a user can switch between them without
duplicates: the console adds only the leaves. `enumerate_branches` folds the leaves in right after
their parent.

Before the first event, `parse` checks the whole file and rejects it with a NormalizationError
that says what does not fit, how often, and what to do (see `_check`).

Both ways `consume` their files: ingest removes a file once its events are in the log, so the
next run does not read it again (a rejected file stays)."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Iterator

from spine.schema import NormalizationError, RawEvent, compute_document_id

SOURCE = "claude-chat"
_SENDER_ROLE = {"human": "user", "assistant": "assistant"}
# the parent claude.ai gives a chat's first message (several roots per chat are allowed)
ROOT_SENTINEL = "00000000-0000-4000-8000-000000000000"
# every block type the full official export and the console fetch carry
KNOWN_BLOCK_TYPES = frozenset({"text", "thinking", "tool_use", "tool_result",
                               "injected_prompt_block"})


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


def _messages(conv: dict) -> list[dict]:
    return [m for m in (conv.get("chat_messages") or []) if isinstance(m, dict)]


def _label(value) -> str:
    """A field value as it is named in a rejection: a string as is, anything else as its repr
    (so odd values can be collected and sorted)."""
    return value if isinstance(value, str) else repr(value)


def _content(m: dict) -> str:
    """The `text` of the message's `text` blocks, joined with a blank line, stripped."""
    return "\n\n".join(b.get("text") or "" for b in m["content"]
                       if isinstance(b, dict) and b.get("type") == "text").strip()


def _check(convs: list[dict], require_attachments_field: bool) -> None:
    """Reject a file that does not fit, over all its conversations, before any event exists.
    The checks run in this order, the first that fails names its count:
    1. a message without a `content` list: an old console file (`rendering_mode=raw`) whose
       only text is the polluted `text` field;
    2. a block type outside KNOWN_BLOCK_TYPES: the format changed, the user wants to stop;
    3. a sender other than `human` and `assistant`;
    4. a parent that is neither the sentinel nor a message of the same chat: messages are
       missing (an export of a time range, or a chat split across files), which would else give
       a second, duplicate branch;
    5. with `require_attachments_field` (the console fetch), no message carrying `attachments`
       at all: the fetch changed and attachments would be lost silently."""
    msgs = [m for conv in convs for m in _messages(conv)]

    raw = sum(1 for m in msgs if not isinstance(m.get("content"), list))
    if raw:
        raise NormalizationError(
            f"old console format without content blocks (rendering_mode=raw) in {raw} messages:"
            f" fetch again with the current tools/claude_chat_export.js")

    types: set[str] = set()
    n_blocks = 0
    for m in msgs:
        for b in m["content"]:
            t = b.get("type") if isinstance(b, dict) else None
            if not (isinstance(t, str) and t in KNOWN_BLOCK_TYPES):
                types.add(_label(t))
                n_blocks += 1
    if n_blocks:
        raise NormalizationError(
            f"unknown content block type(s) {sorted(types)} ({n_blocks} blocks): this format is"
            f" not known to the claude-chat normalizer yet")

    senders = [_label(m.get("sender")) for m in msgs
               if not (isinstance(m.get("sender"), str) and m.get("sender") in _SENDER_ROLE)]
    if senders:
        raise NormalizationError(
            f"unknown sender(s) {sorted(set(senders))} ({len(senders)} messages)")

    orphans = 0
    for conv in convs:
        cmsgs = _messages(conv)
        uuids = {m.get("uuid") for m in cmsgs if isinstance(m.get("uuid"), str)}
        for m in cmsgs:
            p = m.get("parent_message_uuid")
            if not (isinstance(p, str) and (p == ROOT_SENTINEL or p in uuids)):
                orphans += 1
    if orphans:
        raise NormalizationError(
            f"{orphans} messages miss their parent in the conversation: messages are missing"
            f' (an export of a time range, or a chat split across files?); export "all" instead')

    if require_attachments_field and msgs and not any("attachments" in m for m in msgs):
        raise NormalizationError(
            "no message carries an attachments field: the console fetch has changed and"
            " attachments would be lost")


class ClaudeChatNormalizer:
    source = SOURCE
    files_glob = "claude-export*.json"  # combined baseline + dated weekly deltas (claude-export-YYYY-MM-DD.json)
    # the console fetch always carries `attachments`; the official export never does
    require_attachments_field = True
    consume = True  # ingest removes a file once its events are in the log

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
        convs = [c for c in (data if isinstance(data, list) else [data]) if isinstance(c, dict)]
        _check(convs, self.require_attachments_field)
        source_file = path.name if path is not None else ""
        for conv in convs:
            yield from self._parse_conversation(conv, source_file)

    def _parse_conversation(self, conv: dict, source_file: str) -> Iterator[RawEvent]:
        conv_uuid = conv.get("uuid")
        if not conv_uuid:
            raise NormalizationError("claude-chat conversation missing uuid")
        document_id = compute_document_id(SOURCE, conv_uuid)
        title = conv.get("name") or ""
        project_uuid = conv.get("project_uuid")
        msgs = _messages(conv)

        by_uuid = {m.get("uuid"): m for m in msgs if isinstance(m.get("uuid"), str)}
        order = {m.get("uuid"): i for i, m in enumerate(msgs)}

        # invert parent -> children; the sentinel (`_check` allows no other unknown parent)
        # means "root" (None).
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

        child_anchor: dict[str, str] = {}  # message_uuid -> key of its main event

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
            ts = m.get("created_at")
            ts_source = "original" if isinstance(ts, str) and ts else "ingest"
            base = {"conversation_uuid": conv_uuid, "message_uuid": muid,
                    "parent_message_uuid": m.get("parent_message_uuid"),
                    "sender": m.get("sender"), "title": title,
                    "project_uuid": project_uuid, "source_file": source_file}

            def event(key, role, content, parent_key, extra=None):
                return RawEvent(
                    source=SOURCE, document_id=document_id, role=role, content=content,
                    ts=ts if ts_source == "original" else None, ts_source=ts_source,
                    meta={**base, **(extra or {})}, key=key, parent_key=parent_key)

            # the main event and the attachments hang here; children hang on the main event
            # only, never on an attachment, else on the nearest kept ancestor
            anchor = nearest_kept(m.get("parent_message_uuid"))
            content = _content(m)
            if content:
                key = f"{conv_uuid}:{muid}"
                yield event(key, _SENDER_ROLE[m["sender"]], content, anchor)
                anchor = child_anchor[muid] = key
            for n, att in enumerate(m.get("attachments") or []):
                got = _attachment_text(att)
                if got:
                    file_name, file_type, atext = got
                    yield event(f"{conv_uuid}:{muid}:att:{n}", "user", atext, anchor,
                                {"attachment": True, "file_name": file_name,
                                 "file_type": file_type, "attachment_id": att.get("id")})
            for child in reversed(children.get(muid, [])):
                stack.append(child)


class ClaudeChatExportNormalizer(ClaudeChatNormalizer):
    """The official export: its zips (`conversations-000.zip`, more parts as
    `conversations-001.zip` …) each hold one `conversations.json`, which `read` gives to
    `detect` and `parse` as the text of the file. Its messages carry no `attachments`."""
    files_glob = "conversations-*.zip"
    require_attachments_field = False

    def read(self, path: Path) -> str:
        """The UTF-8 text of the zip's one entry named exactly `conversations.json` (at the top,
        not in a folder). NormalizationError when `path` is not a zip, holds no such entry or
        more than one, or the entry is not UTF-8; an OSError passes (ingest says it cannot read
        the file)."""
        try:
            with zipfile.ZipFile(path) as zf:
                entries = [i for i in zf.infolist() if i.filename == "conversations.json"]
                if not entries:
                    raise NormalizationError("the zip holds no conversations.json")
                if len(entries) > 1:
                    raise NormalizationError("the zip holds more than one conversations.json")
                data = zf.read(entries[0])
        except zipfile.BadZipFile as exc:
            raise NormalizationError("not a zip file") from exc
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise NormalizationError("conversations.json is not UTF-8") from exc
