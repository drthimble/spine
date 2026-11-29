# spine/normalizer/hermes.py
from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

from spine.normalizer.base import epoch_iso, first_json_line, json_lines, source_file, ts_fields
from spine.schema import NormalizationError, RawEvent, compute_document_id

SOURCE = "hermes"

# Hermes injects its own runtime scaffolding under the `user` role (cron prompts, system/model
# notes, finished background work, MCP reloads, code-edit reminders). These are system content
# lacking a distinct role -> dropped. A genuine attachment turn starts with "[The user sent" and
# is NOT here, so it survives. Stable strings emitted by Hermes itself; extend as Hermes evolves.
# A prefix counts only at the start of the text. Shared with the hermes-legacy normalizer.
INJECTED_USER_PREFIXES = (
    "[IMPORTANT: You are running as a scheduled cron job",
    "[IMPORTANT: Background process",
    "[System note:",
    "[Note: model was just switched",
    "[Your active task list was preserved",
    "[ASYNC DELEGATION COMPLETE",
    "[ASYNC DELEGATION BATCH COMPLETE",
    "[System: You edited code in this turn",
    "[IMPORTANT: MCP servers have been reloaded",
)
# Hermes' scaffolding under any role: a context compaction summary comes as `user` or as
# `assistant`. Shared with the hermes-legacy normalizer.
INJECTED_ANY_ROLE_PREFIXES = ("[CONTEXT COMPACTION",)
# A session's `source` whose sessions are no chat, dropped as a whole: a scheduled run, a
# subagent's own session. Shared with the hermes-legacy normalizer.
DROPPED_SESSION_SOURCES = frozenset({"cron", "subagent"})

_KEEP_ROLES = {"user", "assistant"}
# Hermes' own runtime messages: a turn the gateway shutdown broke off, an empty interrupted
# turn, a finished background process or subagent.
_RUNTIME_DISPLAY_KINDS = {"failed_turn", "hidden", "internal_notification"}

# The gateway's origin header before a user's text: `Gateway message origin …`, a JSON line, a
# hint line. A message the user sent while Hermes was working (display_kind `steer`) wraps it in
# an envelope: the opening line, the origin header, the user's text, the closing line.
_ORIGIN = "Gateway message origin"
_ORIGIN_HINT = "Do not guess a reply destination"
_STEER_OPEN = "[OUT-OF-BAND USER MESSAGE"
_STEER_CLOSE = "[/OUT-OF-BAND USER MESSAGE]"
# A message replayed after a context compaction: the opening line, the original text, then the
# compaction summary after the end line.
_PRIOR_OPEN = "[PRIOR CONTEXT"
_PRIOR_END = "[END OF PRIOR CONTEXT"

_UNKNOWN_SHAPE = (": the hermes normalizer does not know this shape (a truncated export, or has"
                  " the format changed?); check that the file is a complete Hermes session"
                  " export, else the normalizer needs an update")


def has_id(value) -> bool:
    """A message id as Hermes writes it: an int (not a bool) or a non-empty string. Kept here
    for hermes_legacy (the official export needs an int, `_int_id`)."""
    return (isinstance(value, int) and not isinstance(value, bool)) or (
        isinstance(value, str) and bool(value))


def _int_id(value) -> bool:
    """A message id of the official export: an int (not a bool), its order in the session."""
    return isinstance(value, int) and not isinstance(value, bool)


def _has_uid(value) -> bool:
    return isinstance(value, str) and bool(value)


def _unwrap_prior_context(text: str) -> str:
    """The original text of a replay `[PRIOR CONTEXT …]`, without the compaction summary after
    `[END OF PRIOR CONTEXT …`; another shape unchanged."""
    lines = text.split("\n")
    if not lines[0].startswith(_PRIOR_OPEN):
        return text
    end = next((i for i, line in enumerate(lines) if line.startswith(_PRIOR_END)), None)
    if end is None:
        return text
    return "\n".join(lines[1:end]).strip()


def _is_json_object(line: str) -> bool:
    try:
        return isinstance(json.loads(line), dict)
    except ValueError:
        return False


def _is_origin_header(lines: list[str]) -> bool:
    """Whether three lines are the gateway's origin header: its first line, one JSON object, the
    hint line."""
    return (lines[0].startswith(_ORIGIN) and _is_json_object(lines[1])
            and lines[2].startswith(_ORIGIN_HINT))


def unwrap_user_envelope(text: str) -> str:
    """The user's text of a `steer` envelope (after its fourth line, before the closing line) or
    of a bare origin header (after its third line); another shape (e.g. a multi-line origin JSON,
    no hint line) unchanged, rather than a silent loss. Shared with the hermes-legacy normalizer,
    whose messages carry the same envelopes without a `display_kind`."""
    lines = text.split("\n")
    if (len(lines) >= 5 and lines[0].startswith(_STEER_OPEN) and _is_origin_header(lines[1:4])
            and lines[-1] == _STEER_CLOSE):
        return "\n".join(lines[4:-1]).strip()
    if len(lines) >= 3 and _is_origin_header(lines[:3]):
        return "\n".join(lines[3:]).strip()
    return text


def _kept_text(m: dict) -> str | None:
    """Visible text to keep for a message, or None to drop it. Keeps non-empty user/assistant
    text; drops `tool`/`session_meta`, empty/None content, Hermes' runtime messages (by
    `display_kind`, an interrupted assistant turn) and Hermes-injected scaffolding (the
    denylists). A compaction replay and an envelope around a user message (`steer`, a bare
    origin header) give the text they wrap."""
    role, content = m.get("role"), m.get("content")
    if role not in _KEEP_ROLES or not isinstance(content, str):
        return None
    if m.get("display_kind") in _RUNTIME_DISPLAY_KINDS:
        return None
    display = m.get("display_metadata")
    if role == "assistant" and isinstance(display, dict) and display.get("interrupted"):
        return None
    text = _unwrap_prior_context(content.strip())
    if role == "user":
        text = unwrap_user_envelope(text)
    if not text or is_injected(role, text):
        return None
    return text


def is_injected(role: str, text: str) -> bool:
    """Whether a message's stripped text is Hermes-injected scaffolding (the denylists). Shared
    with the hermes-legacy normalizer."""
    return text.startswith(INJECTED_ANY_ROLE_PREFIXES) or (
        role == "user" and text.startswith(INJECTED_USER_PREFIXES))


def _meta(session: dict, message: dict, source_file: str) -> dict:
    return {
        "session_id": session.get("id"),
        "surface": session.get("source"),   # cli/telegram/tui/api_server
        "model": session.get("model"),
        "title": session.get("title"),
        "message_id": message.get("id"),
        "finish_reason": message.get("finish_reason"),
        "source_file": source_file,
    }


class HermesNormalizer:
    """Hermes' official session export (`hermes sessions export --format jsonl`), one JSON line
    per session, its fields flat beside `messages`. Ingest removes each file once its events
    are in the log, so the next run does not read it again (a rejected file stays)."""
    source = SOURCE
    files_glob = "session_export*.jsonl"  # flat: a folder of dated exports (a file is removed)
    consume = True  # ingest removes a file once its events are in the log

    def detect(self, path: Path | None, text: str) -> bool:
        """A session with an id and a messages list at the top level; the old export (hermes-
        legacy) wraps the session's fields in `session`."""
        d = first_json_line(text)
        if d is None:
            return False
        return (isinstance(d.get("id"), str) and bool(d["id"])
                and isinstance(d.get("messages"), list) and "session" not in d)

    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]:
        """The events of every session of the file but cron runs and subagent sessions, after
        `_sessions` accepted the whole file."""
        file_name = source_file(path)
        for d in _sessions(text):
            if d.get("source") not in DROPPED_SESSION_SOURCES:
                yield from self._parse_session(d, file_name)

    def _parse_session(self, d: dict, file_name: str) -> Iterator[RawEvent]:
        """The kept messages in `id` order, each `message_uid` once: its first occurrence (the
        original, with its own time) claims the uid even when it is dropped, so the replays
        after a context compaction fall away. A message without an int id cannot be kept
        (`_sessions` checked that) and has no place in the order: skipped."""
        session_id = d["id"]                    # `_sessions` checked the shape
        document_id = compute_document_id(SOURCE, session_id)
        messages = sorted((m for m in d["messages"] if _int_id(m.get("id"))),
                          key=lambda m: m["id"])

        seen: set[str] = set()
        prev_key: str | None = None
        for m in messages:
            uid = m.get("message_uid")
            if _has_uid(uid):
                if uid in seen:
                    continue
                seen.add(uid)
            text = _kept_text(m)
            if text is None:
                continue
            key = f"{session_id}:{m['id']}"
            ts, ts_source = ts_fields(epoch_iso(m.get("timestamp")))
            yield RawEvent(
                source=SOURCE,
                document_id=document_id,
                role=m.get("role"),
                content=text,
                ts=ts,
                ts_source=ts_source,
                meta=_meta(d, m, file_name),
                key=key,
                parent_key=prev_key,
            )
            prev_key = key


def _sessions(text: str) -> list[dict]:
    """The sessions of an export, one JSON object per non-blank line, the dropped ones (cron
    runs, subagent sessions) included. A file that does not fit is rejected as a whole before
    any event exists (ingest would else remove it with the skipped part); the checks run in this
    order, the first that fails names its count: a line that is not a JSON object (a truncated
    export: the first such line is named), a session without a non-empty string `id`, one
    without a `messages` list, a message that is not a JSON object, a message that would be kept
    (`_kept_text`) without an int id (its key in the chain and its order), one without a
    non-empty string `message_uid` (its identity across replays)."""
    sessions, bad = [], []
    for number, d in json_lines(text):
        if d is None:
            bad.append(number)
        else:
            sessions.append(d)
    if bad:
        raise NormalizationError(
            f"lines that are not JSON objects: {len(bad)} (first: line {bad[0]}){_UNKNOWN_SHAPE}")
    no_id = sum(1 for d in sessions if not (isinstance(d.get("id"), str) and d["id"]))
    if no_id:
        raise NormalizationError(f"sessions without an id: {no_id}{_UNKNOWN_SHAPE}")
    no_list = sum(1 for d in sessions if not isinstance(d.get("messages"), list))
    if no_list:
        raise NormalizationError(f"sessions without a messages list: {no_list}{_UNKNOWN_SHAPE}")
    messages = [m for d in sessions for m in d["messages"]]
    no_dict = sum(1 for m in messages if not isinstance(m, dict))
    if no_dict:
        raise NormalizationError(f"messages that are not JSON objects: {no_dict}{_UNKNOWN_SHAPE}")
    kept = [m for m in messages if _kept_text(m) is not None]
    no_msg_id = sum(1 for m in kept if not _int_id(m.get("id")))
    if no_msg_id:
        raise NormalizationError(f"messages without an id: {no_msg_id}{_UNKNOWN_SHAPE}")
    no_uid = sum(1 for m in kept if not _has_uid(m.get("message_uid")))
    if no_uid:
        raise NormalizationError(f"messages without a message_uid: {no_uid}{_UNKNOWN_SHAPE}")
    return sessions
