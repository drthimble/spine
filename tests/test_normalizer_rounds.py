# tests/test_normalizer_rounds.py
from spine.normalizer.perplexity import _split_rounds, _round_heading

def test_split_rounds_on_top_level_hr():
    text = "# Q1\nA1\n---\n# Q2\nA2\n"
    rounds = _split_rounds(text)
    assert len(rounds) == 2
    assert rounds[0].strip().startswith("# Q1")
    assert rounds[1].strip().startswith("# Q2")

def test_split_merges_part_without_heading_back():
    # a stray '---' inside an answer must not create a heading-less round
    text = "# Q1\nA1 part one\n---\nA1 part two\n"
    rounds = _split_rounds(text)
    assert len(rounds) == 1
    assert "part two" in rounds[0]

def test_round_heading_detects_level_and_text():
    assert _round_heading("# Wie geht das?\nbody") == (1, "Wie geht das?")
    assert _round_heading("## Topic Title\nbody") == (2, "Topic Title")
    assert _round_heading("no heading here") == (0, "")
