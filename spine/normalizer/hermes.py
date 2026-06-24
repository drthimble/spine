# spine/normalizer/hermes.py
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from spine.schema import RawEvent, compute_document_id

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


def _first_json_line(text: str) -> dict | None:
    """Parse the first non-empty line as JSON; None on empty/invalid/non-dict."""
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except (ValueError, TypeError):
            return None
        return d if isinstance(d, dict) else None
    return None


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
    source = SOURCE
    files_glob = "session_export*.jsonl"  # flat: a file or a folder of dated exports

    def detect(self, path: Path | None, text: str) -> bool:
        d = _first_json_line(text)
        if not isinstance(d, dict):
            return False
        session = d.get("session")
        return (isinstance(session, dict) and "id" in session
                and isinstance(d.get("messages"), list))

    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]:
        source_file = path.name if path is not None else ""
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except (ValueError, TypeError):
                continue  # skip a malformed line (partial last line / drift)
            if isinstance(d, dict):
                yield from self._parse_session(d, source_file)

    def _parse_session(self, d: dict, source_file: str) -> Iterator[RawEvent]:
        session = d.get("session")
        if not isinstance(session, dict):
            return
        session_id = session.get("id")
        if not isinstance(session_id, str) or not session_id:
            return  # no stable anchor -> skip this session
        messages = d.get("messages")
        if not isinstance(messages, list):
            return
        document_id = compute_document_id(SOURCE, session_id)

        prev_key: str | None = None
        for m in messages:
            if not isinstance(m, dict):
                continue
            text = _kept_text(m.get("role"), m.get("content"))
            if text is None:
                continue
            key = f"{session_id}:{m.get('id')}"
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
