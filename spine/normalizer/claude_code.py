# spine/normalizer/claude_code.py
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from spine.schema import NormalizationError, RawEvent, compute_document_id

SOURCE = "claude-code"


def _first_json_line(text: str) -> dict | None:
    """Parse the first non-empty line as JSON; None on empty/invalid."""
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


class ClaudeCodeNormalizer:
    source = SOURCE
    files_glob = "**/*.jsonl"  # recursive: finds <id>.jsonl under a project dir or the root

    def detect(self, path: Path | None, text: str) -> bool:
        # Subagent transcripts live in <id>/subagents/agent-*.jsonl — reject by path.
        if path is not None:
            if "subagents" in path.parts or path.name.startswith("agent-"):
                return False
        d = _first_json_line(text)
        if d is None:
            return False
        return ("sessionId" in d and "uuid" in d and "type" in d
                and ("message" in d or "isSidechain" in d))

    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]:
        raise NotImplementedError  # implemented in a later task
