"""A human or agent page of the wiki as a topic page reads it (PageRecord) and its ref, `@` and
the URL-encoded path (`@homelab/ports.md`): how page data and the markers of a topic page cite
such a page. A leaf: it imports nothing of the wiki, so the page file and the sources modules
can both import it."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote, unquote

# The ref of a human or agent page: `@`, then its path relative to the repo, URL-encoded (`/`
# kept), so it never holds a blank, a bracket or anything else a marker `[…]` would trip on.
PAGE_REF = r"@[A-Za-z0-9_.~%/-]+"


def page_ref(path: str) -> str:
    """The ref of the page at `path` (relative to the repo, with `/`)."""
    return "@" + quote(path, safe="/")


def is_page_ref(ref: str) -> bool:
    """Whether a source ref names a human or agent page (PAGE_REF, `@` first) rather than a
    chat (pagefile.REF, which never starts with `@`)."""
    return ref.startswith("@")


def page_path_of(ref: str) -> str:
    """The path of the page a ref (page_ref) names. Raises ValueError on no PAGE_REF."""
    if not re.fullmatch(PAGE_REF, ref):
        raise ValueError(f"{ref!r} is not a page ref like @homelab/ports.md")
    return unquote(ref[1:])


@dataclass(frozen=True)
class PageRecord:
    """A human or agent page as the wiki reads it (sources.scan_pages). `path` is relative to the
    repo, with `/`; `author` the trimmed `author` of its front matter, None without one (a human
    page then); `title` the front matter's, else the first H1, else the file name without
    `.md`; `updated` a date YYYY-MM-DD or None; `tags` the strings of the `tags` list as
    written; `body` the text after the front matter (the whole text without one); `body_fp` the
    fingerprint of the body (as chatfile.body_fingerprint makes it): what a topic page keeps of
    the page; `template` the front matter's `template` ("" without one)."""
    path: str
    kind: Literal["human", "agent"]
    author: str | None
    title: str
    description: str
    updated: str | None
    tags: tuple[str, ...]
    body: str
    body_fp: str
    template: str = ""

    @property
    def ref(self) -> str:
        return page_ref(self.path)
