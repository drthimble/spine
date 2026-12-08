import re
from dataclasses import replace
from datetime import date
from types import MappingProxyType
from urllib.parse import quote

import pytest

from spine.wiki.language import LanguagePack, find_pack
from spine.wiki.pages import PageStatus
from spine.wiki.records import PageRecord
from spine.wiki.report import (Listed, listed, render_candidates, render_folder_index,
                               render_folder_readmes, render_index, render_readme, render_review,
                               render_year_index)
from spine.wiki.topics import (
    ChatRecord,
    Rules,
    TopicsFile,
    build_model,
    parse_mapping,
    parse_topics,
    render_mapping,
)
from tests.wiki_helpers import copy_pack, record, section

TODAY = "2026-06-01"
DE, EN = find_pack("de", None), find_pack("en", None)
# ai/y and garden/y are listed, so a label web/y fits two topics by its path and stays its own.
# ai/dns is listed as an alias of homelab/dns: the user's own choice, not mapped by path.
TOPICS = parse_topics('[topics."ai/y"]\n[topics."garden/y"]\n'
                      '[topics."homelab/dns"]\naliases = ["ai/dns"]\n')


def status(topic: str, title: str = "", description: str = "", *,
           regenerated: str | None = None, reason: str | None = None,
           split_on: str | None = None, split_into: tuple[str, ...] = (),
           tokens: float | None = None, split_checked: int | None = None,
           behind: int = 0, linkable: bool | None = None) -> PageStatus:
    """The status of the page of `topic` after a run; a generated page has page data when it
    has a `regenerated` date, and by default its page exists then."""
    if linkable is None:
        linkable = regenerated is not None
    return PageStatus(topic=topic, title=title or topic, description=description,
                      path=f"pages/{topic}.md", regenerated=regenerated, reason=reason,
                      split_on=split_on, split_into=split_into, tokens=tokens,
                      split_checked=split_checked, behind=behind, linkable=linkable)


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
        # y in three tags: two listed, web/y on its own.
        record("c:21", "2026-05-05", "ai/y"), record("c:22", "2026-05-06", "garden/y"),
        record("c:23", "2026-05-07", "web/y"),
        # web/c: a candidate since its second chat on 05-12 (three chats within 14 days);
        # ai/dns goes to homelab/dns by topics.toml.
        record("c:31", "2026-05-10", "web/c", "ai/dns"), record("c:32", "2026-05-12", "web/c"),
        record("c:33", "2026-05-13", "web/c"),
        # web/late: first chat long ago, a candidate only since its second chat on 05-14.
        record("c:41", "2026-01-15", "web/late"), record("c:42", "2026-05-14", "web/late"),
    ]


@pytest.fixture
def tree():
    """A model with pages in three tags, a subpage, a page without a description, a dormant
    page, two topics
    without a page and a candidate: (model, chats, pages)."""
    chats = [
        record("c:01", "2025-01-01", "garden/old"), record("c:02", "2025-01-10", "garden/old"),
        record("c:03", "2025-01-20", "garden/old"),
        record("c:11", "2026-04-01", "homelab/x"), record("c:12", "2026-04-10", "homelab/x"),
        record("c:13", "2026-04-20T09:30:00Z", "homelab/x"),
        record("c:21", "2026-05-01", "ai/v"), record("c:22", "2026-05-08", "ai/v/s"),
        record("c:23", "2026-05-15", "ai/v"), record("c:24", "2026-05-20", "ai/v/s"),
        record("c:25", "2026-05-25", "ai/v/s"),
        record("c:26", "2026-04-02", "ai/v-w"), record("c:27", "2026-04-12", "ai/v-w"),
        record("c:28", "2026-04-22", "ai/v-w"),
        record("c:31", "2026-05-02", "web/c"), record("c:32", "2026-05-03", "web/c"),
        record("c:41", "2026-03-01", "ai/b"), record("c:42", "2026-03-10", "ai/b"),
        record("c:43", "2026-03-20", "ai/b"),
        record("c:51", "2026-02-01", "ai/u"), record("c:52", "2026-02-10", "ai/u"),
        record("c:53", "2026-02-20", "ai/u"),
    ]
    model = build_model(chats, TopicsFile({}), {}, Rules(), TODAY)
    pages = {
        "ai/b": status("ai/b", behind=3),                     # its first fold failed: no data
        # Its first rebuild failed after a batch: data, but no page yet.
        "ai/u": status("ai/u", "U", "You.", regenerated="2026-05-25", reason="new",
                       linkable=False),
        "ai/v": status("ai/v", "Hermes Agent", "Der Agent auf dem Mini.",
                       regenerated="2026-05-25", reason="new"),
        "ai/v/s": status("ai/v/s", "Skills", regenerated="2026-05-25", reason="new"),
        "ai/v-w": status("ai/v-w", "V [w]", "A <b> line.", regenerated="2026-05-25",
                         reason="new"),
        "garden/old": status("garden/old", "Old garden", "Beds.", regenerated="2025-01-20",
                             reason="new"),
        "homelab/x": status("homelab/x", "My notes", regenerated="2026-04-20", reason="new"),
    }
    return model, chats, pages


def test_index_is_a_tree_of_pages_with_descriptions(tree):
    model, chats, pages = tree
    # Per tag (alphabetically, only tags with a topic) the tree of the pages, a subpage
    # indented below its parent (ai/v/s under ai/v, before its sibling ai/v-w): a generated
    # page by its title and description (if it has one), a topic whose page does not
    # exist (no data yet, or a first rebuild that failed after a batch) as plain text. The
    # chats are on the pages now. The candidates follow under a heading of their own.
    assert render_index(model, chats, pages, Rules(), EN) == (
        "# All pages\n"
        "\n"
        "As of 2026-05-25 · 22 chats · 7 topics · 5 topic pages\n"
        "\n"
        "## ai\n"
        "\n"
        "- ai/b · 3 chats · 2026-03-01 – 2026-03-20\n"
        "- ai/u · 3 chats · 2026-02-01 – 2026-02-20\n"
        "- [Hermes Agent](pages/ai/v.md) — Der Agent auf dem Mini. · 5 chats"
        " · 2026-05-01 – 2026-05-25 · rebuilt 2026-05-25\n"
        "  - [Skills](pages/ai/v/s.md) · 3 chats · 2026-05-08 – 2026-05-25"
        " · rebuilt 2026-05-25\n"
        "- [V \\[w\\]](pages/ai/v-w.md) — A \\<b\\> line. · 3 chats"
        " · 2026-04-02 – 2026-04-22 · rebuilt 2026-05-25\n"
        "\n"
        "## garden\n"
        "\n"
        "- [Old garden](pages/garden/old.md) — Beds. · 3 chats · 2025-01-01 – 2025-01-20"
        " · dormant · rebuilt 2025-01-20\n"
        "\n"
        "## homelab\n"
        "\n"
        "- [My notes](pages/homelab/x.md) · 3 chats · 2026-04-01 – 2026-04-20"
        " · rebuilt 2026-04-20\n"
        "\n"
        "## Pages without a topic\n"
        "\n"
        "- none\n"
        "\n"
        "## Candidates\n"
        "\n"
        "With 2 or more chats: `web/c` (2)\n"
        "\n"
        "With fewer chats: 0 · [list](_meta/candidates.md)\n"
    )
    # Without page statuses every topic is plain text.
    text = render_index(model, chats, {}, Rules(), EN)
    assert "· 7 topics · 0 topic pages\n" in text
    assert "- ai/v · 5 chats · 2026-05-01 – 2026-05-25\n  - ai/v/s · 3 chats" in text
    assert "](pages/" not in text


def test_index_line_shows_page_date_and_missing_chats(tree):
    model, chats, pages = tree
    pages = {**pages,
             "ai/v": replace(pages["ai/v"], regenerated="2026-05-28", behind=3),
             "ai/v/s": replace(pages["ai/v/s"], behind=1)}
    de = render_index(model, chats, pages, Rules(), DE)
    assert " · 01.05.2026 – 25.05.2026 · neu aufgebaut 28.05.2026 · 3 Chats fehlen\n" in de
    assert " · 08.05.2026 – 25.05.2026 · neu aufgebaut 25.05.2026 · 1 Chat fehlt\n" in de
    en = render_index(model, chats, pages, Rules(), EN)
    assert " · 2026-05-01 – 2026-05-25 · rebuilt 2026-05-28 · 3 chats missing\n" in en


def test_index_line_without_page_data_is_unchanged(tree):
    model, chats, pages = tree
    text = render_index(model, chats, pages, Rules(), EN)
    # ai/b: no page data (behind 3), ai/u: data but no page file: neither shows a date or a count.
    assert "- ai/b · 3 chats · 2026-03-01 – 2026-03-20\n" in text
    assert "- ai/u · 3 chats · 2026-02-01 – 2026-02-20\n" in text
    linked = {"homelab/x": replace(pages["homelab/x"], regenerated=None)}
    assert "- [My notes](pages/homelab/x.md) · 3 chats · 2026-04-01 – 2026-04-20\n" in render_index(
        model, chats, linked | {k: v for k, v in pages.items() if k != "homelab/x"}, Rules(), EN)


def test_missing_chats_show_without_a_page_date(tree):
    model, chats, pages = tree
    pages = {**pages, "homelab/x": replace(pages["homelab/x"], regenerated=None, behind=2,
                                           linkable=True)}
    text = render_index(model, chats, pages, Rules(), EN)
    assert ("- [My notes](pages/homelab/x.md) · 3 chats · 2026-04-01 – 2026-04-20"
            " · 2 chats missing\n") in text


def test_the_candidates_named_are_those_of_the_vocabulary():
    """The index and review.md name the candidates the enrichment is offered again (at least
    vocabulary_chats chats, as the vocabulary takes them) and fold the others."""
    chats = [record("c:1", "2026-05-01", "ai/a"), record("c:2", "2026-05-02", "ai/a"),
             record("c:3", "2026-05-03", "ai/b"), record("c:4", "2026-05-04", "ai/b"),
             record("c:5", "2026-05-05", "ai/b")]
    rules = Rules(vocabulary_chats=3)
    model = build_model(chats, TopicsFile({}), {}, rules, TODAY)
    text = render_index(model, chats, {}, rules, EN)
    assert text.split("\n")[2] == "As of 2026-05-05 · 5 chats · 0 topics · 0 topic pages"
    assert "With 3 or more chats: `ai/b` (3)\n" in text
    assert "With fewer chats: 1 · [list](_meta/candidates.md)\n" in text
    assert "- `ai/a`\n" in render_candidates(model, rules)
    review = render_review(model, chats, [], rules, {}, [])
    assert "## New candidates (3+ chats) (1)\n\n- 2026-05-05 **ai/b** (3 chats)\n" in review


def test_index_counts_candidates_and_single_labels():
    chats = [
        record("c:1", "2026-05-01", "ai/a"), record("c:2", "2026-05-02", "ai/a"),
        record("c:3", "2026-05-03", "homelab/c/d"), record("c:4", "2026-05-04", "ai/b"),
        record("c:5", "2026-04-01", "garden/e"), record("c:6", "2026-04-10", "garden/e"),
        record("c:7", "2026-04-20", "garden/e"),
        record("c:8", "2026-05-05", "web/z/y"), record("c:9", "2026-05-06", "web/z/y"),
    ]
    model = build_model(chats, parse_topics('[topics."web/listed"]\n'), {}, Rules(), TODAY)
    text = render_index(model, chats, {}, Rules(), EN)
    # The parent of a subtopic counts on its own (homelab/c, web/z); a listed topic without
    # chats is in no count and not shown.
    assert text.split("\n")[2] == "As of 2026-05-06 · 9 chats · 1 topic · 0 topic pages"
    assert "With 2 or more chats: `ai/a` (2), `web/z` (2), `web/z/y` (2)\n" in text
    assert text.endswith("With fewer chats: 3 · [list](_meta/candidates.md)\n")
    assert "<details>" not in text
    assert render_candidates(model, Rules()) == (
        "# Candidates with fewer than 2 chats\n"
        "\n"
        "3 topics, by id.\n"
        "\n"
        "- `ai/b`\n"
        "- `homelab/c`\n"
        "- `homelab/c/d`\n")
    assert "web/listed" not in text
    # Without any chat or topic.
    assert render_index(build_model([], TopicsFile({}), {}, Rules(), TODAY), [], {},
                        Rules(), EN) == (
        "# All pages\n"
        "\n"
        "As of none · 0 chats · 0 topics · 0 topic pages\n"
        "\n"
        "## Pages without a topic\n"
        "\n"
        "- none\n"
        "\n"
        "## Candidates\n"
        "\n"
        "With 2 or more chats: none\n"
        "\n"
        "With fewer chats: 0 · [list](_meta/candidates.md)\n"
    )
    assert render_candidates(build_model([], TopicsFile({}), {}, Rules(), TODAY), Rules()) == (
        "# Candidates with fewer than 2 chats\n\n0 topics, by id.\n\n- none\n")


def test_own_index_template_with_fewer_still_works(tmp_path):
    chats = [record("c:1", "2026-05-01", "ai/b")]
    model = build_model(chats, TopicsFile({}), {}, Rules(), TODAY)
    old = ("$tree\n\n<details><summary>$fewer_count</summary>\n\n$fewer\n\n</details>\n")
    copy_pack(tmp_path / "en", **{"index.md": old})
    text = render_index(model, chats, {}, Rules(), find_pack("en", tmp_path))
    assert "<details><summary>1</summary>\n\n- `ai/b`\n\n</details>\n" in text


def test_index_links_are_relative_to_the_repo_root():
    chats = [record("c:1", "2026-05-01", "ai/x y"), record("c:2", "2026-05-02", "ai/x y")]
    model = build_model(chats, TopicsFile({}), {}, Rules(promote_chats=1, promote_days=0),
                        TODAY)
    pages = {"ai/x-y": PageStatus("ai/x-y", "X", "", "pages/ai/my x.md", TODAY, "new",
                                  None, (), None, None, 0, True)}
    text = render_index(model, chats, pages, Rules(), EN)
    # INDEX.md lies at the repo root, so the page's path relative to the repo is the link,
    # URL-encoded; a page without a description shows none.
    assert (f"- [X](pages/ai/my%20x.md) · 2 chats · 2026-05-01 – 2026-05-02"
            f" · rebuilt {TODAY}\n") in text
    assert "](/" not in text and "](./" not in text


def test_year_index_lists_every_chat_newest_first():
    chats = [
        ChatRecord(chat_id="claude:1234abcd-0000", path="chats/2026/claude-1234abcd.md",
                   title="Fix [proxy]\n  config", chat_date="2026-05-15T10:00:00Z",
                   labels=("ai/x",)),
        ChatRecord(chat_id="claude:99", path="chats/2026/my notes.md", title="",
                   chat_date="2026-05-14", labels=("ai/x",)),
        # The year is the folder of the file, not that of its date.
        ChatRecord(chat_id="claude:7", path="chats/2026/late-import.md", title="Late",
                   chat_date="2025-12-31", labels=("ai/x",)),
        ChatRecord(chat_id="claude:8", path="chats/2025/other.md", title="Other",
                   chat_date="2026-01-02", labels=("ai/x",)),
        ChatRecord(chat_id="claude:6", path="chats/2026/html.md",
                   title="How to center a <div> with `flex` \\o/", chat_date="2026-05-14",
                   labels=("ai/x",)),
    ]
    # chats/<year>/README.md links each file by its name; the text is the date and the title on
    # one line, escaped so it becomes no link, raw HTML or code span (a backslash before ASCII
    # punctuation is a literal in CommonMark); a chat without a title shows its date; the name
    # is URL-encoded. The same date: by chat_id, newest first.
    assert render_year_index("2026", chats, EN) == (
        "# Chats 2026\n"
        "\n"
        "- [2026-05-15 Fix \\[proxy\\] config](claude-1234abcd.md)\n"
        "- [2026-05-14](my%20notes.md)\n"
        "- [2026-05-14 How to center a \\<div\\> with \\`flex\\` \\\\o/](html.md)\n"
        "- [2025-12-31 Late](late-import.md)\n"
    )
    assert render_year_index("2025", chats, EN) == (
        "# Chats 2025\n\n- [2026-01-02 Other](other.md)\n")
    assert render_year_index("2024", chats, EN) == "# Chats 2024\n\n- none\n"


def year_chat(chat_id: str, chat_date: str, title: str, path: str) -> ChatRecord:
    """A chat as the year lists read it: its id, date, title and file."""
    return ChatRecord(chat_id=chat_id, path=path, title=title, chat_date=chat_date,
                      labels=("ai/x",))


def test_readme_is_a_short_entry(tree):
    model, chats, pages = tree
    # The head line counts the chats and the pages that exist; recently added are the topics
    # with a page (any depth) by their newest chat, at most recent_limit; per tag one line of
    # the topics with a page and no promoted ancestor, by their link text.
    assert render_readme("team-ada", model, chats, pages, Rules(recent_limit=2), DE) == (
        "# Wiki „team-ada“\n\nStand 25.05.2026 · 22 Chats · 5 Themenseiten\n\n"
        "→ [Alle Seiten](INDEX.md) · [Chats nach Jahr](chats/)\n\n"
        "## Zuletzt dazugekommen\n\n"
        "- [Hermes Agent](pages/ai/v.md) · 25.05.2026\n"
        "- [Skills](pages/ai/v/s.md) · 25.05.2026\n\n"
        "## ai\n\n[Hermes Agent](pages/ai/v.md) · [V \\[w\\]](pages/ai/v-w.md)\n\n"
        "## garden\n\n[Old garden](pages/garden/old.md)\n\n"
        "## homelab\n\n[My notes](pages/homelab/x.md)\n")
    # By default up to ten; the same date goes by id.
    recent = render_readme("team-ada", model, chats, pages, Rules(), EN)
    assert ("## Recently added\n\n"
            "- [Hermes Agent](pages/ai/v.md) · 2026-05-25\n"
            "- [Skills](pages/ai/v/s.md) · 2026-05-25\n"
            "- [V \\[w\\]](pages/ai/v-w.md) · 2026-04-22\n"
            "- [My notes](pages/homelab/x.md) · 2026-04-20\n"
            "- [Old garden](pages/garden/old.md) · 2025-01-20\n\n## ai\n") in recent


def human_page(path: str, title: str, *tags: str, author: str | None = "tcgoellnitz",
               updated: str | None = None) -> PageRecord:
    """A human page (an agent's with `author` agent:…) as scan_pages reads it."""
    kind = "agent" if author and author.startswith("agent:") else "human"
    return PageRecord(path=path, kind=kind, author=author, title=title, description="",
                      updated=updated, tags=tags, body="", body_fp="")


def tag_status(topic: str, path: str, *pages: PageRecord, title: str = "",
               regenerated: str | None = None) -> PageStatus:
    """The status of a topic page only tags make (a list of links, or by the LLM with an
    agent page and a `regenerated` date), its pages `pages`."""
    return PageStatus(topic=topic, title=title or topic, description="", path=path,
                      regenerated=regenerated, reason=regenerated and "new", split_on=None,
                      split_into=(), tokens=None, split_checked=None, behind=0, linkable=True,
                      pages=pages)


@pytest.fixture
def facts():
    """A wiki without chats (a facts wiki): tag topics homelab (a human and an agent page),
    homelab/backup-mac below it and kitchen; a page without a valid tag. (model, pages, loose)."""
    seitan = human_page("kitchen/seitan.md", "Seitan", "kitchen", updated="2026-05-02")
    hosts = human_page("homelab/hosts.md", "Hosts", "Homelab", updated="2026-04-01")
    hermes = human_page("notes/hermes.md", "Ports [8080]", "homelab", author="agent:hermes")
    backup = human_page("homelab/backup.md", "Backup", "homelab/Backup Mac")
    pages = {
        "kitchen": tag_status("kitchen", "kitchen/kitchen-aaaaaa.md", seitan, title="Kitchen"),
        "homelab": tag_status("homelab", "homelab/homelab-bbbbbb.md", hosts, hermes,
                              title="Homelab", regenerated="2026-05-03"),
        "homelab/backup-mac": tag_status("homelab/backup-mac", "homelab/backup-mac-cccccc.md",
                                         backup, title="Backup Mac"),
    }
    loose = (human_page("loose.md", "loose", "a/b?", updated="2026-05-20"),)
    return build_model([], TopicsFile({}), {}, Rules(), TODAY), pages, loose


def test_index_lists_tag_topics_their_pages_and_the_pages_without_a_topic(facts):
    """Review Focus: every topic with a page is in the tree, also one only tags make (its line
    counts its pages instead of chats and dates); below each topic its human and agent pages;
    a page without a valid tag under "pages without a topic"."""
    model, pages, loose = facts
    assert render_index(model, [], pages, Rules(), DE, loose=loose) == (
        "# Alle Seiten\n"
        "\n"
        "Stand 20.05.2026 · 0 Chats · 3 Themen · 3 Themenseiten\n"
        "\n"
        "## homelab\n"
        "\n"
        "- [Homelab](homelab/homelab-bbbbbb.md) · 1 geprüfte Seite · 1 Agenten-Seite"
        " · neu aufgebaut 03.05.2026\n"
        "  - homelab/\n"
        "    - [Hosts](homelab/hosts.md)\n"
        "  - notes/\n"
        "    - [Ports \\[8080\\]](notes/hermes.md) · agent:hermes\n"
        "  - [Backup Mac](homelab/backup-mac-cccccc.md) · 1 geprüfte Seite\n"
        "    - [Backup](homelab/backup.md)\n"
        "\n"
        "## kitchen\n"
        "\n"
        "- [Kitchen](kitchen/kitchen-aaaaaa.md) · 1 geprüfte Seite\n"
        "  - [Seitan](kitchen/seitan.md)\n"
        "\n"
        "## Seiten ohne Thema\n"
        "\n"
        "- [loose](loose.md)\n"
        "\n"
        "## Kandidaten\n"
        "\n"
        "Mit 2 oder mehr Chats: keine\n"
        "\n"
        "Mit weniger Chats: 0 · [Liste](_meta/candidates.md)\n"
    )
    # Without loose pages the section says none.
    assert "## Seiten ohne Thema\n\n- keine\n" in render_index(model, [], pages, Rules(), DE)


@pytest.fixture
def cookbook():
    """A facts wiki with hand-written index pages: the topic kitchen, its pages in folders, two
    of the folders with a README.md. (model, pages)."""
    recipes = [human_page("kitchen/README.md", "Rezepte", "kitchen"),
               human_page("kitchen/weizensauerteig.md", "Weizensauerteig", "kitchen"),
               human_page("kitchen/bread/README.md", "Brote", "kitchen"),
               human_page("kitchen/bread/feinbrot.md", "Feinbrot", "kitchen"),
               human_page("kitchen/drinks/zombie.md", "Zombie", "kitchen")]
    pages = {"kitchen": tag_status("kitchen", "kitchen/kitchen-aaaaaa.md", *recipes,
                                   title="Kitchen")}
    return build_model([], TopicsFile({}), {}, Rules(), TODAY), pages


def test_index_lists_the_pages_of_a_topic_by_their_folders(cookbook):
    """The pages below a topic follow their folders, a folder's README.md leading it
    (pagefile.folder_lines), by path, not by title."""
    model, pages = cookbook
    assert ("- [Kitchen](kitchen/kitchen-aaaaaa.md) · 5 geprüfte Seiten\n"
            "  - [Rezepte](kitchen/README.md)\n"
            "    - [Weizensauerteig](kitchen/weizensauerteig.md)\n"
            "    - [Brote](kitchen/bread/README.md)\n"
            "      - [Feinbrot](kitchen/bread/feinbrot.md)\n"
            "    - drinks/\n"
            "      - [Zombie](kitchen/drinks/zombie.md)\n"
            "\n## Seiten ohne Thema\n") in render_index(model, [], pages, Rules(), DE)


def test_readme_shows_the_index_pages_people_wrote_by_their_folders(cookbook):
    """The entry page leads to the hand-written indexes: below the topics of a tag, the
    README.md pages among their pages, by folder. A tag without one has only its topics."""
    model, pages = cookbook
    hosts = human_page("homelab/hosts.md", "Hosts", "homelab")
    pages = {**pages, "homelab": tag_status("homelab", "homelab/homelab-bbbbbb.md", hosts,
                                            title="Homelab")}
    text = render_readme("facts", model, [], pages, Rules(), DE)
    assert text.endswith(
        "## homelab\n\n[Homelab](homelab/homelab-bbbbbb.md)\n\n"
        "## kitchen\n\n[Kitchen](kitchen/kitchen-aaaaaa.md)\n\n"
        "- [Rezepte](kitchen/README.md)\n"
        "  - [Brote](kitchen/bread/README.md)\n")


def test_index_lists_the_human_pages_of_a_promoted_topic(tree):
    model, chats, pages = tree
    ports = human_page("homelab/ports.md", "Ports", "homelab/x")
    pages = {**pages, "homelab/x": replace(pages["homelab/x"], pages=(ports,))}
    text = render_index(model, chats, pages, Rules(), EN)
    assert ("- [My notes](pages/homelab/x.md) · 3 chats · 2026-04-01 – 2026-04-20"
            " · rebuilt 2026-04-20\n  - [Ports](homelab/ports.md)\n") in text


def test_readme_of_a_wiki_without_chats(facts):
    """Review Focus: no link to chats/ without chats; tag topics in the lines per tag and
    recently added, dated by the newest `updated` of their pages (none: not listed). The head
    line has the date of the newest page (a loose one too), not "none"."""
    model, pages, loose = facts
    text = render_readme("facts", model, [], pages, Rules(), DE)
    assert text == (
        "# Wiki „facts“\n\nStand 02.05.2026 · 0 Chats · 3 Themenseiten\n\n"
        "→ [Alle Seiten](INDEX.md)\n\n"
        "## Zuletzt dazugekommen\n\n"
        "- [Kitchen](kitchen/kitchen-aaaaaa.md) · 02.05.2026\n"
        "- [Homelab](homelab/homelab-bbbbbb.md) · 01.04.2026\n\n"
        "## homelab\n\n[Homelab](homelab/homelab-bbbbbb.md)\n\n"
        "## kitchen\n\n[Kitchen](kitchen/kitchen-aaaaaa.md)\n")
    assert "chats/" not in text
    assert "\nStand 20.05.2026 · 0 Chats · 3 Themenseiten\n" in render_readme(
        "facts", model, [], pages, Rules(), DE, loose=loose)
    # No page with a date: none.
    undated = {topic: replace(status, pages=tuple(replace(page, updated=None)
                                                  for page in status.pages))
               for topic, status in pages.items()}
    assert "\nStand keine · 0 Chats · 3 Themenseiten\n" in render_readme(
        "facts", model, [], undated, Rules(), DE)
    assert "\nStand keine · 0 Chats · 3 Themen · 3 Themenseiten\n" in render_index(
        model, [], undated, Rules(), DE)


def test_an_empty_wiki_has_a_short_readme():
    model = build_model([], TopicsFile({}), {}, Rules(), TODAY)
    text = render_readme("w", model, [], {}, Rules(), EN)
    assert "As of none · 0 chats · 0 topic pages" in text
    assert "## Recently added\n\n- none\n" in text
    assert "$" not in text and text.endswith("- none\n")


def test_index_follows_the_pack(tree):
    model, chats, pages = tree
    de = render_index(model, chats, pages, Rules(), DE)
    assert de.startswith(
        "# Alle Seiten\n\nStand 25.05.2026 · 22 Chats · 7 Themen · 5 Themenseiten\n")
    assert ("- [Skills](pages/ai/v/s.md) · 3 Chats · 08.05.2026 – 25.05.2026"
            " · neu aufgebaut 25.05.2026\n") in de
    assert "· ruht · neu aufgebaut 20.01.2025\n" in de
    assert "Mit 2 oder mehr Chats: `web/c` (2)" in de
    assert ("- [Old garden](pages/garden/old.md) — Beds. · 3 chats · 2025-01-01 – 2025-01-20"
            " · dormant · rebuilt 2025-01-20") in render_index(model, chats, pages, Rules(), EN)


def test_year_list_follows_the_pack():
    chats = [year_chat("c:1", "2026-11-15", "T", "chats/2026/c-1.md")]
    assert render_year_index("2026", chats, DE) == "# Chats 2026\n\n- [15.11.2026 T](c-1.md)\n"
    assert render_year_index("2025", chats, EN) == "# Chats 2025\n\n- none\n"


def symbol_pack(folder) -> LanguagePack:
    """A pack whose texts are symbols and whose list templates are only their placeholders."""
    return LanguagePack(
        id="xx", name="∅", llm_language="∅", folder=folder, chat="", page="", links="",
        readme="$wiki $latest $chats $pages$years\n\n$recent\n\n$tags\n",
        index="$latest $chats $topics $pages\n\n$tree\n\n$loose\n\n$vocabulary_chats "
              "$candidates\n\n$fewer_count\n\n$fewer\n",
        year="$year\n\n$list\n", date_pattern="{day}/{month}/{year}", none="∅", dormant="⌛",
        page_from="⏱{date}", years="⧗",
        counts=MappingProxyType({kind: ("{count}#", "{count}#")
                                 for kind in ("chats", "topics", "pages", "missing", "checked",
                                              "agent_pages")}))


def words_of(model, chats, pages, *more: str) -> set[str]:
    """The words of what the lists are given: ids, tags, titles, descriptions, paths and
    `more`."""
    texts = [*more]
    for topic in model.topics.values():
        texts += [topic.id, topic.tag]
    for status in pages.values():
        texts += [status.title, status.description, status.path]
    for chat in chats:
        texts += [chat.title, chat.path]
    return set(re.findall(r"[A-Za-z]{2,}", " ".join(texts)))


def test_no_word_of_the_lists_is_in_the_code(tmp_path, tree):
    pack = symbol_pack(tmp_path)
    model, chats, pages = tree
    texts = [render_readme("w", model, chats, pages, Rules(), pack),
             render_index(model, chats, pages, Rules(), pack),
             render_year_index("2026", chats, pack), render_year_index("2024", chats, pack),
             render_readme("w", build_model([], TopicsFile({}), {}, Rules(), TODAY), [], {},
                           Rules(), pack)]
    given = words_of(model, chats, pages, "w", "chats")      # the link to chats/
    for text in texts:
        assert set(re.findall(r"[A-Za-z]{2,}", text)) <= given
    # The symbols are there: a dormant page, the empty fewer list, the date and the counts.
    assert "· ⌛ · ⏱20/01/2025\n" in texts[1] and "\n- ∅\n" in texts[1] and "25/05/2026 22#" in texts[0]
    assert texts[3] == "2024\n\n- ∅\n" and texts[4].startswith("w ∅ 0# 0#\n")


def test_no_word_of_the_lists_of_tag_topics_is_in_the_code(tmp_path, facts):
    pack = symbol_pack(tmp_path)
    model, pages, loose = facts
    texts = [render_index(model, [], pages, Rules(), pack, loose=loose),
             render_readme("w", model, [], pages, Rules(), pack)]
    sources = [page for status in pages.values() for page in status.pages] + list(loose)
    given = words_of(model, [], pages, "w",
                     *(f"{page.title} {page.path} {page.author}" for page in sources))
    for text in texts:
        assert set(re.findall(r"[A-Za-z]{2,}", text)) <= given
    assert "(homelab/homelab-bbbbbb.md) · 1# · 1# · ⏱03/05/2026\n" in texts[0]
    assert texts[1].startswith("w 02/05/2026 0# 3#\n")


def test_review_sections_in_order_with_counts():
    chats = review_chats()
    rules = Rules(merge_min_shared=3)            # ai/z and homelab/x share 3 chats
    model = build_model(chats, TOPICS, {}, rules, TODAY)
    unreadable = [("chats/2026/bad.md", "no front matter")]
    # A candidate is dated by its second chat, the day it became one, so web/late comes first;
    # a dormant topic by its first dormant day, 183 days after its last chat.
    assert render_review(model, chats, unreadable, rules, {}, []) == (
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
        "## Mapped by path without tag (2)\n"
        "\n"
        "- 2026-05-04 `ai/x/tls` → **homelab/x/tls**\n"
        "- 2026-05-01 `ai/x` → **homelab/x**\n"
        "\n"
        "## Same path in several tags (1)\n"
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
        "\n"
        "## Unreadable front matter (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Copies (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Broken links (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Without author (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Pages written (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Split (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Large pages (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Pages behind (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Page problems (0)\n"
        "\n"
        "- none\n"
    )


def test_review_keeps_path_mappings_and_same_paths_on_the_next_run():
    chats = review_chats()
    m1 = build_model(chats, TOPICS, {}, Rules(), TODAY)
    mapping = parse_mapping(render_mapping(m1.assignments))
    m2 = build_model(chats, TOPICS, mapping, Rules(), TODAY)
    # The next run finds ai/x, ai/x/tls and web/y in mapping.toml ...
    assert {m2.assignments[label].how for label in ("ai/x", "ai/x/tls", "web/y")} == {"mapping"}
    first = render_review(m1, chats, [], Rules(), {}, [])
    second = render_review(m2, chats, [], Rules(), {}, [])
    # ... and review.md still lists them.
    assert section(second, "Mapped by path without tag") == [
        "- 2026-05-04 `ai/x/tls` → **homelab/x/tls**",
        "- 2026-05-01 `ai/x` → **homelab/x**",
    ]
    assert section(second, "Same path in several tags") == [
        "- 2026-05-07 `y`: **ai/y**, **garden/y**, **web/y**"]
    assert second == first


def test_unchanged_model_renders_identical_text():
    chats = review_chats()
    unreadable = [("chats/2026/bad.md", "no front matter")]
    # Two runs on different days that change no status, the chats in another order.
    m1 = build_model(chats, TOPICS, {}, Rules(), "2026-06-01")
    m2 = build_model(chats[::-1], TOPICS, {}, Rules(), "2026-06-02")
    pages = {"ai/z": status("ai/z", "Z", "Zed.", regenerated="2026-05-01", reason="new")}
    assert (render_index(m1, chats, pages, Rules(), DE)
            == render_index(m2, chats[::-1], pages, Rules(), DE))
    assert (render_readme("w", m1, chats, pages, Rules(), DE)
            == render_readme("w", m2, chats[::-1], pages, Rules(), DE))
    assert render_review(m1, chats, unreadable, Rules(), pages, ["p"]) == render_review(
        m2, chats[::-1], unreadable, Rules(), pages, ["p"])
    # No date of today anywhere.
    texts = (render_index(m2, chats, pages, Rules(), EN)
             + render_readme("w", m2, chats, pages, Rules(), EN)
             + render_review(m2, chats, unreadable, Rules(), pages, ["p"]))
    for day in ("2026-06-01", "2026-06-02", date.today().isoformat()):
        assert day not in texts


def test_review_is_newest_first_and_capped():
    chats = [record("c:1", "2026-05-01", "ai/a"), record("c:2", "2026-05-03", "ai/b"),
             record("c:3", "2026-05-02", "ai/c")]
    rules = Rules(promote_chats=1, promote_days=0, review_limit=2)
    # Promoted on the day of their chat; half a year later all three are dormant, each from
    # the 183rd day after its last chat on.
    model = build_model(chats, TopicsFile({}), {}, rules, "2027-01-01")
    text = render_review(model, chats, [], rules, {}, [])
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
    assert section(render_review(model, chats, [], rules, {}, []), "Promoted") == [
        "- 2026-05-01 **ai/a** (1 chats)", "- 2026-05-01 **ai/b** (1 chats)"]


def test_review_lists_every_unreadable_file():
    chats = [record("c:1", "2026-05-01", "ai/a")]
    model = build_model(chats, TopicsFile({}), {}, Rules(), TODAY)
    unreadable = [("chats/2026/c.md", "duplicate chat_id of chats/2026/a.md"),
                  ("chats/2026/a.md", "no front matter"),
                  ("chats/2026/b.md", "topics: 'x' is not a topic path\ntag/topic[/subtopic]")]
    text = render_review(model, chats, unreadable, Rules(review_limit=1), {}, [])
    # Not capped, by path, each on one line.
    assert "## Unreadable chat files (3)\n" in text
    assert section(text, "Unreadable chat files") == [
        "- chats/2026/a.md: no front matter",
        "- chats/2026/b.md: topics: 'x' is not a topic path tag/topic[/subtopic]",
        "- chats/2026/c.md: duplicate chat_id of chats/2026/a.md",
    ]


def test_review_lists_unreadable_pages_copies_broken_links_and_pages_without_author():
    """The files spine cannot read as pages, the copies of topic pages, the links of human and
    agent pages to no file and the pages without an `author`: each in full, by path, with a
    hint and (with a forge) the editor of the file. An adopted file is no finding: the files
    not spine's have no section any more."""
    model = build_model([], TopicsFile({}), {}, Rules(), TODAY)
    kwargs = dict(
        unreadable_pages=[("notes/b.md", "front matter: line 2\nis no key"),
                          ("notes/a%d.md", "a symbolic link")],
        copies=[("homelab/x-bbbbbb.md", "homelab/x"), ("ai/y-cccccc.md", "ai/y")],
        broken_links=[("notes/a.md", "../../out.md"), ("notes/a.md", "gone.md")],
        without_author=["notes/plain.md", "kitchen/seitan.md"])
    text = render_review(model, [], [], Rules(review_limit=1), {}, [], **kwargs)
    assert "Not written" not in text and "not spine's" not in text
    assert "## Unreadable front matter (2)\n" in text
    assert section(text, "Unreadable front matter") == [
        "Spine cannot read these files as pages (a front matter it cannot read, a symbolic "
        "link, a file it cannot open, a topic page where none may lie) and leaves them as "
        "they are.",
        "- notes/a%d.md: a symbolic link",
        "- notes/b.md: front matter: line 2 is no key",
    ]
    assert section(text, "Copies") == [
        "A copy of a topic page? Put your name in `author` to keep it.",
        "- ai/y-cccccc.md: copy of **ai/y**",
        "- homelab/x-bbbbbb.md: copy of **homelab/x**",
    ]
    assert section(text, "Broken links") == [
        "- notes/a.md → ../../out.md",
        "- notes/a.md → gone.md",
    ]
    assert section(text, "Without author") == [
        "These pages have no `author`: Spine reads them as a person's pages.",
        "- kitchen/seitan.md",
        "- notes/plain.md",
    ]
    links = (lambda path: EDIT + quote(path), lambda path: HISTORY + quote(path))
    linked = render_review(model, [], [], Rules(), {}, [], links=links, **kwargs)
    assert section(linked, "Unreadable front matter")[1] == (
        f"- notes/a%d.md: a symbolic link · [✎]({EDIT}notes/a%25d.md)")
    assert section(linked, "Copies")[1] == (
        f"- ai/y-cccccc.md: copy of **ai/y** · [✎]({EDIT}ai/y-cccccc.md)")
    assert section(linked, "Broken links")[0] == (
        f"- notes/a.md → ../../out.md · [✎]({EDIT}notes/a.md)")
    assert section(linked, "Without author")[1] == (
        f"- kitchen/seitan.md · [✎]({EDIT}kitchen/seitan.md)")


def test_review_says_none_for_empty_sections():
    model = build_model([], TopicsFile({}), {}, Rules(), TODAY)
    assert render_review(model, [], [], Rules(), {}, []) == (
        "# Review\n"
        "\n"
        "Corrections go into _meta/topics.toml; it always wins.\n"
        "\n"
        "## Promoted (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Mapped by path without tag (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Same path in several tags (0)\n"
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
        "\n"
        "## Unreadable front matter (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Copies (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Broken links (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Without author (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Pages written (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Split (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Large pages (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Pages behind (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Page problems (0)\n"
        "\n"
        "- none\n"
    )


EDIT = "https://git.example/o/wiki/_edit/main/"
HISTORY = "https://git.example/o/wiki/commits/branch/main/"


def test_review_links_unreadable_files_and_written_pages():
    model = build_model([], TopicsFile({}), {}, Rules(), TODAY)
    pages = {
        "ai/a": status("ai/a", regenerated="2026-05-01", reason="new"),
        # Page data, but no page file (its first rebuild failed after a batch): no history.
        "ai/u": status("ai/u", regenerated="2026-05-02", reason="new", linkable=False),
        "web/e": status("web/e", behind=3),
    }
    unreadable = [("chats/2026/b%c.md", "no front matter"), ("chats/2026/a.md", "bad\ntopics")]
    links = (lambda path: EDIT + quote(path), lambda path: HISTORY + quote(path))
    text = render_review(model, [], unreadable, Rules(), pages, ["p"], links=links)
    # The edit link of a file and the history of a page take its path relative to the repo.
    assert section(text, "Unreadable chat files") == [
        f"- chats/2026/a.md: bad topics · [✎]({EDIT}chats/2026/a.md)",
        f"- chats/2026/b%c.md: no front matter · [✎]({EDIT}chats/2026/b%25c.md)",
    ]
    assert section(text, "Pages written") == [
        "- 2026-05-02 **ai/u** (new)",
        f"- 2026-05-01 **ai/a** (new) · [history]({HISTORY}pages/ai/a.md)",
    ]
    # Nothing else changes; without links review.md is as before.
    plain = render_review(model, [], unreadable, Rules(), pages, ["p"])
    assert "](" not in plain
    assert re.sub(r" · \[(✎|history)\]\([^)]*\)", "", text) == plain


def test_review_has_the_page_sections():
    model = build_model([], TopicsFile({}), {}, Rules(), TODAY)
    pages = {
        "ai/a": status("ai/a", regenerated="2026-05-01", reason="new", split_on="2026-05-01",
                       split_into=("ai/a/b", "ai/a/c"), tokens=4100.4, split_checked=12,
                       behind=2),
        "ai/a/b": status("ai/a/b", regenerated="2026-05-01", reason="new"),
        "ai/d": status("ai/d", regenerated="2026-05-03", reason="late chat", tokens=5200.0,
                       behind=1),
        "web/e": status("web/e", behind=3),
    }
    problems = ["see_also 'x' of 'ai/a': no page for this topic",
                "_meta/pages/ai/d.json: not valid JSON\n(char 1); the page is rebuilt",
                "chats/x.md: the file name does not fit chats/<year>/<name>.md; it is left "
                "out of the pages"]
    text = render_review(model, [], [], Rules(review_limit=2), pages, problems)
    # After the seven sections of M2 and the files of people and agents: the pages written (by their last rebuild, newest first),
    # the splits, the pages too large (largest first; a page not yet checked says so), the
    # pages behind (most chats missing first), each capped; then every page problem, by text,
    # on one line.
    assert text.endswith(
        "## Unreadable chat files (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Unreadable front matter (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Copies (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Broken links (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Without author (0)\n"
        "\n"
        "- none\n"
        "\n"
        "## Pages written (3)\n"
        "\n"
        "- 2026-05-03 **ai/d** (late chat)\n"
        "- 2026-05-01 **ai/a** (new)\n"
        "- … and 1 more\n"
        "\n"
        "## Split (1)\n"
        "\n"
        "- 2026-05-01 **ai/a** → ai/a/b, ai/a/c\n"
        "\n"
        "## Large pages (2)\n"
        "\n"
        "- **ai/d** (~5200 tokens, not checked yet)\n"
        "- **ai/a** (~4100 tokens, checked at 12 chats)\n"
        "\n"
        "## Pages behind (3)\n"
        "\n"
        "- **web/e**: 3 chats not yet on the page\n"
        "- **ai/a**: 2 chats not yet on the page\n"
        "- … and 1 more\n"
        "\n"
        "## Page problems (3)\n"
        "\n"
        "- _meta/pages/ai/d.json: not valid JSON (char 1); the page is rebuilt\n"
        "- chats/x.md: the file name does not fit chats/<year>/<name>.md; it is left out of "
        "the pages\n"
        "- see_also 'x' of 'ai/a': no page for this topic\n"
    )


# --- a wiki that takes no chats: its folders are the outline ---

@pytest.fixture
def folders():
    """The pages of a wiki people write: one at the top, kitchen with a page and two folders
    (one two levels down), a README.md a person wrote in kitchen/drinks."""
    sourdough = replace(human_page("kitchen/weizensauerteig.md", "Weizensauerteig", "kitchen",
                                   updated="2026-06-27"), description="für Baguettes [und] Brot")
    return listed([
        human_page("about.md", "About", updated="2026-01-05"),
        sourdough,
        human_page("kitchen/bread/feinbrot.md", "Feinbrot", "kitchen", updated="2026-06-26"),
        human_page("kitchen/drinks/README.md", "Getränke", "kitchen"),
        human_page("kitchen/drinks/zombie.md", "Zombie", "kitchen"),
        human_page("notes/2026/q1/plan.md", "Plan", "notes", author="agent:hermes"),
    ], {})


def test_every_folder_gets_a_readme_of_its_pages_and_its_folders(folders):
    """One loop: a folder's README.md lists the pages that lie in it, by path, each with its
    description, then its folders, each linked to its README.md. A folder that holds only
    folders gets one too. A README.md is never listed in its own folder."""
    readmes = render_folder_readmes("facts", folders, DE)
    assert sorted(readmes) == ["README.md", "kitchen/README.md", "kitchen/bread/README.md",
                               "kitchen/drinks/README.md", "notes/2026/README.md",
                               "notes/2026/q1/README.md", "notes/README.md"]
    assert readmes["kitchen/README.md"] == (
        '---\nauthor: "spine"\n---\n\n# kitchen\n\n'
        "- [Weizensauerteig](weizensauerteig.md) — für Baguettes \\[und\\] Brot\n"
        "- [bread/](bread/README.md)\n"
        "- [drinks/](drinks/README.md)\n")
    assert readmes["kitchen/drinks/README.md"].endswith(
        "# kitchen/drinks\n\n- [Zombie](zombie.md)\n")
    assert readmes["notes/README.md"].endswith("# notes\n\n- [2026/](2026/README.md)\n")
    assert readmes["notes/2026/q1/README.md"].endswith(
        "# notes/2026/q1\n\n- [Plan](plan.md) · agent:hermes\n")


def test_the_readme_at_the_top_leads_to_the_index_and_the_schema(folders):
    """The top README.md is the same list, without a head (Spine's by its path), below the
    links to INDEX.md and SCHEMA.md."""
    assert render_folder_readmes("facts", folders, DE)["README.md"] == (
        "# facts\n\n→ [Alle Seiten](INDEX.md) · [SCHEMA.md](SCHEMA.md)\n\n"
        "- [About](about.md)\n"
        "- [kitchen/](kitchen/README.md)\n"
        "- [notes/](notes/README.md)\n")
    assert render_folder_readmes("facts", [], EN) == {
        "README.md": "# facts\n\n→ [All pages](INDEX.md) · [SCHEMA.md](SCHEMA.md)\n\n- none\n"}


def test_the_index_of_a_wiki_without_chats_lists_every_page_by_its_folder(folders):
    """INDEX.md, where an AI starts: every page once, with its description and the date of its
    last review, as the index of a wiki with chats shows its topic pages. The pages at the top
    first, then a section per folder there, a folder below it named and its pages indented.
    The head line has the newest date and the number of pages."""
    assert render_folder_index(folders, DE) == (
        "# Alle Seiten\n\nStand 27.06.2026 · 6 Seiten\n\n"
        "- [About](about.md) · 05.01.2026\n\n"
        "## kitchen\n\n"
        "- [Weizensauerteig](kitchen/weizensauerteig.md) — für Baguettes \\[und\\] Brot"
        " · 27.06.2026\n"
        "- bread/\n"
        "  - [Feinbrot](kitchen/bread/feinbrot.md) · 26.06.2026\n"
        "- drinks/\n"
        "  - [Getränke](kitchen/drinks/README.md)\n"
        "  - [Zombie](kitchen/drinks/zombie.md)\n\n"
        "## notes\n\n"
        "- 2026/\n"
        "  - q1/\n"
        "    - [Plan](notes/2026/q1/plan.md) · agent:hermes\n")


def test_the_index_of_an_empty_wiki_without_chats():
    assert render_folder_index([], EN) == "# All pages\n\n0 pages\n"


def test_listed_takes_the_topic_pages_spine_wrote_along():
    """A page the LLM wrote from agent pages lies in a folder like any other: listed by its
    title and description, a page that does not exist is not."""
    pages = {"homelab": replace(tag_status("homelab", "homelab/homelab-bbbbbb.md",
                                           title="Homelab", regenerated="2026-05-03"),
                                description="Hosts und Ports"),
             "garden": replace(tag_status("garden", "garden/garden-cccccc.md"), linkable=False)}
    hosts = human_page("homelab/hosts.md", "Hosts", "homelab")
    assert listed([hosts], pages) == [
        Listed("homelab/homelab-bbbbbb.md", "Homelab", "Hosts und Ports"),
        Listed("homelab/hosts.md", "Hosts")]
