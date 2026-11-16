"""The anchors of a wiki page's headings, as its forge builds them: a rule per forge. The forge
(spine/wiki/forge.py) names its rule; the page (spine/wiki/pagefile.py) links and checks its
headings by it. A wiki without a forge uses Forgejo's."""
from __future__ import annotations

import re
from collections.abc import Callable

# A rule for heading anchors (slug, gitlab_slug): (the heading, the count of each anchor so far)
# -> its anchor.
Slug = Callable[[str, dict[str, int]], str]


def slug(heading: str, seen: dict[str, int]) -> str:
    """The anchor of `heading` as Forgejo and the knowledge-proxy make it, the rule of a wiki on
    Forgejo or without a forge: its word characters joined by `-`, lowercase. `seen` counts the
    anchors of the page's headings so far (H1 included, in order) and is updated; a repeat gets
    `-1`, `-2`, …"""
    return _numbered("-".join(re.findall(r"\w+", heading)).lower(), seen)


def gitlab_slug(heading: str, seen: dict[str, int]) -> str:
    """The anchor of `heading` as GitLab makes it, the rule of a wiki on GitLab: lowercase, every
    character but word characters, `-` and the space removed, then every space a `-` (no run of
    `-` collapsed: "Fragen & Antworten" -> `fragen--antworten`), as gitlab.com does (checked
    2026-11); an older self-hosted GitLab may join runs of `-` into one, so a contents-line link
    to a heading with `&` or " - " may then jump nowhere. `seen` as in slug."""
    return _numbered(re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-"), seen)


def _numbered(base: str, seen: dict[str, int]) -> str:
    """`base`, or `base-1`, `base-2`, … for its repeats on the page (`seen` counts them and is
    updated)."""
    n = seen.get(base, 0)
    seen[base] = n + 1
    return f"{base}-{n}" if n else base
