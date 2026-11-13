"""load_template: reads a template or prompt file and checks its string.Template placeholders. The
enrichment's prompts and the wiki's prompts and templates load through it; their own tests keep
each loader's messages."""
import pytest

from spine.template import TemplateFileError, load_template


def _load(tmp_path, text: str, **kwargs) -> str:
    p = tmp_path / "t.md"
    p.write_text(text, encoding="utf-8")
    kwargs.setdefault("allowed", ("a",))
    kwargs.setdefault("hint", "$a, …")
    return load_template(p, **kwargs)


def _error(tmp_path, text: str, **kwargs) -> str:
    with pytest.raises(TemplateFileError) as info:
        _load(tmp_path, text, **kwargs)
    return str(info.value)


def test_returns_the_text_as_written(tmp_path):
    # ${name}, $$ and braces are fine; nothing is filled in.
    assert _load(tmp_path, "${a} costs $$5 {x}") == "${a} costs $$5 {x}"


@pytest.mark.parametrize("text", [
    "$a costs $5",              # `$` before a digit
    "$a, then a lone $",        # `$` at the end
    "${a",                      # unclosed brace
    "$a and ${ a }",            # spaces inside the braces
], ids=["dollar-digit", "trailing-dollar", "unclosed-brace", "spaced-brace"])
def test_an_invalid_placeholder_names_the_hint(tmp_path, text):
    assert _error(tmp_path, text) == (
        f"{tmp_path / 't.md'}: invalid placeholder (use $a, …; $$ for a literal $)")


def test_unknown_placeholders_are_sorted_the_allowed_listed_in_order(tmp_path):
    p = tmp_path / "t.md"
    # Placeholders are case-sensitive; each unknown one is named once.
    assert _error(tmp_path, "$a $zed $Y ${zed}", allowed=("b", "a")) == (
        f"{p}: unknown placeholder(s): $Y, $zed; allowed: $b, $a")


def test_the_checks_run_in_order(tmp_path):
    p = tmp_path / "t.md"
    # An unknown placeholder is reported before a missing one, an invalid one before both.
    assert _error(tmp_path, "$zed", allowed=("b", "a"), required=("b",)) == (
        f"{p}: unknown placeholder(s): $zed; allowed: $b, $a")
    assert _error(tmp_path, "$zed costs $5", allowed=("b", "a"), required=("b",)) == (
        f"{p}: invalid placeholder (use $a, …; $$ for a literal $)")


def test_missing_placeholders_are_reported_in_the_given_order(tmp_path):
    p = tmp_path / "t.md"
    allowed = ("areas", "topics")
    # Both missing: the first of `required` is named (not the first allowed, not the first by name).
    assert _error(tmp_path, "none", allowed=allowed, required=("topics", "areas")) == (
        f"{p}: $topics is missing")
    # `why` gives the reason for the names it holds; `$$areas` is a literal, no placeholder.
    why = {"areas": "see the list"}
    assert _error(tmp_path, "$topics; $$areas", allowed=allowed, required=("topics", "areas"),
                  why=why) == f"{p}: $areas is missing (see the list)"
    assert _error(tmp_path, "$areas", allowed=allowed, required=("topics", "areas"),
                  why=why) == f"{p}: $topics is missing"


def test_placeholders_not_required_may_be_left_out(tmp_path):
    allowed = ("areas", "language", "topics")
    assert _load(tmp_path, "Areas: $areas", allowed=allowed, required=("areas",)) == "Areas: $areas"
    assert _load(tmp_path, "No placeholder.", allowed=allowed) == "No placeholder."


def test_an_unreadable_file_raises_as_is(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_template(tmp_path / "missing.md", allowed=("a",), hint="$a")
    latin = tmp_path / "latin.md"
    latin.write_bytes("Grüße $a".encode("latin-1"))
    with pytest.raises(UnicodeDecodeError):
        load_template(latin, allowed=("a",), hint="$a")


def test_template_file_error_is_a_value_error():
    assert issubclass(TemplateFileError, ValueError)
