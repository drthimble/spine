# src/spine/normalizer/base.py
from __future__ import annotations

from pathlib import Path
from typing import Iterator, Protocol


class Normalizer(Protocol):
    source: str
    files_glob: str  # glob used to discover this source's files inside a directory
    def detect(self, path: Path | None, text: str) -> bool: ...
    def parse(self, path: Path | None, text: str) -> Iterator: ...
