# spine/normalizer/claude_chat.py
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from spine.schema import NormalizationError, RawEvent, compute_document_id

SOURCE = "claude-chat"
_ROOT_SENTINEL = "00000000-0000-4000-8000-000000000000"
_SENDER_ROLE = {"human": "user", "assistant": "assistant"}


class ClaudeChatNormalizer:
    source = SOURCE
    files_glob = "claude-export.json"  # the combined file the export snippet downloads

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
        return iter(())  # implemented in Task 2
