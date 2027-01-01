"""Topic pages of the wiki (v2-wiki-team-app-design §5.5.2): the page data the LLM writes
(`_meta/pages/<topic>.json`), the page template, the Markdown page rendered from both on every
run at the path the caller gives (a topic page lies anywhere in the wiki), the link list of a
topic with only human pages, and the check of a rendered page. Nothing here writes a file or
calls the LLM.

Page data cites its sources with markers like `[2026/hermes-c80d2500]`: a ref, the path of the
chat file without `chats/` and `.md`, `[corrections/2026-12-27-shed]`, a correction
(`_corrections/2026-12-27-shed.md`), or `[@homelab/ports.md]`, the ref of a human or agent page
(spine.wiki.records). Rendering turns every run of markers into links named by the chat's date or
the page's title; a human page cited by a list entry that quotes it word for word gets a ✓.
Heading anchors are built as the wiki's forge builds them: as GitLab on GitLab, else as Forgejo
and Thalamus (spine/wiki/anchors.py)."""
from __future__ import annotations

import json
import posixpath
import re
import tomllib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields
from datetime import date
from itertools import count
from pathlib import Path
from string import Template
from types import MappingProxyType
from urllib.parse import quote, unquote

from spine.enrich.schema import TOPIC_PATH, is_topic_id
from spine.template import load_template
from spine.wiki.anchors import Slug, slug
from spine.wiki.authors import SPINE
from spine.wiki.chatfile import NONE, body_of, front_matter_line, one_line, struck
from spine.wiki.frontmatter import FrontMatterError, parse_front_matter
from spine.wiki.forges import FORGES
from spine.wiki.records import PAGE_REF, PageRecord, is_page_ref, page_path_of, page_ref
from spine.wiki.topics import ChatRecord

_TEMPLATES = Path(__file__).parent / "templates"
# Copied into the wiki repo as it is.
SCHEMA_MD = _TEMPLATES / "SCHEMA.md"
# Written into the wiki repo with its anchor rule filled in (render_wiki_schema).
_WIKI_SCHEMA = _TEMPLATES / "wiki-schema.toml"
# The `ignore` line of the shipped wiki-schema.toml.
_IGNORE = re.compile(r"^ignore = \[.*\]$", re.MULTILINE)
# A control character (C0, DEL, C1, Unicode category Cc).
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def toml_string(text: str) -> str:
    """`text` as a TOML basic string (JSON escapes are TOML's; DEL is one TOML wants escaped)."""
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007F")


def render_wiki_schema(forge: str | None, keep: Sequence[str] = ()) -> str:
    """The wiki's `wiki-schema.toml` for Thalamus: the shipped one with `anchors`
    set to the anchor rule of the wiki's forge (`forge`, its connection's `forge`): the forge
    class's ANCHORS, "forgejo" without a forge (a local wiki, as anchors.slug builds them). Its
    `ignore` is the shipped globs, then those of `keep` it lacks, in their order, each once:
    the sink keeps the wiki's own (sources.read_ignore), the one line of the file people
    write."""
    anchors = FORGES[forge].ANCHORS if forge in FORGES else "forgejo"
    text = _WIKI_SCHEMA.read_text(encoding="utf-8").replace('"{anchors}"', f'"{anchors}"')
    line = _IGNORE.search(text)
    shipped = tomllib.loads(line.group())["ignore"]
    extra = [glob for glob in dict.fromkeys(keep) if glob not in shipped]
    if not extra:
        return text
    globs = ", ".join(toml_string(glob) for glob in [*shipped, *extra])
    return f"{text[:line.start()]}ignore = [{globs}]{text[line.end():]}"


# A chat's ref: the year, `/`, the name of the chat file without `.md` (chat_paths makes such
# names).
REF = r"\d{4}/[a-z0-9][a-z0-9-]*"
# A correction's ref: `corrections/` and the name of its file in `_corrections/` without `.md`.
CORRECTION_REF = r"corrections/[A-Za-z0-9][A-Za-z0-9_.-]*"
# The ref of any source: a chat's, a correction's or a human or agent page's (records.PAGE_REF).
SOURCE_REF = rf"(?:{REF}|{CORRECTION_REF}|{PAGE_REF})"
# A source marker in a text of the page data.
CITE = re.compile(rf"\[({SOURCE_REF})\]")
# A run of markers on one line, separated by nothing but blanks, with the blanks before it.
_RUN = re.compile(rf"[ \t]*\[{SOURCE_REF}\](?:[ \t]*\[{SOURCE_REF}\])*")
# Such a run at the end of a text, before its full stop if it has one.
_END_RUN = re.compile(_RUN.pattern + r"(?=[.!?;]?\Z)")
_CHAT_FILE = re.compile(rf"chats/({REF})\.md")
_CORRECTION_FILE = re.compile(rf"_({CORRECTION_REF})\.md")
# A date YYYY-MM-DD: `[0-9]`, since `\d` would take the digits of other scripts too.
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

# The placeholders of a page template, in the order of the shipped ones, and the required ones.
_PLACEHOLDERS = ("title", "checked", "overview", "chat_count", "first", "last", "related",
                 "contents", "state", "sections", "subtopics", "conflicts", "decisions", "rejected",
                 "history", "sources")
_REQUIRED = ("overview", "state", "sections", "sources", "conflicts")
# The same for the template of a link list.
_LINKS_PLACEHOLDERS = ("title", "related", "pages", "subtopics")
_LINKS_REQUIRED = ("pages",)
# A check mark before a human page cited by a list entry that quotes it word for word.
CHECKED = "✓"
# Topic.status -> the page's status.
_STATUS = {"topic": "active"}

# Markdown as Thalamus reads it: an ATX heading (a closing run of `#` needs a blank
# before it), a line that opens or closes a code block, a code span, a link's destination.
_HEADING = re.compile(r"(#{1,6})\s+(.+?)(?:\s+#+)?\s*")
FENCE = re.compile(r"\s{0,3}(```|~~~)")
_CODE_SPAN = re.compile(r"(?<!\\)`[^`]*`")
_LINK = re.compile(r"(?<!\\)\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")


class PageDataError(ValueError):
    """Raised on page data that cannot be read; the message starts with the file."""


@dataclass(frozen=True)
class Statement:
    text: str
    sources: tuple[str, ...]


@dataclass(frozen=True)
class Dated:
    date: str
    text: str
    sources: tuple[str, ...]


@dataclass(frozen=True)
class Rejection:
    option: str
    reason: str
    sources: tuple[str, ...]


@dataclass(frozen=True)
class Section:
    heading: str
    text: str


@dataclass(frozen=True)
class Conflict:
    """A contradiction between sources: what it is about and what each side claims, every claim
    with its sources."""
    subject: str
    claims: tuple[Statement, ...]


@dataclass(frozen=True)
class PageContent:
    """What the LLM writes for a page. `sources` of an entry and markers in any text are refs
    (SOURCE_REF)."""
    title: str
    description: str
    overview: str
    state: tuple[Statement, ...]
    sections: tuple[Section, ...]
    decisions: tuple[Dated, ...]
    rejected: tuple[Rejection, ...]
    history: tuple[Dated, ...]
    conflicts: tuple[Conflict, ...] = ()

    @classmethod
    def empty(cls, topic_id: str) -> PageContent:
        """A page without content, titled by the last segment of `topic_id` (`-` made a blank,
        every word capitalised)."""
        words = topic_id.rsplit("/", 1)[-1].split("-")
        return cls(" ".join(word[:1].upper() + word[1:] for word in words), "", "",
                   (), (), (), (), ())


@dataclass(frozen=True)
class PageData:
    """The page data file: the content, the sources folded into it (ref -> the fingerprint of
    the body of the chat's or the page's file, chatfile.fingerprint), when and why the page
    was last built from scratch, the chats folded since, and the state of splitting it (the
    source count at the last check, the day and the subtopics of the last split)."""
    topic: str
    content: PageContent
    sources: dict[str, str]
    regenerated: str
    reason: str
    since_regen: int
    split_checked: int | None = None
    split_on: str | None = None
    split_into: tuple[str, ...] = ()


# A folder's index page, as a person writes it: it leads its folder in a list (folder_lines).
INDEX_PAGE = "README.md"


@dataclass(frozen=True)
class Link:
    """A link on a page: `path` relative to the repo, or None for plain text without a link.
    `note` follows the link: after a blank under related topics (`(14)`), after `: ` in the
    list of subtopics (`One sentence. (5)`)."""
    title: str
    path: str | None
    note: str = ""


@dataclass(frozen=True)
class PageContext:
    """What a page shows besides its data: the topic's status from the model (`topic` or
    `dormant`), the parent topic, the `see_also` entries, related topics, subtopics, the record
    of every chat source and correction by ref, `slug`: the rule of the heading anchors, the forge's
    (the forge class's slug; anchors.slug without a forge), `pages`: the human and agent
    pages of the topic by ref (records.page_ref), and `parent_topic`: the id of the parent
    topic (plan.page_parent), for the front matter."""
    status: str
    parent: Link | None
    see_also: tuple[Link, ...]
    related: tuple[Link, ...]
    subtopics: tuple[Link, ...]
    chats: Mapping[str, ChatRecord]
    slug: Slug = slug
    pages: Mapping[str, PageRecord] = MappingProxyType({})
    parent_topic: str | None = None


def ref_of(path: str) -> str:
    """The ref of a chat file: `"chats/2026/x.md"` -> `"2026/x"`, or of a correction:
    `"_corrections/x.md"` -> `"corrections/x"`. Raises ValueError on a path that is neither a
    chat file `chats/<year>/<name>.md` with a name like chat_paths makes nor a correction with a
    name CORRECTION_REF allows."""
    match = _CHAT_FILE.fullmatch(path) or _CORRECTION_FILE.fullmatch(path)
    if match is None:
        raise ValueError(f"{path!r} is not a chat file chats/<year>/<name>.md")
    return match.group(1)


def path_of(ref: str) -> str:
    """The file of a chat's or a correction's ref, relative to the repo."""
    return f"_{ref}.md" if is_correction_ref(ref) else f"chats/{ref}.md"


def is_correction_ref(ref: str) -> bool:
    """Whether a source ref names a correction (CORRECTION_REF)."""
    return ref.startswith("corrections/")


def data_path(topic_id: str) -> str:
    return f"_meta/pages/{topic_id}.json"


def dump_page_data(data: PageData) -> str:
    """The page data file: JSON, the keys in the order of the fields, one line end at the end."""
    return json.dumps(asdict(data), ensure_ascii=False, indent=1) + "\n"


def parse_page_data(text: str, where: str) -> PageData:
    """Read a page data file (as dump_page_data writes it). Raises PageDataError, the message
    starting with `where` and naming the key, on invalid JSON, a missing or unknown key, a value of
    the wrong type, a ref that is no `SOURCE_REF`, a topic that is neither a topic path nor one
    segment (a tag; a subtopic of `split_into` must be a topic path), or a date that is no
    `YYYY-MM-DD`."""
    try:
        raw = json.loads(text)
    except ValueError as exc:
        raise PageDataError(f"{where}: not valid JSON ({exc})") from None
    try:
        return _page_data(raw)
    except _Invalid as exc:
        raise PageDataError(f"{where}: {exc}") from None


def content_chars(content: PageContent) -> int:
    """The length of all texts of `content` (dates included, refs not): the measure of its size
    for splitting."""
    texts = [content.title, content.description, content.overview]
    texts += [s.text for s in content.state]
    texts += [part for s in content.sections for part in (s.heading, s.text)]
    texts += [part for d in content.decisions + content.history for part in (d.date, d.text)]
    texts += [part for r in content.rejected for part in (r.option, r.reason)]
    texts += [part for c in content.conflicts
              for part in (c.subject, *(claim.text for claim in c.claims))]
    return sum(map(len, texts))


def load_page_template(path) -> str:
    """Read a page template (UTF-8) and check its string.Template placeholders: `$title`,
    `$checked`, `$overview`, `$chat_count`, `$first`, `$last`, `$related`, `$contents`, `$state`,
    `$sections`, `$subtopics`, `$conflicts`, `$decisions`, `$rejected`, `$history` and `$sources`
    (or `${title}` ...) are allowed; `$overview`, `$state`, `$sections`, `$sources` and
    `$conflicts` must be used (a contradiction never leaves a page); `$$` is a literal `$`.
    Returns the text as written. Raises TemplateFileError (spine.template) on a `$` that starts
    no placeholder, an unknown placeholder or a missing required one; OSError and
    UnicodeDecodeError from reading the file propagate as-is."""
    return load_template(path, allowed=_PLACEHOLDERS, required=_REQUIRED,
                         hint="$overview, $state, …")


def load_links_template(path) -> str:
    """Read the template of a link list (UTF-8) as load_page_template reads a page template:
    `$title`, `$related`, `$pages` and `$subtopics` are allowed, `$pages` must be used."""
    return load_template(path, allowed=_LINKS_PLACEHOLDERS, required=_LINKS_REQUIRED,
                         hint="$pages, …")


def template_headings(template: str) -> tuple[str, ...]:
    """The text of every `## …` line of `template` (`$$` read as `$`), in order: the headings
    every page has once. A placeholder in such a line is taken literally, so it fails
    validate_page; keep placeholders out of `## ` lines."""
    headings = (_HEADING.fullmatch(line) for line in template.split("\n"))
    return tuple(match.group(2).replace("$$", "$") for match in headings
                 if match and match.group(1) == "##")


# Where page_template_findings and links_template_findings render their page: a topic page
# beside its parent, one folder deep, as most are.
_SAMPLE_TOPIC = "tag/topic"
_SAMPLE_PATH = "tag/topic-000000.md"


def page_template_findings(template: str, *, slug: Slug = slug) -> list[str]:
    """validate_page's findings on the page that `template` (a checked page template text)
    renders for a two-segment topic without content, chats or links, at a path one folder deep:
    what would make every page invalid, such as a missing H1. The template's own links are taken
    to exist; one that leaves the repository is a finding. Its anchors are made and checked by
    the rule `slug`, the wiki's forge's (as in PageContext)."""
    topic = _SAMPLE_TOPIC
    data = PageData(topic, PageContent.empty(topic), {}, "2000-01-01", "new", 0)
    text = render_page(data, PageContext("topic", None, (), (), (), {}, slug=slug), template,
                       path=_SAMPLE_PATH)
    return validate_page(text, template_headings(template), lambda path: True, _SAMPLE_PATH,
                         slug=slug)


def links_template_findings(template: str, *, slug: Slug = slug) -> list[str]:
    """page_template_findings for the template of a link list (a checked one): validate_page's
    findings on the link list it renders for a topic without pages or links."""
    ctx = PageContext("topic", None, (), (), (), {}, slug=slug)
    text = render_link_page(_SAMPLE_TOPIC, ctx, template, path=_SAMPLE_PATH)
    return validate_page(text, template_headings(template), lambda path: True, _SAMPLE_PATH,
                         slug=slug, synthesized=False)


def quoted(text: str, body: str) -> bool:
    """Whether `text` stands word for word in `body`, the body of a human page: both without
    source markers and with every whitespace run made one blank, trimmed; `body` also without
    what a reader does not see as said (_unsaid: struck through or commented out); `text` not
    empty and found whole: no word goes on right before or after it (`Port 888` is no quote of
    `Port 8888`, nor `Version 3.` of `Version 3.12`)."""
    said = _plain(text)
    if not said:
        return False
    found = re.search(rf"(?<!\w){re.escape(said)}(?!\w)", _plain(_UNSAID.sub(" ", body)))
    return found is not None


def render_page(data: PageData, ctx: PageContext, template: str, *, path: str) -> str:
    """The page of `data` at `path` (relative to the repo): the front matter (`author:
    "spine"` first; `tags` the topic; `parent` ctx.parent_topic; `updated` the newest date of
    its chats and pages), a blank line, then `template` filled in once, `$contents` last.
    Markers become links relative to the page's folder, a chat's named by its date, a page's by
    its title (by the ref without a record); a correction is linked as a chat, but
    `$chat_count`, `$first` and `$last` count the chats alone; a marker of no source of `data`, or of a page
    outside the repo, stays plain text. A human page a list entry cites and quotes word for
    word gets ✓; `$checked` links every human page of `ctx.pages`. Lists are one line per entry,
    `—` when empty; the history newest first; three or more line ends become two, and the page
    ends with one."""
    at = posixpath.dirname(path)
    content = data.content
    records = sorted(((ref, ctx.chats[ref]) for ref in data.sources if ref in ctx.chats),
                     key=lambda pair: (pair[1].chat_date, pair[1].chat_id))
    days = [record.chat_date[:10] for ref, record in records if not is_correction_ref(ref)]
    source_days = [record.chat_date[:10] for _, record in records]
    page_days = [page.updated for ref in data.sources
                 if (page := ctx.pages.get(ref)) is not None and page.updated]
    front = {"author": SPINE, "topic_id": data.topic, "title": content.title,
             "description": content.description, "tags": [data.topic],
             "parent": ctx.parent_topic, "status": _STATUS.get(ctx.status, ctx.status),
             "updated": max([*source_days, *page_days], default=None),
             "synthesized": True, "sources": len(data.sources),
             "sources_since_regen": data.since_regen, "regenerated": data.regenerated,
             "regen_reason": data.reason}
    head = _head(front)

    def cites(refs: Iterable[str], said: Sequence[str] = ()) -> str:
        """The links of `refs` in brackets; a human page that quotes all of `said` with ✓."""
        return f"({', '.join(_cite(ref, data, ctx, at, said) for ref in refs)})"

    def cite(text: str) -> str:
        def run(match: re.Match) -> str:
            start = match.start()
            lead = " " if start and text[start - 1] != "\n" else ""
            return lead + cites(CITE.findall(match.group()))
        return _RUN.sub(run, text)

    def item(text: str, sources: tuple[str, ...], *said: str) -> str:
        """A list entry: `text` with its markers, then its `sources`; a human page among them
        that quotes `text` and every one of `said` gets ✓. Markers at the end of `text` that only
        name its `sources` are left out: some models write them there as well."""
        line = one_line(text)
        end = _END_RUN.search(line)
        if end and set(CITE.findall(end.group())) <= set(sources):
            line = line[:end.start()] + line[end.end():]
        line = cite(line)
        return f"{line} {cites(sources, (*said, text))}" if sources else line

    related = ([f"↑ {_link(ctx.parent, at, ' ')}"] if ctx.parent else []) + [
        _link(link, at, " ") for link in ctx.see_also + ctx.related]
    newest = sorted(content.history, key=lambda d: d.date, reverse=True)
    sources = [f"- {record.chat_date[:10]} [{escape(record.title) or ref}]"
               f"({_href(path_of(ref), at)})" for ref, record in reversed(records)]
    sources += [f"- {_cite(ref, data, ctx, at)}"
                for ref in data.sources if ref not in ctx.chats and not is_page_ref(ref)]
    sources += [f"- {_page_source(ref, data, ctx, at)}"
                for ref in sorted(ref for ref in data.sources if is_page_ref(ref))]
    checked = [f"[{escape(page.title)}]({_href(page.path, at)})"
               for page in sorted(ctx.pages.values(), key=lambda page: page.path)
               if page.kind == "human"]
    values = {
        "title": one_line(content.title),
        "checked": " · ".join(checked) or NONE,
        "overview": cite(content.overview),
        "chat_count": str(len(days)),
        "first": days[0] if days else NONE,
        "last": days[-1] if days else NONE,
        "related": " · ".join(related) or NONE,
        "state": _lines(f"- {item(s.text, s.sources)}" for s in content.state),
        "sections": "\n\n".join(f"## {one_line(s.heading)}\n\n{cite(s.text)}"
                                for s in content.sections),
        "subtopics": _lines(f"- {_link(link, at, ': ')}" for link in ctx.subtopics),
        "conflicts": _lines(
            f"- **{one_line(c.subject)}**"
            + "".join(f"\n  - {item(claim.text, claim.sources)}" for claim in c.claims)
            for c in content.conflicts),
        "decisions": _lines(f"- {d.date} {item(d.text, d.sources)}" for d in content.decisions),
        # A rejection's line shows its option too: checked only if the page says both.
        "rejected": _lines(f"- {struck(r.option)}: {item(r.reason, r.sources, r.option)}"
                           for r in content.rejected),
        "history": _lines(f"- {d.date} {item(d.text, d.sources)}" for d in newest),
        "sources": _lines(sources),
    }
    mark = _mark(template, *values.values())
    body = Template(template).substitute(values, contents=mark)
    body = body.replace(mark, _contents(body, ctx.slug))
    return _page(head, body)


def render_link_page(topic: str, ctx: PageContext, template: str, *, path: str) -> str:
    """The link list of `topic` at `path` (relative to the repo): the page of a topic with only
    human pages, made without the LLM. The front matter (`author: "spine"`, the topic, its title
    as PageContent.empty makes it, no description, `tags` the topic, `parent` the context's
    `parent_topic`, `updated` the newest of the listed pages', `synthesized: false`, `sources`
    the number of listed pages, `stale_after: "never"`: it states nothing itself, so it never
    goes out of date), a blank line, then `template` (a checked link list template
    text) filled in: `$title`, `$pages` (the human pages of `ctx.pages` by their folders,
    folder_lines, each a link by its title, with ` — ` and its description if it has one; an
    agent page is never listed),
    `$subtopics` and `$related` as on a page (render_page)."""
    at = posixpath.dirname(path)
    pages = sorted((page for page in ctx.pages.values() if page.kind == "human"),
                   key=lambda page: page.path)
    title = PageContent.empty(topic).title
    front = {"author": SPINE, "topic_id": topic, "title": title, "description": "",
             "tags": [topic], "parent": ctx.parent_topic,
             "updated": max((page.updated for page in pages if page.updated), default=None),
             "synthesized": False, "sources": len(pages), "stale_after": "never"}
    related = ([f"↑ {_link(ctx.parent, at, ' ')}"] if ctx.parent else []) + [
        _link(link, at, " ") for link in ctx.see_also + ctx.related]
    lines = folder_lines(pages, lambda page: (
        f"[{escape(page.title)}]({_href(page.path, at)})"
        + (f" — {escape(page.description)}" if one_line(page.description) else "")))
    body = Template(template).substitute(
        title=one_line(title), pages=_lines(lines), related=" · ".join(related) or NONE,
        subtopics=_lines(f"- {_link(link, at, ': ')}" for link in ctx.subtopics))
    return _page(_head(front), body)


@dataclass
class _Folder:
    """A folder of folder_lines: the pages that lie in it, by path, and its folders by name."""
    pages: list[PageRecord] = field(default_factory=list)
    folders: dict[str, _Folder] = field(default_factory=dict)


def folder_lines(pages: Iterable[PageRecord], line: Callable[[PageRecord], str],
                 depth: int = 0) -> list[str]:
    """The list items of `pages` (each shown as `line(page)`), following the folders they lie
    in: people put pages into folders for a reason, so the folders are the outline. Below the
    folder all pages share (never shown), each folder's pages by path, then its folders by
    name, one level deeper per folder. A folder's `README.md` is its index page and leads it:
    the folder's other pages and folders are indented below it. A folder without one is named
    (`bread/`, escaped; folders that hold no listed page share a line, `notes/2026/`); the
    shared folder without one has no line of its own. Each level is two blanks, from `depth`
    on."""
    ordered = sorted(pages, key=lambda page: page.path)
    parts = [page.path.split("/")[:-1] for page in ordered]
    shared = 0
    while parts and all(len(folders) > shared and folders[shared] == parts[0][shared]
                        for folders in parts):
        shared += 1
    top = _Folder()
    for page, folders in zip(ordered, parts):
        node = top
        for name in folders[shared:]:
            node = node.folders.setdefault(name, _Folder())
        node.pages.append(page)
    return _folder_items(top, "", line, depth)


def _folder_items(node: _Folder, name: str, line: Callable[[PageRecord], str],
                  depth: int) -> list[str]:
    """The items of the folder `node`, shown as `name` ("" for the shared folder), at `depth`
    (folder_lines)."""
    while name and not node.pages and len(node.folders) == 1:
        (below, node), = node.folders.items()
        name = f"{name}/{below}"
    index = next((page for page in node.pages
                  if posixpath.basename(page.path) == INDEX_PAGE), None)
    items = []
    if index is not None:
        items.append(f"{'  ' * depth}- {line(index)}")
    elif name:
        items.append(f"{'  ' * depth}- {escape(name)}/")
    if items:
        depth += 1
    items += [f"{'  ' * depth}- {line(page)}" for page in node.pages if page is not index]
    for below in sorted(node.folders):
        items += _folder_items(node.folders[below], below, line, depth)
    return items


def validate_page(text: str, headings: Sequence[str], exists: Callable[[str], bool],
                  page: str, *, slug: Slug = slug, synthesized: bool = True) -> list[str]:
    """The findings on the rendered page `text` at `page` (its path relative to the repo); none
    means valid: no front matter, `author` other than `spine`, `synthesized` other than
    `synthesized` (true for a page the LLM wrote, false for a link list); not
    exactly one H1, or an H1 that is not the first heading; a heading of `headings` that is not
    exactly once a `## ` line; a relative link that leaves the repo or whose target (relative to
    the repo) `exists` does not know; an anchor `#…` that no heading of the page makes by the
    rule `slug` (the wiki's forge's, as in PageContext). Links with a scheme (`https:` …) and
    anchors into other files are not checked."""
    findings = []
    try:
        front = parse_front_matter(text)
    except FrontMatterError as exc:
        findings.append(str(exc))
    else:
        if front.get("author") != SPINE:
            findings.append(f"author is {front.get('author')!r}, want {SPINE!r}")
        if front.get("synthesized") is not synthesized:
            findings.append(f"synthesized is {front.get('synthesized')!r}, "
                            f"want {str(synthesized).lower()}")
    body = body_of(text)
    outline = _outline(body)
    levels = [level for level, _, _ in outline]
    if levels.count(1) != 1:
        findings.append(f"expected exactly one H1, found {levels.count(1)}")
    elif levels[0] != 1:
        findings.append("the H1 is not the first heading")
    second = [heading for level, heading, _ in outline if level == 2]
    findings += [f"heading '## {heading}' occurs {second.count(heading)} times, want once"
                 for heading in headings if second.count(heading) != 1]
    seen: dict[str, int] = {}
    anchors = {slug(heading, seen) for _, heading, _ in outline}
    for href in hrefs(body):
        path = link_target(href, page)
        if path is None:
            continue
        if not path:
            anchor = href.partition("#")[2]
            if anchor and unquote(anchor) not in anchors:
                findings.append(f"anchor #{anchor} not found")
        elif leaves_repo(path):
            findings.append(f"link leaves the repository: {href}")
        elif not exists(path):
            findings.append(f"link target missing: {path}")
    return list(dict.fromkeys(findings))


def link_target(href: str, page: str) -> str | None:
    """The file the link destination `href` on the page at `page` (relative to the repo) points
    to: its path relative to the repo, normalised, URL-decoded, without `?…` and `#…` (a path
    starting with `/` is from the top of the repo); it starts with `..` when the link leaves the
    repo (leaves_repo). "" for a link within the page itself (`#…` alone); None for a link
    with a scheme (`https:` …) or one starting with `//`."""
    if _SCHEME.match(href) or href.startswith("//"):
        return None
    raw = unquote(href.partition("#")[0].partition("?")[0])
    if not raw:
        return ""
    base = "" if raw.startswith("/") else posixpath.dirname(page)
    return posixpath.normpath(posixpath.join(base, raw.lstrip("/")))


def leaves_repo(path: str) -> bool:
    """Whether a path from link_target lies outside the repo."""
    return path == ".." or path.startswith("../")


def escape(s: str) -> str:
    """`s` on one line (one_line) with `\\ [ ] < >` and the backtick escaped (CommonMark takes a
    backslash before ASCII punctuation as a literal), so it becomes no link, raw HTML or code
    span."""
    return re.sub(r"([\\\[\]<>`])", r"\\\1", one_line(s))


def is_date(value: object) -> bool:
    """Whether `value` is a date YYYY-MM-DD: a string of that form (ASCII digits) that names a
    day."""
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


class _Invalid(Exception):
    """A problem in page data, the message naming the key."""


def _page_data(raw) -> PageData:
    obj = _object(raw, "", ("topic", "content", "sources", "regenerated", "reason",
                            "since_regen", "split_checked", "split_on", "split_into"))
    sources = obj["sources"]
    if not isinstance(sources, dict):
        raise _Invalid("sources: must be an object (ref -> body fingerprint)")
    for ref, fingerprint in sources.items():
        _ref(ref, "sources")
        _str(fingerprint, f"sources[{ref!r}]")
    checked, split_on = obj["split_checked"], obj["split_on"]
    if checked is not None:
        _count(checked, "split_checked")
    if split_on is not None:
        _date(split_on, "split_on")
    return PageData(
        topic=_page_topic(obj["topic"], "topic"), content=_content(obj["content"]),
        sources=dict(sources), regenerated=_date(obj["regenerated"], "regenerated"),
        reason=_str(obj["reason"], "reason"), since_regen=_count(obj["since_regen"], "since_regen"),
        split_checked=checked, split_on=split_on,
        split_into=_list(obj["split_into"], "split_into", _topic))


def _content(raw) -> PageContent:
    at = "content"
    obj = _object(raw, at, ("title", "description", "overview", "state", "sections",
                            "decisions", "rejected", "history", "conflicts"))
    return PageContent(
        title=_str(obj["title"], f"{at}.title"),
        description=_str(obj["description"], f"{at}.description"),
        overview=_str(obj["overview"], f"{at}.overview"),
        state=_list(obj["state"], f"{at}.state", _entry_of(Statement)),
        sections=_list(obj["sections"], f"{at}.sections", _entry_of(Section)),
        decisions=_list(obj["decisions"], f"{at}.decisions", _entry_of(Dated)),
        rejected=_list(obj["rejected"], f"{at}.rejected", _entry_of(Rejection)),
        history=_list(obj["history"], f"{at}.history", _entry_of(Dated)),
        conflicts=_list(obj["conflicts"], f"{at}.conflicts", _entry_of(Conflict)))


def _entry_of(cls) -> Callable:
    """A reader of one list entry of `cls`: an object with exactly its fields, each checked."""
    def read(raw, at: str):
        names = tuple(field.name for field in fields(cls))
        obj = _object(raw, at, names)
        return cls(**{name: _FIELDS[name](obj[name], f"{at}.{name}") for name in names})
    return read


def _object(raw, at: str, keys: Sequence[str]) -> dict:
    where = at or "the file"
    if not isinstance(raw, dict):
        raise _Invalid(f"{where}: must be a JSON object")
    missing = [key for key in keys if key not in raw]
    if missing:
        raise _Invalid(f"{_key(at, missing[0])}: missing")
    unknown = sorted(set(raw) - set(keys))
    if unknown:
        raise _Invalid(f"{where}: unknown key(s): {', '.join(unknown)}")
    return raw


def _key(at: str, key: str) -> str:
    return f"{at}.{key}" if at else key


def _list(raw, at: str, read: Callable) -> tuple:
    if not isinstance(raw, list):
        raise _Invalid(f"{at}: must be a list")
    return tuple(read(entry, f"{at}[{i}]") for i, entry in enumerate(raw))


def _str(raw, at: str) -> str:
    if not isinstance(raw, str):
        raise _Invalid(f"{at}: must be a string")
    return raw


def _count(raw, at: str) -> int:
    if not isinstance(raw, int) or isinstance(raw, bool) or raw < 0:
        raise _Invalid(f"{at}: must be a whole number >= 0")
    return raw


def _date(raw, at: str) -> str:
    if not is_date(_str(raw, at)):
        raise _Invalid(f"{at}: {raw!r} is not a date YYYY-MM-DD")
    return raw


def _ref(raw, at: str) -> str:
    if not isinstance(raw, str) or not re.fullmatch(SOURCE_REF, raw):
        raise _Invalid(f"{at}: {raw!r} is not a ref like 2026/hermes-c80d2500 "
                       "or @homelab/ports.md")
    return raw


def _topic(raw, at: str) -> str:
    if not isinstance(raw, str) or not TOPIC_PATH.fullmatch(raw):
        raise _Invalid(f"{at}: {raw!r} is not a topic path tag/topic[/subtopic…]")
    return raw


def _page_topic(raw, at: str) -> str:
    """The topic of a page: a topic path, or one segment (a tag with human or agent pages)."""
    if not is_topic_id(raw):
        raise _Invalid(f"{at}: {raw!r} is not a topic tag[/topic…]")
    return raw


# How each field of a list entry is read.
_FIELDS = {"text": _str, "heading": _str, "option": _str, "reason": _str, "date": _date,
           "subject": _str, "sources": lambda raw, at: _list(raw, at, _ref),
           "claims": lambda raw, at: _list(raw, at, _entry_of(Statement))}


def _head(front: Mapping[str, object]) -> str:
    """The lines of a front matter, without its `---` lines."""
    return "".join(front_matter_line(key, value) + "\n" for key, value in front.items())


def _page(head: str, body: str) -> str:
    """A page of the front matter lines `head` and `body`: three or more line ends made two,
    one line end at the end."""
    text = re.sub(r"\n{3,}", "\n\n", f"---\n{head}---\n\n{body}")
    return text.rstrip("\n") + "\n"


def _page_target(ref: str) -> str | None:
    """The path of the page the page ref `ref` names, if it may be linked: written as page_ref
    writes it, relative, normalised and inside the repo; else None."""
    path = page_path_of(ref)
    if (ref != page_ref(path) or path.startswith("/") or posixpath.normpath(path) != path
            or leaves_repo(path)):
        return None
    return path


def _cite(ref: str, data: PageData, ctx: PageContext, at: str,
          said: Sequence[str] = ()) -> str:
    """One cited source from the folder `at`: a chat or a correction by its date, a page by its title (each by
    its ref without a record), a human page whose body quotes every one of `said` (quoted; at
    least one) with ✓ before it; plain text for a ref that is not a source of `data` or a page
    that may not be linked (_page_target)."""
    if ref not in data.sources:
        return escape(ref)
    if not is_page_ref(ref):
        chat = ctx.chats.get(ref)
        return f"[{escape(chat.chat_date[:10] if chat else ref)}]({_href(path_of(ref), at)})"
    target = _page_target(ref)
    if target is None:
        return escape(ref)
    page = ctx.pages.get(ref)
    link = f"[{escape(page.title if page else ref)}]({_href(target, at)})"
    if (page is not None and page.kind == "human" and said
            and all(quoted(text, page.body) for text in said)):
        return f"{CHECKED} {link}"
    return link


def _page_source(ref: str, data: PageData, ctx: PageContext, at: str) -> str:
    """A page in the list of sources: its link (_cite), then its author and the date it was
    last updated (`—` for none) if the topic has the page."""
    page = ctx.pages.get(ref)
    link = _cite(ref, data, ctx, at)
    if page is None or _page_target(ref) is None:
        return link
    return f"{link} · {escape(page.author or NONE)} · {page.updated or NONE}"


# What a human page holds but does not say: struck-through text (`~~…~~`, `<del>…</del>`,
# `<s>…</s>`) and HTML comments (an unclosed one hides the rest, as in Markdown).
_UNSAID = re.compile(r"~~.*?~~|<!--.*?(?:-->|\Z)|<(del|s)(?:\s[^>]*)?>.*?</\1\s*>",
                     re.DOTALL | re.IGNORECASE)


def _plain(text: str) -> str:
    """`text` without source markers, every whitespace run one blank, trimmed (quoted)."""
    return one_line(CITE.sub(" ", text))


def _href(path: str, at: str) -> str:
    """`path` (relative to the repo) relative to the folder `at`, URL-encoded."""
    return quote(posixpath.relpath(path, at))


def _link(link: Link, at: str, sep: str) -> str:
    """`link` as a link from the folder `at` (its title alone without a path), then `sep` and
    its note, if it has one."""
    text = escape(link.title)
    shown = text if link.path is None else f"[{text}]({_href(link.path, at)})"
    note = one_line(link.note)
    return f"{shown}{sep}{note}" if note else shown


def _lines(lines: Iterable[str]) -> str:
    return "\n".join(lines) or NONE


def _mark(*texts: str) -> str:
    """A text that occurs in none of `texts`, to hold the place of `$contents`."""
    joined = "\n".join(texts)
    return next(mark for n in count() if (mark := f"\x00contents-{n}\x00") not in joined)


def _contents(body: str, slug: Slug) -> str:
    """The contents line of `body`: per `## ` heading, in order, a link to its anchor by the rule
    `slug`, with the count of top-level `- ` lines if the section is a list or `—`; joined by
    ` · `."""
    seen: dict[str, int] = {}
    entries = []
    for level, heading, lines in _outline(body):
        anchor = slug(heading, seen)
        if level == 2:
            n = _list_count(lines)
            entries.append(f"[{escape(heading)}](#{anchor})" + ("" if n is None else f" ({n})"))
    return " · ".join(entries) or NONE


def _list_count(lines: Sequence[str]) -> int | None:
    """The count of top-level `- ` lines if `lines` are a list (`—` is an empty one); else
    None."""
    filled = [line for line in lines if line.strip()]
    if [line.strip() for line in filled] == [NONE]:
        return 0
    if filled and filled[0].startswith("- ") and all(
            line.startswith(("- ", " ", "\t")) for line in filled):
        return sum(line.startswith("- ") for line in filled)
    return None


def _outline(body: str) -> list[tuple[int, str, list[str]]]:
    """Per heading of `body` outside code blocks, in order: its level, its text and the lines
    below it up to the next heading."""
    outline: list[tuple[int, str, list[str]]] = []
    fenced = False
    for line in body.split("\n"):
        if FENCE.match(line):
            fenced = not fenced
        elif not fenced and (match := _HEADING.fullmatch(line)):
            outline.append((len(match.group(1)), match.group(2), []))
            continue
        if outline:
            outline[-1][2].append(line)
    return outline


def hrefs(body: str) -> Iterable[str]:
    """The destination of every link of `body` outside code blocks and code spans."""
    fenced = False
    for line in body.split("\n"):
        if FENCE.match(line):
            fenced = not fenced
        elif not fenced:
            yield from (match.group(1) for match in _LINK.finditer(_CODE_SPAN.sub("", line)))


