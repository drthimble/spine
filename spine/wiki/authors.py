"""Who wrote a wiki file. The front matter line `author` tells: a name is a human, `spine:<name>`
a chat file, `spine` a topic page, `agent:<client>` an agent. No `author`, or a front matter
the wiki cannot read, is a human page: Spine does not touch it."""

from __future__ import annotations

import unicodedata
from typing import Literal

from spine.wiki.frontmatter import FrontMatterError, parse_front_matter

SPINE = "spine"
CHAT_PREFIX = "spine:"
AGENT_PREFIX = "agent:"

Kind = Literal["human", "chat", "topic", "agent"]


def chat_author(name: str) -> str:
    """The `author` of the chat files of the user `name`."""
    return f"{CHAT_PREFIX}{name}"


def kind_of(author: object) -> Kind:
    """The kind of writer an `author` value names; trimmed, case matters, anything else (no
    string, empty) is a human."""
    if not isinstance(author, str):
        return "human"
    author = author.strip()
    if author == SPINE:
        return "topic"
    if author.startswith(CHAT_PREFIX):
        return "chat"
    if author.startswith(AGENT_PREFIX):
        return "agent"
    return "human"


def file_kind(text: str) -> Kind:
    """The kind of writer of the file `text`, by its front matter's `author` (kind_of); a front
    matter the wiki cannot read is a human's."""
    try:
        front = parse_front_matter(text)
    except FrontMatterError:
        return "human"
    return kind_of(front.get("author"))


def owned_by_spine(text: str) -> bool:
    """Whether the file `text` is Spine's own: a chat file or a topic page. A front matter the
    wiki cannot read is not."""
    return file_kind(text) in ("chat", "topic")


def name_problem(name: str) -> str | None:
    """Why `name` cannot be the name in a `spine:<name>` author (and so no maintainer either),
    or None. `spine` is reserved: as an `author` it marks Spine's topic pages, so a person's
    pages under that name would count as Spine's."""
    if not name.strip():
        return "the name is empty"
    if name == SPINE:
        return "the name 'spine' is reserved for Spine's topic pages"
    if name != name.strip():
        return "the name has surrounding whitespace"
    if ":" in name:
        return "the name has a colon"
    if any(unicodedata.category(c) in ("Cc", "Cs") for c in name):
        return "the name has a control character"
    return None
