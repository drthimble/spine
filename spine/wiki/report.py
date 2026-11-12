"""The wiki's two generated overviews: the index (`README.md`) and the review view
(`_meta/review.md`), rendered from the topic model (spec §5.5.1). Both are plain text and carry no
date of today, only the date of the newest chat, so an unchanged model renders the same bytes and
a run without changes makes no commit. Nothing here writes a file."""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from datetime import date, timedelta
from urllib.parse import quote

from spine.wiki.topics import ChatRecord, Rules, TopicModel

# The chat count from which a candidate is listed by name in the index and in review.md.
_SEVERAL = 2


def render_index(model: TopicModel, chats: Sequence[ChatRecord]) -> str:
    """README.md: a head line with the counts; per area (alphabetically, only areas with one) the
    topics and dormant topics by id, each with its chats newest first as links relative to the
    repo root; then, under `## Candidates`, the candidates with 2+ chats and, folded, the
    single-chat candidates. `chats` are the chats `model` was built from."""
    by_id = {chat.chat_id: chat for chat in chats}
    topics = sorted(model.topics.values(), key=lambda topic: topic.id)
    promoted = [topic for topic in topics if topic.status != "candidate"]
    several = [topic for topic in topics
               if topic.status == "candidate" and len(topic.chats) >= _SEVERAL]
    single = [topic for topic in topics if topic.status == "candidate" and len(topic.chats) == 1]
    parts = ["# Wiki index\n",
             f"Latest chat {_latest(chats)} · {len(chats)} chats · {len(promoted)} topics · "
             f"{len(several)} candidates with 2+ chats · {len(single)} single-chat candidates\n"]
    for area in sorted({topic.area for topic in promoted}):
        lines = []
        for topic in (topic for topic in promoted if topic.area == area):
            lines.append(f"- **{topic.id}** · {topic.status} · {len(topic.chats)} chats · "
                         f"{topic.first} – {topic.last}")
            lines.extend(f"  - {_link(by_id[chat_id])}" for chat_id in reversed(topic.chats))
        parts.append(f"## {area}\n\n" + "\n".join(lines) + "\n")
    named = ", ".join(f"`{topic.id}` ({len(topic.chats)})" for topic in several) or "none"
    parts.append(f"## Candidates\n\nCandidates (2+ chats): {named}\n")
    ids = "\n".join(f"- `{topic.id}`" for topic in single) or "- none"
    parts.append(f"<details><summary>Single-chat candidates ({len(single)})</summary>\n\n"
                 f"{ids}\n\n</details>\n")
    return "\n".join(parts)


def render_review(model: TopicModel, chats: Sequence[ChatRecord],
                  unreadable: Sequence[tuple[str, str]], rules: Rules) -> str:
    """_meta/review.md: the dated state of what wants a look, one section each, newest first:
    promoted topics, labels mapped by their path without the area, topics with the same path in
    several areas, merge suggestions (by ratio), candidates with 2+ chats (dated by the chat that
    made them one), dormant topics (dated by their first dormant day), and the unreadable chat
    files `(path, reason)`, by path. Every section but the last shows at most
    `rules.review_limit` lines. All of it comes from the end state of `model`, not from how a
    label was assigned in this run, so an entry stays as long as its cause does. `chats` are the
    chats `model` was built from."""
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
    files = [f"- {path}: {_one_line(reason)}" for path, reason in sorted(unreadable)]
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
    ])


def _latest(chats: Iterable[ChatRecord]) -> str:
    """The date (YYYY-MM-DD) of the newest chat; "none" without chats."""
    return max((chat.chat_date[:10] for chat in chats), default="none")


def _link(chat: ChatRecord) -> str:
    """A link to the chat file, relative to the repo root (where README.md lies): the date and
    the title on one line as text, with `\\ [ ] < >` and the backtick escaped (CommonMark takes a
    backslash before ASCII punctuation as a literal), so no title becomes a link, raw HTML or a
    code span; the path URL-encoded."""
    title = re.sub(r"([\\\[\]<>`])", r"\\\1", _one_line(chat.title))
    text = f"{chat.chat_date[:10]} {title}" if title else chat.chat_date[:10]
    return f"[{text}]({quote(chat.path)})"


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
