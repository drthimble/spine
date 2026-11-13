# tests/test_enrich_vocabulary.py
from spine.enrich.vocabulary import Vocabulary, merge_vocabularies


def test_prompt_block_lists_ids_with_aliases_sorted():
    # Given out of order; the topics are sorted by id, the aliases of each by name.
    vocab = Vocabulary((("homelab/rp", ("homelab/nginx", "homelab/caddy")), ("ai/x", ())))
    assert vocab.prompt_block == "- ai/x\n- homelab/rp (also: homelab/caddy, homelab/nginx)"
    assert vocab.topics == (("ai/x", ()), ("homelab/rp", ("homelab/caddy", "homelab/nginx")))
    assert vocab == Vocabulary((("ai/x", ()), ("homelab/rp", ("homelab/caddy", "homelab/nginx"))))


def test_empty_vocabulary_says_none_yet():
    assert Vocabulary().prompt_block == "(none yet)"
    assert Vocabulary().labels == frozenset()


def test_labels_are_ids_and_aliases():
    vocab = Vocabulary((("ai/hindsight", ()), ("homelab/rp", ("homelab/caddy", "homelab/nginx"))))
    assert vocab.labels == frozenset(
        {"ai/hindsight", "homelab/rp", "homelab/caddy", "homelab/nginx"})


def test_within_keeps_the_topics_and_aliases_of_the_areas():
    vocab = Vocabulary((("ai/hindsight", ("garden/hindsight", "ai/memory")),
                        ("garden/tomatoes", ("ai/tomatoes",)),
                        ("homelab/rp", ())))
    # An alias outside the areas is left out; a topic outside them goes with all its aliases.
    assert vocab.within(["ai", "homelab"]) == Vocabulary(
        (("ai/hindsight", ("ai/memory",)), ("homelab/rp", ())))
    assert vocab.within(("homelab",)) == Vocabulary((("homelab/rp", ()),))
    assert vocab.within([]).prompt_block == "(none yet)"


def test_merge_vocabularies_unions_topics_and_aliases():
    home = Vocabulary((("ai/hindsight", ("ai/memory",)), ("homelab/rp", ())))
    team = Vocabulary((("ai/hindsight", ("ai/recall", "ai/memory")), ("garden/roses", ())))
    # Every topic once; a topic in both gets the aliases of both, each once.
    assert merge_vocabularies([home, team]) == Vocabulary(
        (("ai/hindsight", ("ai/memory", "ai/recall")), ("garden/roses", ()), ("homelab/rp", ())))
    # The order of the vocabularies does not matter, and any iterable will do.
    assert merge_vocabularies(iter([team, home])) == merge_vocabularies([home, team])
    assert merge_vocabularies([home]) == home


def test_merge_of_nothing_is_empty():
    assert merge_vocabularies([]) == Vocabulary()
    assert merge_vocabularies([Vocabulary(), Vocabulary()]) == Vocabulary()
