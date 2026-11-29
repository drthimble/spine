# spine/normalizer/hermes_legacy.py
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from spine.normalizer.base import first_json_line, json_lines, source_file, ts_fields
from spine.normalizer.hermes import (DROPPED_SESSION_SOURCES, has_id, is_injected,
                                     unwrap_user_envelope)
from spine.schema import NormalizationError, RawEvent, compute_document_id

SOURCE = "hermes"

_KEEP_ROLES = {"user", "assistant"}

_UNKNOWN_SHAPE = (": the hermes-legacy normalizer does not know this shape (a truncated export, or"
                  " has the format changed?); check that the file is a complete Hermes session"
                  " export, else the normalizer needs an update")


def _kept_text(role, content) -> str | None:
    """Visible text to keep for a message, or None to drop it. Keeps non-empty
    user/assistant text; drops `tool`/`session_meta`, empty/None content, and
    Hermes-injected scaffolding (the denylists shared with the hermes normalizer). An envelope
    around a user message gives the text it wraps, as in the hermes normalizer."""
    if role not in _KEEP_ROLES or not isinstance(content, str):
        return None
    text = content.strip()
    if role == "user":
        text = unwrap_user_envelope(text)
    if not text or is_injected(role, text):
        return None
    return text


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


class HermesLegacyNormalizer:
    """A Hermes session export, one JSON line per session. Ingest removes each file once its events
    are in the log, so the next run does not read it again (a rejected file stays)."""
    source = SOURCE
    files_glob = "session_export*.jsonl"  # flat: a folder of dated exports (a file is removed)
    consume = True  # ingest removes a file once its events are in the log

    def detect(self, path: Path | None, text: str) -> bool:
        d = first_json_line(text)
        if d is None:
            return False
        session = d.get("session")
        return (isinstance(session, dict) and "id" in session
                and isinstance(d.get("messages"), list))

    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]:
        """The events of every session of the file but cron runs and subagent sessions (their
        `session.source`), after `_sessions` accepted the whole file."""
        file_name = source_file(path)
        for d in _sessions(text):
            if d["session"].get("source") not in DROPPED_SESSION_SOURCES:
                yield from self._parse_session(d, file_name)

    def _parse_session(self, d: dict, file_name: str) -> Iterator[RawEvent]:
        """The kept messages in file order. After a context compaction the old format repeats
        earlier turns with their role, text and time (it has no `message_uid`): a kept message
        equal in all three to an earlier kept one is such a repeat and is skipped. Without a time
        a repeat cannot be told from a new turn: kept."""
        session = d["session"]                  # `_sessions` checked the shape
        session_id = session["id"]
        messages = d["messages"]
        document_id = compute_document_id(SOURCE, session_id)

        seen: set[tuple[str, str, str]] = set()
        prev_key: str | None = None
        for m in messages:
            text = _kept_text(m.get("role"), m.get("content"))
            if text is None:
                continue
            ts, ts_source = ts_fields(m.get("timestamp"))
            if ts is not None:
                turn = (m.get("role"), text, ts)
                if turn in seen:
                    continue
                seen.add(turn)
            key = f"{session_id}:{m['id']}"
            yield RawEvent(
                source=SOURCE,
                document_id=document_id,
                role=m.get("role"),
                content=text,
                ts=ts,
                ts_source=ts_source,
                meta=_meta(session, m, file_name),
                key=key,
                parent_key=prev_key,
            )
            prev_key = key


def _sessions(text: str) -> list[dict]:
    """The sessions of a session export, one JSON object per non-blank line, the dropped ones
    (cron runs, subagent sessions) included. A file that does not fit is rejected as a whole
    before any event exists (ingest would else remove it with the skipped part); the checks run
    in this order, the first that fails names its count: a line that is not a JSON object (a
    truncated export: the first such line is named), a session without a non-empty string
    `session.id`, one without a `messages` list, a message that is not a JSON object, a message
    that would be kept (`_kept_text`) without an id (its key in the chain)."""
    sessions, bad = [], []
    for number, d in json_lines(text):
        if d is None:
            bad.append(number)
        else:
            sessions.append(d)
    if bad:
        raise NormalizationError(
            f"lines that are not JSON objects: {len(bad)} (first: line {bad[0]}){_UNKNOWN_SHAPE}")
    no_id = sum(1 for d in sessions
                if not (isinstance(d.get("session"), dict)
                        and isinstance(d["session"].get("id"), str) and d["session"]["id"]))
    if no_id:
        raise NormalizationError(f"sessions without an id: {no_id}{_UNKNOWN_SHAPE}")
    no_list = sum(1 for d in sessions if not isinstance(d.get("messages"), list))
    if no_list:
        raise NormalizationError(f"sessions without a messages list: {no_list}{_UNKNOWN_SHAPE}")
    messages = [m for d in sessions for m in d["messages"]]
    no_dict = sum(1 for m in messages if not isinstance(m, dict))
    if no_dict:
        raise NormalizationError(f"messages that are not JSON objects: {no_dict}{_UNKNOWN_SHAPE}")
    no_msg_id = sum(1 for m in messages
                    if _kept_text(m.get("role"), m.get("content")) is not None
                    and not has_id(m.get("id")))
    if no_msg_id:
        raise NormalizationError(f"messages without an id: {no_msg_id}{_UNKNOWN_SHAPE}")
    return sessions
