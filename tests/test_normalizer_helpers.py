# tests/test_normalizer_helpers.py
import pytest

from spine.normalizer.base import first_json_line
from spine.normalizer.perplexity import (PerplexityNormalizer, _extract_citations,
                              _inline_citations, _clean_decoration)

LOGO = '<img src="https://r2cdn.perplexity.ai/pplx-full-logo-primary-dark%402x.png"/>'

def test_detect_true_for_perplexity(tmp_path):
    assert PerplexityNormalizer().detect(tmp_path / "x.md", LOGO + "\n# Frage?")

def test_detect_false_for_other():
    assert not PerplexityNormalizer().detect(None, "# Some other markdown\nbody")

def test_extract_citations_parses_definitions():
    text = "body[^1_1]\n\n[^1_1]: https://a.example\n[^1_2]: https://b.example\n"
    cites = _extract_citations(text)
    assert cites == {"1_1": "https://a.example", "1_2": "https://b.example"}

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
