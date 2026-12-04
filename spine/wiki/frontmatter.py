"""The front matter of a wiki file: the `key: value` lines between a first line `---` and the
next line `---`. A leaf: it imports nothing of the wiki, so every wiki module (authors among
them) can read a file's head."""
from __future__ import annotations

import json
import re


class FrontMatterError(ValueError):
    """Raised on a file without a front matter or a chat file with one the wiki cannot use; the
    message names the line, key or label."""


def parse_front_matter(text: str) -> dict:
    """The front matter of a file: the `key: value` lines between a first line `---` and the next
    line `---` (blank lines and `#` comments skipped). A value is read as JSON; failing that,
    `[a, b]` is a list of the unquoted items and anything else the text as a string, so
    YAML-style hand edits stay readable. No key is required. Raises FrontMatterError on no front
    matter or a line that is no `key: value` (naming the line)."""
    return _parse_front(text, block_lists=False)


def parse_page_front_matter(text: str) -> dict:
    """The front matter of a person's or an agent's page: parse_front_matter, and a key with no
    value followed directly by YAML list lines (`- item`, any indentation) is the list of those
    items, as strings (a quoted item read as JSON); blank and comment lines among them are
    skipped and a comment after an item (` # …`) is dropped. How people type `tags`. Spine's own
    files never use it: chat files and topic pages are read by parse_front_matter. A multi-line
    scalar (`description: >`) is still refused, naming its first line."""
    return _parse_front(text, block_lists=True)


# A line of a YAML block list: any indentation, `-`, a blank, the item.
_BLOCK_ITEM = re.compile(r"[ \t]*- (.*?)\s*")


# A comment at the end of a line: a blank, `#` and the rest, as YAML reads it.
_INLINE_COMMENT = re.compile(r"\s+#.*")


def _block_item(written: str) -> str:
    """The item of a block list line, as a string: a quoted item read as JSON, else as written
    (`5` too); a comment after it (` # …`) is dropped."""
    if written.startswith('"'):
        try:
            item, at = json.JSONDecoder().raw_decode(written)
        except ValueError:
            item, at = None, 0
        rest = written[at:].strip()
        if isinstance(item, str) and (not rest or rest.startswith("#")):
            return item
    return _INLINE_COMMENT.sub("", written)


def _parse_front(text: str, *, block_lists: bool) -> dict:
    lines, end = front_matter_lines(text)
    front: dict = {}
    number = 1
    while number < end:
        line = lines[number]
        number += 1
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep or not key.strip():
            raise FrontMatterError(f"line {number}: {line.strip()!r} is not key: value")
        items = []
        if block_lists and not value.strip():
            while number < end:
                following = lines[number]
                if following.strip() and not following.lstrip().startswith("#"):
                    match = _BLOCK_ITEM.fullmatch(following)
                    if match is None:
                        break
                    items.append(_block_item(match.group(1)))
                number += 1
        front[key.strip()] = items if items else _value(value.strip())
    return front


def front_matter_end(lines: list[str]) -> int | None:
    """The index of the line `---` that closes the front matter of a file split into `lines` (at
    `\\n`, so `\\r` stays on them): the first line `---` after the first one, if the first one is
    `---` (blanks at their end ignored); else None."""
    if lines[0].rstrip() != "---":
        return None
    return next((i for i, line in enumerate(lines) if i and line.rstrip() == "---"), None)


def front_matter_lines(text: str) -> tuple[list[str], int]:
    """The lines of `text` (split at `\\n`, so `\\r` stays on them) and the index of the line `---`
    that closes its front matter. Raises FrontMatterError without a front matter."""
    lines = text.split("\n")
    end = front_matter_end(lines)
    if end is None:
        raise FrontMatterError("no front matter (a line --- at the top, closed by another ---)")
    return lines, end


def _value(written: str):
    try:
        return json.loads(written)
    except ValueError:
        pass
    if written.startswith("[") and written.endswith("]"):
        inner = written[1:-1].strip()
        return [item.strip() for item in inner.split(",")] if inner else []
    return written
