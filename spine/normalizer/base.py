# spine/normalizer/base.py
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator, Protocol


class Normalizer(Protocol):
    """What ingest needs of a source's format. Two members are optional, so not part of the
    protocol (ingest asks with getattr): `read(path) -> str`, the text `detect` and `parse` get,
    for a file that is not the text itself (a zip; else ingest reads the file as UTF-8), and
    `consume: bool`, true when ingest removes each file once its events are in the log."""
    source: str
    files_glob: str  # glob used to discover this source's files inside a directory
    def detect(self, path: Path | None, text: str) -> bool: ...
    def parse(self, path: Path | None, text: str) -> Iterator: ...


def first_json_line(text: str) -> dict | None:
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
