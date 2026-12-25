# spine/normalizer/base.py
"""The Normalizer protocol and the helpers the formats share: reading JSON lines, the tree walk
of a chat with forks, the nearest kept ancestor, the event's timestamp fields (and epoch seconds
as ISO-8601) and its `source_file`."""
from __future__ import annotations

import json
from collections.abc import Callable, Hashable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, Protocol

from spine.schema import NormalizationError


class Normalizer(Protocol):
    """What ingest needs of a source's format. Five members are optional, so not part of the
    protocol (ingest asks with getattr or hasattr): `read(path) -> str`, the text `detect` and
    `parse` get, for a file that is not the text itself (a zip; else ingest reads the file as
    UTF-8); `consume: bool`, true when ingest removes each file once its events are in the log;
    `fetch(url, api_key, timeout, folder)`, which fetches the exports of a source with a `url`
    into its folder before it is read (spine.ingest.IngestRun; `timeout` None: the fetch's own
    default) and raises FetchError for a failure; `versions(text) -> dict[str, str]`, the chats of
    a file as (id, state at the provider) for a way that fetches only what changed, which ingest
    notes once the file's events are in (EventLog.note_fetched); and `covers(old, new) -> bool`,
    for a format whose every file holds the whole account, which the archive asks whether a new
    download still holds everything of the old one (spine.archive.Archive.keep_latest)."""
    source: str
    # The glob, or globs, used to discover this source's files inside a directory.
    files_glob: str | tuple[str, ...]
    def detect(self, path: Path | None, text: str) -> bool: ...
    def parse(self, path: Path | None, text: str) -> Iterator: ...


def file_patterns(normalizer: Normalizer) -> tuple[str, ...]:
    """The globs of `normalizer`'s files (`files_glob`), also of a format with only one."""
    globs = normalizer.files_glob
    return (globs,) if isinstance(globs, str) else globs


def name_matches(name: str, patterns: tuple[str, ...]) -> bool:
    """Whether a file `name` directly in a source's folder fits one of its `patterns`
    (file_patterns), upper and lower case told apart on every system."""
    return any(fnmatchcase(name, pattern.rsplit("/", 1)[-1]) for pattern in patterns)


class FetchError(Exception):
    """A normalizer's `fetch` failed: `cannot fetch <url>: <why>` (or `cannot write <file>:
    <why>`). Safe to print: it never holds the key."""


def json_lines(text: str) -> Iterator[tuple[int, dict | None]]:
    """`(line number, the line's JSON object)` per non-blank line, counted from 1; the object is
    None when the line is no JSON object (invalid JSON, or another JSON value). What to do with
    such a line is the format's choice.

    Lines end at "\\n" alone (a "\\r" before it goes with the strip): JSON allows U+2028, U+2029
    and U+0085 raw inside a string, and `str.splitlines()` would break a record apart there."""
    for number, line in enumerate(text.split("\n"), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            d = None
        yield number, d if isinstance(d, dict) else None


def first_json_line(text: str) -> dict | None:
    """Parse the first non-empty line as JSON; None on empty/invalid/non-dict."""
    return next((d for _, d in json_lines(text)), None)


def source_file(path: Path | None) -> str:
    """The `source_file` of an event's meta: the file's name, "" for text without a file."""
    return path.name if path is not None else ""


def ts_fields(ts: Any) -> tuple[str | None, str]:
    """`(ts, ts_source)` of a RawEvent: a non-empty string is the source's own time
    ("original"); anything else gives no time, so ingest stamps the ingest time ("ingest")."""
    if isinstance(ts, str) and ts:
        return ts, "original"
    return None, "ingest"


def epoch_iso(value: Any) -> str | None:
    """Epoch seconds (an int or a float, not a bool) as ISO-8601 in UTC, for `ts_fields`; None
    for anything else."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(value, tz=UTC).isoformat()
    return None


def walk_tree[T](nodes: Sequence[T], node_id: Callable[[T], Hashable],
                 parent_id: Callable[[T], Hashable | None],
                 sort_key: Callable[[T], Any]) -> list[T]:
    """The nodes of a forest in pre-order: each root (`parent_id` None), then its subtree;
    siblings ordered by `sort_key` (ties keep their order in `nodes`), so the oldest sibling
    comes first (the trunk) and every parent before its children. Iterative (an explicit stack
    instead of recursion, for very long chats).

    NormalizationError, before any node is returned, when a node has no id (None) or shares its
    id with another node, or when a node is not reached from a root: its parent chain runs into
    a cycle or to a parent that is not among `nodes`. Such nodes would be lost silently."""
    ids = [node_id(n) for n in nodes]
    n_none = sum(1 for i in ids if i is None)
    if n_none:
        raise NormalizationError(f"nodes without an id: {n_none}")
    n_dup = len(ids) - len(set(ids))
    if n_dup:
        raise NormalizationError(f"nodes that repeat another node's id: {n_dup}")
    root = object()     # the roots' parent; distinct from every id
    children: dict[Hashable, list[T]] = {}
    for n in nodes:
        p = parent_id(n)
        children.setdefault(root if p is None else p, []).append(n)
    for sibs in children.values():
        sibs.sort(key=sort_key)
    order: list[T] = []
    # push children reversed, so siblings pop in sorted order
    stack = list(reversed(children.get(root, [])))
    while stack:
        n = stack.pop()
        order.append(n)
        stack.extend(reversed(children.get(node_id(n), [])))
    if len(order) < len(nodes):
        raise NormalizationError(
            f"nodes that no root reaches: {len(nodes) - len(order)} (their parent chain runs"
            f" into a cycle, or to a missing parent): they would be lost; the export is broken,"
            f" or the normalizer needs an update")
    return order


def nearest_anchor(parent: Any, parent_of: Callable[[str], Any],
                   anchors: Mapping[str, str]) -> str | None:
    """The key an event attaches to: `anchors[p]` for the nearest of `parent` and its ancestors
    (`parent_of(p)`) that has an anchor (a kept node: the key of its event), None when the chain
    ends first (a root, a dropped root, or a value that is not a string id). A cycle in the chain
    ends it too, so it cannot hang."""
    p = parent
    seen: set[str] = set()
    while isinstance(p, str) and p not in seen:
        seen.add(p)
        if p in anchors:
            return anchors[p]
        p = parent_of(p)
    return None
