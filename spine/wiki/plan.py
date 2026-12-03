"""What each topic page needs (v2-wiki-team-app-design §5.5.2): which topics get a generated page,
which chats and human or agent pages flow into which page, whether a page is folded, rebuilt or
kept, its form, its parent, its related topics and `see_also` entries, and when and into what it
is split. Pure functions: nothing here reads or writes a file or calls the LLM; the repo is seen
only through the `exists` callable of resolve_see_also.

A topic gets a page if it is promoted (page_topics) or a human or agent page is tagged with it
(all_topics); Spine knows its pages by their front matter, not by where they lie."""
from __future__ import annotations

import posixpath
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from types import MappingProxyType
from typing import Literal

from spine.wiki.pagefile import PageData, ref_of
from spine.wiki.records import PageRecord
from spine.wiki.topics import (
    ChatRecord,
    Rules,
    TopicModel,
    TopicsFile,
    ancestors,
    canonical,
    normalize_label,
)

# The values of plan_page's `forced` besides None: `spine wiki regen`, a split of the page, page
# data that could not be read.
FORCED = ("command", "split", "invalid data")

# plan_page's default `pages`: none, read only.
_NO_PAGES: Mapping[str, PageRecord] = MappingProxyType({})


@dataclass(frozen=True)
class PageRules:
    """The thresholds of the topic pages, set at the wiki sink. Chats are folded onto a page in
    batches of at most `batch_tokens`; a page whose content exceeds `split_tokens` is split. A
    page shows at most `related_limit` related topics, each with at least `related_min_shared`
    common chats. The split call sees the first `split_excerpt_chars` characters of every chat's
    body."""
    batch_tokens: int = 20000
    split_tokens: int = 4000
    related_limit: int = 5
    related_min_shared: int = 2
    split_excerpt_chars: int = 600


@dataclass(frozen=True)
class Action:
    """What to do with one page: `kind` is "fold" (the chats and pages onto the page as it is),
    "rebuild" (the chats and pages onto an empty page) or "keep" (nothing); `reason` says why a
    page is rebuilt ("" otherwise); `chats` are the chats to fold, by (chat_date, chat_id);
    `pages` the human and agent pages to fold, by path."""
    topic: str
    kind: str
    reason: str
    chats: tuple[ChatRecord, ...]
    pages: tuple[PageRecord, ...] = ()


def page_topics(model: TopicModel) -> list[str]:
    """The topics that get a page: the promoted ones (Topic.promoted), by id."""
    return sorted(topic.id for topic in model.topics.values() if topic.promoted)


def all_topics(model: TopicModel, tagged: Collection[str]) -> list[str]:
    """The topics that get a page: the promoted ones (page_topics) and the topics of `tagged`,
    those a human or agent page is tagged with (one segment or more), each once, by id."""
    return sorted({*page_topics(model), *tagged})


def page_form(chats: int, agent_pages: int) -> Literal["links", "llm"]:
    """How a topic page is written: a list of links to its human pages, without the LLM, if no
    chat (`chats`) and no agent page (`agent_pages`) flows into it; else by the LLM."""
    return "links" if chats == 0 and agent_pages == 0 else "llm"


def page_parent(topic: str, with_page: Collection[str]) -> str | None:
    """The parent of the page `topic`: its nearest ancestor in `with_page`, the first segment
    included (a one-segment topic comes only from a tag); None if none has a page. One notion
    for where a page is created, its parent link and its subtopics."""
    first = (topic.split("/", 1)[0],) if "/" in topic else ()
    return next((up for up in (*ancestors(topic), *first) if up in with_page), None)


def owner(topic: str, pages: Collection[str]) -> str | None:
    """The page a chat of `topic` flows into: `topic` itself or its nearest ancestor in `pages`;
    None if neither has a page."""
    return next((page for page in (topic, *ancestors(topic)) if page in pages), None)


def wanted(model: TopicModel, chats: Sequence[ChatRecord],
           pages: Collection[str]) -> dict[str, dict[str, ChatRecord]]:
    """Per page of `pages` (every one a key, by id), ref -> record of the chats that flow into
    it, by (chat_date, chat_id). A chat flows through each of its labels into the owner of the
    label's topic, so into several pages if its labels lead there. A chat whose path is no chat
    file `chats/<year>/<name>.md` (it has no ref) flows into no page. `model` must be built from
    `chats`."""
    want: dict[str, dict[str, ChatRecord]] = {page: {} for page in sorted(pages)}
    for chat in sorted(chats, key=_key):
        try:
            ref = ref_of(chat.path)
        except ValueError:
            # The page step reports such a file; without a ref it cannot be a source.
            continue
        for raw in chat.labels:
            page = owner(_topic_of(raw, model), pages)
            if page is not None:
                want[page][ref] = chat
    return want


def labels_into(chat: ChatRecord, topic: str, model: TopicModel,
                pages: Collection[str]) -> tuple[str, ...]:
    """The labels of `chat`, as written and in their order, that bring it onto the page
    `topic`."""
    return tuple(raw for raw in chat.labels if owner(_topic_of(raw, model), pages) == topic)


def plan_page(topic: str, data: PageData | None, want: Mapping[str, ChatRecord],
              forced: str | None, unreadable: Collection[str] = (),
              pages: Mapping[str, PageRecord] = _NO_PAGES) -> Action:
    """What to do with the page `topic`, whose page data is `data` (None without) and into which
    the chats `want` (ref -> record) and the human and agent pages `pages` (ref -> record, the
    pages tagged with the topic) flow; `unreadable` are the refs of the chat files that cannot be
    read. The sources of `data` hold both kinds of ref: a page's (`@` and its path) is compared
    with `pages`, a chat's with `want`. The first case that fits wins:
    - `forced` (one of FORCED): rebuild from all chats and pages, the reason `forced`;
    - no page data: rebuild from all, "new";
    - a source's chat file cannot be read: keep, until it can (the file is no removed source;
      a fold could not show the LLM that source, and a rebuild would drop it, to rebuild again
      once the file is fixed);
    - a page that is a source is not in `pages` (deleted, or its tag is gone): rebuild from
      all, "source removed", so its statements surely leave the page;
    - a chat that is a source is not in `want`: rebuild from all, "source removed";
    - a source's fingerprint differs from its chat's `body_fp` (the body of its chat file
      changed: corrected by hand, or written anew for a grown chat; the front matter does not
      count): rebuild from all, "changed chat";
    - a new chat lies before the newest chat source, by (chat_date, chat_id): rebuild from all,
      "late chat";
    - new chats, or new pages or pages whose body changed (their `body_fp` differs from the
      source's fingerprint): fold them, all in one action;
    - else keep.
    Every rebuild carries all chats of `want` and all pages of `pages`.
    Raises ValueError on another `forced`."""
    if forced is not None and forced not in FORCED:
        raise ValueError(f"forced must be None or one of {', '.join(map(repr, FORCED))}, "
                         f"not {forced!r}")
    every = tuple(sorted(want.values(), key=_key))
    all_pages = tuple(sorted(pages.values(), key=lambda page: page.path))
    if forced is not None:
        return Action(topic, "rebuild", forced, every, all_pages)
    if data is None:
        return Action(topic, "rebuild", "new", every, all_pages)
    chat_sources = {ref: fp for ref, fp in data.sources.items() if not _is_page_ref(ref)}
    page_sources = {ref: fp for ref, fp in data.sources.items() if _is_page_ref(ref)}
    if any(ref in unreadable for ref in chat_sources):
        return Action(topic, "keep", "", ())
    if any(ref not in pages for ref in page_sources):
        return Action(topic, "rebuild", "source removed", every, all_pages)
    if any(ref not in want for ref in chat_sources):
        return Action(topic, "rebuild", "source removed", every, all_pages)
    if any(want[ref].body_fp != fingerprint for ref, fingerprint in chat_sources.items()):
        return Action(topic, "rebuild", "changed chat", every, all_pages)
    new = tuple(sorted((chat for ref, chat in want.items() if ref not in chat_sources), key=_key))
    newest = max((_key(want[ref]) for ref in chat_sources), default=None)
    if new and newest is not None and _key(new[0]) < newest:
        return Action(topic, "rebuild", "late chat", every, all_pages)
    changed = tuple(page for page in all_pages if page_sources.get(page.ref) != page.body_fp)
    if new or changed:
        return Action(topic, "fold", "", new, changed)
    return Action(topic, "keep", "", ())


def orphans(data_topics: Iterable[str], pages: Collection[str]) -> list[str]:
    """The topics with page data but no page any more, by id."""
    return sorted({topic for topic in data_topics if topic not in pages})


def related(topic: str, model: TopicModel, pages: Collection[str], rules: PageRules,
            exclude: Collection[str]) -> list[tuple[str, int]]:
    """The topics related to `topic`, as (id, common chats): those of `pages` other than `topic`,
    its ancestors, its descendants and `exclude`, with at least `rules.related_min_shared` chats
    in common (Topic.chats); the most common chats first, then by id, at most
    `rules.related_limit`. A topic not in `model` (one only tags make) has none."""
    found = model.topics.get(topic)
    if found is None:
        return []
    mine = set(found.chats)
    family = {topic, *ancestors(topic)}
    found = []
    for other in pages:
        if other in family or other.startswith(f"{topic}/") or other in exclude:
            continue
        theirs = model.topics.get(other)
        shared = len(mine.intersection(theirs.chats)) if theirs is not None else 0
        if shared >= rules.related_min_shared:
            found.append((other, shared))
    found.sort(key=lambda pair: (-pair[1], pair[0]))
    return found[:rules.related_limit]


def resolve_see_also(topic: str, entries: Sequence[str], topics: TopicsFile,
                     pages: Collection[str],
                     exists: Callable[[str], bool]) -> tuple[list[tuple[str, str]], list[str]]:
    """The `see_also` entries of `topic` (from topics.toml) that can be linked, in their order
    and each once, as ("file", path) or ("page", topic id), and the findings on the others. An
    entry ending in `.md` is a path relative to the repo, which `exists` must know (one that
    leaves the repo is none of its files); any other entry is a topic, normalised and resolved
    through topics.toml, which must have a page in `pages`."""
    found: list[tuple[str, str]] = []
    findings: list[str] = []
    for entry in entries:
        if entry.endswith(".md"):
            path = posixpath.normpath(entry)
            if path == ".." or path.startswith(("../", "/")) or not exists(path):
                findings.append(f"see_also {entry!r} of {topic!r}: no such file")
            else:
                found.append(("file", path))
        else:
            target = canonical(normalize_label(entry), topics)
            if target in pages:
                found.append(("page", target))
            else:
                findings.append(f"see_also {entry!r} of {topic!r}: no page for this topic")
    return list(dict.fromkeys(found)), list(dict.fromkeys(findings))


def oversize_tokens(chars: int, chars_per_token: float, page_rules: PageRules) -> float | None:
    """The estimated tokens of a page's content of `chars` characters (`chars_per_token`
    characters per token) when they are more than `page_rules.split_tokens`: the page is too
    large. None for a page that is not."""
    tokens = chars / chars_per_token
    return tokens if tokens > page_rules.split_tokens else None


def split_due(data: PageData, want_count: int, content_chars: int, chars_per_token: float,
              page_rules: PageRules, rules: Rules) -> bool:
    """Whether to try to split the page of `data`: its content (`content_chars` characters) is
    too large (oversize_tokens), and it was never checked or has grown to at least
    `rules.promote_chats` more chats (`want_count`) than at the last check."""
    too_large = oversize_tokens(content_chars, chars_per_token, page_rules) is not None
    return too_large and (data.split_checked is None
                          or want_count >= data.split_checked + rules.promote_chats)


def keep_promotable(topic: str, groups: Mapping[str, Sequence[str]],
                    chats: Mapping[str, ChatRecord], rules: Rules, topics: TopicsFile,
                    pages: Collection[str],
                    existing: Callable[[str], Iterable[ChatRecord]]) -> dict[str, tuple[str, ...]]:
    """The groups (slug -> refs, every ref a key of `chats`) the split of the page `topic` keeps,
    by slug, the refs as given. A group is dropped if it has no chats, or if
    `<topic>/<slug>`, resolved through topics.toml, does not lie below `topic` (an alias back to
    the topic or to another one). Of the others, a group whose topic has a page in `pages` is
    kept; any other only if its topic would be promoted with the group's chats: at least
    `rules.promote_chats` chats over at least `rules.promote_days` days, counting the chats the
    topic has already (`existing(target)`, those below it included; the LLM may reuse an
    existing subtopic's slug) and each chat once."""
    kept: dict[str, tuple[str, ...]] = {}
    for slug in sorted(groups):
        refs = tuple(groups[slug])
        target = canonical(f"{topic}/{slug}", topics)
        if not refs or not target.startswith(f"{topic}/"):
            continue
        group = {chat.chat_id: chat for chat in (*existing(target), *(chats[ref] for ref in refs))}
        if target in pages or _would_promote(list(group.values()), rules):
            kept[slug] = refs
    return kept


def _would_promote(chats: Sequence[ChatRecord], rules: Rules) -> bool:
    """Whether a topic with `chats` (each once, at least one) would be promoted."""
    days = sorted(chat.chat_date[:10] for chat in chats)
    span = (date.fromisoformat(days[-1]) - date.fromisoformat(days[0])).days
    return len(days) >= rules.promote_chats and span >= rules.promote_days


def _topic_of(label: str, model: TopicModel) -> str:
    """The topic the raw label `label` was assigned to."""
    return model.assignments[normalize_label(label)].topic


def _is_page_ref(ref: str) -> bool:
    """Whether a source ref of page data names a human or agent page (records.PAGE_REF, `@`
    first) rather than a chat (pagefile.REF, which never starts with `@`)."""
    return ref.startswith("@")


def _key(chat: ChatRecord) -> tuple[str, str]:
    return chat.chat_date, chat.chat_id
