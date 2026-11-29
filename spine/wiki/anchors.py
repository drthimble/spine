"""The anchors of a wiki page's headings, as its forge builds them: a rule per forge. The forge
(spine/wiki/forges/) names its rule; the page (spine/wiki/pagefile.py) links and checks its
headings by it. A wiki without a forge uses Forgejo's."""
from __future__ import annotations

import re
from collections.abc import Callable

# A rule for heading anchors (slug; a forge's own in spine/wiki/forges/): (the heading, the count
# of each anchor so far) -> its anchor.
Slug = Callable[[str, dict[str, int]], str]


def slug(heading: str, seen: dict[str, int]) -> str:
    """The anchor of `heading` as Forgejo and Thalamus make it, the rule of a wiki on
    Forgejo or without a forge: its word characters joined by `-`, lowercase. `seen` counts the
    anchors of the page's headings so far (H1 included, in order) and is updated; a repeat gets
    `-1`, `-2`, …"""
    return numbered("-".join(re.findall(r"\w+", heading)).lower(), seen)


def numbered(base: str, seen: dict[str, int]) -> str:
    """`base`, or `base-1`, `base-2`, … for its repeats on the page (`seen` counts them and is
    updated)."""
    n = seen.get(base, 0)
    seen[base] = n + 1
    return f"{base}-{n}" if n else base
