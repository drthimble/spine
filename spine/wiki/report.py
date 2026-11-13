"""The wiki's generated overviews: the index (`README.md`), one list of chats per year
(`chats/<year>/README.md`) and the review view (`_meta/review.md`), rendered from the topic model
and the status of the pages after the page step (spec §5.5.1, §5.5.2). All are plain text and
carry no date of today, only dates of chats and pages, so an unchanged wiki renders the same bytes
and a run without changes makes no commit. Nothing here writes a file."""
from __future__ import annotations

import posixpath
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date, timedelta
from typing import TYPE_CHECKING
from urllib.parse import quote

from spine.wiki.topics import ChatRecord, Rules, Topic, TopicModel

if TYPE_CHECKING:
    from spine.wiki.pages import PageStatus

# The chat count from which a candidate is listed by name in the index and in review.md.
_SEVERAL = 2


def render_index(model: TopicModel, chats: Sequence[ChatRecord],
                 pages: Mapping[str, PageStatus]) -> str:
    """README.md: a head line with the counts; per area (alphabetically, only areas with one) the
    tree of the topics and dormant topics, each subtopic indented below its parent; then, under
    `## Candidates`, the candidates with 2+ chats and, folded, the single-chat candidates. A
    topic whose page exists after the run (`pages`, PageStatus.linkable) links it relative to the
    repo root: a generated page by its title and description, an own page by its id; any other
    topic is plain text. `chats` are the chats `model` was built from."""
    topics = sorted(model.topics.values(), key=lambda topic: topic.id)
    promoted = [topic for topic in topics if topic.status != "candidate"]
    several = [topic for topic in topics
               if topic.status == "candidate" and len(topic.chats) >= _SEVERAL]
    single = [topic for topic in topics if topic.status == "candidate" and len(topic.chats) == 1]
    linked = sum(1 for topic in promoted
                 if topic.id in pages and pages[topic.id].linkable)
    parts = ["# Wiki index\n",
             f"Latest chat {_latest(chats)} · {len(chats)} chats · {len(promoted)} topics · "
             f"{linked} pages · {len(several)} candidates with 2+ chats · "
             f"{len(single)} single-chat candidates\n"]
    shown = {topic.id for topic in promoted}
    for area in sorted({topic.area for topic in promoted}):
        # By segments, so a subtopic follows its parent (`ai/a/b` before `ai/a-c`).
        tree = sorted((topic for topic in promoted if topic.area == area),
                      key=lambda topic: topic.id.split("/"))
        lines = [_page_line(topic, pages.get(topic.id),
                            sum(1 for other in shown if topic.id.startswith(f"{other}/")))
                 for topic in tree]
        parts.append(f"## {area}\n\n" + "\n".join(lines) + "\n")
    named = ", ".join(f"`{topic.id}` ({len(topic.chats)})" for topic in several) or "none"
    parts.append(f"## Candidates\n\nCandidates (2+ chats): {named}\n")
    ids = "\n".join(f"- `{topic.id}`" for topic in single) or "- none"
    parts.append(f"<details><summary>Single-chat candidates ({len(single)})</summary>\n\n"
                 f"{ids}\n\n</details>\n")
    return "\n".join(parts)


def render_year_index(year: str, chats: Sequence[ChatRecord]) -> str:
    """chats/<year>/README.md: every chat of `chats` whose file lies in that folder (the year of
    the path, not of the chat's date), newest first, linked by its path relative to the folder."""
    folder = f"chats/{year}"
    listed = sorted((chat for chat in chats if chat.path.startswith(f"{folder}/")),
                    key=lambda chat: (chat.chat_date, chat.chat_id), reverse=True)
    lines = [f"- [{_chat_text(chat)}]({quote(posixpath.relpath(chat.path, folder))})"
             for chat in listed]
    return f"# Chats {year}\n\n" + ("\n".join(lines) or "- none") + "\n"


def render_review(model: TopicModel, chats: Sequence[ChatRecord],
                  unreadable: Sequence[tuple[str, str]], rules: Rules,
                  pages: Mapping[str, PageStatus], problems: Sequence[str], *,
                  links: tuple[Callable[[str], str], Callable[[str], str]] | None = None) -> str:
    """_meta/review.md: the dated state of what wants a look, one section each, newest first:
    promoted topics, labels mapped by their path without the area, topics with the same path in
    several areas, merge suggestions (by ratio), candidates with 2+ chats (dated by the chat that
    made them one), dormant topics (dated by their first dormant day), the unreadable chat files
    `(path, reason)` by path; then from `pages`, the status of the pages after the page step:
    the pages written (by their last rebuild, with its reason), the splits, the pages too large
    (largest first), the pages behind (most chats missing first); and every one of `problems`,
    sorted. The unreadable files and the problems are shown in full, every other section shows
    at most `rules.review_limit` lines. All of it comes from the end state of `model` and the
    pages, not from what this run did, so an entry stays as long as its cause does. `chats` are
    the chats `model` was built from. `links` is (edit_url, history_url) of the forge, each
    taking a path relative to the repo (None without a forge): then an unreadable file ends with
    ` · [✎](…)`, the editor of the file, and a page written whose file exists (linkable) with
    ` · [history](…)`, the commits of its page file."""
    edit_url, history_url = links or (None, None)
    by_id = {chat.chat_id: chat for chat in chats}
    topics = sorted(model.topics.values(), key=lambda topic: topic.id)
    promoted = [(topic.promoted_on, topic.id,
                 f"- {topic.promoted_on} **{topic.id}** ({len(topic.chats)} chats)")
                for topic in topics if topic.promoted_on is not None]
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
    for topic in topics:
        if topic.status == "candidate" and len(topic.chats) >= _SEVERAL:
            # topic.chats are in date order: the chat with which it reached _SEVERAL chats.
            since = by_id[topic.chats[_SEVERAL - 1]].chat_date[:10]
            candidates.append(
                (since, topic.id, f"- {since} **{topic.id}** ({len(topic.chats)} chats)"))
        elif topic.status == "dormant":
            # build_model: dormant once more than dormant_days days lie after the last chat.
            since = _after(topic.last, rules.dormant_days + 1)
            dormant.append((since, topic.id, f"- {since} **{topic.id}** (last chat {topic.last})"))
    files = [f"- {path}: {_one_line(reason)}" + _web_link("✎", edit_url, path)
             for path, reason in sorted(unreadable)]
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
    found = [f"- {_one_line(problem)}" for problem in sorted(problems)]
    limit = rules.review_limit
    return "\n".join([
        f"# Review\n\nLatest chat {_latest(chats)}. "
        "Corrections go into _meta/topics.toml; it always wins.\n",
        _section("Promoted", _newest_first(promoted), limit),
        _section("Mapped by path without area", _newest_first(by_path), limit),
        _section("Same path in several areas", same_path, limit),
        _section("Merge?", merges, limit),
        _section("New candidates (2+ chats)", _newest_first(candidates), limit),
        _section("Dormant", _newest_first(dormant), limit),
        _section("Unreadable chat files", files, None),
        _section("Pages written", _newest_first(written), limit),
        _section("Split", _newest_first(splits), limit),
        _section("Large pages", large, limit),
        _section("Pages behind", behind, limit),
        _section("Page problems", found, None),
    ])


def _latest(chats: Iterable[ChatRecord]) -> str:
    """The date (YYYY-MM-DD) of the newest chat; "none" without chats."""
    return max((chat.chat_date[:10] for chat in chats), default="none")


def _page_line(topic: Topic, status: PageStatus | None, depth: int) -> str:
    """The index line of a promoted topic, indented by `depth` (its promoted ancestors): its
    page linked relative to the repo root if it exists after the run, then the topic's chats."""
    indent = "  " * depth
    if status is not None and status.linkable:
        href = quote(status.path)
        if status.own:
            return f"{indent}- [{_escape(topic.id)}]({href})"
        head = f"[{_escape(status.title)}]({href})"
        if status.description.strip():
            head += f" — {_escape(status.description)}"
    else:
        head = topic.id
    dormant = " · dormant" if topic.status == "dormant" else ""
    return (f"{indent}- {head} · {len(topic.chats)} chats · {topic.first} – {topic.last}"
            f"{dormant}")


def _web_link(text: str, url_of: Callable[[str], str] | None, path: str) -> str:
    """` · [text](url)`, the forge's web page `url_of(path)`; "" without `url_of`."""
    return f" · [{text}]({url_of(path)})" if url_of else ""


def _chat_text(chat: ChatRecord) -> str:
    """The text of a link to a chat file: the date and the title (if any)."""
    title = _escape(chat.title)
    return f"{chat.chat_date[:10]} {title}" if title else chat.chat_date[:10]


def _escape(s: str) -> str:
    """`s` on one line with `\\ [ ] < >` and the backtick escaped (CommonMark takes a backslash
    before ASCII punctuation as a literal), so it becomes no link, raw HTML or code span."""
    return re.sub(r"([\\\[\]<>`])", r"\\\1", _one_line(s))


def _by_path(label: str, topic: str) -> bool:
    """Whether `topic` lies in another area than `label`, under the same path without it."""
    label_area, label_rest = label.split("/", 1)
    topic_area, topic_rest = topic.split("/", 1)
    return label_area != topic_area and label_rest == topic_rest


def _after(day: str, days: int) -> str:
    """The date `days` days after the date `day`."""
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


def _newest_first(entries: Iterable[tuple[str, str, str]]) -> list[str]:
    """The lines of `(date, key, line)` entries, the newest date first, then by key."""
    ordered = sorted(entries, key=lambda entry: entry[1])
    ordered.sort(key=lambda entry: entry[0], reverse=True)
    return [line for _, _, line in ordered]


def _section(name: str, lines: list[str], limit: int | None) -> str:
    """`## name (count)` and the lines, at most `limit` of them (None: all) and then how many
    more there are; `- none` without lines."""
    shown = lines if limit is None else lines[:limit]
    if len(shown) < len(lines):
        shown = [*shown, f"- … and {len(lines) - len(shown)} more"]
    return f"## {name} ({len(lines)})\n\n" + ("\n".join(shown) or "- none") + "\n"


def _one_line(s: str) -> str:
    """`s` with every whitespace run, newlines included, made one space."""
    return " ".join(s.split())
