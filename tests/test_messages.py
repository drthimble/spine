# tests/test_messages.py
import io
import json
import string

import pytest

from spine import messages
from spine.messages import MESSAGE_LINE, MESSAGES_ENV, CodedError, Message, emit, parse_line


@pytest.fixture
def codes(monkeypatch):
    """CODES starts empty; a test's own table stands in for it."""
    table = {"x.y": "hi {name}"}
    monkeypatch.setattr(messages, "CODES", table)
    return table


def test_text_renders_params(codes):
    assert Message("x.y", {"name": "a"}).text == "hi a"


def test_param_values_become_text(codes):
    """A value that is no str is turned into one, for the text and for the JSON line alike."""
    message = Message("x.y", {"name": 3})
    assert message.text == "hi 3"
    assert parse_line(message.json_line()) == Message("x.y", {"name": "3"})


def test_param_with_braces_is_literal(codes):
    assert Message("x.y", {"name": "{evil}"}).text == "hi {evil}"


def test_emit_without_env_prints_text_only(codes, monkeypatch):
    monkeypatch.delenv(MESSAGES_ENV, raising=False)
    out = io.StringIO()
    emit(Message("x.y", {"name": "a"}), out)
    assert out.getvalue() == "hi a\n"


def test_emit_with_env_prints_json_line_first(codes, monkeypatch):
    monkeypatch.setenv(MESSAGES_ENV, "json")
    out = io.StringIO()
    emit(Message("x.y", {"name": "a"}), out)
    assert out.getvalue().splitlines() == [
        MESSAGE_LINE + '{"code":"x.y","params":{"name":"a"}}', "hi a"]


def test_emit_json_line_keeps_non_ascii(codes, monkeypatch):
    monkeypatch.setenv(MESSAGES_ENV, "json")
    out = io.StringIO()
    emit(Message("x.y", {"name": "Grüße"}), out)
    assert out.getvalue().splitlines()[0] == (
        MESSAGE_LINE + '{"code":"x.y","params":{"name":"Grüße"}}')


def test_emit_with_another_env_value_prints_text_only(codes, monkeypatch):
    monkeypatch.setenv(MESSAGES_ENV, "1")
    out = io.StringIO()
    emit(Message("x.y", {"name": "a"}), out)
    assert out.getvalue() == "hi a\n"


def test_emit_defaults_to_stdout(codes, monkeypatch, capsys):
    monkeypatch.setenv(MESSAGES_ENV, "json")
    emit(Message("x.y", {"name": "a"}))
    assert capsys.readouterr().out.splitlines()[1] == "hi a"


def test_parse_line_roundtrip(codes):
    message = Message("x.y", {"name": "a"})
    assert parse_line(message.json_line()) == message
    assert parse_line(message.json_line() + "\n") == message


@pytest.mark.parametrize("line", [
    "other",
    "hi a",
    MESSAGE_LINE + "{",
    MESSAGE_LINE + "[]",
    MESSAGE_LINE + '{"params":{"name":"a"}}',
    MESSAGE_LINE + '{"code":1,"params":{}}',
    MESSAGE_LINE + '{"code":"x.y"}',
    MESSAGE_LINE + '{"code":"x.y","params":["a"]}',
    MESSAGE_LINE + '{"code":"x.y","params":{"name":1}}',
    "  " + MESSAGE_LINE + '{"code":"x.y","params":{}}',
])
def test_parse_line_rejects(line):
    assert parse_line(line) is None


def _named_placeholders_only(text: str) -> bool:
    """Every placeholder is a bare name: no {} or {0}, no attribute or index, no !r, no :spec."""
    return all(field is None or (field.isidentifier() and not spec and conversion is None)
               for _literal, field, spec, conversion in string.Formatter().parse(text))


def test_codes_have_named_placeholders_only():
    for code, text in messages.CODES.items():
        assert _named_placeholders_only(text), (code, text)


@pytest.mark.parametrize("text", ["x {}", "x {0}", "x {a.b}", "x {a[0]}", "x {a!r}", "x {a:>3}"])
def test_named_placeholders_check_rejects(text):
    assert not _named_placeholders_only(text)


@pytest.mark.parametrize("text", ["x", "x {name}", "{a} and {b_2}", "{{literal}}"])
def test_named_placeholders_check_accepts(text):
    assert _named_placeholders_only(text)


def test_coded_error_str_is_english_text(codes):
    exc = CodedError("x.y", name="a")
    assert exc.message == Message("x.y", {"name": "a"})
    assert str(exc) == "hi a"
    with pytest.raises(CodedError, match="^hi a$"):
        raise exc


def test_coded_error_takes_a_param_named_code(monkeypatch):
    monkeypatch.setattr(messages, "CODES", {"x.code": "bad code {code}"})
    exc = CodedError("x.code", code="1234")
    assert exc.message == Message("x.code", {"code": "1234"})
    assert str(exc) == "bad code 1234"


def test_json_line_is_compact_code_and_params(codes):
    line = Message("x.y", {"name": "a"}).json_line()
    assert line.startswith(MESSAGE_LINE)
    assert json.loads(line[len(MESSAGE_LINE):]) == {"code": "x.y", "params": {"name": "a"}}
