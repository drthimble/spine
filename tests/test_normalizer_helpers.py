# tests/test_normalizer_helpers.py
import json

import pytest

from pathlib import Path

from spine.normalizer.base import (first_json_line, json_lines, nearest_anchor, source_file,
                                   ts_fields, walk_tree)
from spine.normalizer.perplexity import (PerplexityNormalizer, _extract_citations,
                              _inline_citations, _clean_decoration)
from spine.schema import NormalizationError

LOGO = '<img src="https://r2cdn.perplexity.ai/pplx-full-logo-primary-dark%402x.png"/>'

def test_detect_true_for_perplexity(tmp_path):
    assert PerplexityNormalizer().detect(tmp_path / "x.md", LOGO + "\n# Frage?")

def test_detect_false_for_other():
    assert not PerplexityNormalizer().detect(None, "# Some other markdown\nbody")

def test_extract_citations_parses_definitions():
    text = "body[^1_1]\n\n[^1_1]: https://a.example\n[^1_2]: https://b.example\n"
    cites = _extract_citations(text)
    assert cites == {"1_1": "https://a.example", "1_2": "https://b.example"}

def test_cite_def_with_space_in_url():
    text = "Fakt[^1_3].\n\n[^1_3]: https://ex.example/a b.pdf\n"
    cites = _extract_citations(text)
    assert cites == {"1_3": "https://ex.example/a b.pdf"}
    clean = _clean_decoration(text)
    assert "[^1_3]:" not in clean
    out, used = _inline_citations(clean, cites)
    assert out.strip() == "Fakt[3](<https://ex.example/a b.pdf>)."
    assert used == {"1_3": "https://ex.example/a b.pdf"}

def test_inline_link_with_space_in_url_uses_angle_brackets():
    # CommonMark renders a destination with a space only inside <...>; other URLs stay bare
    cites = {"1_1": "https://a.example/x", "1_2": "https://b.example/a b.pdf"}
    out, used = _inline_citations("Eins[^1_1] zwei[^1_2].", cites)
    assert out == "Eins[1](https://a.example/x) zwei[2](<https://b.example/a b.pdf>)."
    assert used == cites

def test_cite_def_trailing_spaces_not_in_url():
    assert _extract_citations("[^1_1]: https://a.example/x  \t\n") == {"1_1": "https://a.example/x"}

def test_footnote_line_without_url_is_kept():
    # a line that only looks like a footnote but is not a citation definition stays text
    text = "[^1_1]:\n[^note]: eine Anmerkung\nweiter\n"
    assert _extract_citations(text) == {}
    assert _clean_decoration(text) == text

def test_whitespace_only_footnote_is_no_definition():
    # blanks after the colon are no URL: the line stays text, the marker gets no link
    text = "Fakt[^1_1].\n\n[^1_1]:  \t\n"
    assert _extract_citations(text) == {}
    assert _clean_decoration(text) == text
    out, used = _inline_citations(text, {})
    assert out.startswith("Fakt.") and used == {}

def test_inline_citations_replaces_markers_with_links():
    cites = {"1_1": "https://a.example", "1_3": "https://c.example"}
    out, used = _inline_citations("Fakt[^1_1] und mehr[^1_3].", cites)
    assert out == "Fakt[1](https://a.example) und mehr[3](https://c.example)."
    assert used == {"1_1": "https://a.example", "1_3": "https://c.example"}

def test_inline_drops_unknown_marker():
    out, used = _inline_citations("Fakt[^9_9].", {})
    assert out == "Fakt."
    assert used == {}

def test_clean_decoration_strips_logo_div_and_hidden_span():
    text = (LOGO + '\nHallo\n<span style="display:none">[^1_5]</span>\n'
            '<div align="center">⁂</div>\n')
    assert "r2cdn.perplexity.ai" not in _clean_decoration(text)
    assert "display:none" not in _clean_decoration(text)
    assert "⁂" not in _clean_decoration(text)
    assert "Hallo" in _clean_decoration(text)


@pytest.mark.parametrize("text, expected", [("", None), ("\n\n{\"a\": 1}\n{\"b\": 2}", {"a": 1}),
                                            ("[1]", None), ("{bad", None), ("  \n{}", {})])
def test_first_json_line(text, expected):
    assert first_json_line(text) == expected


def test_json_lines_numbers_non_blank_lines_and_marks_non_objects():
    text = '{"a": 1}\n\n  [1]\n{bad\n null \n{"b": 2}\n'
    assert list(json_lines(text)) == [(1, {"a": 1}), (3, None), (4, None), (5, None),
                                      (6, {"b": 2})]


@pytest.mark.parametrize("sep", ["\u2028", "\u2029", "\x85"])
def test_json_lines_splits_only_at_newline(sep):
    # JSON allows these characters raw inside a string (control characters it escapes);
    # str.splitlines() broke a line at them and lost whole Claude Code records that quoted
    # such a character (2026-11-26).
    line = json.dumps({"t": f"a{sep}b"}, ensure_ascii=False)
    assert sep in line
    assert list(json_lines(line + "\r\n" + '{"n": 2}\n')) == [(1, {"t": f"a{sep}b"}),
                                                            (2, {"n": 2})]


def test_source_file_is_the_name_or_empty():
    assert source_file(Path("/x/y/session.jsonl")) == "session.jsonl"
    assert source_file(None) == ""


@pytest.mark.parametrize("ts, expected", [
    ("2026-01-01T00:00:00Z", ("2026-01-01T00:00:00Z", "original")),
    ("", (None, "ingest")), (None, (None, "ingest")), (1700000000, (None, "ingest"))])
def test_ts_fields(ts, expected):
    assert ts_fields(ts) == expected


def _walk(nodes):
    """walk_tree over (id, parent, sort) triples; returns the ids in walk order."""
    return [n[0] for n in walk_tree(nodes, lambda n: n[0], lambda n: n[1], lambda n: n[2])]


def test_walk_tree_is_pre_order_with_siblings_sorted():
    # input order deliberately not the walk order
    nodes = [("b2", "r", 2), ("a", None, 0), ("b1", "r", 1), ("c", "b1", 0), ("r", None, 0),
             ("r2", None, 5)]
    assert _walk(nodes) == ["a", "r", "b1", "c", "b2", "r2"]


def test_walk_tree_ties_keep_the_input_order():
    nodes = [("r", None, 0), ("y", "r", 1), ("x", "r", 1), ("z", "r", 0)]
    assert _walk(nodes) == ["r", "z", "y", "x"]


def test_walk_tree_deep_chain_does_not_overflow():
    nodes = [("0", None, 0)] + [(str(i), str(i - 1), 0) for i in range(1, 5000)]
    assert _walk(nodes) == [str(i) for i in range(5000)]


@pytest.mark.parametrize("nodes, n", [
    ([("r", None, 0), ("a", "b", 0), ("b", "a", 0), ("c", "a", 0)], 3),   # a cycle and below it
    ([("r", None, 0), ("a", "a", 0)], 1),                                 # its own parent
    ([("r", None, 0), ("a", "gone", 0)], 1),                              # a missing parent
])
def test_walk_tree_rejects_nodes_no_root_reaches(nodes, n):
    with pytest.raises(NormalizationError, match=f"^nodes that no root reaches: {n} "):
        _walk(nodes)


def test_walk_tree_rejects_a_missing_or_repeated_id():
    with pytest.raises(NormalizationError, match="^nodes without an id: 1$"):
        _walk([("r", None, 0), (None, "r", 0)])
    with pytest.raises(NormalizationError, match="^nodes that repeat another node's id: 1$"):
        _walk([("r", None, 0), ("a", "r", 0), ("a", "r", 1)])


def test_nearest_anchor_skips_unanchored_ancestors_and_ends_at_a_root():
    parents = {"c": "b", "b": "a", "a": None}
    assert nearest_anchor("c", parents.get, {"a": "K-a"}) == "K-a"
    assert nearest_anchor("c", parents.get, {"a": "K-a", "c": "K-c"}) == "K-c"
    assert nearest_anchor("c", parents.get, {}) is None
    assert nearest_anchor(None, parents.get, {"a": "K-a"}) is None
    assert nearest_anchor(7, parents.get, {"a": "K-a"}) is None          # not a string id


def test_nearest_anchor_ends_in_a_cycle():
    parents = {"x": "y", "y": "x"}
    assert nearest_anchor("x", parents.get, {}) is None
