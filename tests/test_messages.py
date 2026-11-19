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


# --- the core's codes: the CLI's text as before, the JSON line only with SPINE_MESSAGES=json ---

# The texts of the four coded messages as the core printed them before they had codes (the
# constants RUN_WIKI_INIT, LENGTH_ERROR and the two [enrich] details of spine.check), verbatim.
OLD_NO_WORKING_COPY = "wiki repo {path} does not exist (run spine wiki init)"
OLD_ANSWER_CUT = ("output cut off at max_output_tokens{limit}: run spine check --enrich (it finds "
                  "what turns the model's thinking off, or says what is left), or raise [enrich] "
                  "max_output_tokens")
OLD_DIRECT = "answers directly"
OLD_FORCED = "thinks first and no known way turns it off"


def _thinking_detail(kind: str) -> str:
    from spine.check import _thinking_result
    from spine.enrich.thinking import ThinkingFinding
    return _thinking_result("[enrich]", "reachable; ", ThinkingFinding(kind), "m", []).detail


def test_cli_output_unchanged_without_env(tmp_path, monkeypatch):
    from spine.enrich.llm import AnswerCutOff
    from spine.wiki.repo import check_repo
    monkeypatch.delenv(MESSAGES_ENV, raising=False)
    missing = tmp_path / "wiki"
    with pytest.raises(messages.CodedError) as exc:
        check_repo(missing)
    assert str(exc.value) == OLD_NO_WORKING_COPY.format(path=missing)
    assert str(AnswerCutOff(None)) == OLD_ANSWER_CUT.format(limit="")
    assert str(AnswerCutOff(8192)) == OLD_ANSWER_CUT.format(limit=" (8192)")
    assert _thinking_detail("direct") == "reachable; " + OLD_DIRECT
    assert _thinking_detail("stuck") == "reachable; " + OLD_FORCED
    # A line that holds them prints as the line alone.
    out = io.StringIO()
    messages.say(messages.coded("x: " + str(exc.value), exc.value), out)
    assert out.getvalue() == "x: " + OLD_NO_WORKING_COPY.format(path=missing) + "\n"


# The questions of the delete and restore previews as the core printed them before they had
# codes (the constants DELETE_ASK and RESTORE_ASK), verbatim.
OLD_DELETE_ASK = "re-run with --yes to delete"
OLD_RESTORE_ASK = "re-run with --yes to restore"


def test_preview_questions_print_as_before_without_env(monkeypatch):
    from spine.backup import RESTORE_ASK
    from spine.delete import DELETE_ASK
    monkeypatch.delenv(MESSAGES_ENV, raising=False)
    assert (DELETE_ASK.code, RESTORE_ASK.code) == ("delete.ask", "restore.ask")
    out = io.StringIO()
    emit(DELETE_ASK, out)
    emit(RESTORE_ASK, out)
    assert out.getvalue() == f"{OLD_DELETE_ASK}\n{OLD_RESTORE_ASK}\n"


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


def test_say_prints_the_json_lines_of_what_the_line_holds(codes, monkeypatch):
    monkeypatch.setenv(MESSAGES_ENV, "json")
    first, second = Message("x.y", {"name": "a"}), Message("x.y", {"name": "b"})
    out = io.StringIO()
    messages.say(messages.CodedText("the line", (first, second)), out)
    assert out.getvalue().splitlines() == [first.json_line(), second.json_line(), "the line"]
    out = io.StringIO()
    messages.say("plain", out)
    assert out.getvalue() == "plain\n"


def test_coded_text_is_the_text_holding_its_message(codes):
    message = Message("x.y", {"name": "a"})
    text = messages.coded_text(message)
    assert text == "hi a" and text.messages == (message,)


# The texts of the area lists' messages as the core printed them before they had codes
# (spine.enrich.areas.read_effective_areas), verbatim, as f-strings of its values.
def _old_area_texts(name: str, own: str, why: str) -> dict[str, str]:
    file = "_meta/areas.txt"
    problem_unreadable = f"sink {name!r}: its area list {file} cannot be read ({why})"
    problem_invalid = f"sink {name!r}: its area list {file} is invalid: {why}"
    return {
        "own unreadable": f"the [enrich] area list {str(own)!r} cannot be read ({why})",
        "own invalid": f"the [enrich] area list is invalid: {why}",
        "home unreadable": problem_unreadable,
        "home invalid": problem_invalid,
        "side unreadable": f"{problem_unreadable}; its areas are left out",
        "side invalid": f"{problem_invalid}; its areas are left out",
        "no copy": (f"sink {name!r}: no working copy (run spine wiki init); its areas are "
                    "left out")}


@pytest.mark.parametrize("name, own", [("team", "/i/areas.txt"),
                                       ("o'neil \\ x", "/it's/a\\b.txt")])
def test_area_messages_print_as_before(name, own):
    # A name or a path with a quote or a backslash prints as its repr, as the f-string did.
    why = "x:1: area 'Kunden' is not a lowercase slug (a-z, 0-9, '-')"
    old = _old_area_texts(name, own, why)
    sink = {"name": name, "file": "_meta/areas.txt", "why": why}
    assert {
        "own unreadable": Message("areas.own.unreadable", {"file": own, "why": why}).text,
        "own invalid": Message("areas.own.invalid", {"why": why}).text,
        "home unreadable": Message("areas.sink.unreadable", sink).text,
        "home invalid": Message("areas.sink.invalid", sink).text,
        "side unreadable": Message("areas.side.unreadable", sink).text,
        "side invalid": Message("areas.side.invalid", sink).text,
        "no copy": Message("areas.sink.no_copy", {"name": name}).text} == old


# The refusals of `spine wiki edit`, `spine delete`, `spine restore` and `spine backup` as the
# core printed them before they had codes (spine.cli, spine.backup, spine.delete,
# spine.approval_view.chat_error, spine.wiki.chatfile.home_chat_file), verbatim, as f-strings of
# their values, each with the code that prints it now.
def test_refusals_print_as_before():
    doc, path, db, why = "perplexity:a'b", "/b/it's.db", "/k/spine.db", "disk I/O error"
    home = "o'n\\x"                         # a quote and a backslash: !r as the f-string
    old = {
        "chat.unknown": f"unknown document: {doc}",
        "chat.deleted": f"{doc} is deleted",
        "chat_file.unreadable": f"the home wiki's chat file cannot be read ({why})",
        "chat_file.missing": "no chat file in the home wiki yet",
        "chat_file.stale": "the home wiki's chat file is of an older state of the chat",
        "wiki.edit.no_home": "no home wiki in spine.toml",
        "wiki.edit.changed": "the chat changed since; its summary was written anew, reload it",
        "wiki.edit.empty_body": "empty body",
        "wiki.edit.unreadable": f"cannot read {path}: {why}",
        "wiki.edit.not_written": f"cannot write {path}: {why}",
        "delete.ssot_only_with_sinks": "--ssot-only is only for an instance without [[sink]]",
        "delete.no_sinks": ("no [[sink]] is defined; add every sink the chat was synced to in "
                            "spine.toml (or pass --config) so it is deleted there too; an "
                            "instance without sinks deletes with --ssot-only"),
        "delete.v1_database": ("this SSOT still has the V1 append-only trigger; import it into "
                               "a fresh V2 database first"),
        "restore.no_backup": f"no backup at {path}",
        "restore.is_database": f"{path} is the database {db}",
        "restore.not_sqlite": f"{path} is not a SQLite database",
        "restore.unreadable": f"cannot read {path}: {why}",
        "restore.integrity": f"{path} failed the integrity check: {why}",
        "restore.no_events": f"{path} has no events table",
        "restore.v1_database": (f"{path}: this SSOT still has the V1 append-only trigger; "
                                f"import it into a fresh V2 database first"),
        "restore.in_use": f"the database {db} is in use or cannot be opened: {why}; try again",
        "restore.copy_removed": f"{path} was removed during the restore; try again",
        "database.missing": f"no database at {db}",
        "database.folder": f"cannot use the database {db}: is a folder",
        "database.unusable": f"cannot use the database {db}: {why}",
        "backup.failed": f"backup failed: {why}",
        "restore.failed": f"restore failed: {why}",
        "sink.home.no_working_copy": (f"the home wiki {home!r}: wiki repo {path} does not exist "
                                      f"(run spine wiki init)"),
        "sink.home.unusable": f"the home wiki {home!r}: {why}",
        "database.is_output": f"{path} is the database {db}",
        "backup.copy_failed": f"copying {db} to {path}: {why}",
    }
    params = {"document_id": doc, "path": path, "file": path, "db": db, "out": path, "why": why,
              "result": why, "home": home}
    new = {code: Message(code, {name: params[name] for name in _names(messages.CODES[code])}).text
           for code in old}
    assert new == old


def _names(text: str) -> set[str]:
    return {field for _, field, _, _ in string.Formatter().parse(text) if field is not None}


def _a_run_with_codes():
    """A warning and a failed chat's reason that hold codes, in the details of a run, and those
    details with their messages (record_messages)."""
    from spine.messages import CodedText, coded_text, record_messages
    w = coded_text(Message("areas.sink.stale_tags", {"name": "x", "areas": "a"}))
    r = CodedText("cut", (Message("enrich.answer_cut", {"limit": ""}),))
    details = {"warnings": [w], "enrich": {"failed": [("d", r)]}, "error": "plain"}
    return w, details, record_messages(details)


def test_record_messages_maps_each_coded_text_to_its_messages():
    from spine.messages import record_messages
    w, details, out = _a_run_with_codes()
    assert out["messages"] == {
        str(w): [{"code": "areas.sink.stale_tags", "params": {"name": "x", "areas": "a"}}],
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
