from __future__ import annotations

import pytest

from spine.facts.edits import Edit, PageInfo, apply, check_edits, context, page_index


def _write(root, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_page_index_skips_readme_index_and_underscore(tmp_path):
    _write(tmp_path, "README.md", "# Wiki\n")
    _write(tmp_path, "INDEX.md", "# Index\n")
    _write(tmp_path, "_drafts/x.md", "# X\n")
    _write(tmp_path, "a/_b.md", "# B\n")
    _write(tmp_path, "sub/README.md", "# Sub\n")
    _write(tmp_path, "ports.md", "---\ntype: reference\ndescription: Ports\nupdated: 2026-01-01\n"
                                 "---\n\n# Port list\n\n## Grafana\n\ntext\n")
    _write(tmp_path, "hosts/nas.md", "no title here\n")
    _write(tmp_path, "notes.txt", "# no\n")
    got = page_index(tmp_path)
    assert [p.path for p in got] == ["hosts/nas.md", "ports.md"]
    assert got[0] == PageInfo("hosts/nas.md", "nas", "", "", ())
    assert got[1].title == "Port list"
    assert (got[1].type, got[1].description) == ("reference", "Ports")
    assert got[1].headings == ("## Grafana",)


def test_page_index_survives_bad_front_matter(tmp_path):
    _write(tmp_path, "p.md", "---\nnot a pair\n---\n# T\n")
    assert page_index(tmp_path)[0].title == "T"


def test_apply_change_add_and_not_unique():
    assert apply("a\nb\n", "change", "b", "c") == "a\nc\n"
    assert apply("a\nb\n", "add", "a", "x") == "a\nx\nb\n"
    assert apply("b\nb\n", "change", "b", "c") is None
    assert apply("a\n", "change", "zz", "c") is None
    assert apply("a\n", "change", "", "c") is None


def test_apply_add_multiline_crlf_and_last_line():
    assert apply("a\nb", "add", "b", "x\ny") == "a\nb\nx\ny\n"
    assert apply("a\nb\n", "add", "a", "x\ny\n") == "a\nx\ny\nb\n"
    assert apply("a\r\nb\r\n", "add", "a", "x") == "a\r\nx\nb\r\n"
    assert apply("a\nb\n", "add", "", "x") is None


def test_apply_is_exact_no_fuzzy_whitespace():
    assert apply("| 3000 |  Grafana |\n", "change", "| 3000 | Grafana |", "x") is None


def _text() -> str:
    return "one\ntwo\nthree\nfour\n"


def test_check_edits_accepts_valid():
    edits = [Edit("change", (0,), "two", "2", ""), Edit("add", (1,), "four", "5", ""),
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
                        Edit("add", (1,), "three", "y", "")], 2)
    with pytest.raises(ValueError, match="entry 0.*more than once"):
        check_edits(t, [Edit("change", (0,), "one", "1", ""),
                        Edit("change", (0,), "four", "4", "")], 1)
    with pytest.raises(ValueError, match="entry 1 has no edit"):
        check_edits(t, [Edit("change", (0,), "one", "1", "")], 2)
    with pytest.raises(ValueError, match="entry 5.*out of range"):
        check_edits(t, [Edit("change", (5,), "one", "1", "")], 1)
    with pytest.raises(ValueError, match="kind"):
        check_edits(t, [Edit("bogus", (0,), "one", "1", "")], 1)
    with pytest.raises(ValueError, match="old is empty"):
        check_edits(t, [Edit("change", (0,), "", "1", "")], 1)


@pytest.mark.parametrize("kind", ["change", "add"])
def test_check_edits_rejects_a_change_or_add_without_entries(kind):
    """A proposal must carry at least one fact: an edit that names none is invalid."""
    with pytest.raises(ValueError, match=f"edit 1 \\({kind}\\): an edit names at least one "
                                         "entry"):
        check_edits(_text(), [Edit("change", (0,), "one", "1", ""),
                              Edit(kind, (), "two", "2", "")], 1)


def test_check_edits_same_edits_do_not_overlap_anything():
    check_edits(_text(), [Edit("same", (0,), "one", "", ""),
                          Edit("change", (1,), "one", "1", "")], 2)


def test_context_five_lines_each_side():
    text = "".join(f"l{i}\n" for i in range(1, 21))
    got = context(text, "change", "l10", "X", 5)
    assert got[0] == (" ", "l5") and got[-1] == (" ", "l15")
    assert ("-", "l10") in got and ("+", "X") in got
    assert len(got) == 5 + 2 + 5


def test_context_add_and_none():
    got = context("a\nb\nc\n", "add", "b", "x")
    assert got == [(" ", "a"), (" ", "b"), ("+", "x"), (" ", "c")]
    assert context("a\n", "change", "zz", "x") is None


def test_context_keeps_lines_that_start_with_dashes_or_pluses():
    assert context("a\n--port 1\nb\n", "change", "--port 1", "--port 2") == [
        (" ", "a"), ("-", "--port 1"), ("+", "--port 2"), (" ", "b")]
    assert context("a\n---\nb\n", "change", "---\n", "") == [
        (" ", "a"), ("-", "---"), (" ", "b")]
    assert context("a\nb\n", "add", "a", "++x") == [(" ", "a"), ("+", "++x"), (" ", "b")]
