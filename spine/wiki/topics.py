"""Topics of the wiki: `_meta/topics.toml` (by hand), `_meta/mapping.toml` (written by spine),
the deterministic assignment of the chats' raw topic labels to topics, and the topic model on top
of it: promotion, dormant topics, merge suggestions, topics with the same path in several tags
and the vocabulary for the enrichment (v2-wiki-team-app-design §5.5.1).

Raw labels are never changed. topics.toml names topics and the labels (aliases) that mean them,
and it always wins; mapping.toml pins where every other label went, so a label stays where it was
placed once. Nothing here writes a file."""
from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from functools import cached_property
from pathlib import Path

from spine.enrich.schema import TOPIC_PATH
from spine.enrich.vocabulary import Vocabulary
from spine.errtext import os_reason
from spine.wiki.repo import refuse_linked

TOPICS_FILE = "_meta/topics.toml"
MAPPING_FILE = "_meta/mapping.toml"
_TOPIC_KEYS = ("aliases", "see_also")
_MAPPING_HEADER = (
    "# _meta/mapping.toml – written by spine on every wiki run. Corrections go into topics.toml,\n"
    "# which always wins; a label listed there is dropped from this file.\n"
    "[labels]\n")


class TopicsFileError(ValueError):
    """Raised on a topics.toml or mapping.toml whose content is invalid; the message starts with
    the file."""


def normalize_label(s: str) -> str:
    """A raw label as the wiki compares it: per segment lowercase and stripped, runs of blanks,
    `_` and `-` turned into one `-`, `-` trimmed at the edges; empty segments dropped. The result
    is not checked; TOPIC_PATH does that."""
    segments = (re.sub(r"[\s_-]+", "-", seg.strip().lower()).strip("-") for seg in s.split("/"))
    return "/".join(seg for seg in segments if seg)


@dataclass(frozen=True)
class TopicEntry:
    """One `[topics."id"]` table: the topic's id and its aliases (labels or old ids that mean
    it), both normalised; `see_also` as written (the page links them: plan.resolve_see_also)."""
    id: str
    aliases: tuple[str, ...] = ()
    see_also: tuple[str, ...] = ()


@dataclass(frozen=True)
class TopicsFile:
    """The parsed topics.toml: its entries by id, in file order."""
    entries: dict[str, TopicEntry]

    def lookup(self, label: str) -> str | None:
        """The id that `label` (normalised) names, as the id itself or as an alias; else None."""
        return self._ids.get(label)

    @cached_property
    def _ids(self) -> dict[str, str]:
        ids = {topic_id: topic_id for topic_id in self.entries}
        for topic_id, entry in self.entries.items():
            for alias in entry.aliases:
                ids.setdefault(alias, topic_id)
        return ids


def parse_topics(text: str, where: str = "_meta/topics.toml") -> TopicsFile:
    """Parse topics.toml: `[topics."id"]` tables with optional `aliases` and `see_also` lists.
    Ids and aliases are normalised; an alias repeated or equal to its own id is kept once, as the
    id. Raises TopicsFileError, the message starting with `where`, on invalid TOML, an unknown
    key, an id or alias that is no topic path, a value that is no list of strings, a label that
    names two topics (an alias at two topics, an alias that is another topic's id, two tables
    with the same id), or a subtopic id with an ancestor that is an alias."""
    table = _toml(text, where, "topics").get("topics", {})
    if not isinstance(table, dict) or not all(isinstance(body, dict) for body in table.values()):
        raise TopicsFileError(f"{where}: [topics] must map topic paths to tables")
    entries: dict[str, TopicEntry] = {}
    written: dict[str, str] = {}  # id -> its table name as written
    for name, body in table.items():
        unknown = set(body) - set(_TOPIC_KEYS)
        if unknown:
            raise TopicsFileError(
                f"{where}: [topics.{name!r}] unknown key(s): {', '.join(sorted(unknown))}; "
                f"valid: {', '.join(_TOPIC_KEYS)}")
        topic_id = _topic_path(name, where)
        if topic_id in written:
            raise TopicsFileError(
                f"{where}: {topic_id!r} names both {written[topic_id]!r} and {name!r}")
        written[topic_id] = name
        aliases = [_topic_path(alias, where) for alias in _strings(body, "aliases", name, where)]
        entries[topic_id] = TopicEntry(
            topic_id, tuple(dict.fromkeys(alias for alias in aliases if alias != topic_id)),
            tuple(_strings(body, "see_also", name, where)))
    owner = {topic_id: topic_id for topic_id in entries}
    for topic_id, entry in entries.items():
        for alias in entry.aliases:
            if owner.setdefault(alias, topic_id) != topic_id:
                raise TopicsFileError(
                    f"{where}: {alias!r} names both {owner[alias]!r} and {topic_id!r}")
    for topic_id in entries:
        for ancestor in ancestors(topic_id):
            if owner.get(ancestor, ancestor) != ancestor:
                raise TopicsFileError(f"{where}: {topic_id!r} sits under {ancestor!r}, which is "
                                      f"an alias of {owner[ancestor]!r}")
    return TopicsFile(entries)


def load_topics(repo) -> TopicsFile:
    """parse_topics on `_meta/topics.toml` of the wiki working copy `repo`, named in messages as
    `repo` joined with it; a missing file is an empty topics.toml, one that cannot be read (or is
    refused unread: refuse_linked) a TopicsFileError."""
    path = Path(repo) / TOPICS_FILE
    text = _read(repo, path)
    return TopicsFile({}) if text is None else parse_topics(text, str(path))


def parse_mapping(text: str, where: str = "_meta/mapping.toml") -> dict[str, str]:
    """Parse mapping.toml: `[labels]` with `"label" = "topic"`, both normalised. Raises
    TopicsFileError, the message starting with `where`, on invalid TOML, an unknown key, a value
    that is no string, either side not a topic path, or a label mapped to two topics."""
    table = _toml(text, where, "labels").get("labels", {})
    if not isinstance(table, dict) or not all(isinstance(t, str) for t in table.values()):
        raise TopicsFileError(f"{where}: [labels] must map labels to topic paths")
    mapping: dict[str, str] = {}
    for written, target in table.items():
        label, topic = _topic_path(written, where), _topic_path(target, where)
        if mapping.setdefault(label, topic) != topic:
            raise TopicsFileError(
                f"{where}: {label!r} names both {mapping[label]!r} and {topic!r}")
    return mapping


def load_mapping(repo) -> dict[str, str]:
    """parse_mapping on `_meta/mapping.toml` of the wiki working copy `repo`, named in messages
    as `repo` joined with it; a missing file is an empty mapping, one that cannot be read (or is
    refused unread: refuse_linked) a TopicsFileError."""
    path = Path(repo) / MAPPING_FILE
    text = _read(repo, path)
    return {} if text is None else parse_mapping(text, str(path))


def render_mapping(assignments: Mapping[str, Assignment]) -> str:
    """mapping.toml for `assignments`: the header, then `"label" = "topic"` for every label not
    listed in topics.toml, sorted by label."""
    lines = (f"{json.dumps(label)} = {json.dumps(assignment.topic)}\n"
             for label, assignment in sorted(assignments.items())
             if assignment.how != "listed")
    return _MAPPING_HEADER + "".join(lines)


@dataclass(frozen=True)
class ChatRecord:
    """A chat as the wiki reads it back from its chat file. `path` is relative to the repo, with
    `/`; `labels` are the chat's raw topic labels in their order; `content_fp` is the file's
    content fingerprint (what a copy of the home wiki's file is compared by); `body_fp` is the
    fingerprint of its body (chatfile.body_fingerprint: what a page keeps of a source); `author`
    is the file's `author`, trimmed (`spine:<name>`: whose chat it is)."""
    chat_id: str
    path: str
    title: str
    chat_date: str
    labels: tuple[str, ...]
    content_fp: str = ""
    body_fp: str = ""
    author: str = ""


@dataclass(frozen=True)
class Assignment:
    """Where a normalised label went. `how` names the rule: "listed" (an id or alias in
    topics.toml), "mapping" (pinned in mapping.toml), "id" (names a known topic), "path" (same
    path without the tag as exactly one known topic), "subtopic" (under its parent's topic) or
    "new". render_mapping and render_review leave out the "listed" labels (topics.toml covers
    them); the other values serve tests and debugging. `first_seen` is the date (YYYY-MM-DD) of
    the first chat with the label."""
    label: str
    topic: str
    how: str
    first_seen: str


def ancestors(topic_id: str) -> tuple[str, ...]:
    """The topics above `topic_id`, from the nearest down to the one with two segments, without
    `topic_id` itself: ("ai/a/b", "ai/a") for "ai/a/b/c", () for "ai/a"."""
    segments = topic_id.split("/")
    return tuple("/".join(segments[:n]) for n in range(len(segments) - 1, 1, -1))


def canonical(target: str, topics: TopicsFile) -> str:
    """Where the topic `target` (normalised) lives now: the id it names in topics.toml; for a
    subtopic below a renamed topic (the longest ancestor that is an alias), the same path below
    the new id, made canonical in turn (it may be an alias, or lie below one); else `target`.
    This is how pinned targets and their subtopics, at any depth, follow a rename. For a topic
    path and a parsed topics.toml, the result is never an alias and lies below none."""
    found = topics.lookup(target)
    if found is not None:
        return found
    for ancestor in ancestors(target):
        moved = topics.lookup(ancestor)
        if moved is not None and moved != ancestor:
            # Ends: no ancestor of an id is an alias (parse_topics), so a further step can only
            # move a part below `moved`, and that part is shorter each time.
            return canonical(moved + target[len(ancestor):], topics)
    return target


def assign_labels(chats: Sequence[ChatRecord], topics: TopicsFile,
                  mapping: Mapping[str, str]) -> dict[str, Assignment]:
    """The topic of every label of `chats`, keyed by normalised label in the order first seen.
    The chats are taken by (chat_date, chat_id), the labels of each in their order; a label
    already assigned is skipped. Each label goes by the first rule that fits: listed in
    topics.toml; pinned in `mapping` (its target made canonical); naming a known topic; the path
    without the tag equal to that of exactly one known topic; for a subtopic (three segments or
    more) whose path without the tag fits no known topic, under the topic of its parent label,
    the label without its last segment (its assignment so far, else found by the same rules,
    this one included, without an assignment of its own), made canonical; else a new topic, the
    label made canonical. Known topics are the ids of topics.toml and every target so far, each
    with all its ancestors. Every label must normalise to a topic path."""
    known = _Known(topics.entries)
    assignments: dict[str, Assignment] = {}
    for chat in sorted(chats, key=lambda chat: (chat.chat_date, chat.chat_id)):
        for raw in chat.labels:
            label = normalize_label(raw)
            if label in assignments:
                continue
            topic, how = _assign(label, topics, mapping, known, assignments)
            assignments[label] = Assignment(label, topic, how, chat.chat_date[:10])
            known.add(topic)
    return assignments


class _Known:
    """The known topics of one assign_labels run, also by their path without the tag."""

    def __init__(self, ids: Iterable[str]):
        self.ids: set[str] = set()
        self._by_rest: dict[str, set[str]] = {}
        for topic_id in ids:
            self.add(topic_id)

    def add(self, topic: str) -> None:
        """A topic and all its ancestors."""
        for known in (topic, *ancestors(topic)):
            self._put(known)

    def same_path(self, label: str) -> set[str]:
        """The known topics whose path without the tag is that of `label`."""
        return self._by_rest.get(label.split("/", 1)[1], set())

    def _put(self, topic: str) -> None:
        self.ids.add(topic)
        self._by_rest.setdefault(topic.split("/", 1)[1], set()).add(topic)


def _assign(label: str, topics: TopicsFile, mapping: Mapping[str, str], known: _Known,
            assignments: Mapping[str, Assignment]) -> tuple[str, str]:
    """The topic of `label` and how it was found (see assign_labels)."""
    found = _match(label, topics, mapping, known)
    if found is not None:
        return found
    parent, _, last = label.rpartition("/")
    # A subtopic (three segments or more) goes under its parent label's topic, but only if no
    # known topic shares its path without the tag: with several, nothing is guessed and the
    # label is a topic of its own.
    if "/" in parent and not known.same_path(label):
        if parent in assignments:
            parent_topic = assignments[parent].topic
        else:
            # By all the rules, this one included, so that a deep label finds its way through
            # every level of parents; the recursion ends at two segments.
            parent_topic = _assign(parent, topics, mapping, known, assignments)[0]
        topic = canonical(f"{parent_topic}/{last}", topics)
        if topic != label:
            return topic, "subtopic"
    # A subtopic of a renamed topic opens under the new id, never under the alias.
    return canonical(label, topics), "new"


def _match(label: str, topics: TopicsFile, mapping: Mapping[str, str],
           known: _Known) -> tuple[str, str] | None:
    """The first of the rules listed, mapping, id and path that fits `label`, or None."""
    listed = topics.lookup(label)
    if listed is not None:
        return listed, "listed"
    if label in mapping:
        return canonical(mapping[label], topics), "mapping"
    topic = canonical(label, topics)
    if topic in known.ids:
        return topic, "id"
    same = known.same_path(label)
    if len(same) == 1:
        return next(iter(same)), "path"
    return None


@dataclass(frozen=True)
class Rules:
    """The thresholds of the topic model, set at the wiki sink. A topic is promoted at
    `promote_chats` chats over at least `promote_days` days, and dormant when its last chat lies
    more than `dormant_days` days back. The vocabulary takes every topic with at least
    `vocabulary_chats` chats. A merge is suggested from a share of `merge_overlap` common chats,
    and only from `merge_min_shared` of them (small topics overlap easily). `review_limit` caps
    each section of review.md, `recent_limit` the topics README.md lists as recently added."""
    promote_chats: int = 3
    promote_days: int = 14
    dormant_days: int = 182
    vocabulary_chats: int = 2
    merge_overlap: float = 0.6
    merge_min_shared: int = 5
    review_limit: int = 30
    recent_limit: int = 10


@dataclass(frozen=True)
class Topic:
    """One topic of the wiki. `tag` is the first segment of the id, `parent` the nearest topic
    above a subtopic (else None). `chats` are the ids of the chats of the topic and of all topics
    below it, by (chat_date, chat_id). `first`, `last` and `promoted_on` are dates YYYY-MM-DD,
    None without chats or promotion. `status` is "topic" (promoted), "dormant" (promoted, but no
    chat for longer than the rules allow) or "candidate". `listed` says that topics.toml names
    the id."""
    id: str
    tag: str
    parent: str | None
    chats: tuple[str, ...]
    first: str | None
    last: str | None
    status: str
    promoted_on: str | None
    listed: bool

    @property
    def promoted(self) -> bool:
        """Whether the topic is promoted: "topic" or "dormant", not "candidate" (then
        `promoted_on` is its date)."""
        return self.status != "candidate"


@dataclass(frozen=True)
class TopicModel:
    """The topics of a wiki by id, sorted; the assignment of every label (see assign_labels);
    the topics with the same path in several tags as (rest of the path, ids, newest first date
    among them), newest first; and the merge suggestions as (a, b, shared chats, ratio), highest ratio
    first."""
    topics: dict[str, Topic]
    assignments: dict[str, Assignment]
    same_path: tuple[tuple[str, tuple[str, ...], str], ...]
    merges: tuple[tuple[str, str, int, float], ...]


def build_model(chats: Sequence[ChatRecord], topics: TopicsFile, mapping: Mapping[str, str],
                rules: Rules, today: str) -> TopicModel:
    """The topic model of `chats` (v2-wiki-team-app-design §5.5.1). The topics are every assignment
    target, every id of topics.toml (with or without chats) and every ancestor of these. A chat
    counts once for the topic of each of its labels and for every ancestor of it. A topic is
    promoted on the date of the first of its chats, in order, at which it has `promote_chats` chats
    and lies `promote_days` days after the first; a promoted topic whose last chat lies more than
    `dormant_days` days before `today` (YYYY-MM-DD) is dormant. A merge is suggested for two
    promoted or dormant topics, neither an ancestor of the other, with at least `merge_min_shared`
    common chats that make at least `merge_overlap` of the smaller one's. Topics with chats group
    by their path without the tag; a group of more than one is a same-path entry."""
    assignments = assign_labels(chats, topics, mapping)
    ids = set(topics.entries) | {assignment.topic for assignment in assignments.values()}
    ids |= {ancestor for topic_id in ids for ancestor in ancestors(topic_id)}
    members: dict[str, dict[str, ChatRecord]] = {topic_id: {} for topic_id in ids}
    for chat in chats:
        for raw in chat.labels:
            topic = assignments[normalize_label(raw)].topic
            for topic_id in (topic, *ancestors(topic)):
                members[topic_id][chat.chat_id] = chat
    model = {topic_id: _topic(topic_id, members[topic_id].values(), topic_id in topics.entries,
                              rules, today)
             for topic_id in sorted(ids)}
    return TopicModel(model, assignments, _same_path(model.values()),
                      _merges(model.values(), rules))


def vocabulary_of(model: TopicModel, topics: TopicsFile, rules: Rules) -> Vocabulary:
    """The vocabulary for the enrichment: every topic of `model` that topics.toml lists or that
    has at least `vocabulary_chats` chats, with its aliases from `topics`, by id."""
    def aliases(topic_id: str) -> tuple[str, ...]:
        entry = topics.entries.get(topic_id)
        return entry.aliases if entry is not None else ()

    return Vocabulary(tuple((topic.id, aliases(topic.id)) for topic in model.topics.values()
                            if topic.listed or len(topic.chats) >= rules.vocabulary_chats))


def _topic(topic_id: str, chats: Iterable[ChatRecord], listed: bool, rules: Rules,
           today: str) -> Topic:
    """The Topic `topic_id` with `chats` (each once, in any order); see build_model."""
    ordered = sorted(chats, key=lambda chat: (chat.chat_date, chat.chat_id))
    days = [chat.chat_date[:10] for chat in ordered]
    promoted_on = next((day for count, day in enumerate(days, 1)
                        if count >= rules.promote_chats
                        and _days(days[0], day) >= rules.promote_days), None)
    if promoted_on is None:
        status = "candidate"
    elif _days(days[-1], today) > rules.dormant_days:
        status = "dormant"
    else:
        status = "topic"
    return Topic(id=topic_id, tag=topic_id.split("/", 1)[0], parent=_parent(topic_id),
                 chats=tuple(chat.chat_id for chat in ordered),
                 first=days[0] if days else None, last=days[-1] if days else None,
                 status=status, promoted_on=promoted_on, listed=listed)


def _same_path(topics: Iterable[Topic]) -> tuple[tuple[str, tuple[str, ...], str], ...]:
    """The groups of topics with chats that share their path without the tag, as (rest, ids,
    newest first date among them, i.e. when the group last gained a member); the newest group
    first, then by rest."""
    groups: dict[str, list[Topic]] = {}
    for topic in topics:
        if topic.chats:
            groups.setdefault(topic.id.split("/", 1)[1], []).append(topic)
    found = sorted((rest, tuple(sorted(topic.id for topic in group)),
                    max(topic.first for topic in group))
                   for rest, group in groups.items() if len(group) > 1)
    return tuple(sorted(found, key=lambda entry: entry[2], reverse=True))


def _merges(topics: Iterable[Topic], rules: Rules) -> tuple[tuple[str, str, int, float], ...]:
    """The merge suggestions among promoted and dormant topics, neither an ancestor of the other,
    as (a, b, shared, ratio) with a < b; the highest ratio first, then by ids."""
    promoted = sorted((topic for topic in topics if topic.promoted),
                      key=lambda topic: topic.id)
    chats = {topic.id: set(topic.chats) for topic in promoted}
    found = []
    for i, a in enumerate(promoted):
        for b in promoted[i + 1:]:
            if a.id in ancestors(b.id) or b.id in ancestors(a.id):
                continue
            shared = len(chats[a.id] & chats[b.id])
            ratio = shared / min(len(a.chats), len(b.chats))
            if shared >= rules.merge_min_shared and ratio >= rules.merge_overlap:
                found.append((a.id, b.id, shared, ratio))
    return tuple(sorted(found, key=lambda merge: (-merge[3], merge[0], merge[1])))


def _parent(topic_id: str) -> str | None:
    """The nearest topic above the subtopic `topic_id`; None for a topic with two segments."""
    found = ancestors(topic_id)
    return found[0] if found else None


def _days(earlier: str, later: str) -> int:
    """The days from the date of `earlier` to that of `later`, both ISO dates or timestamps."""
    return (date.fromisoformat(later[:10]) - date.fromisoformat(earlier[:10])).days


def _toml(text: str, where: str, valid: str) -> dict:
    """`text` parsed as TOML with `valid` as the only top-level key allowed."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise TopicsFileError(f"{where}: invalid TOML: {exc}") from exc
    unknown = set(data) - {valid}
    if unknown:
        raise TopicsFileError(
            f"{where}: unknown top-level key(s): {', '.join(sorted(unknown))}; valid: {valid}")
    return data


def _topic_path(written: str, where: str) -> str:
    """`written` normalised; raises TopicsFileError, naming it as written, if that is no topic
    path."""
    label = normalize_label(written)
    if not TOPIC_PATH.fullmatch(label):
        raise TopicsFileError(f"{where}: {written!r} is not a topic path tag/topic[/subtopic]")
    return label


def _strings(body: dict, key: str, name: str, where: str) -> list[str]:
    """The list of strings at `key` of the table `[topics.name]`; [] if it is absent."""
    value = body.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise TopicsFileError(f"{where}: [topics.{name!r}] {key} must be a list of strings")
    return value


def _read(repo, path) -> str | None:
    """The text of the file at `path` in the working copy `repo`, None if there is none. A file
    that cannot be read (a missing permission, a directory of that name, a symbolic link or one
    outside `repo`: refuse_linked, never opened) is a TopicsFileError with the OS's reason, so
    the CLI reports it like an invalid file; bytes that are not UTF-8 are invalid TOML."""
    try:
        refuse_linked(Path(repo), Path(path))
        data = Path(path).read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise TopicsFileError(f"{path}: cannot be read ({os_reason(exc)})") from exc
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise TopicsFileError(f"{path}: invalid TOML: {exc}") from exc
