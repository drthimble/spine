# spine/enrich/areas.py
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

# An area name is structure, so it is an English lowercase slug (it also becomes a Hindsight tag
# and the first segment of every topic path).
AREA_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

# Where a wiki brings its own areas, relative to the top of its working copy.
WIKI_AREAS_FILE = "_meta/areas.txt"


@dataclass(frozen=True)
class AreaList:
    """The closed set of areas a chat may be filed under, loaded from a text file (or merged
    from several).
    `names` keeps file order; `prompt_block` is the list (with optional per-area hints) as the
    LLM sees it; `hints` gives, per name in `names`, its hints (`()` when none are known)."""
    names: tuple[str, ...]
    prompt_block: str
    hints: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class AreaSource:
    """One list that contributes to the effective area list: `label` is "own" for the instance's
    own list, else the name of the wiki sink it comes from."""
    label: str
    areas: AreaList


@dataclass(frozen=True)
class EffectiveAreas:
    """The effective area list (own list and the wikis' lists, merged) and how reading went:
    `areas` is None exactly when `error` is set; `warnings` name the wikis left out; `sources`
    are the contributing lists in merge order."""
    areas: AreaList | None
    error: str | None
    warnings: tuple[str, ...]
    sources: tuple[AreaSource, ...]


class AreaListError(ValueError):
    """Raised on an area list whose content is invalid (not on an unreadable file)."""


def load_areas(path, *, allow_empty: bool = False) -> AreaList:
    """Parse an area list: one area per line, optionally `name: hint`; blank lines and `#` lines
    are skipped. Raises AreaListError on a name that is not a lowercase slug, a duplicate, or a
    list without areas (with `allow_empty`, that is the empty list instead). OSError and
    UnicodeDecodeError from reading the file propagate as-is."""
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
    if not entries and not allow_empty:
        raise AreaListError(f"{path}: no areas")
    return _area_list([(name, (hint,) if hint else ()) for name, hint in entries])


def merge_area_lists(lists: Iterable[AreaList]) -> AreaList:
    """Several area lists as one: every name once, where it first occurs; its hints from all
    lists in order, each once (compared without surrounding whitespace), joined with "; " in the
    prompt block. A list without hints (`hints` empty) contributes only its names."""
    merged: dict[str, list[str]] = {}
    for area_list in lists:
        for name, hints in zip(area_list.names,
                               area_list.hints or ((),) * len(area_list.names), strict=True):
            kept = merged.setdefault(name, [])
            for hint in hints:
                if hint.strip() not in kept:
                    kept.append(hint.strip())
    return _area_list([(name, tuple(hints)) for name, hints in merged.items()])


def _area_list(entries: list[tuple[str, tuple[str, ...]]]) -> AreaList:
    """The AreaList of (name, hints) entries in order, with its prompt block."""
    prompt_block = "\n".join(f"- {name}: {'; '.join(hints)}" if hints else f"- {name}"
                             for name, hints in entries)
    return AreaList(names=tuple(name for name, _ in entries), prompt_block=prompt_block,
                    hints=tuple(hints for _, hints in entries))
