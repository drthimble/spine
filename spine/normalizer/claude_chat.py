# spine/normalizer/claude_chat.py
"""claude.ai chats, which arrive two ways and project to the same events:

- the console fetch: the console script (the app's settings, Sources › Script to copy; in the
  package `spine_app/web/static/claude_chat_export.js`) in the browser writes `claude-export*.json`,
  a JSON array of conversations whose messages carry `attachments`, `files` and `index`, each
  with the script's own field `spine` (`version`, `account`, `organization`);
- the official export: claude.ai's data export, zips with a `conversations.json` of the same
  conversations, or that file alone, with `account` and `injected_prompt_block`s. Up to November
  2026 it had no `attachments` and `files`; in December 2026 it brought the text of a text
  file attached that month as the console fetch does, but none of those attached up to November,
  which the console fetch brings.

A message's content comes only from its `content` blocks of type `text`, joined with a blank line
and stripped. Its `text` field is never read: it mixes thinking and "This block is not supported
on your current device yet." placeholders into the answer. `thinking`, `tool_use`, `tool_result`
and `injected_prompt_block` are dropped, and `document` and `image` as well, which only refer to an
attached file: the text of a text file is in `attachments`, that of a PDF in neither way. In an
answer the citation markup of a web search is dropped too (`_CITE`): the official export keeps it
in the text, the console fetch does not, and only equal text gives equal events both ways. A
message without text gives no main event; its children hang on the nearest kept ancestor.

Each text attachment becomes a user event of its own, a leaf under the message's
main event (or, without one, under the nearest kept ancestor). Children never hang on an
attachment, so the main chain is the same both ways and a user can switch between them without
duplicates: what brings attachments adds only the leaves. `enumerate_branches` folds the leaves
in right after their parent.

`detect` only asks for JSON. Before the first event, `parse` checks the whole file, its shape
first, and rejects it with a NormalizationError that says what does not fit, how often, and what
to do (see `_check`). So a file whose format drifted is rejected loudly, also in a folder scan,
never skipped quietly as a foreign file.

Both ways `consume` their files: ingest removes a file once its events are in the log, so the
next run does not read it again (a rejected file stays)."""
from __future__ import annotations

import json
import re
import zipfile
from collections.abc import Iterator
from pathlib import Path

from spine.normalizer.base import nearest_anchor, source_file, ts_fields, walk_tree
from spine.schema import NormalizationError, RawEvent, compute_document_id

SOURCE = "claude-chat"
_SENDER_ROLE = {"human": "user", "assistant": "assistant"}
# the parent claude.ai gives a chat's first message (several roots per chat are allowed)
ROOT_SENTINEL = "00000000-0000-4000-8000-000000000000"
# every block type the full official export and the console fetch carry
KNOWN_BLOCK_TYPES = frozenset({"text", "thinking", "tool_use", "tool_result",
                               "injected_prompt_block", "document", "image"})
# the web-search citation tags the official export leaves in an answer's text, as the real export
# spells them: `(cite index="3-1">` and `< cite index="3-1">`, plus the plain `<cite`; the
# console fetch shows the same text without them
_CITE = re.compile(r'[<(] ?cite index="[^"]*">|</cite>')
# ends every rejection of a shape the normalizer does not read
_UNKNOWN_SHAPE = (": the claude-chat normalizer does not know this shape (has the format"
                  " changed?); check that the file is a claude.ai chat export, else the"
                  " normalizer needs an update")


def _attachment_text(att) -> tuple[str, str, str] | None:
    """(file_name, file_type, text) for a text attachment, else None.
    Gate: non-empty `extracted_content` string with no NUL byte. Binary/image uploads
    live in `files[]` (no `extracted_content`) and never reach here — so claude-code's
    three-layer binary guard is unnecessary (claude-chat-normalizer-design §4.6)."""
    if not isinstance(att, dict):
        return None
    text = att.get("extracted_content")
    if not isinstance(text, str) or not text.strip() or "\x00" in text:
        return None
    return att.get("file_name") or "", att.get("file_type") or "", text


def _messages(conv: dict) -> list[dict]:
    """The conversation's messages (`_check` has made sure they are a list of dicts)."""
    return conv["chat_messages"]


def _label(value) -> str:
    """A field value as it is named in a rejection: a string as is, anything else as its repr
    (so odd values can be collected and sorted)."""
    return value if isinstance(value, str) else repr(value)


def _content(m: dict) -> str:
    """The `text` of the message's `text` blocks, joined with a blank line, stripped; in an
    answer without citation tags (`_CITE`). A user's own text is kept as written."""
    text = "\n\n".join(b.get("text") or "" for b in m["content"]
                         if isinstance(b, dict) and b.get("type") == "text")
    if m.get("sender") == "assistant":
        text = _CITE.sub("", text)
    return text.strip()


def _check_shape(convs: list) -> None:
    """Reject conversations and messages the normalizer cannot read at all, each with its count:
    a conversation that is not a dict, one without a non-empty string `uuid`, one without a
    `chat_messages` list, a message that is not a dict, a message without a `sender`, one without
    a non-empty string `uuid`. Such a file is not a claude.ai chat export, or its format
    changed."""
    no_dict = sum(1 for c in convs if not isinstance(c, dict))
    if no_dict:
        raise NormalizationError(f"{no_dict} conversations are not JSON objects{_UNKNOWN_SHAPE}")
    if any("mapping" in c for c in convs):
        raise NormalizationError("this is a ChatGPT export: add it to a ChatGPT source")
    no_uuid = sum(1 for c in convs if not (isinstance(c.get("uuid"), str) and c["uuid"]))
    if no_uuid:
        raise NormalizationError(f"{no_uuid} conversations have no uuid{_UNKNOWN_SHAPE}")
    no_list = sum(1 for c in convs if not isinstance(c.get("chat_messages"), list))
    if no_list:
        raise NormalizationError(
            f"{no_list} conversations have no chat_messages list{_UNKNOWN_SHAPE}")
    msgs = [m for c in convs for m in c["chat_messages"]]
    no_dict = sum(1 for m in msgs if not isinstance(m, dict))
    if no_dict:
        raise NormalizationError(f"{no_dict} messages are not JSON objects{_UNKNOWN_SHAPE}")
    no_sender = sum(1 for m in msgs if "sender" not in m)
    if no_sender:
        raise NormalizationError(f"{no_sender} messages have no sender{_UNKNOWN_SHAPE}")
    no_uuid = sum(1 for m in msgs if not (isinstance(m.get("uuid"), str) and m["uuid"]))
    if no_uuid:
        raise NormalizationError(f"{no_uuid} messages have no uuid{_UNKNOWN_SHAPE}")


def _scripted(conv: dict) -> bool:
    """Whether the console script fetched the chat: it adds the field `spine` to each."""
    return isinstance(conv.get("spine"), dict)


def _check(convs: list) -> None:
    """Reject a file that does not fit, over all its conversations, before any event exists.
    The checks run in this order, the first that fails names its count:
    0. the shape (`_check_shape`): conversations and messages the normalizer cannot read;
    1. a message without a `content` list: an old console file (`rendering_mode=raw`) whose
       only text is the polluted `text` field;
    2. a block type outside KNOWN_BLOCK_TYPES: the format changed, the user wants to stop;
    3. a sender other than `human` and `assistant`;
    4. a parent that is neither the sentinel nor a message of the same chat: messages are
       missing (an export of a time range, or a chat split across files), which would else give
       a second, duplicate branch;
    5. in the console script's chats (`_scripted`) no message carrying `attachments`
       at all: the fetch changed and attachments would be lost silently.
    6. also there, a message whose `text` says something while its `content` is empty or has
       only `text` blocks without a text: the format changed, and a chat taken as empty would
       count as fetched for good.
    What only the walk sees comes after, from `_walk` (`walk_tree`), still before any event: a
    uuid two messages share, and messages no root reaches (their parents form a cycle)."""
    _check_shape(convs)
    msgs = [m for conv in convs for m in _messages(conv)]

    raw = sum(1 for m in msgs if not isinstance(m.get("content"), list))
    if raw:
        raise NormalizationError(
            f"old console format without content blocks (rendering_mode=raw) in {raw} messages:"
            " fetch again with the current console script (the app's settings, Sources ›"
            " Script to copy; in the package spine_app/web/static/claude_chat_export.js)")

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

    fetched = [m for conv in convs if _scripted(conv) for m in _messages(conv)]
    # `text` is no source of content (above), but it tells that there is some; not beside a tool
    # call or thinking, for which it holds a placeholder.
    unread = sum(1 for m in fetched if str(m.get("text") or "").strip() and not _content(m)
                 and all(b["type"] == "text" for b in m["content"]))
    if unread:
        raise NormalizationError(f"{unread} messages have a text but no text block{_UNKNOWN_SHAPE}")
    if fetched and not any("attachments" in m for m in fetched):
        raise NormalizationError(
            "no message carries an attachments field: the console fetch has changed and"
            " attachments would be lost")


class ClaudeChatNormalizer:
    """Both ways in one format: what a file is, its content says (`_scripted`), never its name. A
    browser may have unpacked the export's zip (Safari does), which leaves the
    `conversations.json` that was in it, under that name or a numbered one."""
    source = SOURCE
    files_glob = ("claude-export*.json", "conversations*.zip", "conversations*.json")
    consume = True  # ingest removes a file once its events are in the log

    def read(self, path: Path) -> str:
        """The file as UTF-8 text; of a zip, the text of its one entry named exactly
        `conversations.json` (at the top, not in a folder). NormalizationError when a `.zip` is
        none, holds no such entry or more than one, or the entry is not UTF-8; an OSError passes
        (ingest says it cannot read the file)."""
        if path.suffix.lower() != ".zip":
            return path.read_text(encoding="utf-8")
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

    def detect(self, path: Path | None, text: str) -> bool:
        """True for any JSON text. Whether its shape fits is `parse`'s question, which rejects
        with a reason: a file in this source's folder whose format drifted must fail loudly, not
        be skipped as a foreign file."""
        try:
            json.loads(text)
        except (ValueError, TypeError):
            return False
        return True

    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]:
        """The events of a JSON list of conversations (a single conversation dict counts as a
        list of one), after `_check` accepted the whole file."""
        data = json.loads(text)
        convs = [data] if isinstance(data, dict) else data
        if not isinstance(convs, list):
            raise NormalizationError(
                f"the file is not a list of conversations but a JSON {type(data).__name__}"
                f"{_UNKNOWN_SHAPE}")
        _check(convs)
        walks = [(conv, _walk(conv)) for conv in convs]  # a parent cycle rejects before any event
        file_name = source_file(path)
        for conv, order in walks:
            yield from self._parse_conversation(conv, order, file_name)

    def versions(self, text: str) -> dict[str, str]:
        """The chats of a file the console script made, each with its state at claude.ai as the
        script listed it: the field `spine` the script adds to each. A chat without it counts as
        not fetched, so the script fetches it once more: claude.ai's official export may lack
        attachments, and only this field tells the two apart for sure."""
        data = json.loads(text)
        versions = {}
        for conv in [data] if isinstance(data, dict) else data:
            version = conv["spine"].get("version") if _scripted(conv) else None
            if isinstance(version, str) and version:
                versions[conv["uuid"]] = version
        return versions

    def _parse_conversation(self, conv: dict, order: list[dict],
                            file_name: str) -> Iterator[RawEvent]:
        conv_uuid = conv["uuid"]                 # `_check` made sure it is a non-empty string
        document_id = compute_document_id(SOURCE, conv_uuid)
        title = conv.get("name") or ""
        project_uuid = conv.get("project_uuid")
        by_uuid = {m["uuid"]: m for m in order}  # `_walk` made sure each has its own uuid
        anchors: dict[str, str] = {}  # message_uuid -> key of its main event
        origin = _origin(conv)

        for m in order:
            muid = m["uuid"]
            ts, ts_source = ts_fields(m.get("created_at"))
            base = {"conversation_uuid": conv_uuid, "message_uuid": muid,
                    "parent_message_uuid": m.get("parent_message_uuid"),
                    "sender": m.get("sender"), "title": title,
                    "project_uuid": project_uuid, "source_file": file_name, **origin}

            def event(key, role, content, parent_key, extra=None):
                return RawEvent(
                    source=SOURCE, document_id=document_id, role=role, content=content,
                    ts=ts, ts_source=ts_source,
                    meta={**base, **(extra or {})}, key=key, parent_key=parent_key)

            # the main event and the attachments hang here; children hang on the main event
            # only, never on an attachment, else on the nearest kept ancestor
            anchor = nearest_anchor(m.get("parent_message_uuid"),
                                    lambda p: by_uuid[p].get("parent_message_uuid")
                                    if p in by_uuid else None, anchors)
            content = _content(m)
            if content:
                key = f"{conv_uuid}:{muid}"
                yield event(key, _SENDER_ROLE[m["sender"]], content, anchor)
                anchor = anchors[muid] = key
            for n, att in enumerate(m.get("attachments") or []):
                got = _attachment_text(att)
                if got:
                    att_name, file_type, atext = got
                    yield event(f"{conv_uuid}:{muid}:att:{n}", "user", atext, anchor,
                                {"attachment": True, "file_name": att_name,
                                 "file_type": file_type, "attachment_id": att.get("id")})


def _origin(conv: dict) -> dict[str, str]:
    """Where the chat is from, for its events' meta, as far as the file says: `account_uuid`
    (the same id from both ways) and, from the console script, `organization_uuid`. Nothing
    uses them yet; a stored event's meta never changes, so they are kept from the start."""
    mark = conv["spine"] if _scripted(conv) else {}
    account = conv.get("account")
    account = account.get("uuid") if isinstance(account, dict) else mark.get("account")
    found = {"account_uuid": account, "organization_uuid": mark.get("organization")}
    return {key: value for key, value in found.items() if isinstance(value, str) and value}


def _walk(conv: dict) -> list[dict]:
    """The conversation's messages in walk order (`walk_tree`, which rejects a repeated uuid and
    a parent cycle); the sentinel parent (`_check` allows no other unknown parent) means a root.
    Siblings by `created_at`, then by `index` (the console fetch's) or else their place in the
    list."""
    msgs = _messages(conv)
    order = {id(m): i for i, m in enumerate(msgs)}

    def sort_key(m: dict):
        idx = m.get("index")
        return (m.get("created_at") or "", idx if isinstance(idx, int) else order[id(m)])

    return walk_tree(msgs, lambda m: m.get("uuid"),
                     lambda m: None if m.get("parent_message_uuid") == ROOT_SENTINEL
                     else m.get("parent_message_uuid"), sort_key)

