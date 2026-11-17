import random
import re

import pytest

from spine.enrich.schema import TOPIC_PATH
from spine.wiki.topics import (
    Assignment,
    TopicEntry,
    TopicsFile,
    TopicsFileError,
    Rules,
    assign_labels,
    ancestors,
    build_model,
    canonical,
    load_mapping,
    load_topics,
    normalize_label,
    parse_mapping,
    parse_topics,
    render_mapping,
)
from tests.wiki_helpers import record

MAPPING_HEADER = (
    "# _meta/mapping.toml – written by spine on every wiki run. Corrections go into topics.toml,\n"
    "# which always wins; a label listed there is dropped from this file.\n"
    "[labels]\n")

RENAMED = parse_topics('[topics."homelab/reverse-proxy"]\naliases = ["homelab/caddy"]\n')


def topics_of(a: dict[str, Assignment]) -> dict[str, tuple[str, str]]:
    return {label: (x.topic, x.how) for label, x in a.items()}


def test_normalize_label():
    assert normalize_label(" Homelab / Reverse_Proxy ") == "homelab/reverse-proxy"
    # Runs of blanks, `_` and `-` become one `-`; `-` at a segment's edge goes.
    assert normalize_label("AI/Knowledge  -_ Pipeline/_Tags_") == "ai/knowledge-pipeline/tags"
    assert normalize_label("ai\t/hind\nsight") == "ai/hind-sight"
    # Empty segments are dropped.
    assert normalize_label("/ai//hindsight/ /") == "ai/hindsight"
    assert normalize_label("") == ""


def test_topics_file_parses_ids_aliases_and_bare_entries():
    topics = parse_topics(
        "# _meta/topics.toml – by hand\n"
        '[topics."Homelab/Reverse_Proxy"]\n'
        'aliases = ["homelab/caddy", "Homelab/Nginx", "homelab/caddy", "homelab/reverse-proxy"]\n'
        'see_also = ["notes/caddy.md"]\n'
        "\n"
        '[topics."ai/knowledge-pipeline"]\n'
        '[topics."ai/knowledge-pipeline/tags"]\n'
        "aliases = []\n")
    # IDs and aliases are normalised; a repeated alias and the topic's own id are kept once, as
    # the id; `see_also` is kept as written; entries keep file order.
    assert topics == TopicsFile({
        "homelab/reverse-proxy": TopicEntry("homelab/reverse-proxy",
                                            ("homelab/caddy", "homelab/nginx"),
                                            ("notes/caddy.md",)),
        "ai/knowledge-pipeline": TopicEntry("ai/knowledge-pipeline"),
        "ai/knowledge-pipeline/tags": TopicEntry("ai/knowledge-pipeline/tags"),
    })
    assert list(topics.entries) == [
        "homelab/reverse-proxy", "ai/knowledge-pipeline", "ai/knowledge-pipeline/tags"]
    assert topics.lookup("homelab/reverse-proxy") == "homelab/reverse-proxy"
    assert topics.lookup("homelab/caddy") == "homelab/reverse-proxy"
    assert topics.lookup("homelab/nginx") == "homelab/reverse-proxy"
    assert topics.lookup("ai/knowledge-pipeline") == "ai/knowledge-pipeline"
    assert topics.lookup("ai/hindsight") is None
    assert parse_topics("") == TopicsFile({})
    assert parse_topics("").lookup("ai/x") is None


def test_topics_file_errors():
    t, m = "_meta/topics.toml", "_meta/mapping.toml"
    with pytest.raises(TopicsFileError, match=r"^_meta/topics\.toml: invalid TOML: .+"):
        parse_topics('[topics."ai/x"\n')
    with pytest.raises(TopicsFileError, match=r"^_meta/mapping\.toml: invalid TOML: .+"):
        parse_mapping('[labels]\n"ai/x" = \n')
    cases = [
        (parse_topics, '[topic."ai/x"]\n[areas]\n',
         f"{t}: unknown top-level key(s): areas, topic; valid: topics"),
        (parse_mapping, '[labels]\n[topics."ai/x"]\n',
         f"{m}: unknown top-level key(s): topics; valid: labels"),
        (parse_topics, '[topics."ai/x"]\nalias = ["ai/y"]\nsee = []\n',
         f"{t}: [topics.'ai/x'] unknown key(s): alias, see; valid: aliases, see_also"),
        (parse_topics, '[topics."Homelab"]\n',
         f"{t}: 'Homelab' is not a topic path area/topic[/subtopic]"),
        (parse_topics, '[topics."ai/x"]\naliases = ["ai/c++"]\n',
         f"{t}: 'ai/c++' is not a topic path area/topic[/subtopic]"),
        (parse_mapping, '[labels]\n"ai" = "ai/x"\n',
         f"{m}: 'ai' is not a topic path area/topic[/subtopic]"),
        (parse_mapping, '[labels]\n"ai/x" = "/ x /"\n',
         f"{m}: '/ x /' is not a topic path area/topic[/subtopic]"),
        (parse_topics, '[topics."ai/x"]\naliases = "ai/y"\n',
         f"{t}: [topics.'ai/x'] aliases must be a list of strings"),
        (parse_topics, '[topics."ai/x"]\nsee_also = ["notes/a.md", 1]\n',
         f"{t}: [topics.'ai/x'] see_also must be a list of strings"),
        # An alias at two topics ...
        (parse_topics, '[topics."ai/x"]\naliases = ["ai/z"]\n[topics."ai/y"]\naliases = ["AI/Z"]\n',
         f"{t}: 'ai/z' names both 'ai/x' and 'ai/y'"),
        # ... or an alias that is another topic's id (also when that topic comes later) ...
        (parse_topics, '[topics."ai/x"]\naliases = ["ai/y"]\n[topics."ai/y"]\n',
         f"{t}: 'ai/y' names both 'ai/y' and 'ai/x'"),
        # ... or two tables that normalise to the same id (named as written) ...
        (parse_topics, '[topics."ai/x"]\n[topics."AI/X"]\n',
         f"{t}: 'ai/x' names both 'ai/x' and 'AI/X'"),
        # ... or a label mapped twice after normalisation, to different topics.
        (parse_mapping, '[labels]\n"ai/x" = "ai/y"\n"AI/X" = "ai/z"\n',
         f"{m}: 'ai/x' names both 'ai/y' and 'ai/z'"),
        (parse_mapping, 'labels = ["ai/x"]\n',
         f"{m}: [labels] must map labels to topic paths"),
        # A subtopic under an alias: its id belongs under the topic the alias names.
        (parse_topics, '[topics."homelab/reverse-proxy"]\naliases = ["homelab/caddy"]\n'
                       '[topics."Homelab/Caddy/TLS"]\n',
         f"{t}: 'homelab/caddy/tls' sits under 'homelab/caddy', which is an alias of "
         "'homelab/reverse-proxy'"),
        (parse_mapping, '[labels]\n"ai/x" = 1\n',
         f"{m}: [labels] must map labels to topic paths"),
        (parse_mapping, '[labels]\nai.x = "ai/y"\n',
         f"{m}: [labels] must map labels to topic paths"),
        # Not a table of tables: no list of messages covers it, so it says what is expected.
        (parse_topics, 'topics = ["ai/x"]\n', f"{t}: [topics] must map topic paths to tables"),
        (parse_topics, '[topics]\n"ai/x" = "ai/y"\n',
         f"{t}: [topics] must map topic paths to tables"),
    ]
    for parse, text, message in cases:
        with pytest.raises(TopicsFileError) as err:
            parse(text)
        assert str(err.value) == message, text
    # A path may be of any depth.
    assert parse_topics('[topics."ai/x"]\naliases = ["AI/X/Y/Z"]\n[topics."ai/a/b/c/d"]\n') \
        == TopicsFile({"ai/x": TopicEntry("ai/x", ("ai/x/y/z",)),
                       "ai/a/b/c/d": TopicEntry("ai/a/b/c/d")})
    assert parse_mapping('[labels]\n"ai/x/y/z" = "ai/a/b/c/d"\n') == {"ai/x/y/z": "ai/a/b/c/d"}
    # The same label mapped twice to the same topic is fine.
    assert parse_mapping('[labels]\n"ai/x" = "ai/y"\n"AI/X" = "AI/Y"\n') == {"ai/x": "ai/y"}
    # `where` names the file in every message.
    with pytest.raises(TopicsFileError, match=r"^wiki/_meta/topics\.toml: 'ai' is not"):
        parse_topics('[topics."ai"]\n', where="wiki/_meta/topics.toml")


def test_topics_file_refuses_an_id_under_an_alias_ancestor():
    # Not only the parent: any ancestor that is an alias puts the id below the wrong topic.
    cases = [
        # The grandparent is an alias.
        ('[topics."homelab/reverse-proxy"]\naliases = ["homelab/caddy"]\n'
         '[topics."homelab/caddy/tls/acme"]\n',
         "'homelab/caddy/tls/acme' sits under 'homelab/caddy', which is an alias of "
         "'homelab/reverse-proxy'"),
        # Two ancestors are aliases: the nearest one is named.
        ('[topics."homelab/reverse-proxy"]\naliases = ["homelab/caddy", "homelab/caddy/tls"]\n'
         '[topics."homelab/caddy/tls/acme/v2"]\n',
         "'homelab/caddy/tls/acme/v2' sits under 'homelab/caddy/tls', which is an alias of "
         "'homelab/reverse-proxy'"),
    ]
    for text, message in cases:
        with pytest.raises(TopicsFileError) as err:
            parse_topics(text)
        assert str(err.value) == f"_meta/topics.toml: {message}"
    # Below an id (or below nothing listed) is fine at any depth.
    assert list(parse_topics('[topics."homelab/reverse-proxy"]\naliases = ["homelab/caddy"]\n'
                             '[topics."homelab/reverse-proxy/tls/acme"]\n'
                             '[topics."homelab/caddyfile/x/y"]\n').entries) == [
        "homelab/reverse-proxy", "homelab/reverse-proxy/tls/acme", "homelab/caddyfile/x/y"]


def test_load_topics_and_mapping(tmp_path):
    meta = tmp_path / "_meta"
    topics_path, mapping_path = meta / "topics.toml", meta / "mapping.toml"
    # A missing file is an empty one.
    assert load_topics(tmp_path) == TopicsFile({})
    assert load_mapping(tmp_path) == {}
    topics_path.parent.mkdir()
    topics_path.write_text('[topics."homelab/reverse-proxy"]\naliases = ["homelab/caddy"]\n',
                           encoding="utf-8")
    mapping_path.write_text('[labels]\n"ai/caddy" = "homelab/caddy"\n', encoding="utf-8")
    assert load_topics(tmp_path) == RENAMED
    assert load_mapping(tmp_path) == {"ai/caddy": "homelab/caddy"}
    # Messages name the file in the working copy; bytes that are not UTF-8 are invalid TOML.
    topics_path.write_text('[topics."ai"]\n', encoding="utf-8")
    with pytest.raises(TopicsFileError,
                       match=rf"^{re.escape(str(topics_path))}: 'ai' is not a topic path"):
        load_topics(tmp_path)
    mapping_path.write_bytes(b'[labels]\n"ai/x" = "ai/\xff"\n')
    with pytest.raises(TopicsFileError, match=rf"^{re.escape(str(mapping_path))}: invalid TOML: "):
        load_mapping(tmp_path)


def test_unreadable_topics_or_mapping_file_is_a_topics_file_error(tmp_path):
    """A file that exists but cannot be read (here: a directory of that name; also a missing
    permission) is a TopicsFileError naming the file and the OS reason, not an OSError."""
    meta = tmp_path / "_meta"
    for name, load in (("topics.toml", load_topics), ("mapping.toml", load_mapping)):
        (meta / name).mkdir(parents=True)
        with pytest.raises(TopicsFileError) as exc:
            load(tmp_path)
        assert str(exc.value) == f"{meta / name}: cannot be read (Is a directory)"
    # `_meta` a file: the path below it cannot be read either.
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    (blocked / "_meta").write_text("", encoding="utf-8")
    with pytest.raises(TopicsFileError) as exc:
        load_topics(blocked)
    assert str(exc.value) == (f"{blocked / '_meta' / 'topics.toml'}: cannot be read "
                              "(Not a directory)")


def test_mapping_roundtrip():
    a = assign_labels([record("c:1", "2026-05-01", "homelab/hindsight", "homelab/caddy"),
                       record("c:2", "2026-05-02", "ai/hindsight", "ai/hindsight/tags")],
                      RENAMED, {})
    text = render_mapping(a)
    # One line per label not listed in topics.toml, sorted by label.
    assert text == MAPPING_HEADER + (
        '"ai/hindsight" = "homelab/hindsight"\n'
        '"ai/hindsight/tags" = "homelab/hindsight/tags"\n'
        '"homelab/hindsight" = "homelab/hindsight"\n')
    assert parse_mapping(text) == {label: x.topic for label, x in a.items()
                                   if x.how != "listed"}
    assert render_mapping({}) == MAPPING_HEADER
    assert parse_mapping(MAPPING_HEADER) == {}


def test_exact_label_is_a_new_topic_then_an_id():
    a = assign_labels([record("c:1", "2026-05-01", "Homelab/Caddy_TLS/Certs"),
                       record("c:2", "2026-05-02", "homelab/caddy-tls",
                              "homelab/caddy-tls/certs")],
                      TopicsFile({}), {})
    # A label no rule places opens its own topic; one already assigned is skipped, so
    # `first_seen` is its first chat. A later label naming a known topic exactly (here the
    # parent the subtopic implied) joins it.
    assert a == {
        "homelab/caddy-tls/certs": Assignment(
            "homelab/caddy-tls/certs", "homelab/caddy-tls/certs", "new", "2026-05-01"),
        "homelab/caddy-tls": Assignment(
            "homelab/caddy-tls", "homelab/caddy-tls", "id", "2026-05-02"),
    }


def test_alias_wins_over_mapping_and_rules():
    # garden/caddy would win by its path, and the mapping names it too: the alias in
    # topics.toml beats both. The id itself is listed as well.
    a = assign_labels([record("c:1", "2026-05-01", "garden/caddy"),
                       record("c:2", "2026-05-02", "homelab/caddy", "homelab/reverse-proxy")],
                      RENAMED, {"homelab/caddy": "garden/caddy"})
    assert topics_of(a) == {
        "garden/caddy": ("garden/caddy", "new"),
        "homelab/caddy": ("homelab/reverse-proxy", "listed"),
        "homelab/reverse-proxy": ("homelab/reverse-proxy", "listed"),
    }


def test_path_without_area_joins_the_existing_topic():
    a = assign_labels([record("c:1", "2026-05-01", "homelab/hindsight"),
                       record("c:2", "2026-05-02", "ai/hindsight")], TopicsFile({}), {})
    assert (a["ai/hindsight"].topic, a["ai/hindsight"].how) == ("homelab/hindsight", "path")


def test_ambiguous_path_stays_its_own_topic():
    two = parse_topics('[topics."homelab/x"]\n[topics."garden/x"]\n')
    # Two topics share the rest "x": nothing is guessed, for the label or for a subtopic's parent.
    assert topics_of(assign_labels([record("c:1", "2026-05-01", "ai/x")], two, {})) == {
        "ai/x": ("ai/x", "new")}
    assert topics_of(assign_labels([record("c:1", "2026-05-01", "ai/x/sub")], two, {})) == {
        "ai/x/sub": ("ai/x/sub", "new")}
    # With one of them it is not ambiguous.
    one = parse_topics('[topics."homelab/x"]\n')
    assert topics_of(assign_labels([record("c:2", "2026-05-02", "ai/x")], one, {})) == {
        "ai/x": ("homelab/x", "path")}
    # An ambiguous path of the label itself goes straight to "new", even when its parent would
    # place it as a subtopic.
    subs = parse_topics('[topics."homelab/x/sub"]\n[topics."garden/x/sub"]\n')
    assert topics_of(assign_labels([record("c:1", "2026-05-01", "ai/x/sub")], subs,
                                   {"ai/x": "homelab/x"})) == {"ai/x/sub": ("ai/x/sub", "new")}


def test_subtopic_follows_its_mapped_parent():
    # The parent's mapping places the subtopic, although the parent's label is in no chat and
    # its target is not yet a known topic.
    a = assign_labels([record("c:1", "2026-05-01", "ai/hindsight/tags"),
                       record("c:2", "2026-05-02", "ai/hindsight")],
                      TopicsFile({}), {"ai/hindsight": "homelab/hindsight"})
    assert topics_of(a) == {
        "ai/hindsight/tags": ("homelab/hindsight/tags", "subtopic"),
        "ai/hindsight": ("homelab/hindsight", "mapping"),
    }
    # The same when the parent is placed by its path in this run.
    a = assign_labels([record("c:1", "2026-05-01", "homelab/hindsight"),
                       record("c:2", "2026-05-02", "ai/hindsight/tags")], TopicsFile({}), {})
    assert topics_of(a)["ai/hindsight/tags"] == ("homelab/hindsight/tags", "subtopic")


def test_deep_subtopic_follows_its_mapped_ancestor():
    # Only the grandparent is pinned: the parent label goes by the subtopic rule as well, so the
    # label finds its way through ai/hindsight/tags.
    a = assign_labels([record("c:1", "2026-05-01", "ai/hindsight/tags/x")],
                      TopicsFile({}), {"ai/hindsight": "homelab/hindsight"})
    assert topics_of(a) == {"ai/hindsight/tags/x": ("homelab/hindsight/tags/x", "subtopic")}
    # As deep as it goes, and with the parent label placed by its path in this run.
    a = assign_labels([record("c:1", "2026-05-01", "homelab/a"),
                       record("c:2", "2026-05-02", "ai/a/b/c/d")], TopicsFile({}), {})
    assert topics_of(a)["ai/a/b/c/d"] == ("homelab/a/b/c/d", "subtopic")
    # A parent label with an assignment of its own goes there.
    a = assign_labels([record("c:1", "2026-05-01", "ai/hindsight/tags"),
                       record("c:2", "2026-05-02", "ai/hindsight/tags/x")], TopicsFile({}),
                      {"ai/hindsight": "homelab/hindsight", "ai/hindsight/tags": "ai/tagging"})
    assert topics_of(a) == {
        "ai/hindsight/tags": ("ai/tagging", "mapping"),
        "ai/hindsight/tags/x": ("ai/tagging/x", "subtopic"),
    }


def test_subtopic_of_a_three_segment_topic_gets_four_segments():
    # ai/caddy went to a topic with three segments; its subtopic goes below it, not into it.
    a = assign_labels([record("c:1", "2026-05-01", "ai/caddy", "ai/caddy/acme")],
                      TopicsFile({}), {"ai/caddy": "homelab/proxy/caddy"})
    assert topics_of(a) == {
        "ai/caddy": ("homelab/proxy/caddy", "mapping"),
        "ai/caddy/acme": ("homelab/proxy/caddy/acme", "subtopic"),
    }
    assert parse_mapping(render_mapping(a)) == {label: x.topic for label, x in a.items()}


def test_subtopic_follows_its_parent_label_after_its_path_became_ambiguous():
    # garden/x joined homelab/x by its path; then ai/x, pinned to itself, made the path "x"
    # ambiguous. garden/x/y still goes where its parent label went.
    a = assign_labels([record("c:1", "2026-05-01", "homelab/x"),
                       record("c:2", "2026-05-02", "garden/x"),
                       record("c:3", "2026-05-03", "ai/x"),
                       record("c:4", "2026-05-04", "garden/x/y")],
                      TopicsFile({}), {"ai/x": "ai/x"})
    assert topics_of(a) == {
        "homelab/x": ("homelab/x", "new"),
        "garden/x": ("homelab/x", "path"),
        "ai/x": ("ai/x", "mapping"),
        "garden/x/y": ("homelab/x/y", "subtopic"),
    }


def test_composed_subtopic_target_is_made_canonical():
    # ai/hindsight/tags would go under homelab/hindsight, but topics.toml names
    # homelab/hindsight/tags an alias of ai/tagging.
    topics = parse_topics('[topics."ai/tagging"]\naliases = ["homelab/hindsight/tags"]\n')
    a = assign_labels([record("c:1", "2026-05-01", "homelab/hindsight"),
                       record("c:2", "2026-05-02", "ai/hindsight/tags")], topics, {})
    assert topics_of(a)["ai/hindsight/tags"] == ("ai/tagging", "subtopic")
    assert '"ai/hindsight/tags" = "ai/tagging"' in render_mapping(a).splitlines()


def test_new_label_under_an_alias_parent_lands_under_the_canonical_parent():
    # homelab/caddy/tls shares its rest with two known topics, so it is a topic of its own; its
    # parent homelab/caddy is an alias, so it opens under homelab/reverse-proxy instead, and
    # the alias never becomes a known topic (web/caddy would join it by its path).
    topics = parse_topics('[topics."homelab/reverse-proxy"]\naliases = ["homelab/caddy"]\n'
                          '[topics."ai/caddy/tls"]\n[topics."garden/caddy/tls"]\n')
    a = assign_labels([record("c:1", "2026-05-01", "homelab/caddy/tls"),
                       record("c:2", "2026-05-02", "web/caddy")], topics, {})
    assert topics_of(a) == {
        "homelab/caddy/tls": ("homelab/reverse-proxy/tls", "new"),
        "web/caddy": ("web/caddy", "new"),
    }
    assert '"homelab/caddy/tls" = "homelab/reverse-proxy/tls"' in render_mapping(a).splitlines()


def test_implied_parent_is_known_for_the_path_rule():
    a = assign_labels([record("c:1", "2026-05-01", "ai/hindsight/tags"),
                       record("c:2", "2026-05-02", "homelab/hindsight")], TopicsFile({}), {})
    # ai/hindsight has no label of its own, but its subtopic made it a topic.
    assert topics_of(a) == {
        "ai/hindsight/tags": ("ai/hindsight/tags", "new"),
        "homelab/hindsight": ("ai/hindsight", "path"),
    }


def test_every_ancestor_of_a_deep_topic_is_known_for_the_path_rule():
    a = assign_labels([record("c:1", "2026-05-01", "ai/hindsight/tags/x"),
                       record("c:2", "2026-05-02", "homelab/hindsight", "homelab/hindsight/tags")],
                      TopicsFile({}), {})
    # Neither ai/hindsight/tags nor ai/hindsight has a label of its own.
    assert topics_of(a) == {
        "ai/hindsight/tags/x": ("ai/hindsight/tags/x", "new"),
        "homelab/hindsight": ("ai/hindsight", "path"),
        "homelab/hindsight/tags": ("ai/hindsight/tags", "path"),
    }
    # The same for the ancestors of a listed topic, before any chat.
    a = assign_labels([record("c:1", "2026-05-01", "homelab/x")],
                      parse_topics('[topics."ai/x/y/z"]\n'), {})
    assert topics_of(a) == {"homelab/x": ("ai/x", "path")}


def test_parent_of_a_listed_subtopic_is_known_from_the_start():
    # topics.toml names only ai/x/y; its parent ai/x is a known topic before any chat, so
    # homelab/x joins it by its path.
    topics = parse_topics('[topics."ai/x/y"]\n')
    a = assign_labels([record("c:1", "2026-05-01", "homelab/x")], topics, {})
    assert topics_of(a) == {"homelab/x": ("ai/x", "path")}


def test_mapping_is_sticky():
    chats = [record("c:2", "2026-05-02", "ai/x"), record("c:1", "2026-05-01", "homelab/x")]
    # Without the mapping, the earlier-dated homelab/x would take ai/x by its path ...
    assert topics_of(assign_labels(chats, TopicsFile({}), {}))["ai/x"] == ("homelab/x", "path")
    # ... with it, ai/x stays where it was placed.
    a = assign_labels(chats, TopicsFile({}), {"ai/x": "ai/x"})
    assert topics_of(a) == {"homelab/x": ("homelab/x", "new"), "ai/x": ("ai/x", "mapping")}


def test_rename_via_alias_moves_every_label():
    # The last run placed everything at homelab/caddy; now topics.toml renames it.
    mapping = {"homelab/caddy": "homelab/caddy", "ai/caddy": "homelab/caddy",
               "homelab/caddy/tls": "homelab/caddy/tls"}
    chats = [record("c:1", "2026-05-01", "homelab/caddy"),
             record("c:2", "2026-05-02", "ai/caddy"),
             record("c:3", "2026-05-03", "homelab/caddy/tls")]
    a = assign_labels(chats, RENAMED, mapping)
    assert topics_of(a) == {
        "homelab/caddy": ("homelab/reverse-proxy", "listed"),
        "ai/caddy": ("homelab/reverse-proxy", "mapping"),
        "homelab/caddy/tls": ("homelab/reverse-proxy/tls", "mapping"),
    }
    text = render_mapping(a)
    assert '"ai/caddy" = "homelab/reverse-proxy"' in text.splitlines()
    assert '"homelab/caddy/tls" = "homelab/reverse-proxy/tls"' in text.splitlines()
    assert '"homelab/caddy"' not in text
    # The old id is gone from the written mapping, and the next run places every label the same.
    assert "homelab/caddy" not in parse_mapping(text).values()
    assert assign_labels(chats, RENAMED, parse_mapping(text)) == a


def test_order_is_by_chat_date_then_chat_id():
    chats = [record("c:b", "2026-05-02T08:00:00Z", "homelab/x"),
             record("c:a", "2026-05-02T08:00:00Z", "ai/x"),
             record("c:z", "2026-05-01T23:00:00Z", "garden/y", "ai/y")]
    for given in (chats, chats[::-1]):
        a = assign_labels(given, TopicsFile({}), {})
        # c:z first (earlier date), its labels in their order; then c:a before c:b (same date).
        assert list(a) == ["garden/y", "ai/y", "ai/x", "homelab/x"]
        assert a["garden/y"] == Assignment("garden/y", "garden/y", "new", "2026-05-01")
        assert a["ai/y"] == Assignment("ai/y", "garden/y", "path", "2026-05-01")
        assert a["ai/x"] == Assignment("ai/x", "ai/x", "new", "2026-05-02")
        assert a["homelab/x"] == Assignment("homelab/x", "ai/x", "path", "2026-05-02")


def test_canonical():
    assert canonical("homelab/caddy", RENAMED) == "homelab/reverse-proxy"
    assert canonical("homelab/reverse-proxy", RENAMED) == "homelab/reverse-proxy"
    # A subtopic moves with its renamed parent; others stay.
    assert canonical("homelab/caddy/tls", RENAMED) == "homelab/reverse-proxy/tls"
    assert canonical("homelab/reverse-proxy/tls", RENAMED) == "homelab/reverse-proxy/tls"
    assert canonical("ai/caddy/tls", RENAMED) == "ai/caddy/tls"
    assert canonical("ai/caddy", RENAMED) == "ai/caddy"


def test_ancestors():
    assert ancestors("ai/a/b/c") == ("ai/a/b", "ai/a")
    assert ancestors("ai/a/b") == ("ai/a",)
    assert ancestors("ai/a") == ()


def test_canonical_at_any_depth():
    assert canonical("homelab/caddy/tls/acme/v2", RENAMED) == "homelab/reverse-proxy/tls/acme/v2"
    # Prefixes are whole segments.
    assert canonical("homelab/caddyfile/tls/acme", RENAMED) == "homelab/caddyfile/tls/acme"
    # The longest prefix that is an alias decides.
    topics = parse_topics('[topics."homelab/reverse-proxy"]\naliases = ["homelab/caddy"]\n'
                          '[topics."ai/tls"]\naliases = ["homelab/caddy/tls"]\n')
    assert canonical("homelab/caddy/tls/acme", topics) == "ai/tls/acme"
    assert canonical("homelab/caddy/x/acme", topics) == "homelab/reverse-proxy/x/acme"
    # The moved path is made canonical again: here a prefix below the new id is an alias.
    topics = parse_topics('[topics."homelab/reverse-proxy"]\naliases = ["homelab/caddy"]\n'
                          '[topics."ai/tls"]\naliases = ["homelab/reverse-proxy/tls"]\n')
    assert canonical("homelab/caddy/tls/acme", topics) == "ai/tls/acme"


def test_rename_moves_deep_subtopics():
    # The last run pinned a deep label at itself; now topics.toml renames its grandparent.
    mapping = {"homelab/caddy/tls/acme": "homelab/caddy/tls/acme"}
    chats = [record("c:1", "2026-05-01", "homelab/caddy/tls/acme"),
             record("c:2", "2026-05-02", "homelab/caddy/tls/x/y")]
    a = assign_labels(chats, RENAMED, mapping)
    # A new deep label of the old id opens below the new one too.
    assert topics_of(a) == {
        "homelab/caddy/tls/acme": ("homelab/reverse-proxy/tls/acme", "mapping"),
        "homelab/caddy/tls/x/y": ("homelab/reverse-proxy/tls/x/y", "subtopic"),
    }
    text = render_mapping(a)
    assert '"homelab/caddy/tls/acme" = "homelab/reverse-proxy/tls/acme"' in text.splitlines()
    # The next run places every label the same, now by the mapping.
    again = assign_labels(chats, RENAMED, parse_mapping(text))
    assert {label: x.topic for label, x in again.items()} == {
        label: x.topic for label, x in a.items()}


def test_canonical_resolves_a_moved_path_that_is_an_alias():
    # homelab/caddy was renamed, and the subtopic path it moves to is itself an alias.
    topics = parse_topics('[topics."homelab/reverse-proxy"]\naliases = ["homelab/caddy"]\n'
                          '[topics."ai/tls"]\naliases = ["homelab/reverse-proxy/tls"]\n')
    assert canonical("homelab/caddy/tls", topics) == "ai/tls"
    a = assign_labels([record("c:1", "2026-05-01", "homelab/caddy/tls")], topics,
                      {"homelab/caddy/tls": "homelab/caddy/tls"})
    assert topics_of(a) == {"homelab/caddy/tls": ("ai/tls", "mapping")}
    assert '"homelab/caddy/tls" = "ai/tls"' in render_mapping(a).splitlines()


def test_no_target_is_an_alias_or_below_one():
    # Every label over a small alphabet, down to four segments; a topics.toml with a rename (b/x),
    # a topic and a subtopic label folded into a subtopic (b/y, a/x/t), a moved subtopic path
    # that is an alias (b/x/s -> a/y/s), a deep alias below an alias (b/y/s/u); random, partly
    # stale mappings; random chat orders. Every target and each of its ancestors is a topic path
    # that no alias names.
    topics = parse_topics('[topics."a/y"]\naliases = ["b/x"]\n'
                          '[topics."c/x/s"]\naliases = ["a/x/t", "b/y"]\n'
                          '[topics."c/y"]\naliases = ["a/y/s", "b/y/s/u"]\n')
    labels = [f"{area}/{name}" for area in "abc" for name in "xy"]
    labels += [f"{label}/{sub}" for label in labels for sub in "st"]
    labels += [f"{label}/{sub}" for label in labels if label.count("/") == 2 for sub in "uv"]
    rng = random.Random(20261112)
    for _ in range(300):
        mapping = {label: rng.choice(labels)
                   for label in rng.sample(labels, rng.randrange(len(labels)))}
        chats = [record(f"c:{i}", f"2026-05-{rng.randrange(1, 29):02d}",
                        *rng.sample(labels, rng.randrange(1, 4))) for i in range(12)]
        for x in assign_labels(chats, topics, mapping).values():
            assert TOPIC_PATH.fullmatch(x.topic), (x, mapping)
            for topic in (x.topic, *ancestors(x.topic)):
                assert topics.lookup(topic) in (None, topic), (x, mapping)


def test_a_parent_renamed_to_a_subtopic_takes_its_subtopics_along():
    # homelab/caddy became a subtopic; its subtopics move below it and get four segments.
    topics = parse_topics('[topics."homelab/reverse-proxy/caddy"]\naliases = ["homelab/caddy"]\n')
    assert canonical("homelab/caddy/tls", topics) == "homelab/reverse-proxy/caddy/tls"
    # A pinned subtopic, a subtopic of a parent pinned there and a new subtopic of the renamed
    # id all land below it.
    mapping = {"homelab/caddy/tls": "homelab/caddy/tls", "ai/caddy": "homelab/reverse-proxy/caddy"}
    a = assign_labels([record("c:1", "2026-05-01", "homelab/caddy/tls", "ai/caddy/acme",
                              "homelab/caddy/acme")], topics, mapping)
    assert topics_of(a) == {
        "homelab/caddy/tls": ("homelab/reverse-proxy/caddy/tls", "mapping"),
        "ai/caddy/acme": ("homelab/reverse-proxy/caddy/acme", "subtopic"),
        "homelab/caddy/acme": ("homelab/reverse-proxy/caddy/acme", "id"),
    }
    # Every written target is a valid topic path.
    assert parse_mapping(render_mapping(a)) == {label: x.topic for label, x in a.items()}


def test_a_topic_is_promoted_unless_it_is_a_candidate():
    days = ("05-01", "05-08", "05-15")
    chats = ([record(f"x:{i}", f"2026-{day}", "ai/x") for i, day in enumerate(days)]
             + [record(f"y:{i}", f"2025-{day}", "ai/y") for i, day in enumerate(days)]
             + [record("z:0", "2026-05-01", "ai/z")])
    model = build_model(chats, TopicsFile({}), {}, Rules(), "2026-06-01")
    topic, dormant, candidate = (model.topics[t] for t in ("ai/x", "ai/y", "ai/z"))
    assert [t.status for t in (topic, dormant, candidate)] == ["topic", "dormant", "candidate"]
    assert [t.promoted for t in (topic, dormant, candidate)] == [True, True, False]
    assert all(t.promoted == (t.promoted_on is not None) for t in model.topics.values())
