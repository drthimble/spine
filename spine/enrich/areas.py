# spine/enrich/areas.py
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

# An area name is structure, so it is an English lowercase slug (it also becomes a Hindsight tag
# and the first segment of every topic path).
AREA_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


@dataclass(frozen=True)
class AreaList:
    """The closed set of areas a chat may be filed under, loaded from a text file.
    `names` keeps file order; `prompt_block` is the list (with optional per-area hints) as the
    LLM sees it."""
    names: tuple[str, ...]
    prompt_block: str


class AreaListError(ValueError):
    """Raised on an area list whose content is invalid (not on an unreadable file)."""


def load_areas(path) -> AreaList:
    """Parse an area list: one area per line, optionally `name: hint`; blank lines and `#` lines
    are skipped. Raises AreaListError on a name that is not a lowercase slug, a duplicate, or a
    list without areas. OSError and UnicodeDecodeError from reading the file propagate as-is."""
    entries: list[tuple[str, str | None]] = []
    for lineno, raw in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if ":" in line:
            name, hint = line.split(":", 1)
            name, hint = name.strip(), hint.strip() or None
        else:
            name, hint = line, None
        if not AREA_SLUG.fullmatch(name):
            raise AreaListError(
                f"{path}:{lineno}: area {name!r} is not a lowercase slug (a-z, 0-9, '-')")
        if any(name == seen for seen, _ in entries):
            raise AreaListError(f"{path}:{lineno}: duplicate area {name!r}")
        entries.append((name, hint))
    if not entries:
        raise AreaListError(f"{path}: no areas")
    prompt_block = "\n".join(f"- {name}: {hint}" if hint else f"- {name}"
                             for name, hint in entries)
    return AreaList(names=tuple(name for name, _ in entries), prompt_block=prompt_block)
