from __future__ import annotations

import pytest

from spine.facts.edits import (Edit, PageInfo, apply, check_edits, context, fit_old, page_index,
                               pages_for, valid_edits, with_line_ends)
from spine.wiki.pagefile import SCHEMA_MD


def _write(root, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_page_index_skips_spines_files_at_the_top_and_underscore(tmp_path):
    _write(tmp_path, "README.md", "# Wiki\n")
    _write(tmp_path, "INDEX.md", "# Index\n")
    _write(tmp_path, "SCHEMA.md", "# Schema\n")
    _write(tmp_path, "chats/2026/README.md", "# 2026\n")
    _write(tmp_path, "_drafts/x.md", "# X\n")
    _write(tmp_path, "a/_b.md", "# B\n")
    _write(tmp_path, "ports.md", "---\ntemplate: fact\ndescription: Ports\nupdated: 2026-01-01\n"
                                 "---\n\n# Port list\n\n## Grafana\n\ntext\n")
    _write(tmp_path, "hosts/nas.md", "no title here\n")
    _write(tmp_path, "notes.txt", "# no\n")
    got = page_index(tmp_path)
    assert [p.path for p in got] == ["hosts/nas.md", "ports.md"]
    assert got[0] == PageInfo("hosts/nas.md", "nas", "", "", ())
    assert got[1].title == "Port list"
    assert (got[1].template, got[1].description) == ("fact", "Ports")
    assert got[1].headings == ("## Grafana",)


def test_page_index_offers_a_readme_in_a_folder_never_spines_schema(tmp_path):
    """Spine's SCHEMA.md at the top is never a target (a fact there would be overwritten by the
    next run of the wiki sink); a README.md in a folder is a person's page like any other."""
    _write(tmp_path, "SCHEMA.md", SCHEMA_MD.read_text(encoding="utf-8"))
    _write(tmp_path, "README.md", "# x\n")
    _write(tmp_path, "kitchen/kitchen-aaaaaa.md",
           '---\nauthor: "spine"\ntopic_id: "kitchen"\n---\n# Kitchen\n')
    _write(tmp_path, "kitchen/README.md",
           '---\nauthor: "tc"\ntags: ["kitchen"]\n---\n# Kitchen area\n')
    _write(tmp_path, "chats/README.md", "# Chats by hand\n")
    assert [p.path for p in page_index(tmp_path)] == ["chats/README.md", "kitchen/README.md"]


def test_page_index_holds_human_pages_only(tmp_path):
    """The pages scan_pages reads, human ones only: a page whose front matter cannot be read is
    no page (scan_pages names it unreadable), so a fact never goes there."""
    _write(tmp_path, "topic.md", "---\nauthor: spine\ntopic_id: topic\n---\n# Topic\n")
    _write(tmp_path, "chat.md", "---\nauthor: spine:tom\n---\n# Chat\n")
    _write(tmp_path, "agent.md", "---\nauthor: agent:claude\n---\n# Agent\n")
    _write(tmp_path, "human.md", "---\nauthor: Tom\n---\n# Human\n")
    _write(tmp_path, "noauthor.md", "# No author\n")
    _write(tmp_path, "broken.md", "---\nnot a pair\n---\n# Broken\n")
    _write(tmp_path, "_templates/fact.md", "---\ntemplate: fact\n---\n# Fact\n")
    assert [p.path for p in page_index(tmp_path)] == ["human.md", "noauthor.md"]


def test_page_index_human_pages_with_tags(tmp_path):
    """Only human pages, with their tags as written; never a topic page, an agent page, Spine's
    facts files or a file the wiki's `ignore` globs leave out."""
    _write(tmp_path, "wiki-schema.toml", 'ignore = ["skill/**"]\n')
    _write(tmp_path, "homelab/ports.md",
           '---\nauthor: tcgoellnitz\ntags: [homelab]\n---\n# Ports\n\n## Grafana\n')
    _write(tmp_path, "homelab/homelab-aaaaaa.md",
           '---\nauthor: spine\ntopic_id: homelab\ntags: [homelab]\n---\n# Homelab\n')
    _write(tmp_path, "notes/agent.md",
           '---\nauthor: agent:claude\ntags: [homelab]\n---\n# Agent notes\n')
    _write(tmp_path, "_facts/a.json", '{"facts": []}\n')
    _write(tmp_path, "skill/x.md", '---\nauthor: tcgoellnitz\ntags: [homelab]\n---\n# Skill\n')
    (page,) = page_index(tmp_path)
    assert page == PageInfo("homelab/ports.md", "Ports", "", "", ("## Grafana",), ("homelab",))


def test_pages_for():
    """A page matches when the first segment of one of its tags is the first segment of one of
    the fact's tags, both normalised like a label; a page without tags never matches."""
    backup = PageInfo("homelab/backup.md", "Backup", "", "", (), ("Homelab/Backup",))
    bare = PageInfo("misc.md", "Misc", "", "", ())
    kitchen = PageInfo("kitchen/pasta.md", "Pasta", "", "", (), ("Kitchen", "recipes"))
    index = [backup, bare, kitchen]
    assert pages_for(("homelab",), index) == ("homelab/backup.md",)
    assert pages_for(("homelab/backup-mac",), index) == ("homelab/backup.md",)
    assert pages_for(("kitchen",), index) == ("kitchen/pasta.md",)
    assert pages_for(("Home_Lab",), index) == ()
    assert pages_for(("garden",), index) == ()
    assert pages_for(("homelab", "recipes"), index) == ("homelab/backup.md", "kitchen/pasta.md")
    assert pages_for((), index) == ()


def test_page_index_ignores_old_type_key(tmp_path):
    _write(tmp_path, "p.md", "---\ntype: reference\n---\n# P\n")
    assert page_index(tmp_path)[0].template == ""


def test_page_index_leaves_out_linked_pages(tmp_path):
    """A facts wiki is shared: a page that is a symbolic link (or lies in a linked folder) is
    never read, so a link to a file outside the clone cannot reach the LLM."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("# Secret\n\ntoken = abc\n", encoding="utf-8")
    repo = tmp_path / "repo"
    _write(repo, "ports.md", "# Ports\n")
    (repo / "notes.md").symlink_to(outside / "secret.md")
    (repo / "linked").symlink_to(outside, target_is_directory=True)
    assert [p.path for p in page_index(repo)] == ["ports.md"]


def test_page_index_title_and_headings(tmp_path):
    """The title as scan_pages reads it (the front matter's, else the first H1); the headings of
    the body outside code blocks, the first H1 left out."""
    _write(tmp_path, "p.md", "---\ntitle: Front\n---\n# T\n\n```\n# not\n```\n## A\n# B\n")
    (page,) = page_index(tmp_path)
    assert (page.title, page.headings) == ("Front", ("## A", "# B"))


def test_apply_change_and_not_unique():
    assert apply("a\nb\n", "change", "b", "c") == "a\nc\n"
    assert apply("b\nb\n", "change", "b", "c") is None
    assert apply("a\n", "change", "zz", "c") is None
    assert apply("a\n", "change", "", "c") is None


def test_apply_knows_no_other_kind():
    """`change` is the only kind apply knows: an `add` (a proposal stored before it was
    dropped) gives None, the place changed, so confirm puts its facts back for a new match."""
    assert apply("a\nb\n", "add", "a", "x") is None
    assert context("a\nb\n", "add", "a", "x") is None


def test_change_adds_a_row_by_replacing_its_anchor_with_anchor_and_row():
    """Something new goes in as a change: `old` the line it belongs next to, `new` that line
    and the new one. The anchor stays once, nothing is duplicated."""
    page = "# Ports\n\n| Port | Service |\n|------|---------|\n| 3000 | Grafana |\n\nEnd\n"
    after = apply(page, "change", "| 3000 | Grafana |", "| 3000 | Grafana |\n| 3100 | Loki |")
    assert after == ("# Ports\n\n| Port | Service |\n|------|---------|\n| 3000 | Grafana |\n"
                     "| 3100 | Loki |\n\nEnd\n")
    assert after.count("| 3000 | Grafana |") == 1 and after.count("# Ports") == 1


def test_change_adds_a_list_item_on_a_crlf_page_bytes_exact():
    page = "# Hosts\r\n\r\n- nas: 10.0.0.2\r\n- mini: 10.0.0.3\r\n"
    old, new = with_line_ends(page, "- nas: 10.0.0.2", "- nas: 10.0.0.2\n- pi: 10.0.0.4")
    after = apply(page, "change", old, new)
    assert after.encode() == (b"# Hosts\r\n\r\n- nas: 10.0.0.2\r\n- pi: 10.0.0.4\r\n"
                              b"- mini: 10.0.0.3\r\n")
    assert after.count("- nas: 10.0.0.2") == 1
    assert context(page, "change", old, new, lines=1) == [
        (" ", "- nas: 10.0.0.2"), ("+", "- pi: 10.0.0.4"), (" ", "- mini: 10.0.0.3")]


def test_apply_is_exact_no_fuzzy_whitespace():
    assert apply("| 3000 |  Grafana |\n", "change", "| 3000 | Grafana |", "x") is None


def _text() -> str:
    return "one\ntwo\nthree\nfour\n"


def test_check_edits_accepts_valid():
    edits = [Edit("change", (0,), "two", "2", ""), Edit("change", (1,), "four", "four\n5", ""),
             Edit("same", (2,), "", "", "")]
    check_edits(_text(), edits, 3)


def test_check_edits_rejects_overlap_duplicate_missing_and_bad_index():
    t = _text()
    with pytest.raises(ValueError, match="not found"):
        check_edits(t, [Edit("change", (0,), "zzz", "x", "")], 1)
    with pytest.raises(ValueError, match="2 times"):
        check_edits("b\nb\n", [Edit("change", (0,), "b", "x", "")], 1)
    with pytest.raises(ValueError, match="overlap"):
        check_edits(t, [Edit("change", (0,), "two\nthree", "x", ""),
                        Edit("change", (1,), "three", "y", "")], 2)
    with pytest.raises(ValueError, match="entry 0.*more than once"):
        check_edits(t, [Edit("change", (0,), "one", "1", ""),
                        Edit("change", (0,), "four", "4", "")], 1)
    with pytest.raises(ValueError, match="entry 1 has no edit"):
        check_edits(t, [Edit("change", (0,), "one", "1", "")], 2)
    with pytest.raises(ValueError, match="entry 5.*out of range"):
        check_edits(t, [Edit("change", (5,), "one", "1", "")], 1)
    with pytest.raises(ValueError, match="kind"):
        check_edits(t, [Edit("bogus", (0,), "one", "1", "")], 1)
    with pytest.raises(ValueError, match="kind 'add' is none of change, same"):
        check_edits(t, [Edit("add", (0,), "one", "one\n1", "")], 1)
    with pytest.raises(ValueError, match="old is empty"):
        check_edits(t, [Edit("change", (0,), "", "1", "")], 1)


def test_check_edits_not_found_says_old_is_copied_exactly():
    with pytest.raises(ValueError, match="character for character"):
        check_edits(_text(), [Edit("change", (0,), "tw o", "2", "")], 1)


@pytest.mark.parametrize("old", ["type: reference", "---\ntype: reference\n---\n# P",
                                 "reference\n---"])
def test_check_edits_rejects_old_in_the_front_matter(old):
    """An `old` that reaches into the front matter is invalid (a repair round): confirm would
    refuse its proposal anyway."""
    page = "---\ntype: reference\n---\n# P\n\nbody\n"
    with pytest.raises(ValueError, match="edit 0 \\(change\\): old lies in the front matter"):
        check_edits(page, [Edit("change", (0,), old, "x", "")], 1)
    check_edits(page, [Edit("change", (0,), "body", "x", "")], 1)
    check_edits("# P\n\ntype: reference\n", [Edit("change", (0,), "type: reference", "x", "")],
                1)


def test_check_edits_rejects_a_change_without_entries():
    """A proposal must carry at least one fact: an edit that names none is invalid."""
    with pytest.raises(ValueError, match="edit 1 \\(change\\): an edit names at least one "
                                         "entry"):
        check_edits(_text(), [Edit("change", (0,), "one", "1", ""),
                              Edit("change", (), "two", "2", "")], 1)


def test_check_edits_same_edits_do_not_overlap_anything():
    check_edits(_text(), [Edit("same", (0,), "one", "", ""),
                          Edit("change", (1,), "one", "1", "")], 2)


def test_context_five_lines_each_side():
    text = "".join(f"l{i}\n" for i in range(1, 21))
    got = context(text, "change", "l10", "X", 5)
    assert got[0] == (" ", "l5") and got[-1] == (" ", "l15")
    assert ("-", "l10") in got and ("+", "X") in got
    assert len(got) == 5 + 2 + 5


def test_context_marks_the_gap_between_two_places_of_one_edit():
    """One edit whose changes lie far apart (a long anchor) gives two hunks: a ("@", "…") row
    stands between them, so they do not read as one stretch of the page."""
    text = "".join(f"l{i}\n" for i in range(1, 31))
    old = "".join(f"l{i}\n" for i in range(5, 26))
    new = old.replace("l5\n", "X\n").replace("l25\n", "Y\n")
    got = context(text, "change", old, new, 5)
    assert got.count(("@", "…")) == 1
    gap = got.index(("@", "…"))
    assert ("-", "l5") in got[:gap] and ("-", "l25") in got[gap:]
    assert got[gap - 1] == (" ", "l10") and got[gap + 1] == (" ", "l20")
    assert ("@", "…") not in context(text, "change", "l10", "X", 5)     # one place: no gap


def test_context_anchor_kept_and_none():
    got = context("a\nb\nc\n", "change", "b", "b\nx")
    assert got == [(" ", "a"), (" ", "b"), ("+", "x"), (" ", "c")]
    assert context("a\n", "change", "zz", "x") is None


def test_context_keeps_lines_that_start_with_dashes_or_pluses():
    assert context("a\n--port 1\nb\n", "change", "--port 1", "--port 2") == [
        (" ", "a"), ("-", "--port 1"), ("+", "--port 2"), (" ", "b")]
    assert context("a\n---\nb\n", "change", "---\n", "") == [
        (" ", "a"), ("-", "---"), (" ", "b")]
    assert context("a\nb\n", "change", "a", "a\n++x") == [(" ", "a"), ("+", "++x"), (" ", "b")]


def test_with_line_ends_maps_old_and_new_to_crlf_on_a_crlf_page():
    crlf = "a\r\nb\r\nc\r\n"
    assert with_line_ends("a\nb\n", "a\nb", "x\ny") == ("a\nb", "x\ny")
    assert with_line_ends(crlf, "a\nb", "x\ny") == ("a\r\nb", "x\r\ny")
    assert with_line_ends(crlf, "a\r\nb", "x") == ("a\r\nb", "x")
    assert with_line_ends(crlf, "a", "a\nx\ny\n") == ("a", "a\r\nx\r\ny\r\n")
    old, new = with_line_ends(crlf, "a\nb", "x\ny")
    assert apply(crlf, "change", old, new) == "x\r\ny\r\nc\r\n"
    old, new = with_line_ends(crlf, "a", "a\nx\ny")
    assert apply(crlf, "change", old, new) == "a\r\nx\r\ny\r\nb\r\nc\r\n"
    assert context(crlf, "change", old, new, lines=1) == [(" ", "a"), ("+", "x"), ("+", "y"),
                                                          (" ", "b")]
    # Mixed line ends: an old across a bare LF matches nothing.
    old, new = with_line_ends("a\nb\r\n", "a\nb", "x")
    assert apply("a\nb\r\n", "change", old, new) is None


def test_change_at_a_crlf_last_line_without_line_end():
    old, new = with_line_ends("a\r\nb", "b", "b\nx")
    assert apply("a\r\nb", "change", old, new) == "a\r\nb\r\nx"


TABLE = ("### Dev\n\n| Port | Service |\n|------|---------|\n|      |         |  \n\n## Next\n")


def test_fit_old_takes_the_page_text_when_only_spaces_at_line_ends_differ():
    """The LLM moved the two spaces at the end of the empty row onto the line above (a real
    case): old is not in the page as written, but exactly once when spaces and tabs at line
    ends are ignored; the edit then takes the page's own text as old, nothing else changes."""
    wrong = "| Port | Service |\n|------|---------|  "
    got = fit_old(TABLE, Edit("change", (0,), wrong, "x", "r"))
    assert got == Edit("change", (0,), "| Port | Service |\n|------|---------|", "x", "r")
    check_edits(TABLE, [fit_old(TABLE, Edit("change", (0,), wrong, "x", "r"))], 1)


def test_fit_old_leaves_everything_else_alone():
    exact = Edit("change", (0,), "| Port | Service |", "x", "r")
    assert fit_old(TABLE, exact) is exact
    same = Edit("same", (0,), "", "", "r")
    assert fit_old(TABLE, same) is same
    # Not a line end: a space inside a line is text, never ignored.
    inner = Edit("change", (0,), "| Port |  Service |", "x", "r")
    assert fit_old(TABLE, inner) is inner
    assert fit_old("foo bar\n", Edit("change", (0,), "foo ", "x", "r")).old == "foo "
    # Twice when loosened: left as it is, check_edits says why.
    twice = "a  \nb\na\nb\n"
    assert fit_old(twice, Edit("change", (0,), "a\nb ", "x", "r")).old == "a\nb "
    # Leading spaces are text as well.
    assert fit_old(TABLE, Edit("change", (0,), " ## Next", "x", "r")).old == " ## Next"


def test_valid_edits_keeps_the_good_ones_and_says_why_the_others_go():
    text = "# P\n\n| a | 1 |\n| b | 2 |\n| c | 3 |\n"
    edits = [Edit("change", (0,), "| a | 1 |", "| a | 9 |", "r"),
             Edit("change", (1,), "| nowhere |", "x", "r"),
             Edit("change", (2,), "| a | 1 |\n| b | 2 |", "y", "r"),    # overlaps edit 0
             Edit("change", (0, 3), "| c | 3 |", "z", "r"),               # entry 0 again
             Edit("same", (4,), "", "", "r"),
             Edit("change", (5,), "| b | 2 |", "| b | 8 |", "r")]
    kept, dropped = valid_edits(text, edits, 7)
    assert kept == [edits[0], edits[4], edits[5]]
    assert [reason.split(":")[0] for reason in dropped] == [
        "edit 1 (change)", "edits 0 and 2 overlap in the page text", "edit 3"]
