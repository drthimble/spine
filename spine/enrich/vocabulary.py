# spine/enrich/vocabulary.py
"""The topic vocabulary: the topics the enrichment should reuse, shown to the LLM through
`$topics` and used to set `known` on every topic of a result. Each wiki computes its own (see
docs/wiki-files.md); this module only holds them and merges those of several wikis."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Vocabulary:
    """Known topics as (id, aliases) pairs, each a topic path tag/topic[/subtopic]. The pairs are
    sorted by id and the aliases of each by name, however they were given, so two vocabularies
    with the same content are equal and render the same prompt."""
    topics: tuple[tuple[str, tuple[str, ...]], ...] = ()

    def __post_init__(self):
        object.__setattr__(self, "topics", tuple(sorted(
            (topic_id, tuple(sorted(aliases))) for topic_id, aliases in self.topics)))

    @property
    def labels(self) -> frozenset[str]:
        """Every id and alias: a raw topic label among them is `known`."""
        return frozenset(label for topic_id, aliases in self.topics
                         for label in (topic_id, *aliases))

    @property
    def prompt_block(self) -> str:
        """The vocabulary as the LLM sees it: one line per topic, `- id (also: alias, ...)`;
        `(none yet)` when empty."""
        lines = [f"- {topic_id} (also: {', '.join(aliases)})" if aliases else f"- {topic_id}"
                 for topic_id, aliases in self.topics]
        return "\n".join(lines) or "(none yet)"

    def within(self, tags: Iterable[str]) -> Vocabulary:
        """Only the topics and aliases whose first segment is one of `tags`; a topic left out
        takes all its aliases with it. Offering the LLM a topic outside the tag list would make
        it propose one the validation rejects."""
        keep = frozenset(tags)

        def inside(label: str) -> bool:
            return label.split("/", 1)[0] in keep

        return Vocabulary(tuple((topic_id, tuple(a for a in aliases if inside(a)))
                                for topic_id, aliases in self.topics if inside(topic_id)))


def merge_vocabularies(vocabularies: Iterable[Vocabulary]) -> Vocabulary:
    """The vocabularies of several wikis as one: every topic once, with the aliases that any of
    them gives it, each once. Their order does not matter; none at all is the empty vocabulary.
    Only a union: the rules of one wiki's topics.toml need not hold across wikis, so in the
    result an alias may stand at two topics, or be another topic's id."""
    merged: dict[str, set[str]] = {}
    for vocabulary in vocabularies:
        for topic_id, aliases in vocabulary.topics:
            merged.setdefault(topic_id, set()).update(aliases)
    return Vocabulary(tuple((topic_id, tuple(aliases)) for topic_id, aliases in merged.items()))
