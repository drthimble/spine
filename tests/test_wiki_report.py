from datetime import date

from spine.wiki.report import render_index, render_review
from spine.wiki.topics import (
    ChatRecord,
    Rules,
    TopicsFile,
    build_model,
    parse_mapping,
    parse_topics,
    render_mapping,
)
from tests.wiki_helpers import record

TODAY = "2026-06-01"
# ai/y and garden/y are listed, so a label web/y fits two topics by its path and stays its own.
# ai/dns is listed as an alias of homelab/dns: the user's own choice, not mapped by path.
TOPICS = parse_topics('[topics."ai/y"]\n[topics."garden/y"]\n'
                      '[topics."homelab/dns"]\naliases = ["ai/dns"]\n')


def section(text: str, name: str) -> list[str]:
    """The lines of the review section `## name (...)`, without its heading and blank lines."""
    lines = text.split("\n")
    start = next(i for i, line in enumerate(lines) if line.startswith(f"## {name} ("))
    body = []
    for line in lines[start + 1:]:
        if line.startswith("## "):
            break
        if line:
            body.append(line)
    return body


def review_chats():
    """Chats with an entry in every section of review.md (today 2026-06-01, default rules)."""
    return [
        # garden/old: promoted 2025-01-20, dormant since.
        record("c:01", "2025-01-01", "garden/old"), record("c:02", "2025-01-10", "garden/old"),
        record("c:03", "2025-01-20", "garden/old"),
        # homelab/x: promoted 2026-04-20; ai/x joins it by its path, ai/x/tls under it.
        record("c:11", "2026-04-01", "homelab/x"),
        record("c:12", "2026-04-10", "homelab/x", "ai/z"),
        record("c:13", "2026-04-20T09:30:00Z", "homelab/x", "ai/z"),
        # ai/z: promoted 2026-05-01, every chat shared with homelab/x.
        record("c:14", "2026-05-01", "ai/x", "ai/z"),
        record("c:15", "2026-05-04", "ai/x/tls"),
        # y in three areas: two listed, web/y on its own.
        record("c:21", "2026-05-05", "ai/y"), record("c:22", "2026-05-06", "garden/y"),
        record("c:23", "2026-05-07", "web/y"),
        # web/c: a candidate since its second chat on 05-12 (three chats within 14 days);
        # ai/dns goes to homelab/dns by topics.toml.
        record("c:31", "2026-05-10", "web/c", "ai/dns"), record("c:32", "2026-05-12", "web/c"),
        record("c:33", "2026-05-13", "web/c"),
        # web/late: first chat long ago, a candidate only since its second chat on 05-14.
        record("c:41", "2026-01-15", "web/late"), record("c:42", "2026-05-14", "web/late"),
    ]


def test_index_lists_topics_by_area_with_their_chats():
    chats = [
        record("c:01", "2025-01-01", "garden/old"), record("c:02", "2025-01-10", "garden/old"),
        record("c:03", "2025-01-20", "garden/old"),
        record("c:11", "2026-04-01", "homelab/x"), record("c:12", "2026-04-10", "homelab/x"),
        record("c:13", "2026-04-20T09:30:00Z", "homelab/x"),
        record("c:21", "2026-05-01", "ai/v"), record("c:22", "2026-05-08", "ai/v/s"),
        record("c:23", "2026-05-15", "ai/v"),
        record("c:31", "2026-05-02", "web/c"), record("c:32", "2026-05-03", "web/c"),
        record("c:41", "2026-03-01", "ai/b"), record("c:42", "2026-03-10", "ai/b"),
        record("c:43", "2026-03-20", "ai/b"),
    ]
    model = build_model(chats, TopicsFile({}), {}, Rules(), TODAY)
    # Areas alphabetically, only those with a topic; in each the topics and dormant topics by
    # id, each with all its chats (ai/v also with its subtopic's), newest first. web has only a
    # candidate, ai/v/s is one. The candidates follow under a heading of their own.
    assert render_index(model, chats) == (
        "# Wiki index\n"
        "\n"
        "Latest chat 2026-05-15 · 14 chats · 4 topics · 1 candidates with 2+ chats"
        " · 1 single-chat candidates\n"
        "\n"
        "## ai\n"
        "\n"
        "- **ai/b** · topic · 3 chats · 2026-03-01 – 2026-03-20\n"
        "  - [2026-03-20 c:43](chats/2026/c-43.md)\n"
        "  - [2026-03-10 c:42](chats/2026/c-42.md)\n"
        "  - [2026-03-01 c:41](chats/2026/c-41.md)\n"
        "- **ai/v** · topic · 3 chats · 2026-05-01 – 2026-05-15\n"
        "  - [2026-05-15 c:23](chats/2026/c-23.md)\n"
        "  - [2026-05-08 c:22](chats/2026/c-22.md)\n"
        "  - [2026-05-01 c:21](chats/2026/c-21.md)\n"
        "\n"
        "## garden\n"
        "\n"
        "- **garden/old** · dormant · 3 chats · 2025-01-01 – 2025-01-20\n"
        "  - [2025-01-20 c:03](chats/2025/c-03.md)\n"
        "  - [2025-01-10 c:02](chats/2025/c-02.md)\n"
        "  - [2025-01-01 c:01](chats/2025/c-01.md)\n"
        "\n"
        "## homelab\n"
        "\n"
        "- **homelab/x** · topic · 3 chats · 2026-04-01 – 2026-04-20\n"
        "  - [2026-04-20 c:13](chats/2026/c-13.md)\n"
        "  - [2026-04-10 c:12](chats/2026/c-12.md)\n"
        "  - [2026-04-01 c:11](chats/2026/c-11.md)\n"
        "\n"
        "## Candidates\n"
        "\n"
        "Candidates (2+ chats): `web/c` (2)\n"
        "\n"
        "<details><summary>Single-chat candidates (1)</summary>\n"
        "\n"
        "- `ai/v/s`\n"
        "\n"
        "</details>\n"
    )


def test_index_counts_candidates_and_single_labels():
    chats = [
        record("c:1", "2026-05-01", "ai/a"), record("c:2", "2026-05-02", "ai/a"),
        record("c:3", "2026-05-03", "homelab/c/d"), record("c:4", "2026-05-04", "ai/b"),
        record("c:5", "2026-04-01", "garden/e"), record("c:6", "2026-04-10", "garden/e"),
        record("c:7", "2026-04-20", "garden/e"),
        record("c:8", "2026-05-05", "web/z/y"), record("c:9", "2026-05-06", "web/z/y"),
    ]
    model = build_model(chats, parse_topics('[topics."web/listed"]\n'), {}, Rules(), TODAY)
    text = render_index(model, chats)
    # The parent of a subtopic counts on its own (homelab/c, web/z); a listed topic without
    # chats is in no count and not shown.
    assert text.split("\n")[2] == (
        "Latest chat 2026-05-06 · 9 chats · 1 topics · 3 candidates with 2+ chats"
        " · 3 single-chat candidates")
    assert "Candidates (2+ chats): `ai/a` (2), `web/z` (2), `web/z/y` (2)\n" in text
    assert text.endswith(
        "<details><summary>Single-chat candidates (3)</summary>\n"
        "\n"
        "- `ai/b`\n"
        "- `homelab/c`\n"
        "- `homelab/c/d`\n"
        "\n"
        "</details>\n")
    assert "web/listed" not in text
    # Without any chat or topic.
    assert render_index(build_model([], TopicsFile({}), {}, Rules(), TODAY), []) == (
        "# Wiki index\n"
        "\n"
        "Latest chat none · 0 chats · 0 topics · 0 candidates with 2+ chats"
        " · 0 single-chat candidates\n"
        "\n"
        "## Candidates\n"
        "\n"
        "Candidates (2+ chats): none\n"
        "\n"
        "<details><summary>Single-chat candidates (0)</summary>\n"
        "\n"
        "- none\n"
        "\n"
        "</details>\n"
    )


def test_index_links_are_relative_to_the_repo_root():
    chats = [
        ChatRecord(chat_id="claude:1234abcd-0000", path="chats/2026/claude-1234abcd.md",
                   title="Fix [proxy]\n  config", chat_date="2026-05-15T10:00:00Z",
                   labels=("ai/x",)),
        ChatRecord(chat_id="claude:99", path="chats/2026/my notes.md", title="",
                   chat_date="2026-05-14", labels=("ai/x",)),
    ]
    model = build_model(chats, TopicsFile({}), {}, Rules(promote_chats=1, promote_days=0),
                        TODAY)
    text = render_index(model, chats)
    # README.md lies at the repo root, so the chat's path relative to the repo is the link.
    # The text is one line with its brackets escaped; a blank in the path is encoded; a chat
    # without a title shows its date.
    assert "  - [2026-05-15 Fix \\[proxy\\] config](chats/2026/claude-1234abcd.md)\n" in text
    assert "  - [2026-05-14](chats/2026/my%20notes.md)\n" in text
    assert "](/" not in text and "](./" not in text


def test_index_link_text_cannot_become_html_or_code():
    # A backslash before ASCII punctuation is a literal in CommonMark: `<div>` stays text in
    # README.md, a backtick opens no code span.
    chats = [ChatRecord(chat_id="claude:1", path="chats/2026/claude-1.md",
                        title="How to center a <div> with `flex` \\o/", chat_date="2026-05-15",
                        labels=("ai/x",))]
    model = build_model(chats, TopicsFile({}), {}, Rules(promote_chats=1, promote_days=0),
                        TODAY)
    text = render_index(model, chats)
    assert ("  - [2026-05-15 How to center a \\<div\\> with \\`flex\\` \\\\o/]"
            "(chats/2026/claude-1.md)\n") in text


def test_review_sections_in_order_with_counts():
    chats = review_chats()
    rules = Rules(merge_min_shared=3)            # ai/z and homelab/x share 3 chats
    model = build_model(chats, TOPICS, {}, rules, TODAY)
    unreadable = [("chats/2026/bad.md", "no front matter")]
    # A candidate is dated by its second chat, the day it became one, so web/late comes first;
    # a dormant topic by its first dormant day, 183 days after its last chat.
    assert render_review(model, chats, unreadable, rules) == (
        "# Review\n"
        "\n"
        "Latest chat 2026-05-14. Corrections go into _meta/topics.toml; it always wins.\n"
        "\n"
        "## Promoted (3)\n"
        "\n"
        "- 2026-05-01 **ai/z** (3 chats)\n"
        "- 2026-04-20 **homelab/x** (5 chats)\n"
        "- 2025-01-20 **garden/old** (3 chats)\n"
        "\n"
        "## Mapped by path without area (2)\n"
        "\n"
        "- 2026-05-04 `ai/x/tls` → **homelab/x/tls**\n"
        "- 2026-05-01 `ai/x` → **homelab/x**\n"
        "\n"
        "## Same path in several areas (1)\n"
        "\n"
        "- 2026-05-07 `y`: **ai/y**, **garden/y**, **web/y**\n"
        "\n"
        "## Merge? (1)\n"
        "\n"
        "- **ai/z** + **homelab/x**: 3 shared chats (100% of the smaller)\n"
        "\n"
        "## New candidates (2+ chats) (2)\n"
        "\n"
        "- 2026-05-14 **web/late** (2 chats)\n"
        "- 2026-05-12 **web/c** (3 chats)\n"
        "\n"
        "## Dormant (1)\n"
        "\n"
        "- 2025-07-22 **garden/old** (last chat 2025-01-20)\n"
        "\n"
        "## Unreadable chat files (1)\n"
        "\n"
        "- chats/2026/bad.md: no front matter\n"
    )


def test_review_keeps_path_mappings_and_same_paths_on_the_next_run():
    chats = review_chats()
    m1 = build_model(chats, TOPICS, {}, Rules(), TODAY)
    mapping = parse_mapping(render_mapping(m1.assignments))
    m2 = build_model(chats, TOPICS, mapping, Rules(), TODAY)
    # The next run finds ai/x, ai/x/tls and web/y in mapping.toml ...
    assert {m2.assignments[label].how for label in ("ai/x", "ai/x/tls", "web/y")} == {"mapping"}
    first = render_review(m1, chats, [], Rules())
    second = render_review(m2, chats, [], Rules())
    # ... and review.md still lists them.
    assert section(second, "Mapped by path without area") == [
        "- 2026-05-04 `ai/x/tls` → **homelab/x/tls**",
        "- 2026-05-01 `ai/x` → **homelab/x**",
    ]
    assert section(second, "Same path in several areas") == [
        "- 2026-05-07 `y`: **ai/y**, **garden/y**, **web/y**"]
    assert second == first


def test_unchanged_model_renders_identical_text():
    chats = review_chats()
    unreadable = [("chats/2026/bad.md", "no front matter")]
    # Two runs on different days that change no status, the chats in another order.
    m1 = build_model(chats, TOPICS, {}, Rules(), "2026-06-01")
    m2 = build_model(chats[::-1], TOPICS, {}, Rules(), "2026-06-02")
    assert render_index(m1, chats) == render_index(m2, chats[::-1])
    assert render_review(m1, chats, unreadable, Rules()) == render_review(
        m2, chats[::-1], unreadable, Rules())
    # No date of today anywhere.
    texts = render_index(m2, chats) + render_review(m2, chats, unreadable, Rules())
    for day in ("2026-06-01", "2026-06-02", date.today().isoformat()):
        assert day not in texts


def test_review_is_newest_first_and_capped():
    chats = [record("c:1", "2026-05-01", "ai/a"), record("c:2", "2026-05-03", "ai/b"),
             record("c:3", "2026-05-02", "ai/c")]
    rules = Rules(promote_chats=1, promote_days=0, review_limit=2)
    # Promoted on the day of their chat; half a year later all three are dormant, each from
    # the 183rd day after its last chat on.
    model = build_model(chats, TopicsFile({}), {}, rules, "2027-01-01")
    text = render_review(model, chats, [], rules)
    assert "## Promoted (3)\n" in text
    assert section(text, "Promoted") == [
        "- 2026-05-03 **ai/b** (1 chats)",
        "- 2026-05-02 **ai/c** (1 chats)",
        "- … and 1 more",
    ]
    assert "## Dormant (3)\n" in text
    assert section(text, "Dormant") == [
        "- 2026-11-02 **ai/b** (last chat 2026-05-03)",
        "- 2026-11-01 **ai/c** (last chat 2026-05-02)",
        "- … and 1 more",
    ]
    # The same date: by id.
    chats = [record("c:1", "2026-05-01", "ai/b"), record("c:2", "2026-05-01", "ai/a")]
    model = build_model(chats, TopicsFile({}), {}, rules, TODAY)
    assert section(render_review(model, chats, [], rules), "Promoted") == [
        "- 2026-05-01 **ai/a** (1 chats)", "- 2026-05-01 **ai/b** (1 chats)"]


def test_review_lists_every_unreadable_file():
    chats = [record("c:1", "2026-05-01", "ai/a")]
    model = build_model(chats, TopicsFile({}), {}, Rules(), TODAY)
    unreadable = [("chats/2026/c.md", "duplicate chat_id of chats/2026/a.md"),
                  ("chats/2026/a.md", "no front matter"),
                  ("chats/2026/b.md", "topics: 'x' is not a topic path\narea/topic[/subtopic]")]
    text = render_review(model, chats, unreadable, Rules(review_limit=1))
    # Not capped, by path, each on one line.
    assert "## Unreadable chat files (3)\n" in text
    assert section(text, "Unreadable chat files") == [
        "- chats/2026/a.md: no front matter",
        "- chats/2026/b.md: topics: 'x' is not a topic path area/topic[/subtopic]",
        "- chats/2026/c.md: duplicate chat_id of chats/2026/a.md",
    ]


def test_review_says_none_for_empty_sections():
    model = build_model([], TopicsFile({}), {}, Rules(), TODAY)
    assert render_review(model, [], [], Rules()) == (
        "# Review\n"
        "\n"
        "Latest chat none. Corrections go into _meta/topics.toml; it always wins.\n"
        "\n"
        "## Promoted (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Mapped by path without area (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Same path in several areas (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Merge? (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## New candidates (2+ chats) (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Dormant (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Unreadable chat files (0)\n"
        "\n"
        "- none\n"
    )
