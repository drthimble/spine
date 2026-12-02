from __future__ import annotations

import difflib
from dataclasses import dataclass
from pathlib import Path

from spine.wiki.chatfile import FrontMatterError, front_matter_end, parse_front_matter

_SKIP_NAMES = ("README.md", "INDEX.md")


@dataclass(frozen=True)
class PageInfo:
    path: str
    title: str
    type: str
    description: str
    headings: tuple[str, ...]


@dataclass(frozen=True)
class Edit:
    kind: str                  # "change" | "same"
    entries: tuple[int, ...]   # indices into the list of entries given to the LLM
    old: str
    new: str
    reason: str


def _skipped(rel: Path) -> bool:
    return rel.name in _SKIP_NAMES or any(part.startswith("_") for part in rel.parts)


def _page(repo: Path, file: Path) -> PageInfo:
    rel = file.relative_to(repo).as_posix()
    text = file.read_text(encoding="utf-8", errors="replace")
    try:
        front = parse_front_matter(text)
    except FrontMatterError:
        front = {}
    title, headings, fenced = "", [], False
    for line in text[front_matter_length(text):].splitlines():       # the body
        if line.lstrip().startswith("```"):
            fenced = not fenced
        if fenced or not line.startswith("#"):
            continue
        heading = line.strip()
        if heading.startswith("# ") and not title:
            title = heading[2:].strip()
        else:
            headings.append(heading)
    str_of = lambda key: front[key] if isinstance(front.get(key), str) else ""
    return PageInfo(rel, title or file.stem, str_of("type"), str_of("description"),
                    tuple(headings))


def page_index(repo: Path) -> list[PageInfo]:
    """Every `*.md` page of the facts wiki checkout `repo`, sorted by path, without README.md,
    INDEX.md and paths with a segment that starts with `_`. `title` is the first H1 (else the file
    name), `type` and `description` come from the front matter ("" if missing), `headings` are
    the other headings, as written."""
    files = (f for f in repo.rglob("*.md")
             if f.is_file() and not _skipped(f.relative_to(repo))
             and ".git" not in f.relative_to(repo).parts)
    return [_page(repo, f) for f in sorted(files, key=lambda f: f.relative_to(repo).as_posix())]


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
        if edit.kind not in ("change", "same"):
            raise ValueError(f"edit {number}: kind {edit.kind!r} is none of change, same (to add "
                             f"something, change the line(s) it belongs next to into those "
                             f"lines plus the new ones)")
        for index in edit.entries:
            if not 0 <= index < n:
                raise ValueError(f"edit {number}: entry {index} is out of range (0 to {n - 1})")
            if index in seen:
                raise ValueError(f"entry {index} is named more than once")
            seen.add(index)
        if edit.kind == "same":
            continue
        if not edit.entries:
            raise ValueError(f"edit {number} ({edit.kind}): an edit names at least one entry")
        span = _span(text, edit.old)
        if isinstance(span, str):
            raise ValueError(f"edit {number} ({edit.kind}): {span}")
        if span[0] < front_matter:
            raise ValueError(f"edit {number} ({edit.kind}): old lies in the front matter (the "
                             f"lines from the first `---` to the next); the front matter is "
                             f"never edited, take old from the page's body")
        for start, end, other in spans:
            if span[0] < end and start < span[1]:
                raise ValueError(f"edits {other} and {number} overlap in the page text")
        spans.append((span[0], span[1], number))
    for index in range(n):
        if index not in seen:
            raise ValueError(f"entry {index} has no edit")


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
    pairs without headers; None if `apply` would give None."""
    after = apply(text, kind, old, new)
    if after is None:
        return None
    diff = list(difflib.unified_diff(text.splitlines(), after.splitlines(), n=lines,
                                     lineterm=""))[2:]  # drop the two file header lines
    return [(line[0], line[1:]) for line in diff if not line.startswith("@@")]
