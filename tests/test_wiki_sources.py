"""The sources a topic page is made of besides chats: the human and agent pages of the whole
repo, Spine's topic pages found by their front matter, tags as people type them, and the links
of a page (spine/wiki/sources.py, spine/wiki/records.py)."""
import re

import pytest

from spine.wiki.chatfile import body_of, fingerprint
from spine.wiki.records import PAGE_REF, PageRecord, page_path_of, page_ref
from spine.wiki.repo import LINKED_FILE
from spine.wiki.sources import (
    NOT_HERE,
    broken_links,
    page_topics_of,
    read_ignore,
    scan_pages,
    tagged,
    usable_page_path,
)
from spine.wiki.topics import TopicsFile, parse_topics

NO_TOPICS = TopicsFile({})


def _put(repo, path: str, text: str) -> None:
    file = repo / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")


def _page(path: str = "homelab/ports.md", *, tags=(), body: str = "") -> PageRecord:
    return PageRecord(path=path, kind="human", author="tcgoellnitz", title="T", description="",
                      updated=None, tags=tuple(tags), body=body, body_fp="fp")


CHAT = ('---\nauthor: "spine:tcgoellnitz"\nchat_id: "claude:a"\nchat_date: "2026-07-14"\n'
        'content_fingerprint: "fp"\ntopics: ["ai/x"]\n---\n\nbody\n')


def test_scan_pages_sorts_by_author(tmp_path):
    repo = tmp_path
    _put(repo, "homelab/ports.md",
         '---\nauthor: "tcgoellnitz"\ntitle: "Ports"\ndescription: "Who listens where"\n'
         'updated: 2026-11-30\ntags: ["homelab"]\n---\n\n# Heading\n\nPort 80.\n')
    _put(repo, "notes/fix.md", '---\nauthor: "agent:claude"\n---\n\n# The fix\n')
    _put(repo, "homelab/homelab-1a2b3c.md",
         '---\nauthor: "spine"\ntopic_id: "homelab"\n---\n\n# Homelab\n')
    _put(repo, "chats/2026/a-1.md", CHAT)
    _put(repo, "chats/2026/b-2.md",
         '---\nauthor: "tcgoellnitz"\nchat_date: "2026-07-14"\n---\n\n# Adopted\n')
    _put(repo, "chats/2026/README.md", "# 2026\n")
    _put(repo, "README.md", "# Wiki\n")
    _put(repo, "INDEX.md", "# Index\n")
    _put(repo, "_templates/fact.md", '---\nauthor: "x"\n---\n')
    _put(repo, "skill/s.md", '---\nauthor: "x"\n---\n')
    _put(repo, "loose.md", "Just text.\n")
    scan = scan_pages(repo, ("skill/**",))
    assert set(scan.pages) == {"chats/2026/b-2.md", "homelab/ports.md", "loose.md",
                               "notes/fix.md"}
    assert scan.spine == {"homelab": ("homelab/homelab-1a2b3c.md",)}
    assert scan.without_author == ("loose.md",)
    assert scan.unreadable == ()
    assert scan.pages["notes/fix.md"].kind == "agent"
    assert scan.pages["notes/fix.md"].title == "The fix"
    assert scan.pages["loose.md"].title == "loose"
    assert scan.pages["loose.md"].author is None
    ports = scan.pages["homelab/ports.md"]
    assert (ports.kind, ports.author, ports.title, ports.description, ports.updated,
            ports.tags) == ("human", "tcgoellnitz", "Ports", "Who listens where", "2026-11-30",
                            ("homelab",))
    assert ports.body == "\n# Heading\n\nPort 80.\n"
    assert ports.body_fp == fingerprint(body_of((repo / "homelab/ports.md").read_text()))
    assert ports.ref == "@homelab/ports.md"


def test_scan_pages_reads_what_people_write(tmp_path):
    # A date that is none, tags that are no list, a list with other things than strings, a
    # title that is no string: all read without a finding.
    _put(tmp_path, "a.md", '---\nauthor: "x"\nupdated: "soon"\ntags: "homelab"\ntitle: 5\n'
                           '---\n\n```\n# not this\n```\n# This\n')
    _put(tmp_path, "b.md", '---\nauthor: "x"\ntags: ["ok", 3]\n---\n')
    _put(tmp_path, "c.md", '---\ntitle: "C"\n---\n')
    scan = scan_pages(tmp_path, ())
    assert (scan.pages["a.md"].updated, scan.pages["a.md"].tags,
            scan.pages["a.md"].title) == (None, (), "This")
    assert scan.pages["b.md"].tags == ("ok",)
    assert scan.without_author == ("c.md",)
    assert scan.pages["c.md"].kind == "human"
    assert read_ignore(tmp_path) == ()


def test_scan_pages_unreadable(tmp_path):
    _put(tmp_path, "broken.md", "---\nno key value here\n---\n")
    _put(tmp_path, "topic.md", '---\nauthor: "spine"\n---\n\n# A topic page without id\n')
    _put(tmp_path, "bad-id.md", '---\nauthor: "spine"\ntopic_id: "Not A Path?"\n---\n')
    (tmp_path / "binary.md").write_bytes(b"---\nauthor: \xff\n---\n")
    outside = tmp_path.parent / f"{tmp_path.name}-outside.md"
    outside.write_text('---\nauthor: "x"\n---\n', encoding="utf-8")
    (tmp_path / "linked.md").symlink_to(outside)
    scan = scan_pages(tmp_path, ())
    assert [path for path, _ in scan.unreadable] == [
        "bad-id.md", "binary.md", "broken.md", "linked.md", "topic.md"]
    assert dict(scan.unreadable)["linked.md"] == LINKED_FILE
    assert scan.pages == {} and scan.spine == {} and scan.without_author == ()


def test_scan_pages_leaves_spines_chat_files_to_scan_chats(tmp_path):
    # A chat file Spine cannot read is scan_chats' finding, not a page or a second finding.
    _put(tmp_path, "chats/2026/broken.md", "---\nno key value\n---\n")
    _put(tmp_path, "chats/2026/bare.md", "# no front matter\n")
    _put(tmp_path, "chats/2026/strict.md", '---\nauthor: "spine:x"\n---\n')
    _put(tmp_path, "chats/README.md", "# Chats by hand\n")
    scan = scan_pages(tmp_path, ())
    assert set(scan.pages) == {"chats/README.md"}
    assert scan.unreadable == ()


def test_read_ignore(tmp_path):
    (tmp_path / "wiki-schema.toml").write_text('base = 2\nignore = ["skill/**", "x.md"]\n',
                                               encoding="utf-8")
    assert read_ignore(tmp_path) == ("skill/**", "x.md")
    (tmp_path / "wiki-schema.toml").write_text("ignore = [1]\n", encoding="utf-8")
    assert read_ignore(tmp_path) == ()
    (tmp_path / "wiki-schema.toml").write_text("not toml [", encoding="utf-8")
    assert read_ignore(tmp_path) == ()


def test_page_ref_roundtrip():
    ref = page_ref("kitchen/Mains Ö.md")
    assert re.fullmatch(PAGE_REF, ref)
    assert page_path_of(ref) == "kitchen/Mains Ö.md"
    assert page_ref("homelab/ports.md") == "@homelab/ports.md"


def test_tags_like_people_type_them():
    page = _page(tags=["Homelab", "homelab/Backup Mac", "kitchen/", "a/b?"])
    assert page_topics_of(page, NO_TOPICS) == (("homelab", "homelab/backup-mac", "kitchen"),
                                               ("a/b?",))
    assert page_topics_of(_page(tags=()), NO_TOPICS) == ((), ())
    topics = parse_topics('[topics."homelab/backup"]\naliases = ["homelab/backup-old"]\n')
    assert page_topics_of(_page(tags=["homelab/backup-old"]), topics) == (
        ("homelab/backup",), ())


def test_tags_that_are_no_list_give_no_topics(tmp_path):
    """A `tags` that is no list gives no topics and is named, so review.md can show it; an
    empty `tags:` is no tags and not named."""
    _put(tmp_path, "a.md", '---\nauthor: "x"\ntags: "homelab"\n---\n')
    _put(tmp_path, "b.md", '---\nauthor: "x"\ntags:\n---\n')
    _put(tmp_path, "c.md", '---\nauthor: "x"\ntags: []\n---\n')
    scan = scan_pages(tmp_path, ())
    assert page_topics_of(scan.pages["a.md"], NO_TOPICS) == ((), ())
    assert scan.tags_no_list == (("a.md", "homelab"),)
    assert scan.pages["b.md"].tags == scan.pages["c.md"].tags == ()


def test_tagged():
    a = _page("a.md", tags=["homelab", "Homelab", "x?"])
    b = _page("b/b.md", tags=["homelab/backup"])
    c = _page("c.md")
    by_topic, invalid = tagged({"b/b.md": b, "a.md": a, "c.md": c}, NO_TOPICS)
    assert by_topic == {"homelab": {"@a.md": a}, "homelab/backup": {"@b/b.md": b}}
    assert invalid == [("a.md", "x?")]


def test_broken_links():
    body = ("[a](ports.md) [b](fehlt.md) [c](../../raus.md) [d](https://x.y) [e](#abschnitt)\n"
            "`[f](code.md)`\n[g](/homelab/ports.md#top)\n")
    page = _page("homelab/ports.md", body=body)
    assert broken_links(page, lambda path: path == "homelab/ports.md") == [
        "fehlt.md", "../../raus.md"]


def test_block_list_tags_put_a_page_on_its_topics(tmp_path):
    # Tags as people type them in YAML: one `- item` line each, any indentation.
    _put(tmp_path, "homelab/ports.md", '---\nauthor: "tcgoellnitz"\ntags:\n  - homelab\n'
                                       '  - "homelab/Backup Mac"\ntitle: "Ports"\n---\n')
    _put(tmp_path, "notes/fix.md", '---\nauthor: "agent:claude"\ntags:\n- kitchen\r\n---\n')
    scan = scan_pages(tmp_path, ())
    assert scan.unreadable == ()
    assert scan.pages["homelab/ports.md"].tags == ("homelab", "homelab/Backup Mac")
    assert scan.pages["homelab/ports.md"].title == "Ports"
    assert scan.pages["notes/fix.md"].kind == "agent"
    by_topic, invalid = tagged(scan.pages, NO_TOPICS)
    assert {topic: set(pages) for topic, pages in by_topic.items()} == {
        "homelab": {"@homelab/ports.md"}, "homelab/backup-mac": {"@homelab/ports.md"},
        "kitchen": {"@notes/fix.md"}}
    assert invalid == []


def test_a_multi_line_scalar_stays_unreadable(tmp_path):
    _put(tmp_path, "a.md", '---\nauthor: "tcgoellnitz"\ndescription: >\n  Two lines\n'
                           '  of text\n---\n')
    scan = scan_pages(tmp_path, ())
    assert scan.unreadable == (("a.md", "line 4: 'Two lines' is not key: value"),)
    assert scan.pages == {}


def test_a_linked_folder_in_an_ignored_area_is_not_named(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "s.md").write_text('---\nauthor: "x"\n---\n', encoding="utf-8")
    repo = tmp_path / "wiki"
    repo.mkdir()
    (repo / "skill").symlink_to(outside, target_is_directory=True)
    (repo / "notes").symlink_to(outside, target_is_directory=True)
    scan = scan_pages(repo, ("skill/**",))
    assert scan.unreadable == (("notes", LINKED_FILE),)


def test_a_chat_file_outside_chats_is_named(tmp_path):
    _put(tmp_path, "homelab/old-chat.md", CHAT)
    scan = scan_pages(tmp_path, ())
    assert scan.unreadable == (("homelab/old-chat.md", "chat file outside chats/"),)
    assert scan.pages == {}


def test_a_topic_page_where_none_may_lie_is_no_page_of_its_topic(tmp_path):
    """A topic page below chats/ (any letter case) or as a fixed file's name in another letter
    case is not its topic's page: it is named as unreadable, its topic goes on as if it were not
    there."""
    topic = '---\nauthor: "spine"\ntopic_id: "kitchen"\n---\n\n# Kitchen\n'
    _put(tmp_path, "chats/2026/kitchen.md", topic)
    _put(tmp_path, "Chats/old/kitchen.md", topic)
    _put(tmp_path, "readme.md", topic)
    _put(tmp_path, "kitchen/kitchen-aaaaaa.md", topic)
    scan = scan_pages(tmp_path, ())
    assert scan.spine == {"kitchen": ("kitchen/kitchen-aaaaaa.md",)}
    # Chats/ is chats/ on a file system that ignores letter case.
    assert {(path.casefold(), reason) for path, reason in scan.unreadable} == {
        (path, NOT_HERE) for path in ("chats/2026/kitchen.md", "chats/old/kitchen.md",
                                      "readme.md")}
    assert scan.pages == {}


@pytest.mark.parametrize("name", ["kitchen/kit\tchen.md", "kitchen/kit\\chen.md"])
def test_a_topic_page_whose_name_another_system_cannot_hold_is_no_page_of_its_topic(
        tmp_path, name):
    """A control character or a backslash in the name of a topic page: named as unreadable, as
    a page below chats/ is."""
    _put(tmp_path, name, '---\nauthor: "spine"\ntopic_id: "kitchen"\n---\n\n# Kitchen\n')
    scan = scan_pages(tmp_path, ())
    assert (scan.spine, scan.unreadable) == ({}, ((name, NOT_HERE),))


def test_usable_page_path():
    assert usable_page_path("kitchen/kitchen-aaaaaa.md")
    assert usable_page_path("kitchen/README.md")
    assert usable_page_path("chats-aaaaaa.md")
    for page in ("chats/2026/a.md", "CHATS/a.md", ".git/a.md", "a/.Git/b.md", "README.md",
                 "Index.md", "schema.md", "_meta/a.md", "a/_x/b.md", "a\x00.md", "a\x85.md",
                 "a/../b.md", "/a.md", "a.txt"):
        assert not usable_page_path(page), page


def test_usable_page_path_refuses_what_leaves_the_repo_on_windows():
    """_meta/paths.toml is shared: a member may push any path. Windows takes a backslash as a
    separator and a drive as an absolute path, so such a page would lie outside the repo there;
    it is refused on every system. A colon further on names no drive."""
    for page in ("..\\..\\x.md", "a\\b.md", "C:/Users/x/a.md", "c:a.md"):
        assert not usable_page_path(page), page
    assert usable_page_path("kitchen/a: b.md")


def test_scan_pages_knows_the_folder_readmes_spine_wrote(tmp_path):
    """A README.md whose head says `author: spine` and names no topic is Spine's list of its
    folder (report.render_folder_readmes): no page, and not unreadable. One a person wrote, or
    one without a head, is a human page; a topic page a person named README.md stays one."""
    repo = tmp_path
    _put(repo, "kitchen/README.md", '---\nauthor: "spine"\n---\n\n# kitchen\n')
    _put(repo, "garden/README.md", '---\nauthor: "tcgoellnitz"\n---\n\n# Garden\n')
    _put(repo, "notes/README.md", "# Notes\n")
    _put(repo, "homelab/README.md",
         '---\nauthor: "spine"\ntopic_id: "homelab"\n---\n\n# Homelab\n')
    _put(repo, "kitchen/odd.md", '---\nauthor: "spine"\n---\n\n# Odd\n')
    scan = scan_pages(repo, ())
    assert scan.indexes == ("kitchen/README.md",)
    assert set(scan.pages) == {"garden/README.md", "notes/README.md"}
    assert scan.spine == {"homelab": ("homelab/README.md",)}
    assert scan.unreadable == (("kitchen/odd.md", "topic_id: None is no topic path"),)
