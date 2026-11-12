"""The state of a wiki working copy, read from its files (spec §5.5): `_meta/topics.toml`,
`_meta/mapping.toml` and the chat files, and the topic model on top. The wiki keeps no state of
its own elsewhere; the enrichment takes its vocabulary from here too."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from spine.enrich.vocabulary import Vocabulary
from spine.wiki.chatfile import scan_chats
from spine.wiki.repo import check_repo
from spine.wiki.topics import (ChatRecord, Rules, TopicModel, TopicsFile, build_model,
                               load_mapping, load_topics, vocabulary_of)


@dataclass(frozen=True)
class WikiState:
    """A wiki working copy as read: topics.toml, the records of the readable chat files,
    `(path, reason)` for the unreadable ones, and the topic model of the readable ones."""
    topics: TopicsFile
    chats: list[ChatRecord]
    unreadable: list[tuple[str, str]]
    model: TopicModel


def utc_today() -> str:
    """Today's date in UTC, YYYY-MM-DD."""
    return datetime.now(timezone.utc).date().isoformat()


def read_state(repo: Path, rules: Rules, today: str) -> WikiState:
    """Read `_meta/topics.toml`, `_meta/mapping.toml` (a missing one is empty) and the chat files
    of the wiki at `repo`, and build the topic model for `today` (YYYY-MM-DD). TopicsFileError
    from either toml file propagates."""
    repo = Path(repo)
    topics = load_topics(repo / "_meta" / "topics.toml")
    mapping = load_mapping(repo / "_meta" / "mapping.toml")
    chats, unreadable = scan_chats(repo)
    return WikiState(topics, chats, unreadable,
                     build_model(chats, topics, mapping, rules, today))


def load_vocabulary(repo: str | Path, rules: Rules) -> Vocabulary:
    """The vocabulary for the enrichment from the wiki working copy at `repo`: what the last wiki
    run wrote is what the next enrichment sees. Raises WikiRepoError (check_repo) and
    TopicsFileError."""
    state = read_state(check_repo(repo), rules, utc_today())
    return vocabulary_of(state.model, state.topics, rules)
