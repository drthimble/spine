# src/spine/normalizer/chatgpt.py
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from spine.schema import RawEvent, compute_document_id


class ChatGPTNormalizer:
    source = "chatgpt"

    def detect(self, path: Path | None, text: str) -> bool:
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            return False
        if not isinstance(data, list) or not data:
            return False
        first = data[0]
        return (isinstance(first, dict) and "mapping" in first
                and ("conversation_id" in first or "id" in first))

    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]:
        return iter(())  # implemented in Task 2
