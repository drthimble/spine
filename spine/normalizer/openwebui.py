"""OpenWebUI chats, which arrive two ways as the same file, `chat-export-*.json`, a JSON array of
chat objects:

- the browser export: OpenWebUI's own "Export chats", uploaded by the user; its file references
  carry no text;
- the API fetch: the chats of `/api/v1/chats/all`, written as `chat-export-api.json`, with the
  text of each referenced file (`/api/v1/files/{id}`) set at `files[i].file.data.content`.

A chat's messages are the tree in `chat.history.messages` (message id -> message, linked by
`parentId`); the stale `chat.messages` is never read. A message's text is its `content`,
stripped; for an answer whose `content` is empty, the `text` of the `output_text` parts of its
`output` entries of type `message`, each stripped, empty ones left out, joined with a blank line
(OpenWebUI versions that wrote the answer only there). Other `output` types (reasoning, tool
calls), `error`, `usage`, `sources` are not read. Older OpenWebUI versions wrote thinking and tool
calls as `<details type="reasoning|tool_calls|code_interpreter" …>…</details>` into an answer's
`content`: these blocks are removed (`_KNOWN_DETAILS`); a user's text is kept as written. A
message without text gives no event, nor does an answer still being written (`done` false: the
fetch may catch it half-way, and a half text would stay a wrong branch for good); their children
hang on the nearest kept ancestor. The placeholder title `New Chat` counts as no title, since
titles are frozen at first sight.

Each `type: "file"` entry of a user message's `files` with text (`attachment_text`, which keeps
out binary junk) becomes a user event of its own, a leaf under the message's event (or, without
one, under the nearest kept ancestor); a file id listed twice in one message is one leaf, its
first entry's. Nothing hangs on a leaf, so the main chain is the same
both ways and the fetch adds only the leaves. Images (`type: "image"`) stay out.

`detect` only asks for JSON. Before the first event, `parse` checks the whole file and rejects it
with a NormalizationError that says what does not fit and how often (see `_check`), so a file
whose format drifted fails loudly, never skipped quietly as a foreign file. `covers` tells the
archive whether a newer file still holds everything an older one did.

Ingest removes (`consume`s) a file once its events are in the log (a rejected file stays)."""
from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path

from spine.normalizer import openwebui_api
from spine.normalizer.base import epoch_iso, nearest_anchor, source_file, ts_fields, walk_tree
from spine.schema import NormalizationError, RawEvent, compute_document_id

SOURCE = "openwebui"
_ROLES = frozenset({"user", "assistant"})
# the title OpenWebUI shows until it has generated one
_PLACEHOLDER_TITLE = "New Chat"
# the blocks older OpenWebUI versions wrote into an answer's content, removed with their content
_KNOWN_DETAILS = re.compile(
    r'<details type="(reasoning|tool_calls|code_interpreter)"[^>]*>.*?</details>', re.DOTALL)
# any other details block left in an answer after the known ones are removed: rejected
_UNKNOWN_DETAILS = re.compile(r'<details type="([^"]*)"')
# control characters (Unicode Cc: C0, DEL, C1) other than \t \n \f \r: text with one is
# binary junk, not a text file
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f]")
# ends every rejection of a shape the normalizer does not read
_UNKNOWN_SHAPE = (": the openwebui normalizer does not know this shape (has the format"
                  " changed?); check that the file is an OpenWebUI chat export, else the"
                  " normalizer needs an update")


def _file_content(entry) -> str | None:
    """The raw `file.data.content` of an entry of a message's `files`, None when there is no
    such string."""
    if not isinstance(entry, dict):
        return None
    record = entry.get("file")
    data = record.get("data") if isinstance(record, dict) else None
    text = data.get("content") if isinstance(data, dict) else None
    return text if isinstance(text, str) else None


def attachment_text(entry: dict) -> str | None:
    """The text of `entry["file"]["data"]["content"]` (`entry` one element of a message's
    `files`), None when it is missing, empty or blank, or not textual: a NUL or any other control
    character (Unicode category Cc: U+0000-U+001F, U+007F-U+009F) but \\t, \\n, \\r and \\f
    marks binary junk OpenWebUI "extracted" anyway (a macOS alias file, its bytes read as Latin-1,
    holds C1 controls)."""
    text = _file_content(entry)
    if text is None or not text.strip() or _CONTROL.search(text):
        return None
    return text


def _messages(chat: dict) -> dict:
    """The chat's message tree (`_check` has made sure it is a dict)."""
    return chat["chat"]["history"]["messages"]


def _label(value) -> str:
    """A field value as it is named in a rejection: a string as is, anything else as its repr
    (so odd values can be collected and sorted)."""
    return value if isinstance(value, str) else repr(value)


def _output_parts(m: dict) -> list[str]:
    """The raw `text` of the `output_text` parts of the message's `output` entries of type
    `message`, in order. Anything else is skipped."""
    out = m.get("output")
    parts = []
    for o in out if isinstance(out, list) else []:
        if not (isinstance(o, dict) and o.get("type") == "message"
                and isinstance(o.get("content"), list)):
            continue
        parts.extend(p["text"] for p in o["content"]
                     if isinstance(p, dict) and p.get("type") == "output_text"
                     and isinstance(p.get("text"), str))
    return parts


def _output_text(m: dict) -> str:
    """The text of an answer's `output` (`_output_parts`), each part stripped, empty ones left
    out, joined with a blank line."""
    return "\n\n".join(t.strip() for t in _output_parts(m) if t.strip())


def _raw_text(m: dict) -> str:
    """The raw text `covers` compares: `content` when it is not blank, else the raw `output`
    parts joined with a blank line, the same fields the normalizer reads its text from (so an
    answer whose text lives only in `output` is protected too)."""
    return m["content"] if m["content"].strip() else "\n\n".join(_output_parts(m))


def _content(m: dict) -> str:
    """The message's text: its `content` stripped (in an answer, without the known details
    blocks); for an answer without one, the text of its `output`."""
    if m["role"] != "assistant":
        return m["content"].strip()
    return _KNOWN_DETAILS.sub("", m["content"]).strip() or _output_text(m)


def _check_shape(chats: list) -> None:
    """Reject chats and messages the normalizer cannot read at all, each with its count: a chat
    that is not a dict, one without a non-empty string `id`, one without `chat.history.messages`
    as a dict, a message that is not a dict, one without a non-empty string `id`, one whose `id`
    is not its key in the dict. Such a file is not an OpenWebUI chat export, or its format
    changed."""
    no_dict = sum(1 for c in chats if not isinstance(c, dict))
    if no_dict:
        raise NormalizationError(f"{no_dict} chats are not JSON objects{_UNKNOWN_SHAPE}")
    no_id = sum(1 for c in chats if not (isinstance(c.get("id"), str) and c["id"]))
    if no_id:
        raise NormalizationError(f"{no_id} chats have no id{_UNKNOWN_SHAPE}")

    def tree(c):
        inner = c.get("chat")
        history = inner.get("history") if isinstance(inner, dict) else None
        return history.get("messages") if isinstance(history, dict) else None
    no_tree = sum(1 for c in chats if not isinstance(tree(c), dict))
    if no_tree:
        raise NormalizationError(
            f"{no_tree} chats have no chat.history.messages dict{_UNKNOWN_SHAPE}")
    items = [(k, m) for c in chats for k, m in _messages(c).items()]
    no_dict = sum(1 for _, m in items if not isinstance(m, dict))
    if no_dict:
        raise NormalizationError(f"{no_dict} messages are not JSON objects{_UNKNOWN_SHAPE}")
    no_id = sum(1 for _, m in items if not (isinstance(m.get("id"), str) and m["id"]))
    if no_id:
        raise NormalizationError(f"{no_id} messages have no id{_UNKNOWN_SHAPE}")
    other = sum(1 for k, m in items if m["id"] != k)
    if other:
        raise NormalizationError(
            f"{other} messages have an id other than their key{_UNKNOWN_SHAPE}")


def _check(chats: list) -> None:
    """Reject a file that does not fit, over all its chats, before any event exists. The checks
    run in this order, the first that fails names its count:
    0. the shape (`_check_shape`): chats and messages the normalizer cannot read;
    1. a message whose `content` is not a string;
    2. a role other than `user` and `assistant`;
    3. a `parentId` that is neither None nor a message of the same chat: messages are missing,
       which would else give a second, duplicate branch;
    4. a details block in an answer's `content` of a type outside `_KNOWN_DETAILS`: an older
       format the normalizer does not know yet, whose content would else land in the answer.
    What only the walk sees comes after, from `_walk` (`walk_tree`), still before any event:
    messages no root reaches (their parents form a cycle)."""
    _check_shape(chats)
    msgs = [m for c in chats for m in _messages(c).values()]

    no_content = sum(1 for m in msgs if not isinstance(m.get("content"), str))
    if no_content:
        raise NormalizationError(
            f"{no_content} messages have no content string{_UNKNOWN_SHAPE}")

    roles = [_label(m.get("role")) for m in msgs
             if not (isinstance(m.get("role"), str) and m["role"] in _ROLES)]
    if roles:
        raise NormalizationError(
            f"unknown role(s) {sorted(set(roles))} ({len(roles)} messages)")

    orphans = 0
    for c in chats:
        tree = _messages(c)
        orphans += sum(1 for m in tree.values()
                       if not (m.get("parentId") is None
                               or (isinstance(m.get("parentId"), str)
                                   and m["parentId"] in tree)))
    if orphans:
        raise NormalizationError(
            f"{orphans} messages miss their parent in the chat: messages are missing (has the"
            f" export been cut, or the chat changed while it was written?); export again")

    types: set[str] = set()
    n_answers = 0
    for m in msgs:
        if m["role"] == "assistant":
            found = _UNKNOWN_DETAILS.findall(_KNOWN_DETAILS.sub("", m["content"]))
            if found:
                types.update(found)
                n_answers += 1
    if n_answers:
        raise NormalizationError(
            f"unknown <details> block type(s) {sorted(types)} in {n_answers} answers: an older"
            f" OpenWebUI format the openwebui normalizer does not know yet")


def _chats(text: str) -> list:
    """The chats of an export's text (a single chat dict counts as a list of one), after `_check`
    accepted them. ValueError when the text is no JSON, NormalizationError when it does not fit."""
    data = json.loads(text)
    chats = [data] if isinstance(data, dict) else data
    if not isinstance(chats, list):
        raise NormalizationError(
            f"the file is not a list of chats but a JSON {type(data).__name__}{_UNKNOWN_SHAPE}")
    _check(chats)
    return chats


def _walk(chat: dict) -> list[dict]:
    """The chat's messages in walk order (`walk_tree`, which rejects a parent cycle); a root has
    `parentId` None. Siblings by `timestamp`, then by their place in the parent's `childrenIds`,
    then by their place in the dict."""
    tree = _messages(chat)
    order = {mid: i for i, mid in enumerate(tree)}

    def sort_key(m: dict):
        ts = m.get("timestamp")
        ts = ts if isinstance(ts, (int, float)) and not isinstance(ts, bool) else 0
        parent = tree.get(m.get("parentId"))
        siblings = parent.get("childrenIds") if parent is not None else None
        siblings = siblings if isinstance(siblings, list) else []
        place = siblings.index(m["id"]) if m["id"] in siblings else len(siblings)
        return ts, place, order[m["id"]]

    return walk_tree(list(tree.values()), lambda m: m["id"], lambda m: m.get("parentId"),
                     sort_key)


def _raw_index(chats: list) -> tuple[dict, dict]:
    """`({(chat id, message id): raw text (`_raw_text`)}, {(chat id, message id, file id):
    raw file.data.content})` of accepted chats, for `covers`; a file id that is not a string
    counts by its repr (`_label`), so an odd one cannot break the lookup."""
    contents: dict[tuple, str] = {}
    files: dict[tuple, str] = {}
    for c in chats:
        for mid, m in _messages(c).items():
            contents[(c["id"], mid)] = _raw_text(m)
            entries = m.get("files")
            for entry in entries if isinstance(entries, list) else []:
                text = _file_content(entry)
                if text is not None:
                    files[(c["id"], mid, _label(entry.get("id")))] = text
    return contents, files


class OpenWebUINormalizer:
    source = SOURCE
    files_glob = "chat-export-*.json"  # the browser export's name, and the fetch's
    consume = True  # ingest removes a file once its events are in the log
    # IngestRun fetches a source with a `url` before it reads its folder (openwebui_api.fetch)
    fetch = staticmethod(openwebui_api.fetch)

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
        """The events of a JSON list of chats (a single chat dict counts as a list of one), after
        `_check` accepted the whole file."""
        chats = _chats(text)
        walks = [(chat, _walk(chat)) for chat in chats]  # a parent cycle rejects before any event
        file_name = source_file(path)
        for chat, order in walks:
            yield from self._parse_chat(chat, order, file_name)

    def covers(self, old: str, new: str) -> bool:
        """True when the export `new` still holds everything of `old`: every message of `old`
        (by chat and message id) is in `new` with a raw text (`_raw_text`: `content`, else the
        `output` text) that begins with the old one (an answer still written in `old` has
        grown), and every attachment text of `old` (by chat, message and file id) is in `new`
        unchanged. The raw fields count, not the normalized text; titles, tags and other fields
        do not count. False when either text is no export
        `parse` would accept, so an unreadable old file is kept as a backup."""
        try:
            old_contents, old_files = _raw_index(_chats(old))
            new_contents, new_files = _raw_index(_chats(new))
        except (ValueError, NormalizationError):
            return False
        return (all(k in new_contents and new_contents[k].startswith(v)
                    for k, v in old_contents.items())
                and all(new_files.get(k) == v for k, v in old_files.items()))

    def _parse_chat(self, chat: dict, order: list[dict], file_name: str) -> Iterator[RawEvent]:
        chat_id = chat["id"]                     # `_check` made sure it is a non-empty string
        document_id = compute_document_id(SOURCE, chat_id)
        title = chat.get("title")
        title = title if isinstance(title, str) and title != _PLACEHOLDER_TITLE else ""
        meta = chat.get("meta")
        tags = meta.get("tags") if isinstance(meta, dict) else None
        tree = _messages(chat)
        anchors: dict[str, str] = {}  # message id -> key of its event

        for m in order:
            mid = m["id"]
            ts, ts_source = ts_fields(epoch_iso(m.get("timestamp")))
            base = {"chat_id": chat_id, "message_id": mid, "parent_id": m.get("parentId"),
                    "title": title, "tags": tags if isinstance(tags, list) else [],
                    "archived": chat.get("archived"), "pinned": chat.get("pinned"),
                    "folder_id": chat.get("folder_id")}
            if m["role"] == "assistant":
                base["model"] = m.get("model")
            base["source_file"] = file_name

            def event(key, role, content, parent_key, extra=None):
                return RawEvent(
                    source=SOURCE, document_id=document_id, role=role, content=content,
                    ts=ts, ts_source=ts_source,
                    meta={**base, **(extra or {})}, key=key, parent_key=parent_key)

            # the event and the attachments hang here; children hang on the event only, never
            # on an attachment, else on the nearest kept ancestor
            anchor = nearest_anchor(m.get("parentId"),
                                    lambda p: tree[p].get("parentId") if p in tree else None,
                                    anchors)
            running = m["role"] == "assistant" and m.get("done") is False
            content = "" if running else _content(m)
            if content:
                key = f"{chat_id}:{mid}"
                yield event(key, m["role"], content, anchor)
                anchor = anchors[mid] = key
            if m["role"] != "user":
                continue
            entries = m.get("files")
            leaves: set[str] = set()  # a file listed twice is one leaf, not a repeated key
            for entry in entries if isinstance(entries, list) else []:
                if not (isinstance(entry, dict) and entry.get("type") == "file"):
                    continue          # images belong to the later images topic
                atext = attachment_text(entry)
                file_id = entry.get("id")
                leaf_key = f"{chat_id}:{mid}:file:{file_id}"
                if atext is not None and leaf_key not in leaves:
                    leaves.add(leaf_key)
                    yield event(leaf_key, "user", atext, anchor,
                                {"attachment": True, "file_id": file_id,
                                 "file_name": entry.get("name"),
                                 "content_type": entry.get("content_type")})
