"""Where each topic page lies: `_meta/paths.toml` (written by spine), the folder and name of a
new topic page, and how a topic's page is found again by its front matter.

Spine creates a topic page next to its parent's page (a topic without one in a folder named after
the first segment of its path), named after the topic's last segment and a suffix of six random
characters, and never moves it afterwards. A person may move it; Spine finds it by its front
matter (`author: spine`, `topic_id`) and keeps writing it there. Nothing here writes a file."""
from __future__ import annotations

import json
import secrets
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from spine.enrich.schema import TOPIC_PATH
from spine.errtext import os_reason
from spine.wiki.repo import refuse_linked
from spine.wiki.sources import SEGMENT, usable_page_path

PATHS_FILE = "_meta/paths.toml"
_HEADER = ("# written by spine: where each topic page lies; move a page in the wiki, not here\n"
           "[paths]\n")
# How often new_path draws a suffix before it gives up.
_TRIES = 20


class PathsFileError(ValueError):
    """Raised on a paths.toml that cannot be read or whose content is invalid; the message starts
    with `_meta/paths.toml`."""


def load_paths(repo: Path) -> dict[str, str]:
    """The topic pages' paths of `_meta/paths.toml` in the wiki working copy `repo`: topic id
    (a topic path or one segment) -> path of its page relative to the repo, with `/`. A missing
    file is {}. Raises PathsFileError on a file that cannot be read (refused unread too:
    refuse_linked) and on what parse_paths refuses."""
    path = Path(repo) / PATHS_FILE
    try:
        refuse_linked(Path(repo), path)
        data = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise PathsFileError(f"{PATHS_FILE}: cannot be read ({os_reason(exc)})") from exc
    return parse_paths(data)


def parse_paths(data: bytes) -> dict[str, str]:
    """The topic pages' paths of the content `data` of a `_meta/paths.toml` (see load_paths).
    Raises PathsFileError on data that is no UTF-8, invalid TOML, a key besides `[paths]`, or an
    entry path_problem refuses."""
    try:
        parsed = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise PathsFileError(f"{PATHS_FILE}: invalid TOML: {exc}") from exc
    unknown = set(parsed) - {"paths"}
    if unknown:
        raise PathsFileError(
            f"{PATHS_FILE}: unknown top-level key(s): {', '.join(sorted(unknown))}; valid: paths")
    table = parsed.get("paths", {})
    if not isinstance(table, dict) or not all(isinstance(v, str) for v in table.values()):
        raise PathsFileError(f"{PATHS_FILE}: [paths] must map topic ids to paths")
    for topic, page in table.items():
        problem = path_problem(topic, page)
        if problem:
            raise PathsFileError(f"{PATHS_FILE}: {problem}")
    return dict(table)


def path_problem(topic: str, page: str) -> str | None:
    """Why `topic` = `page` cannot stand in paths.toml (without the file's name), None when it
    can: the topic is no topic id (a topic path, or one segment), or the page is no path a topic
    page may lie at (sources.usable_page_path)."""
    if not (TOPIC_PATH.fullmatch(topic) or SEGMENT.fullmatch(topic)):
        return f"{topic!r} is not a topic id"
    if not usable_page_path(page):
        return (f"{topic!r} = {page!r} is not the path of a .md file in the wiki (outside "
                "chats/, .git and _ folders, not README.md, INDEX.md or SCHEMA.md at the top, "
                "no control character)")
    return None


def render_paths(paths: Mapping[str, str]) -> str:
    """paths.toml for `paths` (topic id -> page path): a comment, `[paths]`, then
    `"<topic>" = "<path>"` per topic, sorted by topic."""
    return _HEADER + "".join(f"{_quote(topic)} = {_quote(page)}\n"
                             for topic, page in sorted(paths.items()))


def _quote(text: str) -> str:
    """`text` as a TOML basic string (JSON escapes are TOML's; DEL is one TOML wants escaped)."""
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007F")


def suffix() -> str:
    """A new suffix of a topic page's name: six random hex characters."""
    return secrets.token_hex(3)


def creation_folder(topic: str, parent_path: str | None) -> str:
    """The folder a new page of `topic` goes into: that of its parent's page at `parent_path`
    ("" at the root), else the topic's first segment (the root for `chats`)."""
    if parent_path is not None:
        folder = PurePosixPath(parent_path).parent.as_posix()
        return "" if folder == "." else folder
    first = topic.split("/")[0]
    # No topic page lies below chats/ (usable_page_path): the page of a tag `chats` goes to the
    # root.
    return "" if first == "chats" else first


def new_path(topic: str, folder: str, taken: Callable[[str], bool],
             make_suffix: Callable[[], str] = suffix) -> str:
    """The path of a new page of `topic` in `folder` ("" at the root): `<folder>/<last segment of
    the topic>-<suffix>.md`, with a new suffix while `taken(path)`. Raises RuntimeError after
    _TRIES suffixes all taken."""
    name = topic.rsplit("/", 1)[-1]
    for _ in range(_TRIES):
        path = f"{name}-{make_suffix()}.md"
        if folder:
            path = f"{folder}/{path}"
        if not taken(path):
            return path
    raise RuntimeError(f"no free path for a page of {topic!r} in {folder or 'the root'!r} "
                       f"after {_TRIES} suffixes")


@dataclass(frozen=True)
class Located:
    """Where a topic's page is this run (locate): `how` it was found, its `path` (None when Spine
    writes none: adopted (a new page goes next to the adopted one), new (where creation_folder
    and new_path say), paused) and the other Spine files of the topic (`copies`), which Spine
    neither writes nor removes and lists in review.md."""
    how: Literal["here", "moved", "recreate", "adopted", "new", "paused"]
    path: str | None
    copies: tuple[str, ...]


def locate(registered: str | None, found: Sequence[str], registered_taken: bool) -> Located:
    """Where the page of a topic is: `registered` is its path in paths.toml (None without one),
    `found` the paths of Spine's files with the topic's id, `registered_taken` whether a file
    that is not in `found` lies at `registered` (adopted, or its front matter cannot be read).
    In this order: the registered file is Spine's -> "here", the others are copies; a file not
    Spine's lies there -> "adopted", every found file a copy (an adopted page never hands its
    topic to a copy); exactly one found elsewhere -> "moved" there; several -> "paused", all
    copies; a registered path -> "recreate" there; else "new"."""
    if registered is not None and registered in found:
        return Located("here", registered, tuple(path for path in found if path != registered))
    if registered_taken:
        return Located("adopted", None, tuple(found))
    if len(found) == 1:
        return Located("moved", found[0], ())
    if found:
        return Located("paused", None, tuple(found))
    if registered is not None:
        return Located("recreate", registered, ())
    return Located("new", None, ())
