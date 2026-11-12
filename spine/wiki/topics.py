"""Topics of the wiki: `_meta/topics.toml` (by hand), `_meta/mapping.toml` (written by spine) and
the deterministic assignment of the chats' raw topic labels to topics (spec §5.5.1).

Raw labels are never changed. topics.toml names topics and the labels (aliases) that mean them,
and it always wins; mapping.toml pins where every other label went, so a label stays where it was
placed once. Nothing here writes a file."""
from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from spine.enrich.schema import TOPIC_PATH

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
    it), both normalised; `see_also` as written (used from M3 on)."""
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
    with the same id), or a subtopic id whose parent is an alias."""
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
        parent = topic_id.rsplit("/", 1)[0]
        if topic_id.count("/") == 2 and owner.get(parent, parent) != parent:
            raise TopicsFileError(f"{where}: {topic_id!r} sits under {parent!r}, which is an "
                                  f"alias of {owner[parent]!r}")
    return TopicsFile(entries)


def load_topics(path) -> TopicsFile:
    """parse_topics on the file at `path`, named as given in messages; a missing file is an
    empty topics.toml."""
    text = _read(path)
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


def load_mapping(path) -> dict[str, str]:
    """parse_mapping on the file at `path`, named as given in messages; a missing file is an
    empty mapping."""
    text = _read(path)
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
    `/`; `labels` are the chat's raw topic labels in their order."""
    chat_id: str
    path: str
    title: str
    chat_date: str
    labels: tuple[str, ...]


@dataclass(frozen=True)
class Assignment:
    """Where a normalised label went. `how` names the rule: "listed" (an id or alias in
    topics.toml), "mapping" (pinned in mapping.toml), "id" (names a known topic), "path" (same
    path without the area as exactly one known topic), "subtopic" (under its parent's topic) or
    "new"; it is for tests and debugging only. `first_seen` is the date (YYYY-MM-DD) of the first
    chat with the label."""
    label: str
    topic: str
    how: str
    first_seen: str


def canonical(target: str, topics: TopicsFile) -> str:
    """Where the topic `target` (normalised) lives now: the id it names in topics.toml; for a
    subtopic whose parent was renamed (is an alias), the same subtopic under the new id (or the
    id that path is an alias of); else `target`. This is how pinned targets and their subtopics
    follow a rename. For a topic path from a parsed topics.toml, the result is never an alias
    and has at most three segments."""
    found = topics.lookup(target)
    if found is not None:
        return found
    segments = target.split("/")
    if len(segments) == 3:
        parent = "/".join(segments[:2])
        moved = topics.lookup(parent)
        if moved is not None and moved != parent:
            # The moved path may itself be an alias; lookup always yields an id, so once is enough.
            path = _under(moved, segments[2])
            return topics.lookup(path) or path
    return target


def assign_labels(chats: Sequence[ChatRecord], topics: TopicsFile,
                  mapping: Mapping[str, str]) -> dict[str, Assignment]:
    """The topic of every label of `chats`, keyed by normalised label in the order first seen.
    The chats are taken by (chat_date, chat_id), the labels of each in their order; a label
    already assigned is skipped. Each label goes by the first rule that fits: listed in
    topics.toml; pinned in `mapping` (its target made canonical); naming a known topic; the path
    without the area equal to that of exactly one known topic; for a subtopic whose path without
    the area fits no known topic, under the topic of its parent label (its assignment so far, else
    found by the same rules without an assignment of its own), made canonical; else a new topic,
    the label made canonical. Known topics are the ids of topics.toml and every target so far,
    with the parent of a subtopic. Every label must normalise to a topic path."""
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
    """The known topics of one assign_labels run, also by their path without the area."""

    def __init__(self, ids: Iterable[str]):
        self.ids: set[str] = set()
        self._by_rest: dict[str, set[str]] = {}
        for topic_id in ids:
            self._put(topic_id)

    def add(self, topic: str) -> None:
        """An assignment's target, and the parent of a subtopic."""
        self._put(topic)
        if topic.count("/") == 2:
            self._put(topic.rsplit("/", 1)[0])

    def same_path(self, label: str) -> set[str]:
        """The known topics whose path without the area is that of `label`."""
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
    segments = label.split("/")
    # Under the parent only if no known topic shares the path without the area: with several,
    # nothing is guessed and the label is a topic of its own.
    if len(segments) == 3 and not known.same_path(label):
        parent = "/".join(segments[:2])
        if parent in assignments:
            parent_topic = assignments[parent].topic
        else:
            parent_found = _match(parent, topics, mapping, known)
            parent_topic = parent_found[0] if parent_found else parent
        topic = canonical(_under(parent_topic, segments[2]), topics)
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


def _under(parent: str, last: str) -> str:
    """The subtopic `last` of `parent`. A parent with three segments takes it in itself: a topic
    path has three segments at most."""
    return parent if parent.count("/") == 2 else f"{parent}/{last}"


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
        raise TopicsFileError(f"{where}: {written!r} is not a topic path area/topic[/subtopic]")
    return label


def _strings(body: dict, key: str, name: str, where: str) -> list[str]:
    """The list of strings at `key` of the table `[topics.name]`; [] if it is absent."""
    value = body.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise TopicsFileError(f"{where}: [topics.{name!r}] {key} must be a list of strings")
    return value


def _read(path) -> str | None:
    """The text of the file at `path`, None if there is none. Bytes that are not UTF-8 are
    invalid TOML."""
    try:
        data = Path(path).read_bytes()
    except FileNotFoundError:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise TopicsFileError(f"{path}: invalid TOML: {exc}") from exc
