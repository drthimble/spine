"""The pages of the wiki besides chat files, read from the whole repo: human and agent pages, the
sources of a topic page next to its chats, and Spine's topic pages, known by their front matter
(`author: spine` and `topic_id`), not by their path. A page stands on the topic of each of its
`tags`, normalised like a label; a tag with `/` is a finer topic path. Nothing here writes a
file.

Not pages: Spine's files at the top (`README.md`, `INDEX.md`, `SCHEMA.md`), the year lists
`chats/<year>/README.md`, the `README.md` Spine wrote into a folder of a wiki that takes no chats
(its head says `author: spine` and names no topic), every path with a segment starting with `_`, the globs of `ignore` in
the wiki's `wiki-schema.toml` (as Thalamus skips them) and Spine's chat files (scan_chats reads
those, and reports the ones it cannot read)."""
from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

from spine.enrich.schema import TOPIC_PATH, is_topic_id
from spine.enrich.tags import TAG_SLUG
from spine.errtext import os_reason
from spine.wiki.authors import kind_of
from spine.wiki.chatfile import body_of, fingerprint
from spine.wiki.frontmatter import FrontMatterError, front_matter_end, parse_page_front_matter
from spine.wiki.pagefile import CONTROL, FENCE, hrefs, is_date, leaves_repo, link_target
from spine.wiki.records import PageRecord
from spine.wiki.repo import LINKED_FILE, LinkedFileError, read_wiki_file
from spine.wiki.topics import TopicsFile, canonical, normalize_label

# Spine's files at the top of the repo, never pages.
_TOP = ("README.md", "INDEX.md", "SCHEMA.md")
WIKI_SCHEMA = "wiki-schema.toml"
# Why a topic page at a path usable_page_path refuses (below chats/, say) is not used.
NOT_HERE = "a topic page cannot lie here (below chats/, say); not used, move it out"
# An ATX heading of level 1.
_H1 = re.compile(r" {0,3}#[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*\r?")


@dataclass(frozen=True)
class PageScan:
    """What scan_pages found: the human and agent pages by path; Spine's topic pages as topic id
    -> their paths (sorted; more than one is a copy); the files that cannot be read as (path,
    reason), sorted by path; the pages without an `author` (human pages), sorted; the pages
    whose `tags` is no list (and not empty), as (path, the value), sorted: such a page has no
    tags; the folder lists Spine wrote (`indexes`: every `README.md` whose head says
    `author: spine` and names no topic), sorted."""
    pages: dict[str, PageRecord]
    spine: dict[str, tuple[str, ...]]
    unreadable: tuple[tuple[str, str], ...]
    without_author: tuple[str, ...]
    tags_no_list: tuple[tuple[str, str], ...] = ()
    indexes: tuple[str, ...] = ()


def read_ignore(repo: Path) -> tuple[str, ...]:
    """The `ignore` globs of the wiki's `wiki-schema.toml`; () when the file is missing, cannot
    be read (a symbolic link too: read_wiki_file), is no valid TOML or its `ignore` is no list
    of strings."""
    repo = Path(repo)
    try:
        data = tomllib.loads(read_wiki_file(repo, repo / WIKI_SCHEMA))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return ()
    ignore = data.get("ignore", [])
    if not isinstance(ignore, list) or not all(isinstance(glob, str) for glob in ignore):
        return ()
    return tuple(ignore)


def scan_pages(repo: Path, ignore: Sequence[str]) -> PageScan:
    """Every page `*.md` of the wiki at `repo` but those that are none (see the module, `ignore`
    the globs, PurePosixPath.full_match). A file whose front matter names a chat file's author
    (`spine:<name>`) is Spine's chat file, and so is any file below `chats/` without a front
    matter it can read: scan_chats reads those (a chat file outside `chats/` is unreadable,
    scan_chats never sees it). The front matter is read as people write it
    (parse_page_front_matter: YAML block lists too). `author: spine` is a topic page, under its
    `topic_id`; `agent:<client>` an agent page; any other author a human page, and so is a
    file without a front matter or without `author` (also listed in `without_author`). A
    `README.md` with `author: spine` and no `topic_id` is the list Spine wrote of its folder
    (PageScan.indexes), no page.
    Unreadable: a symbolic link (a linked folder, named by the link, too; never opened), a file
    that is not UTF-8 or cannot be read, a front matter parse_page_front_matter refuses, a
    topic page without a valid `topic_id` (a topic path, or one segment), a topic page at a
    path where none may lie (usable_page_path refuses it: below `chats/`, say), which is then
    no page of its topic. A reason never names
    a machine path. A `tags` that is no list (`tags: homelab`) gives a page no tags and is named
    (PageScan.tags_no_list); an empty one (`tags:`) is no tags. `.git` is not entered."""
    repo = Path(repo)
    pages: dict[str, PageRecord] = {}
    spine: dict[str, list[str]] = {}
    unreadable: list[tuple[str, str]] = []
    without: list[str] = []
    no_list: list[tuple[str, str]] = []
    indexes: list[str] = []
    for path, linked in _walk(repo):
        if _skipped(path, ignore, folder=linked):
            continue
        # What scan_chats reads: below chats/, but no README.md.
        in_chats = path.startswith("chats/") and PurePosixPath(path).name != "README.md"
        if linked:
            if not in_chats:
                unreadable.append((path, LINKED_FILE))
            continue
        try:
            text = read_wiki_file(repo, repo / path)
            lines = text.split("\n")
            end = front_matter_end(lines)
            if in_chats and end is None:
                continue
            front = {} if end is None else parse_page_front_matter(text)
        except (FrontMatterError, OSError, UnicodeDecodeError) as exc:
            # Below chats/, scan_chats names what cannot be read: a chat file, as far as one
            # can tell.
            if not in_chats:
                unreadable.append((path, _reason(exc)))
            continue
        author = front.get("author")
        kind = kind_of(author)
        if kind == "chat":
            # Spine's chat file; outside chats/ scan_chats never sees it, so it is named here.
            if not path.startswith("chats/"):
                unreadable.append((path, "chat file outside chats/"))
            continue
        if kind == "topic":
            topic_id = front.get("topic_id")
            if topic_id is None and PurePosixPath(path).name == "README.md":
                indexes.append(path)
            elif not is_topic_id(topic_id):
                unreadable.append((path, f"topic_id: {topic_id!r} is no topic path"))
            elif not usable_page_path(path):
                # Not its topic's page: the topic goes on as if this file were not here.
                unreadable.append((path, NOT_HERE))
            else:
                spine.setdefault(topic_id, []).append(path)
            continue
        name = author.strip() if isinstance(author, str) and author.strip() else None
        if name is None:
            without.append(path)
        tags = front.get("tags")
        if tags not in (None, "") and not isinstance(tags, list):
            no_list.append((path, str(tags)))
        body = body_of(text)
        pages[path] = PageRecord(
            path=path, kind="agent" if kind == "agent" else "human", author=name,
            title=_title(front, body, path), description=_string(front.get("description")),
            updated=front["updated"] if is_date(front.get("updated")) else None,
            tags=_tags(tags), body=body, body_fp=fingerprint(body),
            template=_string(front.get("template")))
    return PageScan(pages, {topic: tuple(sorted(paths)) for topic, paths in sorted(spine.items())},
                    tuple(sorted(unreadable)), tuple(sorted(without)), tuple(sorted(no_list)),
                    tuple(sorted(indexes)))


def usable_page_path(page: str) -> bool:
    """Whether a topic page may lie at `page`: a relative path with `/` of a `.md` file that
    stays inside the repo, without a control character, neither one of Spine's files at the top
    (`_TOP`) nor below `chats/` or in a `.git` folder (each in any letter case: a
    case-insensitive file system mixes them up), nor below a folder (or a file) starting with
    `_`. No backslash and no drive (`C:`) either, on any system: a wiki is shared, and on Windows
    they lead out of the repo."""
    segments = page.split("/")
    return (page.endswith(".md") and not CONTROL.search(page)
            and "\\" not in page and not PureWindowsPath(page).drive
            and segments[0].casefold() != "chats"
            and page.casefold() not in {name.casefold() for name in _TOP}
            and all(seg not in ("", ".", "..") and not seg.startswith("_")
                    and seg.casefold() != ".git" for seg in segments))


def page_topics_of(page: PageRecord,
                   topics: TopicsFile) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The topics `page` stands on and its invalid tags (as written), each once, in the order of
    its tags. A tag is normalised like a label (normalize_label): one segment (TAG_SLUG) is that
    topic; a topic path goes where topics.toml says it lives now (canonical); anything else is
    invalid."""
    valid: list[str] = []
    invalid: list[str] = []
    for tag in page.tags:
        label = normalize_label(tag)
        if TAG_SLUG.fullmatch(label):
            valid.append(label)
        elif TOPIC_PATH.fullmatch(label):
            valid.append(canonical(label, topics))
        else:
            invalid.append(tag)
    return tuple(dict.fromkeys(valid)), tuple(dict.fromkeys(invalid))


def tagged(pages: Mapping[str, PageRecord], topics: TopicsFile
           ) -> tuple[dict[str, dict[str, PageRecord]], list[tuple[str, str]]]:
    """The pages of every topic with at least one, as topic -> ref -> page (page_topics_of; the
    pages by path), and (path, tag) for every invalid tag of a page."""
    by_topic: dict[str, dict[str, PageRecord]] = {}
    invalid: list[tuple[str, str]] = []
    for path in sorted(pages):
        page = pages[path]
        valid, bad = page_topics_of(page, topics)
        for topic in valid:
            by_topic.setdefault(topic, {})[page.ref] = page
        invalid += [(path, tag) for tag in bad]
    return by_topic, invalid


def broken_links(page: PageRecord, exists: Callable[[str], bool]) -> list[str]:
    """The destinations (as written, each once) of the relative links in the body of `page` that
    leave the repo or whose file (relative to the repo) `exists` does not know. Links with a
    scheme, links within the page (`#…`) and anchors are not checked; nor are links in code."""
    broken = []
    for href in hrefs(page.body):
        path = link_target(href, page.path)
        if path and (leaves_repo(path) or not exists(path)):
            broken.append(href)
    return list(dict.fromkeys(broken))


def _walk(repo: Path) -> Iterator[tuple[str, bool]]:
    """Every `*.md` file and every linked folder below `repo` (relative, with `/`), with whether
    it is a linked folder; no linked folder and no `.git` is entered."""
    for top, folders, files in os.walk(repo):
        at = Path(top).relative_to(repo)
        kept = []
        for folder in sorted(folders):
            path = (at / folder).as_posix()
            if path == ".git":
                continue
            if (Path(top) / folder).is_symlink():
                yield path, True
            else:
                kept.append(folder)
        folders[:] = kept
        for name in sorted(files):
            if name.endswith(".md"):
                yield (at / name).as_posix(), False


def _skipped(path: str, ignore: Sequence[str], *, folder: bool = False) -> bool:
    """Whether `path` is no page (see the module). A `folder` is skipped when a file in it would
    be: `skill` by the glob `skill/**`."""
    parts = path.split("/")
    if path in _TOP or any(part.startswith("_") for part in parts):
        return True
    if len(parts) == 3 and parts[0] == "chats" and parts[2] == "README.md":
        return True
    if path == "chats":     # a linked chats folder: scan_chats names it
        return True
    pure = PurePosixPath(f"{path}/x" if folder else path)
    return any(pure.full_match(glob) for glob in ignore)


def _title(front: dict, body: str, path: str) -> str:
    """The front matter's `title`, else the first H1 of `body` outside code blocks, else the
    file name without `.md`."""
    title = front.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()
    fenced = False
    for line in body.split("\n"):
        if FENCE.match(line):
            fenced = not fenced
        elif not fenced and (match := _H1.fullmatch(line)):
            return match.group(1).strip()
    return PurePosixPath(path).name.removesuffix(".md")


def _reason(exc: Exception) -> str:
    """Why a file cannot be read, without a machine path."""
    if isinstance(exc, LinkedFileError):
        return LINKED_FILE
    if isinstance(exc, OSError):
        return os_reason(exc)
    return str(exc)


def _string(value: object) -> str:
    return value if isinstance(value, str) else ""


def _tags(value: object) -> tuple[str, ...]:
    """The strings of a `tags` list; () for anything else."""
    if not isinstance(value, list):
        return ()
    return tuple(tag for tag in value if isinstance(tag, str))
