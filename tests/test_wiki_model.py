from datetime import date, timedelta

from spine.enrich.vocabulary import Vocabulary
from spine.wiki.topics import (
    Rules,
    Topic,
    TopicsFile,
    build_model,
    parse_topics,
    vocabulary_of,
)
from tests.wiki_helpers import record

RENAMED = parse_topics('[topics."homelab/reverse-proxy"]\naliases = ["homelab/caddy"]\n')


def spaced(*labels_per_chat: tuple[str, ...]):
    """One chat c:<i> per entry, with those labels, five days apart from 2026-05-01."""
    start = date(2026, 5, 1)
    return [record(f"c:{i}", (start + timedelta(days=5 * i)).isoformat(), *labels)
            for i, labels in enumerate(labels_per_chat)]


def test_three_chats_over_fourteen_days_promote():
    chats = [record(f"c:{i}", d, "ai/x") for i, d in enumerate(["2026-05-01", "2026-05-05", "2026-05-15"])]
    t = build_model(chats, TopicsFile({}), {}, Rules(), "2026-06-01").topics["ai/x"]
    assert (t.status, t.promoted_on, t.first, t.last) == ("topic", "2026-05-15", "2026-05-01", "2026-05-15")


def test_three_chats_within_thirteen_days_stay_a_candidate():
    chats = [record(f"c:{i}", d, "ai/x")
             for i, d in enumerate(["2026-05-01T08:00:00Z", "2026-05-05", "2026-05-14T23:59:00Z"])]
    t = build_model(chats, TopicsFile({}), {}, Rules(), "2026-06-01").topics["ai/x"]
    # Days count by date, not by time of day: 13 days are not enough.
    assert (t.status, t.promoted_on, t.first, t.last) == (
        "candidate", None, "2026-05-01", "2026-05-14")
    # Promoted with the first chat at which both are reached: the count ...
    chats = spaced(("ai/x",), ("ai/x",), ("ai/x",), ("ai/x",))
    t = build_model(chats, TopicsFile({}), {}, Rules(), "2026-06-01").topics["ai/x"]
    assert (t.status, t.promoted_on) == ("topic", "2026-05-16")
    # ... or the days.
    chats = [record("c:1", "2026-05-01", "ai/x"), record("c:2", "2026-05-20", "ai/x"),
             record("c:3", "2026-05-21", "ai/x")]
    t = build_model(chats, TopicsFile({}), {}, Rules(), "2026-06-01").topics["ai/x"]
    assert (t.status, t.promoted_on) == ("topic", "2026-05-21")


def test_subtopic_chats_count_for_the_parent():
    chats = [record("c:1", "2026-05-01", "ai/x/a"), record("c:2", "2026-05-05", "ai/x/b"),
             record("c:3", "2026-05-15", "ai/x/c")]
    model = build_model(chats, TopicsFile({}), {}, Rules(), "2026-06-01")
    # ai/x has no label of its own, but its subtopics make it a topic and promote it.
    assert "ai/x" not in model.assignments
    assert model.topics["ai/x"] == Topic(
        id="ai/x", area="ai", parent=None, chats=("c:1", "c:2", "c:3"), first="2026-05-01",
        last="2026-05-15", status="topic", promoted_on="2026-05-15", listed=False)
    assert model.topics["ai/x/b"] == Topic(
        id="ai/x/b", area="ai", parent="ai/x", chats=("c:2",), first="2026-05-05",
        last="2026-05-05", status="candidate", promoted_on=None, listed=False)
    assert list(model.topics) == ["ai/x", "ai/x/a", "ai/x/b", "ai/x/c"]


def test_deep_chats_count_for_every_ancestor():
    chats = [record(f"c:{i}", d, "ai/x/a/b")
             for i, d in enumerate(["2026-05-01", "2026-05-05", "2026-05-15"])]
    model = build_model(chats, TopicsFile({}), {}, Rules(), "2026-06-01")
    # Neither ai/x/a nor ai/x has a label of its own; the chats make both topics and promote them.
    assert list(model.topics) == ["ai/x", "ai/x/a", "ai/x/a/b"]
    assert {i: (t.parent, t.chats, t.status) for i, t in model.topics.items()} == {
        "ai/x": (None, ("c:0", "c:1", "c:2"), "topic"),
        "ai/x/a": ("ai/x", ("c:0", "c:1", "c:2"), "topic"),
        "ai/x/a/b": ("ai/x/a", ("c:0", "c:1", "c:2"), "topic"),
    }
    # A chat with labels at several depths of one branch counts once for each topic.
    model = build_model([record("c:1", "2026-05-01", "ai/x/a/b", "ai/x/a", "ai/x/c")],
                        TopicsFile({}), {}, Rules(), "2026-06-01")
    assert {i: t.chats for i, t in model.topics.items()} == {
        "ai/x": ("c:1",), "ai/x/a": ("c:1",), "ai/x/a/b": ("c:1",), "ai/x/c": ("c:1",)}
    # A listed deep topic brings all its ancestors, with or without chats.
    model = build_model([], parse_topics('[topics."ai/x/y/z"]\n'), {}, Rules(), "2026-06-01")
    assert {i: (t.parent, t.listed) for i, t in model.topics.items()} == {
        "ai/x": (None, False), "ai/x/y": ("ai/x", False), "ai/x/y/z": ("ai/x/y", True)}


def test_same_path_groups_topics_across_areas():
    # Pinned in the mapping, so none joins another by its path.
    pinned = {label: label for label in ("ai/x", "homelab/x", "garden/x", "ai/y", "homelab/y")}
    chats = [record("c:1", "2026-05-03", "ai/x"), record("c:2", "2026-05-01", "homelab/x"),
             record("c:3", "2026-05-02", "garden/x"), record("c:4", "2026-05-10", "homelab/y"),
             record("c:5", "2026-04-01", "ai/y"), record("c:6", "2026-04-20", "ai/z")]
    # web/x is listed but has no chat: it is in no group.
    model = build_model(chats, parse_topics('[topics."web/x"]\n'), pinned, Rules(), "2026-06-01")
    # One group per rest with more than one topic, dated by the newest first date among them
    # (when the group last gained a member); newest first. y formed last, though ai/y is the
    # oldest topic of all.
    assert model.same_path == (
        ("y", ("ai/y", "homelab/y"), "2026-05-10"),
        ("x", ("ai/x", "garden/x", "homelab/x"), "2026-05-03"),
    )
    # The rest is all of the path after the area, also for subtopics.
    chats = [record("c:1", "2026-05-01", "ai/x/s"), record("c:2", "2026-05-02", "homelab/x/s")]
    model = build_model(chats, TopicsFile({}), {"homelab/x/s": "homelab/x/s"}, Rules(),
                        "2026-06-01")
    assert model.same_path == (
        ("x", ("ai/x", "homelab/x"), "2026-05-02"),
        ("x/s", ("ai/x/s", "homelab/x/s"), "2026-05-02"),
    )


def test_a_chat_counts_once_per_topic():
    model = build_model([record("c:1", "2026-05-01", "ai/x", "ai/x/a", "AI/X")], TopicsFile({}),
                        {}, Rules(), "2026-06-01")
    assert model.topics["ai/x"].chats == ("c:1",)
    assert model.topics["ai/x/a"].chats == ("c:1",)
    # Two labels of one topic: an id and its alias.
    model = build_model([record("c:1", "2026-05-01", "homelab/caddy", "homelab/reverse-proxy")],
                        RENAMED, {}, Rules(), "2026-06-01")
    assert model.topics["homelab/reverse-proxy"].chats == ("c:1",)


def test_dormant_after_six_months():
    chats = [record("c:1", "2026-05-01", "ai/x"), record("c:2", "2026-05-08", "ai/x"),
             record("c:3", "2026-05-15T12:00:00Z", "ai/x"), record("c:4", "2026-05-01", "ai/y")]
    # 182 days after the last chat it is still a topic, 183 days after it is dormant.
    model = build_model(chats, TopicsFile({}), {}, Rules(), "2026-11-13")
    assert model.topics["ai/x"].status == "topic"
    model = build_model(chats, TopicsFile({}), {}, Rules(), "2026-11-14")
    t = model.topics["ai/x"]
    assert (t.status, t.promoted_on, t.last) == ("dormant", "2026-05-15", "2026-05-15")
    # A candidate stays a candidate, however old.
    assert model.topics["ai/y"].status == "candidate"


def test_listed_topic_without_chats_exists_as_candidate():
    model = build_model([], parse_topics('[topics."ai/x/y"]\n'), {}, Rules(), "2026-06-01")
    assert model.topics == {
        "ai/x": Topic(id="ai/x", area="ai", parent=None, chats=(), first=None, last=None,
                      status="candidate", promoted_on=None, listed=False),
        "ai/x/y": Topic(id="ai/x/y", area="ai", parent="ai/x", chats=(), first=None, last=None,
                        status="candidate", promoted_on=None, listed=True),
    }
    assert (model.assignments, model.same_path, model.merges) == ({}, (), ())


def test_merge_suggested_for_overlapping_topics():
    chats = spaced(("ai/x", "garden/z", "web/v"), ("ai/x", "homelab/y", "garden/z", "web/v"),
                   ("ai/x", "homelab/y", "garden/z"), ("ai/x", "homelab/y", "garden/z"),
                   ("ai/x", "homelab/y"), ("homelab/y", "web/w"), ("homelab/y", "web/w"),
                   ("web/w",), ("web/w",))
    # From 3 shared chats on, so that the share alone decides here.
    rules = Rules(merge_min_shared=3)
    model = build_model(chats, TopicsFile({}), {}, rules, "2026-06-15")
    assert {i: t.status for i, t in model.topics.items()} == {
        "ai/x": "topic", "garden/z": "topic", "homelab/y": "topic", "web/v": "candidate",
        "web/w": "topic"}
    # ai/x and homelab/y share 4 chats, ai/x has 5: 4 of 5. web/v shares all its chats with
    # ai/x but is a candidate; homelab/y and web/w share 2 of 4, below 0.6.
    assert model.merges == (
        ("ai/x", "garden/z", 4, 1.0),
        ("ai/x", "homelab/y", 4, 0.8),
        ("garden/z", "homelab/y", 3, 0.75),
    )
    # Dormant topics count as well.
    model = build_model(chats, TopicsFile({}), {}, rules, "2027-06-01")
    assert {t.status for t in model.topics.values()} == {"dormant", "candidate"}
    assert [m[:2] for m in model.merges] == [
        ("ai/x", "garden/z"), ("ai/x", "homelab/y"), ("garden/z", "homelab/y")]


def test_merge_needs_a_minimum_of_shared_chats():
    # Two topics with the same 4 chats: all of the smaller one's, but fewer than 5 shared chats.
    chats = spaced(*[("ai/x", "homelab/y")] * 4)
    model = build_model(chats, TopicsFile({}), {}, Rules(), "2026-06-01")
    assert {i: (t.status, len(t.chats)) for i, t in model.topics.items()} == {
        "ai/x": ("topic", 4), "homelab/y": ("topic", 4)}
    assert model.merges == ()
    rules = Rules(merge_min_shared=4)
    assert build_model(chats, TopicsFile({}), {}, rules, "2026-06-01").merges == (
        ("ai/x", "homelab/y", 4, 1.0),)
    # A fifth shared chat is enough at the default.
    chats = spaced(*[("ai/x", "homelab/y")] * 5)
    assert build_model(chats, TopicsFile({}), {}, Rules(), "2026-06-01").merges == (
        ("ai/x", "homelab/y", 5, 1.0),)


def test_no_merge_between_parent_and_subtopic():
    chats = spaced(*[("ai/x/a", "ai/x/b")] * 5)
    model = build_model(chats, TopicsFile({}), {}, Rules(), "2026-06-01")
    assert {i: (t.status, len(t.chats)) for i, t in model.topics.items()} == {
        "ai/x": ("topic", 5), "ai/x/a": ("topic", 5), "ai/x/b": ("topic", 5)}
    # ai/x shares every chat with both subtopics; only the two siblings are suggested.
    assert model.merges == (("ai/x/a", "ai/x/b", 5, 1.0),)


def test_no_merge_between_ancestor_and_descendant():
    chats = spaced(*[("ai/x/a/b", "ai/x/c")] * 5)
    model = build_model(chats, TopicsFile({}), {}, Rules(), "2026-06-01")
    assert {i: (t.status, len(t.chats)) for i, t in model.topics.items()} == {
        "ai/x": ("topic", 5), "ai/x/a": ("topic", 5), "ai/x/a/b": ("topic", 5),
        "ai/x/c": ("topic", 5)}
    # Every topic shares all its chats with every other; ai/x/a/b with its grandparent ai/x as
    # well. Only the pairs on different branches are suggested.
    assert model.merges == (("ai/x/a", "ai/x/c", 5, 1.0), ("ai/x/a/b", "ai/x/c", 5, 1.0))


def test_rules_come_from_the_arguments():
    chats = [record("c:1", "2026-05-01T08:00:00Z", "ai/x"),
             record("c:2", "2026-05-01T09:00:00Z", "ai/x", "homelab/y"),
             record("c:3", "2026-05-01T10:00:00Z", "homelab/y")]
    assert build_model(chats, TopicsFile({}), {}, Rules(), "2026-05-11").topics[
        "ai/x"].status == "candidate"
    rules = Rules(promote_chats=2, promote_days=0, merge_min_shared=1)
    model = build_model(chats, TopicsFile({}), {}, rules, "2026-05-11")
    t = model.topics["ai/x"]
    assert (t.status, t.promoted_on) == ("topic", "2026-05-01")
    # 1 of 2 shared: 0.5 is below the default overlap ...
    assert model.merges == ()
    # ... and enough for a lower one.
    rules = Rules(promote_chats=2, promote_days=0, merge_overlap=0.5, merge_min_shared=1)
    assert build_model(chats, TopicsFile({}), {}, rules, "2026-05-11").merges == (
        ("ai/x", "homelab/y", 1, 0.5),)
    rules = Rules(promote_chats=2, promote_days=0, dormant_days=9)
    assert build_model(chats, TopicsFile({}), {}, rules, "2026-05-11").topics[
        "ai/x"].status == "dormant"
    # One chat is enough for the vocabulary with vocabulary_chats = 1.
    one = build_model([record("c:1", "2026-05-01", "ai/x")], TopicsFile({}), {}, Rules(),
                      "2026-05-11")
    assert vocabulary_of(one, TopicsFile({}), Rules()) == Vocabulary()
    assert vocabulary_of(one, TopicsFile({}), Rules(vocabulary_chats=1)) == Vocabulary(
        (("ai/x", ()),))


def test_vocabulary_has_listed_and_two_chat_topics_with_aliases():
    topics = parse_topics('[topics."homelab/reverse-proxy"]\n'
                          'aliases = ["homelab/caddy", "ai/caddy"]\n'
                          '[topics."ai/empty"]\n')
    chats = [record("c:1", "2026-05-01", "homelab/caddy", "ai/two"),
             record("c:2", "2026-05-02", "ai/two/sub"),
             record("c:3", "2026-05-03", "ai/one")]
    model = build_model(chats, topics, {}, Rules(), "2026-06-01")
    # Listed with one chat or none; ai/two has two chats with its subtopic's; ai/two/sub and
    # ai/one have one each.
    assert vocabulary_of(model, topics, Rules()).topics == (
        ("ai/empty", ()),
        ("ai/two", ()),
        ("homelab/reverse-proxy", ("ai/caddy", "homelab/caddy")),
    )


def test_vocabulary_drops_a_renamed_old_id():
    # The last run pinned everything at homelab/caddy; now topics.toml renames it.
    mapping = {"homelab/caddy": "homelab/caddy", "ai/caddy": "homelab/caddy",
               "homelab/caddy/tls": "homelab/caddy/tls"}
    chats = [record("c:1", "2026-05-01", "homelab/caddy"),
             record("c:2", "2026-05-02", "ai/caddy", "homelab/caddy"),
             record("c:3", "2026-05-03", "homelab/caddy/tls"),
             record("c:4", "2026-05-04", "homelab/caddy/tls", "ai/caddy")]
    model = build_model(chats, RENAMED, mapping, Rules(), "2026-06-01")
    # Every label lands at the new id, and no chat counts twice.
    assert list(model.topics) == ["homelab/reverse-proxy", "homelab/reverse-proxy/tls"]
    assert model.topics["homelab/reverse-proxy"].chats == ("c:1", "c:2", "c:3", "c:4")
    assert model.topics["homelab/reverse-proxy/tls"].chats == ("c:3", "c:4")
    # The old id is only an alias of the vocabulary, no topic of it.
    vocabulary = vocabulary_of(model, RENAMED, Rules())
    assert vocabulary.topics == (
        ("homelab/reverse-proxy", ("homelab/caddy",)),
        ("homelab/reverse-proxy/tls", ()),
    )
    assert "homelab/caddy" in vocabulary.labels
