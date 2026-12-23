"""The wiki's generated overviews: the entry page (`README.md`), the full index (`INDEX.md`), one
list of chats per year (`chats/<year>/README.md`) and the review view (`_meta/review.md`), rendered
from the topic model and the status of the pages after the page step (v2-wiki-team-app-design
§5.5.1, §5.5.2). A wiki that takes no chats holds the pages people write, in the folders they
chose: there the folders are the outline, a `README.md` in every folder and an INDEX.md of
every page by its folder (render_folder_readmes, render_folder_index). README.md, INDEX.md and the year lists are in the wiki's language: their
templates, words, counts and dates come from its language pack (spine.wiki.language); spine renders
the lists and fills them in as a whole. review.md stays English. All are plain text and carry no
date of today, only dates of chats and pages, so an unchanged wiki renders the same bytes and a run
without changes makes no commit. Nothing here writes a file."""
from __future__ import annotations

import posixpath
import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from string import Template
from typing import TYPE_CHECKING
from urllib.parse import quote

from spine.wiki.chatfile import one_line
from spine.wiki.pagefile import INDEX_PAGE, escape, folder_lines
from spine.wiki.plan import page_parent
from spine.wiki.records import PageRecord
from spine.wiki.topics import ChatRecord, Rules, Topic, TopicModel

if TYPE_CHECKING:
    from spine.wiki.language import LanguagePack
    from spine.wiki.pages import PageStatus


# The hints of review.md's sections on the files of people and agents.
_UNREADABLE = ("Spine cannot read these files as pages (a front matter it cannot read, a symbolic "
               "link, a file it cannot open, a topic page where none may lie) and leaves them as "
               "they are.")
_COPIES = "A copy of a topic page? Put your name in `author` to keep it."
_WITHOUT_AUTHOR = "These pages have no `author`: Spine reads them as a person's pages."


def render_readme(name: str, model: TopicModel, chats: Sequence[ChatRecord],
                  pages: Mapping[str, PageStatus], rules: Rules, pack: LanguagePack, *,
                  loose: Sequence[PageRecord] = ()) -> str:
    """README.md, the entry page of the wiki `name` (its sink's name), from the pack's
    readme.md: the date of the newest chat (without chats: of the newest page, _latest_in), the
    chats and the pages that exist, the link to the
    chats' year lists (`$years`, after ` · `; "" in a wiki without chats); recently added, the
    topics with a page (any depth, a topic only tags make too) by their day (_day: their newest
    chat, else the newest `updated` of their pages; one without either is not listed), newest
    first, then by id, at most `rules.recent_limit`, each with that day; per tag (the first
    segment, alphabetically) one line of its topics with a page and no ancestor in the index
    (_shown), by their link text, and below it the index pages people wrote (the `README.md`
    files among the human pages of the tag's topics), by their folders
    (pagefile.folder_lines): the entry page leads to the hand-written indexes. A topic without
    a page shows nowhere; a tag without such a topic has no line. `chats` are the chats
    `model` was built from."""
    linked = _linked(pages)
    dated = sorted(((day, topic) for topic in linked
                    if (day := _day(model.topics.get(topic), pages[topic])) is not None),
                   key=lambda entry: entry[1])
    dated.sort(key=lambda entry: entry[0], reverse=True)
    lines = [f"- {_link(pages[topic])} · {pack.date(day)}"
             for day, topic in dated[:rules.recent_limit]]
    shown = _shown(model, pages)
    top = [topic for topic in linked
           if not any(topic.startswith(f"{other}/") for other in shown)]
    tags = []
    for tag in sorted({_tag(topic) for topic in top}):
        ordered = sorted((topic for topic in top if _tag(topic) == tag),
                         key=lambda topic: (pages[topic].title.casefold(), topic))
        # The index pages people wrote, of every topic of the tag: each once, by its path.
        indexes = {page.path: page for topic in linked if _tag(topic) == tag
                   for page in pages[topic].pages
                   if page.kind == "human" and posixpath.basename(page.path) == INDEX_PAGE}
        items = folder_lines(indexes.values(), _source)
        tags.append(f"## {tag}\n\n"
                    + " · ".join(_link(pages[topic]) for topic in ordered)
                    + ("\n\n" + "\n".join(items) if items else ""))
    return _fill(pack.readme, wiki=name, latest=_latest_in(chats, pages, loose, pack),
                 chats=pack.count("chats", len(chats)), pages=pack.count("pages", len(linked)),
                 years=f" · [{escape(pack.years)}](chats/)" if chats else "",
                 recent="\n".join(lines) or f"- {pack.none}", tags="\n\n".join(tags))


def render_index(model: TopicModel, chats: Sequence[ChatRecord],
                 pages: Mapping[str, PageStatus], rules: Rules, pack: LanguagePack, *,
                 loose: Sequence[PageRecord] = ()) -> str:
    """INDEX.md, from the pack's index.md: the date of the newest chat (without chats: of the
    newest page, _latest_in), the chats, the topics
    and the pages that exist; per tag (the first segment, alphabetically, only tags with one)
    the tree of the topics (_shown: the promoted ones, dormant too, and every topic with a page,
    one only tags make too), each indented below its nearest ancestor in the tree
    (plan.page_parent), and below each topic, indented one more, its human and agent pages
    (PageStatus.pages, _source) by their folders, a folder's `README.md` leading it
    (pagefile.folder_lines); the pages without a valid tag (`loose`, by path;
    `$loose`); then the candidates with at least `rules.vocabulary_chats` chats (from this many
    on a candidate goes into the enrichment's vocabulary, so it grows towards a page; a topic
    of topics.toml is in it anyway) and the others (the shipped templates show only their
    number and link _meta/candidates.md, see render_candidates; `$fewer` stays for own
    templates). A topic whose page exists after the run (`pages`, PageStatus.linkable) links
    it relative to the repo root by its title and description; any other topic is plain text
    (_page_line). `chats` are the chats `model` was built from."""
    topics = sorted(model.topics.values(), key=lambda topic: topic.id)
    candidates = [topic for topic in topics if topic.status == "candidate"]
    several = [topic for topic in candidates if len(topic.chats) >= rules.vocabulary_chats]
    fewer = _fewer(model, rules)
    shown = _shown(model, pages)
    tree = []
    for tag in sorted({_tag(topic) for topic in shown}):
        # By segments, so a subtopic follows its parent (`ai/a/b` before `ai/a-c`).
        ordered = sorted((topic for topic in shown if _tag(topic) == tag),
                         key=lambda topic: topic.split("/"))
        lines = []
        for topic in ordered:
            depth = _depth(topic, shown)
            status = pages.get(topic)
            lines.append(_page_line(topic, model.topics.get(topic), status, depth, pack))
            if status is not None:
                lines += folder_lines(status.pages, _source, depth + 1)
        tree.append(f"## {tag}\n\n" + "\n".join(lines))
    return _fill(pack.index, latest=_latest_in(chats, pages, loose, pack),
                 chats=pack.count("chats", len(chats)),
                 topics=pack.count("topics", len(shown)),
                 pages=pack.count("pages", len(_linked(pages))),
                 tree="\n\n".join(tree),
                 loose="\n".join(f"- {_source(page)}"
                                 for page in sorted(loose, key=lambda page: page.path))
                 or f"- {pack.none}",
                 vocabulary_chats=str(rules.vocabulary_chats),
                 candidates=", ".join(f"`{topic.id}` ({len(topic.chats)})" for topic in several)
                 or pack.none,
                 fewer_count=str(len(fewer)),
                 fewer="\n".join(f"- `{topic.id}`" for topic in fewer) or f"- {pack.none}")


@dataclass(frozen=True)
class Listed:
    """A page as the lists of a wiki without chats show it: its path relative to the repo, its
    title, its description, the date of its last review (YYYY-MM-DD, None without one) and a
    note (an agent page's `author`)."""
    path: str
    title: str
    description: str = ""
    updated: str | None = None
    note: str = ""


def listed(pages: Iterable[PageRecord], statuses: Mapping[str, PageStatus]) -> list[Listed]:
    """What the lists of a wiki without chats show, by path: the human and agent `pages` and
    the topic pages of `statuses` that exist after the run (PageStatus.linkable: a page the LLM
    wrote from agent pages lies in a folder like any other)."""
    found = [Listed(page.path, page.title, page.description, page.updated,
                    page.author if page.kind == "agent" and page.author else "")
             for page in pages]
    found += [Listed(status.path, status.title, status.description)
              for status in statuses.values() if status.linkable]
    return sorted(found, key=lambda entry: entry.path)


@dataclass
class _Folder:
    """A folder of a wiki without chats: the pages that lie in it, by path, and its folders by
    name."""
    pages: list[Listed] = field(default_factory=list)
    folders: dict[str, _Folder] = field(default_factory=dict)


def _folders(entries: Iterable[Listed]) -> _Folder:
    """The folders of `entries`, from the top of the repo."""
    top = _Folder()
    for entry in sorted(entries, key=lambda entry: entry.path):
        node = top
        for name in entry.path.split("/")[:-1]:
            node = node.folders.setdefault(name, _Folder())
        node.pages.append(entry)
    return top


def _listed_line(entry: Listed, at: str, pack: LanguagePack | None = None) -> str:
    """`entry` in a list: its title linked from the folder `at`, its description, an agent's
    name and, with `pack`, the date of its last review."""
    line = f"[{escape(entry.title)}]({quote(posixpath.relpath(entry.path, at or '.'))})"
    if entry.description.strip():
        line += f" — {escape(entry.description)}"
    if entry.note:
        line += f" · {escape(entry.note)}"
    if pack is not None and entry.updated:
        line += f" · {pack.date(entry.updated)}"
    return line


def render_folder_readmes(name: str, entries: Iterable[Listed],
                          pack: LanguagePack) -> dict[str, str]:
    """The `README.md` of every folder of a wiki that takes no chats, by path: one walk through
    the folders of `entries`, so the repo reads like the folders on a disk. Each lists the pages
    that lie in its folder (by path, never the folder's own README.md), then its folders (by
    name), each linked to its own `README.md`. The one at the top (`README.md`, titled `name`,
    the wiki's sink) leads to INDEX.md and SCHEMA.md first and has no head: it is Spine's by its
    path. Every other one is titled by its folder's path and starts with the head
    `author: "spine"`, by which Spine knows its own. A folder gets one when a page lies in it
    or below it. Which of them Spine writes is the sink's call (never over a person's)."""
    readmes = {}

    def walk(node: _Folder, at: str) -> None:
        lines = [f"- {_listed_line(entry, at)}" for entry in node.pages
                 if posixpath.basename(entry.path) != INDEX_PAGE]
        lines += [f"- [{escape(below)}/]({quote(below)}/{INDEX_PAGE})"
                  for below in sorted(node.folders)]
        body = "\n".join(lines) or f"- {pack.none}"
        if at:
            readmes[f"{at}/{INDEX_PAGE}"] = (
                f'---\nauthor: "spine"\n---\n\n# {escape(at)}\n\n{body}\n')
        else:
            readmes[INDEX_PAGE] = (f"# {escape(name)}\n\n→ [{escape(pack.all_pages)}](INDEX.md)"
                                   f" · [SCHEMA.md](SCHEMA.md)\n\n{body}\n")
        for below in sorted(node.folders):
            walk(node.folders[below], f"{at}/{below}" if at else below)

    walk(_folders(entries), "")
    return readmes


def render_folder_index(entries: Iterable[Listed], pack: LanguagePack) -> str:
    """INDEX.md of a wiki that takes no chats, where an AI starts: every page of `entries` once,
    linked from the top of the repo, with its description and the date of its last review, as
    the index of a wiki with chats shows its topic pages. The pages at the top first, then one
    section per folder there (by name); a folder below it is a line with its name, its pages
    and folders indented below. The head line has the newest date (none without one) and the
    number of pages. No date of today: an unchanged wiki renders the same bytes."""
    entries = list(entries)
    top = _folders(entries)

    def items(node: _Folder, depth: int) -> list[str]:
        lines = [f"{'  ' * depth}- {_listed_line(entry, '', pack)}" for entry in node.pages]
        for below in sorted(node.folders):
            lines.append(f"{'  ' * depth}- {escape(below)}/")
            lines += items(node.folders[below], depth + 1)
        return lines

    newest = max((entry.updated for entry in entries if entry.updated), default=None)
    head = [] if newest is None else [pack.as_of.format(date=pack.date(newest))]
    head.append(pack.count("wiki_pages", len(entries)))
    parts = [f"# {escape(pack.all_pages)}", " · ".join(head)]
    if top.pages:
        parts.append("\n".join(f"- {_listed_line(entry, '', pack)}" for entry in top.pages))
    parts += [f"## {escape(below)}\n\n" + "\n".join(items(top.folders[below], 0))
              for below in sorted(top.folders)]
    return "\n\n".join(parts) + "\n"


def render_candidates(model: TopicModel, rules: Rules) -> str:
    """_meta/candidates.md: the candidates with fewer than `rules.vocabulary_chats` chats (and at
    least one), by id, the list INDEX.md links instead of holding it. English, as review.md."""
    fewer = [topic.id for topic in _fewer(model, rules)]
    lines = "\n".join(f"- `{topic_id}`" for topic_id in fewer) or "- none"
    noun = "topic" if len(fewer) == 1 else "topics"
    return (f"# Candidates with fewer than {rules.vocabulary_chats} chats\n\n"
            f"{len(fewer)} {noun}, by id.\n\n{lines}\n")


def render_year_index(year: str, chats: Sequence[ChatRecord], pack: LanguagePack) -> str:
    """chats/<year>/README.md, from the pack's year.md: every chat of `chats` whose file lies in
    that folder (the year of the path, not of the chat's date), newest first, linked by its path
    relative to the folder."""
    folder = f"chats/{year}"
    listed = sorted((chat for chat in chats if chat.path.startswith(f"{folder}/")),
                    key=lambda chat: (chat.chat_date, chat.chat_id), reverse=True)
    lines = [f"- [{_chat_text(chat, pack)}]({quote(posixpath.relpath(chat.path, folder))})"
             for chat in listed]
    return _fill(pack.year, year=year, list="\n".join(lines) or f"- {pack.none}")


def render_review(model: TopicModel, chats: Sequence[ChatRecord],
                  unreadable: Sequence[tuple[str, str]], rules: Rules,
                  pages: Mapping[str, PageStatus], problems: Sequence[str], *,
                  unreadable_pages: Iterable[tuple[str, str]] = (),
                  copies: Iterable[tuple[str, str]] = (),
                  broken_links: Iterable[tuple[str, str]] = (),
                  without_author: Iterable[str] = (),
                  links: tuple[Callable[[str], str], Callable[[str], str]] | None = None) -> str:
    """_meta/review.md: the date of the newest chat (no line in a wiki without chats), then the
    dated state of what wants a look, one section each, newest first:
    promoted topics, labels mapped by their path without the tag, topics with the same path in
    several tags, merge suggestions (by ratio), the candidates with at least
    `rules.vocabulary_chats` chats as render_index names them (dated by the chat with which
    they reached that many), dormant topics (dated by their first dormant day), the unreadable
    chat files `(path, reason)` by path; then the files of people and agents, each by path with
    a hint (PagesReport): the files spine cannot read as pages (`unreadable_pages`, path and
    reason), the copies of topic pages spine leaves (`copies`, path and topic), the links of
    human and agent pages to no file (`broken_links`, page and destination), the pages without
    an `author` (`without_author`); then from `pages`, the status of the pages after the page
    step: the pages written (by their last rebuild, with its reason), the splits, the pages too
    large (largest first), the pages behind (most chats missing first); and every one of
    `problems`, sorted (an invalid tag among them). The unreadable files, the files of people
    and agents and the problems are shown in full, every other section shows at most
    `rules.review_limit` lines. A page a person adopted is no finding. All of it comes from the
    end state of `model` and the pages, not from what this run did, so an entry stays as long
    as its cause does. `chats` are the chats `model` was built from. `links` is (edit_url,
    history_url) of the forge, each taking a path relative to the repo (None without a forge):
    then every line of a file (an unreadable one, a copy, a page with a broken link or without
    an author) ends with ` · [✎](…)`, the editor of the file, and a page written whose file
    exists (linkable) with ` · [history](…)`, the commits of its page file."""
    edit_url, history_url = links or (None, None)
    by_id = {chat.chat_id: chat for chat in chats}
    topics = sorted(model.topics.values(), key=lambda topic: topic.id)
    promoted = [(topic.promoted_on, topic.id,
                 f"- {topic.promoted_on} **{topic.id}** ({len(topic.chats)} chats)")
                for topic in topics if topic.promoted]
    # `how` serves only to leave out the labels of topics.toml: "listed" holds on every run
    # until the user edits that file, while "path" turns into "mapping" on the next run.
    by_path = [(assignment.first_seen, label,
                f"- {assignment.first_seen} `{label}` → **{assignment.topic}**")
               for label, assignment in model.assignments.items()
               if assignment.how != "listed" and _by_path(label, assignment.topic)]
    # model.same_path and model.merges come in their order already.
    same_path = [f"- {day} `{rest}`: " + ", ".join(f"**{topic_id}**" for topic_id in ids)
                 for rest, ids, day in model.same_path]
    merges = [f"- **{a}** + **{b}**: {shared} shared chats ({ratio:.0%} of the smaller)"
              for a, b, shared, ratio in model.merges]
    candidates, dormant = [], []
    several = rules.vocabulary_chats
    for topic in topics:
        if topic.status == "candidate" and len(topic.chats) >= several:
            # topic.chats are in date order: the chat with which it reached `several` chats.
            since = by_id[topic.chats[several - 1]].chat_date[:10]
            candidates.append(
                (since, topic.id, f"- {since} **{topic.id}** ({len(topic.chats)} chats)"))
        elif topic.status == "dormant":
            # build_model: dormant once more than dormant_days days lie after the last chat.
            since = _after(topic.last, rules.dormant_days + 1)
            dormant.append((since, topic.id, f"- {since} **{topic.id}** (last chat {topic.last})"))
    files = [f"- {path}: {one_line(reason)}" + _web_link("✎", edit_url, path)
             for path, reason in sorted(unreadable)]
    unreadable_lines = [f"- {path}: {one_line(reason)}" + _web_link("✎", edit_url, path)
                        for path, reason in sorted(unreadable_pages)]
    copy_lines = [f"- {path}: copy of **{topic}**" + _web_link("✎", edit_url, path)
                  for path, topic in sorted(copies)]
    link_lines = [f"- {page} → {one_line(target)}" + _web_link("✎", edit_url, page)
                  for page, target in sorted(broken_links)]
    authorless = [f"- {path}" + _web_link("✎", edit_url, path)
                  for path in sorted(without_author)]
    statuses = sorted(pages.values(), key=lambda status: status.topic)
    written = [(s.regenerated, s.topic, f"- {s.regenerated} **{s.topic}** ({s.reason})"
                + _web_link("history", history_url if s.linkable else None, s.path))
               for s in statuses if s.regenerated is not None]
    splits = [(s.split_on, s.topic, f"- {s.split_on} **{s.topic}** → {', '.join(s.split_into)}")
              for s in statuses if s.split_on is not None]
    large = [f"- **{s.topic}** (~{round(s.tokens)} tokens, "
             + ("not checked yet)" if s.split_checked is None
                else f"checked at {s.split_checked} chats)")
             for s in sorted((s for s in statuses if s.tokens is not None),
                             key=lambda s: -s.tokens)]
    behind = [f"- **{s.topic}**: {s.behind} chats not yet on the page"
              for s in sorted((s for s in statuses if s.behind), key=lambda s: -s.behind)]
    found = [f"- {one_line(problem)}" for problem in sorted(problems)]
    limit = rules.review_limit
    return "\n".join([
        "# Review\n\n" + (f"Latest chat {_latest(chats)}. " if chats else "")
        + "Corrections go into _meta/topics.toml; it always wins.\n",
        _section("Promoted", _newest_first(promoted), limit),
        _section("Mapped by path without tag", _newest_first(by_path), limit),
        _section("Same path in several tags", same_path, limit),
        _section("Merge?", merges, limit),
        _section(f"New candidates ({several}+ chats)", _newest_first(candidates), limit),
        _section("Dormant", _newest_first(dormant), limit),
        _section("Unreadable chat files", files, None),
        _section("Unreadable front matter", unreadable_lines, None, note=_UNREADABLE),
        _section("Copies", copy_lines, None, note=_COPIES),
        _section("Broken links", link_lines, None),
        _section("Without author", authorless, None, note=_WITHOUT_AUTHOR),
        _section("Pages written", _newest_first(written), limit),
        _section("Split", _newest_first(splits), limit),
        _section("Large pages", large, limit),
        _section("Pages behind", behind, limit),
        _section("Page problems", found, None),
    ])


def _latest(chats: Iterable[ChatRecord]) -> str:
    """The date (YYYY-MM-DD) of the newest of `chats` (at least one)."""
    return max(chat.chat_date[:10] for chat in chats)


def _latest_in(chats: Iterable[ChatRecord], pages: Mapping[str, PageStatus],
               loose: Iterable[PageRecord], pack: LanguagePack) -> str:
    """The date of the newest chat in the pack's format; without chats (a wiki that accepts no
    chats) the newest `updated` of the human and agent pages (those of the topics in `pages`
    and the `loose` ones); the pack's word for nothing when neither has a date."""
    newest = max((chat.chat_date[:10] for chat in chats), default=None)
    if newest is None:
        records = [*(page for status in pages.values() for page in status.pages), *loose]
        newest = max((page.updated for page in records if page.updated), default=None)
    return pack.none if newest is None else pack.date(newest)


def _fill(template: str, **parts: str) -> str:
    """`template` with `parts` filled in, three or more line ends made two (an empty part leaves
    no gap) and exactly one line end at the end."""
    text = re.sub(r"\n{3,}", "\n\n", Template(template).substitute(parts))
    return text.rstrip("\n") + "\n"


def _shown(model: TopicModel, pages: Mapping[str, PageStatus]) -> list[str]:
    """The topics of the index, by id: the promoted ones (with a page or not) and every topic
    with a page (`pages`: a candidate a page is tagged with, a topic only tags make)."""
    return sorted({*(topic.id for topic in model.topics.values() if topic.promoted), *pages})


def _linked(pages: Mapping[str, PageStatus]) -> list[str]:
    """The topics whose page exists after the run (PageStatus.linkable), by id."""
    return sorted(topic for topic, status in pages.items() if status.linkable)


def _tag(topic: str) -> str:
    """The tag of a topic: its first segment."""
    return topic.split("/", 1)[0]


def _depth(topic: str, shown: Collection[str]) -> int:
    """How deep `topic` lies in the index: the number of its ancestors among `shown`, nearest
    first (plan.page_parent)."""
    depth = 0
    while (topic := page_parent(topic, shown)) is not None:
        depth += 1
    return depth


def _day(topic: Topic | None, status: PageStatus) -> str | None:
    """The day of a page for recently added: the newest chat of its topic, else the newest
    `updated` of its human and agent pages; None without either."""
    if topic is not None and topic.last:
        return topic.last
    return max((page.updated for page in status.pages if page.updated), default=None)


def _link(status: PageStatus) -> str:
    """The link to a topic's page relative to the repo root, its title escaped."""
    return f"[{escape(status.title)}]({quote(status.path)})"


def _fewer(model: TopicModel, rules: Rules) -> list[Topic]:
    """The candidates with at least one chat but fewer than `rules.vocabulary_chats`, by id: the
    ones INDEX.md only counts and _meta/candidates.md lists (a topic of topics.toml without a chat
    yet is a candidate in no list)."""
    return sorted((topic for topic in model.topics.values() if topic.status == "candidate"
                   and 0 < len(topic.chats) < rules.vocabulary_chats), key=lambda topic: topic.id)


def _page_line(topic_id: str, topic: Topic | None, status: PageStatus | None, depth: int,
               pack: LanguagePack) -> str:
    """The index line of a topic, indented by `depth`: its page linked relative to the repo root
    if it exists after the run, else its id; then the topic's chats and their dates (a dormant
    one says so), or for a topic without chats (`topic` None: one only tags make) the number of
    its human pages (`checked`) and of its agent pages, each if there are any; for a page that
    exists, the date of its last rebuild and the chats not yet in it (if any)."""
    indent = "  " * depth
    linked = status is not None and status.linkable
    if linked:
        head = _link(status)
        if status.description.strip():
            head += f" — {escape(status.description)}"
    else:
        head = topic_id
    if topic is not None and topic.chats:
        dormant = f" · {pack.dormant}" if topic.status == "dormant" else ""
        what = (f" · {pack.count('chats', len(topic.chats))} · "
                f"{pack.date(topic.first)} – {pack.date(topic.last)}{dormant}")
    else:
        sources = status.pages if status is not None else ()
        humans = sum(1 for page in sources if page.kind == "human")
        agents = len(sources) - humans
        what = "".join(f" · {pack.count(kind, number)}"
                       for kind, number in (("checked", humans), ("agent_pages", agents))
                       if number)
    fresh = ""
    if linked:
        if status.regenerated:
            fresh += f" · {pack.page_date(status.regenerated)}"
        if status.behind > 0:
            fresh += f" · {pack.count('missing', status.behind)}"
    return f"{indent}- {head}{what}{fresh}"


def _source(page: PageRecord) -> str:
    """A human or agent page in the index: its title linked relative to the repo root, an
    agent page with its `author` (` · agent:<client>`)."""
    agent = f" · {escape(page.author)}" if page.kind == "agent" and page.author else ""
    return f"[{escape(page.title)}]({quote(page.path)}){agent}"


def _web_link(text: str, url_of: Callable[[str], str] | None, path: str) -> str:
    """` · [text](url)`, the forge's web page `url_of(path)`; "" without `url_of`."""
    return f" · [{text}]({url_of(path)})" if url_of else ""


def _chat_text(chat: ChatRecord, pack: LanguagePack) -> str:
    """The text of a link to a chat file: the date in the pack's format and the title (if
    any)."""
    day, title = pack.date(chat.chat_date), escape(chat.title)
    return f"{day} {title}" if title else day


def _by_path(label: str, topic: str) -> bool:
    """Whether `topic` lies under another tag than `label`, with the same path below it."""
    label_tag, label_rest = label.split("/", 1)
    topic_tag, topic_rest = topic.split("/", 1)
    return label_tag != topic_tag and label_rest == topic_rest


def _after(day: str, days: int) -> str:
    """The date `days` days after the date `day`."""
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


def _newest_first(entries: Iterable[tuple[str, str, str]]) -> list[str]:
    """The lines of `(date, key, line)` entries, the newest date first, then by key."""
    ordered = sorted(entries, key=lambda entry: entry[1])
    ordered.sort(key=lambda entry: entry[0], reverse=True)
    return [line for _, _, line in ordered]


def _section(name: str, lines: list[str], limit: int | None, *, note: str = "") -> str:
    """`## name (count)` and the lines, at most `limit` of them (None: all) and then how many
    more there are; `- none` without lines. A `note` goes before the lines, if there are any."""
    shown = lines if limit is None else lines[:limit]
    if len(shown) < len(lines):
        shown = [*shown, f"- … and {len(lines) - len(shown)} more"]
    head = f"{note}\n\n" if note and lines else ""
    return f"## {name} ({len(lines)})\n\n" + head + ("\n".join(shown) or "- none") + "\n"
