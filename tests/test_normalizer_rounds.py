# tests/test_normalizer_rounds.py
from pathlib import Path

from spine.normalizer.perplexity import PerplexityNormalizer, _round_heading, _split_rounds

LOGO = ('<img src="https://r2cdn.perplexity.ai/pplx-full-logo-primary-dark%402x.png" '
        'style="height:64px;margin-right:32px"/>\n\n')
STAR = '\n<div align="center">⁂</div>\n\n'
FIX = Path(__file__).parent / "fixtures" / "perplexity"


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


# --- an answer's own sections ('---' + heading) stay in the answer; ⁂ ends a round -----------

def _events(text):
    return list(PerplexityNormalizer().parse(None, text))


def test_section_after_hr_stays_in_answer():
    text = (LOGO + "# Is this setup safe?\n\nMostly yes.\n\n---\n\n## Security\n\n"
            "Keep the port closed.\n" + STAR)
    events = _events(text)
    assert [e.role for e in events] == ["user", "assistant"]
    assert "Mostly yes." in events[1].content
    assert "## Security" in events[1].content
    assert "Keep the port closed." in events[1].content
    assert "topic" not in events[1].meta


def test_round_after_star_divider_is_new_round():
    text = (LOGO + "# First question?\n\nFirst answer.\n" + STAR + "---\n\n"
            "# Second question?\n\nSecond answer.\n" + STAR)
    events = _events(text)
    assert [e.role for e in events] == ["user", "assistant", "user", "assistant"]
    assert events[2].content == "Second question?"
    assert events[3].content == "Second answer."


def test_h3_round_after_star_divider_is_new_round():
    # "mac vlc blueray" shape: a round that starts with an H3 right after the ⁂ divider
    text = (LOGO + "# Where does the key file go?\n\nIn the config folder.\n" + STAR + "---\n\n"
            "### Right place for the key file\n\nUse the user folder.\n" + STAR + "---\n\n"
            "# Does it work now?\n\nYes.\n" + STAR)
    events = _events(text)
    assert [e.role for e in events] == ["user", "assistant", "assistant", "user", "assistant"]
    assert events[2].meta["topic"] == "Right place for the key file"
    assert events[2].content == "Use the user folder."
    assert "Right place" not in events[1].content


def test_hr_without_heading_still_reattached():
    text = (LOGO + "# A question?\n\nPart one.\n\n---\n\nPart two.\n" + STAR)
    events = _events(text)
    assert [e.role for e in events] == ["user", "assistant"]
    assert "Part one." in events[1].content and "Part two." in events[1].content


def test_h1_without_star_divider_still_starts_new_round():
    # some exports end a round without ⁂; a following H1 is still the next question
    text = (LOGO + "# First question?\n\nFirst answer.\n\n---\n\n"
            "# Second question?\n\nSecond answer.\n" + STAR)
    events = _events(text)
    assert [e.role for e in events] == ["user", "assistant", "user", "assistant"]


def test_topic_first_export_keeps_sections_in_its_answers():
    text = (FIX / "Tee vs Kaffee_ A Comprehensive Comparison.md").read_text(encoding="utf-8")
    events = _events(text)
    assert [e.role for e in events] == ["assistant", "user", "assistant", "assistant"]
    first, _, run, green = events
    assert first.meta["topic"] == "Tee vs Kaffee: A Comprehensive Comparison"
    for section in ("### **Tee**", "### **Kaffee**", "### **Summary**"):
        assert section in first.content
    assert set(first.meta["citations"]) == {"1_1", "1_2"}
    assert "topic" not in run.meta
    assert green.meta["topic"] == "Brewing Temperature for Green Tea"
    assert "### **Why it matters**" in green.content


def test_round_without_heading_keeps_its_whole_text():
    # a heading further down (an attached section) is not the round's heading
    text = LOGO + "Intro without heading.\n\n---\n\n## Details\n\nMore.\n" + STAR
    events = _events(text)
    assert [e.role for e in events] == ["assistant"]
    assert "Intro without heading." in events[0].content
    assert "## Details" in events[0].content
    assert "topic" not in events[0].meta


def test_part_without_heading_after_star_divider_stays_in_its_round():
    # footnote definitions behind a '---' after the ⁂ divider still belong to the round before
    text = (LOGO + "# A question?\n\nFakt[^1_1].\n" + STAR + "---\n\n"
            "[^1_1]: https://a.example\n")
    events = _events(text)
    assert [e.role for e in events] == ["user", "assistant"]
    assert events[1].content.startswith("Fakt[1](https://a.example).")
    assert events[1].meta["citations"] == {"1_1": "https://a.example"}
