# spine/normalizer/hermes.py
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from spine.normalizer.base import first_json_line
from spine.schema import NormalizationError, RawEvent, compute_document_id

SOURCE = "hermes"

# Hermes injects its own runtime scaffolding under the `user` role (cron prompts, context
# compaction summaries, system/model notes). These are system content lacking a distinct
# role -> dropped. A genuine attachment turn starts with "[The user sent" and is NOT here,
# so it survives. Stable strings emitted by Hermes itself; extend as Hermes evolves.
_INJECTED_USER_PREFIXES = (
    "[IMPORTANT: You are running as a scheduled cron job",
    "[IMPORTANT: Background process",
    "[CONTEXT COMPACTION",
    "[System note:",
    "[Note: model was just switched",
    "[Your active task list was preserved",
)

_KEEP_ROLES = {"user", "assistant"}

_UNKNOWN_SHAPE = (": the hermes normalizer does not know this shape (a truncated export, or has"
                  " the format changed?); check that the file is a complete Hermes session"
                  " export, else the normalizer needs an update")


def _kept_text(role, content) -> str | None:
    """Visible text to keep for a message, or None to drop it. Keeps non-empty
    user/assistant text; drops `tool`/`session_meta`, empty/None content, and
    Hermes-injected user scaffolding (the denylist)."""
    if role not in _KEEP_ROLES or not isinstance(content, str):
        return None
    text = content.strip()
    if not text:
        return None
    if role == "user" and text.startswith(_INJECTED_USER_PREFIXES):
        return None
    return text


def _meta(session: dict, message: dict, source_file: str) -> dict:
    return {
        "session_id": session.get("id"),
        "surface": session.get("source"),   # cli/telegram/cron/tui/api_server
        "model": session.get("model"),
        "title": session.get("title"),
        "message_id": message.get("id"),
        "finish_reason": message.get("finish_reason"),
        "source_file": source_file,
    }


class HermesNormalizer:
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
        """The events of every session of the file, after `_sessions` accepted the whole
        file."""
        source_file = path.name if path is not None else ""
        for d in _sessions(text):
            yield from self._parse_session(d, source_file)

    def _parse_session(self, d: dict, source_file: str) -> Iterator[RawEvent]:
        session = d["session"]                  # `_sessions` checked the shape
        session_id = session["id"]
        messages = d["messages"]
        document_id = compute_document_id(SOURCE, session_id)

        prev_key: str | None = None
        for m in messages:
            text = _kept_text(m.get("role"), m.get("content"))
            if text is None:
                continue
            key = f"{session_id}:{m['id']}"
            ts = m.get("timestamp")
            ts_source = "original" if isinstance(ts, str) and ts else "ingest"
            yield RawEvent(
                source=SOURCE,
                document_id=document_id,
                role=m.get("role"),
                content=text,
                ts=ts if ts_source == "original" else None,
                ts_source=ts_source,
                meta=_meta(session, m, source_file),
                key=key,
                parent_key=prev_key,
            )
            prev_key = key


def _has_id(value) -> bool:
    """A message id as Hermes writes it: an int (not a bool) or a non-empty string."""
    return (isinstance(value, int) and not isinstance(value, bool)) or (
        isinstance(value, str) and bool(value))


def _sessions(text: str) -> list[dict]:
    """The sessions of a session export, one JSON object per non-blank line. A file that does
    not fit is rejected as a whole before any event exists (ingest would else remove it with
    the skipped part); the checks run in this order, the first that fails names its count:
    a line that is not a JSON object (a truncated export: the first such line is named), a
    session without a non-empty string `session.id`, one without a `messages` list, a message
    that is not a JSON object, a message that would be kept (`_kept_text`) without an id (its
    key in the chain)."""
    sessions, bad = [], []
    for number, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            d = None
        if isinstance(d, dict):
            sessions.append(d)
        else:
            bad.append(number)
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
                    and not _has_id(m.get("id")))
    if no_msg_id:
        raise NormalizationError(f"messages without an id: {no_msg_id}{_UNKNOWN_SHAPE}")
    return sessions
