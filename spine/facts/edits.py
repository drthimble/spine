from __future__ import annotations

import difflib
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from spine.wiki.chatfile import front_matter_end
from spine.wiki.records import PageRecord
from spine.wiki.sources import read_ignore, scan_pages
from spine.wiki.topics import normalize_label


@dataclass(frozen=True)
class PageInfo:
    path: str
    title: str
    template: str
    description: str
    headings: tuple[str, ...]
    tags: tuple[str, ...] = ()      # the page's tags, as written


@dataclass(frozen=True)
class Edit:
    kind: str                  # "change" | "same"
    entries: tuple[int, ...]   # indices into the list of entries given to the LLM
    old: str
    new: str
    reason: str


def _headings(body: str) -> tuple[str, ...]:
    """The headings of `body` outside code blocks, as written, but the first H1 (the title)."""
    headings, fenced, title = [], False, False
    for line in body.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        if fenced or not line.startswith("#"):
            continue
        heading = line.strip()
        if heading.startswith("# ") and not title:
            title = True
        else:
            headings.append(heading)
    return tuple(headings)


def _info(page: PageRecord) -> PageInfo:
    return PageInfo(page.path, page.title, page.template, page.description,
                    _headings(page.body), page.tags)


def page_index(repo: Path) -> list[PageInfo]:
    """The human pages of the wiki checkout `repo`, sorted by path: the pages scan_pages reads
    (with the wiki's `ignore` globs; so never Spine's files at the top, the year lists, a path
    with a segment that starts with `_`, a linked file, a chat file, a file it cannot read) whose
    kind is "human". `title`, `description` and `template` as scan_pages reads them, `headings`
    the other headings of the body (_headings), `tags` as written."""
    scan = scan_pages(repo, read_ignore(repo))
    return [_info(scan.pages[path]) for path in sorted(scan.pages)
            if scan.pages[path].kind == "human"]


def _firsts(tags: Sequence[str]) -> set[str]:
    """The first segments of `tags`, normalised like a label (empty ones dropped)."""
    return {label.split("/")[0] for label in map(normalize_label, tags) if label}


def pages_for(tags: Sequence[str], index: Sequence[PageInfo]) -> tuple[str, ...]:
    """The paths of the pages of `index` (in its order) a fact with `tags` may go to: those with
    a tag whose first segment is among the first segments of `tags` (both normalised like a
    label). A page without tags matches nothing."""
    wanted = _firsts(tags)
    return tuple(page.path for page in index if _firsts(page.tags) & wanted)


def _span(text: str, old: str) -> tuple[int, int] | str:
    """(start, end) of the only occurrence of `old`, else the reason why not."""
    if not old:
        return "old is empty"
    count = text.count(old)
    if count == 0:
        return (f"old text not found in the page: {old!r}; copy old from the page character "
                f"for character (matching is exact, spaces and line breaks included)")
    if count > 1:
        return f"old text found {count} times, it must be exactly once: {old!r}"
    start = text.index(old)
    return start, start + len(old)


def front_matter_length(text: str) -> int:
    """How many characters of `text` its front matter takes, its closing `---` line with its
    line end included (chatfile.front_matter_end); 0 without one."""
    lines = text.split("\n")
    end = front_matter_end(lines)
    return 0 if end is None else min(len(text), sum(len(line) + 1 for line in lines[:end + 1]))


def _edit_error(text: str, front_matter: int, number: int, edit: Edit, n: int,
                seen: set[int], spans: list[tuple[int, int, int]]) -> str | None:
    """Why the edit `number` does not fit `text` and the `n` entries, after the edits that fit
    before it (their entries `seen`, their `spans`); None if it fits, and then its entries and
    its span are added to them."""
    if edit.kind not in ("change", "same"):
        return (f"edit {number}: kind {edit.kind!r} is none of change, same (to add something, "
                f"change the line(s) it belongs next to into those lines plus the new ones)")
    mine: set[int] = set()
    for index in edit.entries:
        if not 0 <= index < n:
            return f"edit {number}: entry {index} is out of range (0 to {n - 1})"
        if index in seen or index in mine:
            return f"edit {number}: entry {index} is named more than once"
        mine.add(index)
    span = None
    if edit.kind == "change":
        if not edit.entries:
            return f"edit {number} ({edit.kind}): an edit names at least one entry"
        span = _span(text, edit.old)
        if isinstance(span, str):
            return f"edit {number} ({edit.kind}): {span}"
        if span[0] < front_matter:
            return (f"edit {number} ({edit.kind}): old lies in the front matter (the lines from "
                    f"the first `---` to the next); the front matter is never edited, take old "
                    f"from the page's body")
        for start, end, other in spans:
            if span[0] < end and start < span[1]:
                return f"edits {other} and {number} overlap in the page text"
    seen |= mine
    if span is not None:
        spans.append((span[0], span[1], number))
    return None


def check_edits(text: str, edits: list[Edit], n: int) -> None:
    """Raise ValueError saying exactly what is wrong if `edits` do not fit `text` and the `n`
    entries: a kind other than change and same, an `old` (of a change) that is empty or not
    exactly once in the text or that reaches into the front matter (confirm never edits it), two
    changes whose `old` share a character, a change that names no entry, an entry index twice,
    not at all or outside range(n). `same` edits need no `old`."""
    front_matter = front_matter_length(text)
    spans: list[tuple[int, int, int]] = []
    seen: set[int] = set()
    for number, edit in enumerate(edits):
        error = _edit_error(text, front_matter, number, edit, n, seen, spans)
        if error is not None:
            raise ValueError(error)
    for index in range(n):
        if index not in seen:
            raise ValueError(f"entry {index} has no edit")


def valid_edits(text: str, edits: list[Edit], n: int) -> tuple[list[Edit], list[str]]:
    """The edits that fit on their own, in order, as check_edits checks each (an edit that
    names an entry of one kept before it, or overlaps one, goes), and why each other one goes.
    An entry no kept edit names is no error here: its fact waits for the next run."""
    front_matter = front_matter_length(text)
    spans: list[tuple[int, int, int]] = []
    seen: set[int] = set()
    kept: list[Edit] = []
    dropped: list[str] = []
    for number, edit in enumerate(edits):
        error = _edit_error(text, front_matter, number, edit, n, seen, spans)
        if error is None:
            kept.append(edit)
        else:
            dropped.append(error)
    return kept, dropped


def fit_old(text: str, edit: Edit) -> Edit:
    """`edit` with the page's own text as `old` when its `old` is not in `text` but is exactly
    once if spaces and tabs at line ends are ignored (they are invisible, and the LLM moves or
    drops them: the two spaces of a Markdown line break); else `edit` as it is. A space inside a
    line or at its start is text and must match."""
    if edit.kind != "change" or not edit.old or edit.old in text:
        return edit
    lines = edit.old.split("\n")
    parts = []
    for number, line in enumerate(lines):
        bare = re.escape(line.rstrip(" \t"))
        if number < len(lines) - 1:
            parts.append(bare + r"[ \t]*")
        elif line != line.rstrip(" \t"):        # the last line ends in spaces: at a line end
            parts.append(bare + r"[ \t]*(?=\n|\Z)")
        else:
            parts.append(bare)
    found = list(re.finditer("\n".join(parts), text))
    if len(found) != 1 or not found[0].group():
        return edit
    return replace(edit, old=found[0].group())


def apply(text: str, kind: str, old: str, new: str) -> str | None:
    """`text` with `old` replaced by `new`, or None if `old` is not exactly once in it or `kind`
    is not change (a proposal of a kind since dropped: its place counts as changed). Something
    new comes as a change of the line(s) it belongs next to into those lines plus the new ones.
    Matching is exact, no whitespace tolerance."""
    if kind != "change":
        return None
    span = _span(text, old)
    if isinstance(span, str):
        return None
    start, end = span
    return text[:start] + new + text[end:]


def with_line_ends(text: str, old: str, new: str) -> tuple[str, str]:
    """`old` and `new` with the line ends of the page `text`, for apply and context. The LLM
    saw the page with every line end read as LF, so on a page with a CRLF in it every line end
    of `old` and `new` becomes CRLF: the edit brings no bare LF into a CRLF page. On a page with
    mixed line ends an `old` across one of its bare LFs then matches nothing (apply: None, the
    place changed). A page without CRLF: both as given."""
    if "\r\n" not in text:
        return old, new
    old, new = (s.replace("\r\n", "\n").replace("\n", "\r\n") for s in (old, new))
    return old, new


def context(text: str, kind: str, old: str, new: str,
            lines: int = 5) -> list[tuple[str, str]] | None:
    """The edit as a diff of its place with `lines` lines of context, as `(" "|"-"|"+", line)`
    pairs without headers; where the edit's changes lie so far apart that the diff has several
    hunks, a ("@", "…") row stands between two of them. None if `apply` would give None."""
    after = apply(text, kind, old, new)
    if after is None:
        return None
    diff = list(difflib.unified_diff(text.splitlines(), after.splitlines(), n=lines,
                                     lineterm=""))[2:]  # drop the two file header lines
    rows: list[tuple[str, str]] = []
    for line in diff:
        if line.startswith("@@"):           # a hunk's header: the gap before every one but the first
            if rows:
                rows.append(("@", "…"))
            continue
        rows.append((line[0], line[1:]))
    return rows
