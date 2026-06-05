# src/spine/normalizer/base.py
from __future__ import annotations

from pathlib import Path
from typing import Iterator, Protocol


class Normalizer(Protocol):
    source: str
    def detect(self, path: Path | None, text: str) -> bool: ...
    def parse(self, path: Path | None, text: str) -> Iterator: ...
