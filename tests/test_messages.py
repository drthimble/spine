# tests/test_messages.py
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


def test_emit_without_env_prints_text_only(codes, monkeypatch, capsys):
    monkeypatch.delenv(MESSAGES_ENV, raising=False)
    emit(Message("x.y", {"name": "a"}))
    assert capsys.readouterr().out == "hi a\n"


def test_emit_with_env_prints_json_line_first(codes, monkeypatch, capsys):
    monkeypatch.setenv(MESSAGES_ENV, "json")
    emit(Message("x.y", {"name": "a"}))
    assert capsys.readouterr().out.splitlines() == [
        MESSAGE_LINE + '{"code":"x.y","params":{"name":"a"}}', "hi a"]


def test_emit_json_line_keeps_non_ascii(codes, monkeypatch, capsys):
    monkeypatch.setenv(MESSAGES_ENV, "json")
    emit(Message("x.y", {"name": "Grüße"}))
    assert capsys.readouterr().out.splitlines()[0] == (
        MESSAGE_LINE + '{"code":"x.y","params":{"name":"Grüße"}}')


def test_emit_with_another_env_value_prints_text_only(codes, monkeypatch, capsys):
    monkeypatch.setenv(MESSAGES_ENV, "1")
    emit(Message("x.y", {"name": "a"}))
    assert capsys.readouterr().out == "hi a\n"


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
    """Every placeholder is a name: no {} or {0}, no attribute or index, no :spec, and no
    conversion but !r (the repr the core's f-strings print, `sink 'x'`)."""
    return all(field is None or (field.isidentifier() and not spec and conversion in (None, "r"))
               for _literal, field, spec, conversion in string.Formatter().parse(text))


def test_codes_have_named_placeholders_only():
    for code, text in messages.CODES.items():
        assert _named_placeholders_only(text), (code, text)


@pytest.mark.parametrize("text", ["x {}", "x {0}", "x {a.b}", "x {a[0]}", "x {a!s}", "x {a!a}",
                                  "x {a:>3}", "x {a!r:>3}"])
def test_named_placeholders_check_rejects(text):
    assert not _named_placeholders_only(text)


@pytest.mark.parametrize("text", ["x", "x {name}", "{a} and {b_2}", "{{literal}}", "x {a!r}"])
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


# --- the core's codes: the CLI prints the text, the JSON line only with SPINE_MESSAGES=json ---

# The texts the CLI prints for four coded messages, written out.
NO_WORKING_COPY = "wiki repo {path} does not exist (run spine wiki init)"
ANSWER_CUT = ("output cut off at max_output_tokens{limit}: run spine check --enrich (it finds "
              "what turns the model's thinking off, or says what is left), or raise [enrich] "
              "max_output_tokens")
DIRECT = "answers directly"
FORCED = "thinks first and no known way turns it off"


def _thinking_detail(kind: str) -> str:
    from spine.check import _thinking_result
    from spine.enrich.thinking import ThinkingFinding
    return _thinking_result("[enrich]", "reachable; ", ThinkingFinding(kind), "m", []).detail


def test_cli_output_without_env_is_the_text(tmp_path, monkeypatch, capsys):
    from spine.enrich.llm import AnswerCutOff
    from spine.wiki.repo import check_repo
    monkeypatch.delenv(MESSAGES_ENV, raising=False)
    missing = tmp_path / "wiki"
    with pytest.raises(messages.CodedError) as exc:
        check_repo(missing)
    assert str(exc.value) == NO_WORKING_COPY.format(path=missing)
    assert str(AnswerCutOff(None)) == ANSWER_CUT.format(limit="")
    assert str(AnswerCutOff(8192)) == ANSWER_CUT.format(limit=" (8192)")
    assert _thinking_detail("direct") == "reachable; " + DIRECT
    assert _thinking_detail("stuck") == "reachable; " + FORCED
    # A line that holds them prints as the line alone.
    capsys.readouterr()
    messages.say(messages.coded("x: " + str(exc.value), exc.value))
    assert capsys.readouterr().out == "x: " + NO_WORKING_COPY.format(path=missing) + "\n"


def test_codes_the_run_panel_explains_are_core_codes():
    assert {"wiki.no_working_copy", "enrich.answer_cut", "check.thinking.direct",
            "check.thinking.forced"} <= set(messages.CODES)


def test_thinking_details_hold_their_codes():
    assert messages.messages_of(_thinking_detail("direct")) == (
        Message("check.thinking.direct", {}),)
    assert messages.messages_of(_thinking_detail("stuck")) == (
        Message("check.thinking.forced", {}),)
    # The line of a raise also says no known way turns it off, but holds no code: the app's
    # note of the raise explains it.
    assert messages.messages_of(_thinking_detail("raise")) == ()


# --- CodedText, coded, messages_of, say ---

def test_coded_holds_the_messages_of_its_sources(codes):
    exc = CodedError("x.y", name="a")
    text = messages.coded("sink 'w': " + str(exc), exc)
    assert text == "sink 'w': hi a" and text.messages == (exc.message,)
    # A longer text built from it holds them again only through coded.
    assert messages.messages_of(f"more: {text}") == ()
    assert messages.coded(f"more: {text}", text).messages == (exc.message,)
    # Without a coded source the text stays a plain str.
    plain = messages.coded("plain", "other", ValueError("no"))
    assert plain == "plain" and type(plain) is str


def test_messages_of_follows_the_exceptions_raised_from(codes):
    try:
        try:
            raise CodedError("x.y", name="inner")
        except CodedError as inner:
            raise RuntimeError("wrapped") from inner
    except RuntimeError as exc:
        wrapped = exc
    assert messages.messages_of(wrapped) == (Message("x.y", {"name": "inner"}),)
    # Raised while handling it, not from it: a failure of the handler, not the message's.
    try:
        try:
            raise CodedError("x.y", name="inner")
        except CodedError:
            raise RuntimeError("context")
    except RuntimeError as exc:
        assert messages.messages_of(exc) == ()
    try:
        try:
            raise CodedError("x.y", name="inner")
        except CodedError:
            raise RuntimeError("suppressed") from None
    except RuntimeError as exc:
        assert messages.messages_of(exc) == ()


def test_messages_of_names_each_message_once(codes):
    message = Message("x.y", {"name": "a"})
    text = messages.CodedText("t", (message,))
    assert messages.messages_of(text, message, CodedError("x.y", name="a")) == (message,)


def test_a_coded_text_survives_copies(codes):
    """A run's details are copied (dataclasses.asdict) before they are written as JSON."""
    import copy
    text = messages.CodedText("t", (Message("x.y", {"name": "a"}),))
    assert copy.deepcopy(text).messages == text.messages
    assert json.dumps({"failed": [["id", text]]}) == '{"failed": [["id", "t"]]}'


def test_say_prints_the_json_lines_of_what_the_line_holds(codes, monkeypatch, capsys):
    monkeypatch.setenv(MESSAGES_ENV, "json")
    first, second = Message("x.y", {"name": "a"}), Message("x.y", {"name": "b"})
    messages.say(messages.CodedText("the line", (first, second)))
    assert capsys.readouterr().out.splitlines() == [first.json_line(), second.json_line(),
                                                    "the line"]
    messages.say("plain")
    assert capsys.readouterr().out == "plain\n"


def test_coded_text_is_the_text_holding_its_message(codes):
    message = Message("x.y", {"name": "a"})
    text = messages.coded_text(message)
    assert text == "hi a" and text.messages == (message,)


def _a_run_with_codes():
    """A warning and a failed chat's reason that hold codes, in the details of a run, and those
    details with their messages (record_messages)."""
    from spine.messages import CodedText, coded_text, record_messages
    w = coded_text(Message("tags.sink.stale_tags", {"name": "x", "tags": "a"}))
    r = CodedText("cut", (Message("enrich.answer_cut", {"limit": ""}),))
    details = {"warnings": [w], "enrich": {"failed": [("d", r)]}, "error": "plain"}
    return w, details, record_messages(details)


def test_record_messages_maps_each_coded_text_to_its_messages():
    from spine.messages import record_messages
    w, details, out = _a_run_with_codes()
    assert out["messages"] == {
        str(w): [{"code": "tags.sink.stale_tags", "params": {"name": "x", "tags": "a"}}],
        "cut": [{"code": "enrich.answer_cut", "params": {"limit": ""}}]}
    # A flat copy: the details themselves stay as they are, the other keys are theirs.
    assert "messages" not in details
    assert {key: out[key] for key in details} == details
    assert "messages" not in record_messages({"error": "plain"})
    assert "messages" not in record_messages({})


@pytest.mark.parametrize("records", [None, [], {"t": 5}, {"t": [{"code": 1}]},
                                     {"t": [{"code": "x", "params": {"a": 1}}]},
                                     {"t": [{"code": "x"}]}, {"t": ["x"]},
                                     {"t": [{"code": "x", "params": []}]}, {"u": []}])
def test_recorded_text_gives_up_quietly(records):
    from spine.messages import messages_of, recorded_text
    text = recorded_text("t", records)
    assert text == "t" and messages_of(text) == ()


def test_recorded_text_gives_the_text_its_messages_back():
    from spine.messages import messages_of, recorded_text
    w, _, out = _a_run_with_codes()
    records = json.loads(json.dumps(out["messages"]))     # as the run log stores them
    assert messages_of(recorded_text(str(w), records)) == (w.messages[0],)
    assert recorded_text(str(w), records) == str(w)
    assert messages_of(recorded_text("plain", records)) == ()
