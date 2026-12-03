"""The wiki's generated overviews: the entry page (`README.md`), the full index (`INDEX.md`), one
list of chats per year (`chats/<year>/README.md`) and the review view (`_meta/review.md`), rendered
from the topic model and the status of the pages after the page step (v2-wiki-team-app-design
§5.5.1, §5.5.2). README.md, INDEX.md and the year lists are in the wiki's language: their
templates, words, counts and dates come from its language pack (spine.wiki.language); spine renders
the lists and fills them in as a whole. review.md stays English. All are plain text and carry no
date of today, only dates of chats and pages, so an unchanged wiki renders the same bytes and a run
without changes makes no commit. Nothing here writes a file."""
from __future__ import annotations

import posixpath
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date, timedelta
from string import Template
from typing import TYPE_CHECKING
from urllib.parse import quote

from spine.wiki.chatfile import one_line
from spine.wiki.pagefile import escape
from spine.wiki.topics import ChatRecord, Rules, Topic, TopicModel

if TYPE_CHECKING:
    from spine.wiki.language import LanguagePack
    from spine.wiki.pages import PageStatus


# The hint of review.md's section of the files not spine's.
_NOT_SPINES = ("A human adopted these files (their `author` is not spine's), or spine cannot read "
               "them (a front matter it cannot read, a symbolic link, a file it cannot open): "
               "spine leaves them as they are.")


def render_readme(name: str, model: TopicModel, chats: Sequence[ChatRecord],
                  pages: Mapping[str, PageStatus], rules: Rules, pack: LanguagePack) -> str:
    """README.md, the entry page of the wiki `name` (its sink's name), from the pack's
    readme.md: the date of the newest chat, the chats and the pages that exist, the link to the
    chats' year lists (`$years`, after ` · `); recently added,
    the topics with a page (any depth) by their newest chat, newest first, then by id, at most
    `rules.recent_limit`, each with that chat's date; per tag (alphabetically) one line of its
    topics with a page and no promoted ancestor, by their link text. A topic without a page shows
    nowhere; a tag without such a topic has no line. `chats` are the chats `model` was built
    from."""
    linked = _linked(model, pages)
    recent = sorted(linked, key=lambda topic: topic.id)
    recent.sort(key=lambda topic: topic.last, reverse=True)
    lines = [f"- {_link(pages[topic.id])} · {pack.date(topic.last)}"
             for topic in recent[:rules.recent_limit]]
    promoted = {topic.id for topic in model.topics.values() if topic.promoted}
    top = [topic for topic in linked
           if not any(topic.id.startswith(f"{other}/") for other in promoted)]
    tags = []
    for tag in sorted({topic.tag for topic in top}):
        ordered = sorted((topic for topic in top if topic.tag == tag),
                         key=lambda topic: (pages[topic.id].title.casefold(), topic.id))
        tags.append(f"## {tag}\n\n"
                    + " · ".join(_link(pages[topic.id]) for topic in ordered))
    return _fill(pack.readme, wiki=name, latest=_latest_in(chats, pack),
                 chats=pack.count("chats", len(chats)), pages=pack.count("pages", len(linked)),
                 years=f" · [{escape(pack.years)}](chats/)",
                 recent="\n".join(lines) or f"- {pack.none}", tags="\n\n".join(tags))


def render_index(model: TopicModel, chats: Sequence[ChatRecord],
                 pages: Mapping[str, PageStatus], rules: Rules, pack: LanguagePack) -> str:
    """INDEX.md, from the pack's index.md: the date of the newest chat, the chats, the topics and
    the pages that exist; per tag (alphabetically, only tags with one) the tree of the topics
    and dormant topics, each subtopic indented below its parent; the pages without a topic
    (`$loose`; none yet); then the candidates with at
    least `rules.vocabulary_chats` chats (from this many on a candidate goes into the
    enrichment's vocabulary, so it grows towards a page; a topic of topics.toml is in it anyway)
    and the others (the shipped templates show only their number and link
    _meta/candidates.md, see render_candidates; `$fewer` stays for own templates). A topic
    whose page exists after the run (`pages`, PageStatus.linkable) links
    it relative to the repo root by its title and description; any other topic is plain text. `chats` are the chats `model` was built from."""
    topics = sorted(model.topics.values(), key=lambda topic: topic.id)
    promoted = [topic for topic in topics if topic.promoted]
    candidates = [topic for topic in topics if topic.status == "candidate"]
    several = [topic for topic in candidates if len(topic.chats) >= rules.vocabulary_chats]
    fewer = _fewer(model, rules)
    shown = {topic.id for topic in promoted}
    tree = []
    for tag in sorted({topic.tag for topic in promoted}):
        # By segments, so a subtopic follows its parent (`ai/a/b` before `ai/a-c`).
        ordered = sorted((topic for topic in promoted if topic.tag == tag),
                         key=lambda topic: topic.id.split("/"))
        lines = [_page_line(topic, pages.get(topic.id),
                            sum(1 for other in shown if topic.id.startswith(f"{other}/")), pack)
                 for topic in ordered]
        tree.append(f"## {tag}\n\n" + "\n".join(lines))
    return _fill(pack.index, latest=_latest_in(chats, pack),
                 chats=pack.count("chats", len(chats)),
                 topics=pack.count("topics", len(promoted)),
                 pages=pack.count("pages", len(_linked(model, pages))),
                 tree="\n\n".join(tree), loose=f"- {pack.none}",
                 vocabulary_chats=str(rules.vocabulary_chats),
                 candidates=", ".join(f"`{topic.id}` ({len(topic.chats)})" for topic in several)
                 or pack.none,
                 fewer_count=str(len(fewer)),
                 fewer="\n".join(f"- `{topic.id}`" for topic in fewer) or f"- {pack.none}")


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
                  foreign: Iterable[str] = (),
                  links: tuple[Callable[[str], str], Callable[[str], str]] | None = None) -> str:
    """_meta/review.md: the dated state of what wants a look, one section each, newest first:
    promoted topics, labels mapped by their path without the tag, topics with the same path in
    several tags, merge suggestions (by ratio), the candidates with at least
    `rules.vocabulary_chats` chats as render_index names them (dated by the chat with which
    they reached that many), dormant topics (dated by their first dormant day), the unreadable
    chat files `(path, reason)` by path, the files spine did not write because they are not
    spine's (`foreign`: a human adopted them, or they cannot be read; by path, one
    that is among the unreadable chat files left out, with a hint); then from `pages`, the status
    of the pages after the page step: the pages written (by their last rebuild, with its
    reason), the splits, the pages too large (largest first), the pages behind (most chats
    missing first); and every one of `problems`, sorted. The unreadable files, the files not
    spine's and the problems are shown in full, every other section shows at most
    `rules.review_limit` lines. All of it comes from the end state of `model` and the pages, not
    from what this run did, so an entry stays as long as its cause does. `chats` are the chats
    `model` was built from. `links` is (edit_url, history_url) of the forge, each taking a path
    relative to the repo (None without a forge): then an unreadable file and a file not spine's
    end with ` · [✎](…)`, the editor of the file, and a page written whose file exists
    (linkable) with ` · [history](…)`, the commits of its page file."""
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
    listed = {path for path, _ in unreadable}
    theirs = [f"- {path}" + _web_link("✎", edit_url, path)
              for path in sorted(set(foreign) - listed)]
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
        f"# Review\n\nLatest chat {_latest(chats)}. "
        "Corrections go into _meta/topics.toml; it always wins.\n",
        _section("Promoted", _newest_first(promoted), limit),
        _section("Mapped by path without tag", _newest_first(by_path), limit),
        _section("Same path in several tags", same_path, limit),
        _section("Merge?", merges, limit),
        _section(f"New candidates ({several}+ chats)", _newest_first(candidates), limit),
        _section("Dormant", _newest_first(dormant), limit),
        _section("Unreadable chat files", files, None),
        _section("Not written: not spine's", theirs, None, note=_NOT_SPINES),
        _section("Pages written", _newest_first(written), limit),
        _section("Split", _newest_first(splits), limit),
        _section("Large pages", large, limit),
        _section("Pages behind", behind, limit),
        _section("Page problems", found, None),
    ])


def _latest(chats: Iterable[ChatRecord]) -> str:
    """The date (YYYY-MM-DD) of the newest chat; "none" without chats."""
    return max((chat.chat_date[:10] for chat in chats), default="none")


def _latest_in(chats: Iterable[ChatRecord], pack: LanguagePack) -> str:
    """The date of the newest chat in the pack's format; the pack's word for nothing without
    chats."""
    newest = max((chat.chat_date[:10] for chat in chats), default=None)
    return pack.none if newest is None else pack.date(newest)


def _fill(template: str, **parts: str) -> str:
    """`template` with `parts` filled in, three or more line ends made two (an empty part leaves
    no gap) and exactly one line end at the end."""
    text = re.sub(r"\n{3,}", "\n\n", Template(template).substitute(parts))
    return text.rstrip("\n") + "\n"


def _linked(model: TopicModel, pages: Mapping[str, PageStatus]) -> list[Topic]:
    """The promoted topics whose page exists after the run (PageStatus.linkable), by id."""
    return [topic for topic in sorted(model.topics.values(), key=lambda topic: topic.id)
            if topic.promoted and topic.id in pages and pages[topic.id].linkable]


def _link(status: PageStatus) -> str:
    """The link to a topic's page relative to the repo root, its title escaped."""
    return f"[{escape(status.title)}]({quote(status.path)})"


def _fewer(model: TopicModel, rules: Rules) -> list[Topic]:
    """The candidates with at least one chat but fewer than `rules.vocabulary_chats`, by id: the
    ones INDEX.md only counts and _meta/candidates.md lists (a topic of topics.toml without a chat
    yet is a candidate in no list)."""
    return sorted((topic for topic in model.topics.values() if topic.status == "candidate"
                   and 0 < len(topic.chats) < rules.vocabulary_chats), key=lambda topic: topic.id)


def _page_line(topic: Topic, status: PageStatus | None, depth: int, pack: LanguagePack) -> str:
    """The index line of a promoted topic, indented by `depth` (its promoted ancestors): its
    page linked relative to the repo root if it exists after the run, then the topic's chats;
    for a page that exists, the date of its last rebuild and the chats not yet in it (if any)."""
    indent = "  " * depth
    if status is not None and status.linkable:
        head = _link(status)
        if status.description.strip():
            head += f" — {escape(status.description)}"
    else:
        head = topic.id
    dormant = f" · {pack.dormant}" if topic.status == "dormant" else ""
    fresh = ""
    if status is not None and status.linkable:
        if status.regenerated:
            fresh += f" · {pack.page_date(status.regenerated)}"
        if status.behind > 0:
            fresh += f" · {pack.count('missing', status.behind)}"
    return (f"{indent}- {head} · {pack.count('chats', len(topic.chats))} · "
            f"{pack.date(topic.first)} – {pack.date(topic.last)}{dormant}{fresh}")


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
