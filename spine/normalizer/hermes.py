# spine/normalizer/hermes.py
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from spine.schema import RawEvent, compute_document_id

SOURCE = "hermes"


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


class HermesNormalizer:
    source = SOURCE
    files_glob = "session_export*.jsonl"  # flat: a file or a folder of dated exports

    def detect(self, path: Path | None, text: str) -> bool:
        # JSONL: the first line is one session object {"session": {...}, "messages": [...]}.
        # Distinct from claude-code (top-level sessionId+type) and chatgpt/claude-chat
        # (the whole file is a single JSON array/object, so the first line is not a dict).
        d = _first_json_line(text)
        if not isinstance(d, dict):
            return False
        session = d.get("session")
        return (isinstance(session, dict) and "id" in session
                and isinstance(d.get("messages"), list))

    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]:
        raise NotImplementedError  # implemented in Task 3
