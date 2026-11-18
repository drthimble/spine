"""Coded messages: a message of the core with a short, stable code (`wiki.edit.changed`) and its
parameters, besides its English text. The core prints or raises it as that text, as before, so
the terminal sees no change. A caller that sets SPINE_MESSAGES=json (the app, for each child
process) gets one more line before the text: MESSAGE_LINE and the code with its parameters as
one line of JSON, which the app reads (parse_line), hides from the shown output and translates.
A reason nested in a message (os_reason, a TOML error) is a parameter and stays English.

A coded message may reach its line inside a longer one (`sink 'x': <the reason>`, a failed chat's
`[i/n] … -> FAILED: <the reason>`): the text that carries it is then a CodedText, which holds
the message besides its words on its way there, and the line that prints it (say) has the JSON
line before it all the same."""
from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TextIO

# The prefix of the extra line; the app reads it (spine_app): keep it.
MESSAGE_LINE = "spine-message: "
# The variable that turns the extra lines on, with the value "json"; any other value or none
# leaves the output as it is in the terminal.
MESSAGES_ENV = "SPINE_MESSAGES"

# Code -> English text, with named placeholders only ({name}, never {} or {0}); `{name!r}`
# shows the value as the core's f-strings do (`sink 'x'`), so the terminal sees no change.
CODES: dict[str, str] = {
    # A wiki's working copy is missing (spine.wiki.repo.check_repo, spine check of a wiki with a
    # forge): `spine wiki init` clones or makes it.
    "wiki.no_working_copy": "wiki repo {path} does not exist (run spine wiki init)",
    # An LLM answer cut off at the output limit (spine.enrich.llm.ask_json); `limit` is " (<n>)"
    # when the client names the max_tokens it sent, else "".
    "enrich.answer_cut": ("output cut off at max_output_tokens{limit}: run spine check --enrich "
                          "(it finds what turns the model's thinking off, or says what is "
                          "left), or raise [enrich] max_output_tokens"),
    # What `spine check --enrich`'s test question found (spine.check._thinking_result): the
    # model answers at once, or it thinks first and neither a way nor a limit helps.
    "check.thinking.direct": "answers directly",
    "check.thinking.forced": "thinks first and no known way turns it off",
    # The last line of `spine delete` and `spine restore` without --yes, after the preview
    # (spine.delete.DELETE_ASK, spine.backup.RESTORE_ASK): the app knows the preview by it.
    "delete.ask": "re-run with --yes to delete",
    "restore.ask": "re-run with --yes to restore",
    # What reading the effective area list found (spine.enrich.areas.read_effective_areas): the
    # own list ([enrich] areas) that cannot be read or is invalid (the error), a wiki's
    # _meta/areas.txt that cannot be read or is invalid (the home wiki's: the error; a side
    # wiki's: a warning, `left_out` set), a wiki without its working copy (a warning). `why` is
    # the reason as it is (os_reason, the AreaListError).
    "areas.own.unreadable": "the [enrich] area list {file!r} cannot be read ({why})",
    "areas.own.invalid": "the [enrich] area list is invalid: {why}",
    "areas.sink.unreadable": ("sink {name!r}: its area list {file} cannot be read "
                              "({why}){left_out}"),
    "areas.sink.invalid": "sink {name!r}: its area list {file} is invalid: {why}{left_out}",
    "areas.sink.no_copy": "sink {name!r}: no working copy (run spine wiki init); its areas are "
                          "left out",
}

# Parameters that are a flag, "1" (set) or "" (not set), with the words their placeholder stands
# for in the English text when set (nothing when not). The JSON line carries the flag, never the
# words: the app says them in its own language.
FLAGS: dict[str, str] = {
    # A side wiki's area list that is left out of the effective list (areas.sink.*).
    "left_out": "; its areas are left out",
}


@dataclass(frozen=True)
class Message:
    """A coded message: its code (a key of CODES) and its parameters. A value that is no str is
    turned into one, so the text and the JSON line carry the same thing."""
    code: str
    params: dict[str, str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "params", {key: str(value) for key, value in self.params.items()})

    @property
    def text(self) -> str:
        """The English text: the code's text with the parameters filled in, a flag (FLAGS) as
        its words when set. A value's braces stay as they are (format_map does not format what
        it fills in)."""
        return CODES[self.code].format_map({
            name: (FLAGS[name] if value else "") if name in FLAGS else value
            for name, value in self.params.items()})

    def json_line(self) -> str:
        """MESSAGE_LINE and `{"code": …, "params": {…}}` as compact JSON, non-ASCII kept."""
        return MESSAGE_LINE + json.dumps({"code": self.code, "params": self.params},
                                         ensure_ascii=False, separators=(",", ":"))


class CodedError(Exception):
    """An error whose text is a coded message: str() is the English text, `message` the code
    and its parameters. `code` is positional-only, so a parameter may be named `code` too."""

    def __init__(self, code: str, /, **params) -> None:
        self.message = Message(code, params)
        super().__init__(self.message.text)


class CodedText(str):
    """A text that holds coded messages besides its words (`messages`): a longer text built
    around a coded one (`sink 'x': <the reason>`), on its way to the line that prints it (say).
    Only the object itself holds them: str(), an f-string or a method of str gives a plain str,
    so a place that builds a longer text from it builds a CodedText again (coded). A forgotten
    `coded` loses the code silently (the text is the same), so every path from a code to the
    line that prints it has one end-to-end CLI test with SPINE_MESSAGES=json that asserts its
    JSON line before that line."""
    messages: tuple[Message, ...]

    def __new__(cls, text: str = "", messages: tuple[Message, ...] = ()) -> CodedText:
        self = super().__new__(cls, text)
        self.messages = tuple(messages)
        return self


def messages_of(*sources: object) -> tuple[Message, ...]:
    """The coded messages `sources` hold, in their order, each once: a Message itself, a
    CodedText's, and a CodedError's with those of the exceptions it was raised from (`raise …
    from`: __cause__ only; an exception merely raised while handling another holds nothing of
    it). Anything else holds none."""
    found: list[Message] = []
    for source in sources:
        for message in _held(source):
            if message not in found:
                found.append(message)
    return tuple(found)


def _held(source: object) -> Iterator[Message]:
    """The messages of one source of messages_of, its chain of exceptions followed once."""
    if isinstance(source, Message):
        yield source
    elif isinstance(source, CodedText):
        yield from source.messages
    elif isinstance(source, BaseException):
        seen: set[int] = set()
        exc: BaseException | None = source
        while exc is not None and id(exc) not in seen:
            seen.add(id(exc))
            if isinstance(exc, CodedError):
                yield exc.message
            exc = exc.__cause__


def coded_text(message: Message) -> CodedText:
    """The English text of `message`, holding it: a line or a longer text made of it (coded)
    gets its JSON line where it is printed (say)."""
    return CodedText(message.text, (message,))


def coded(text: str, *sources: object) -> str:
    """`text` holding the coded messages of `sources` (messages_of): a CodedText, or `text`
    itself when they hold none."""
    held = messages_of(*sources)
    return CodedText(text, held) if held else text


def say(line: str, out: TextIO | None = None) -> None:
    """Print `line` to `out` (stdout when none): with SPINE_MESSAGES=json the JSON line of each
    coded message it holds (a CodedText's) first, then always the line itself, each flushed.
    Without them, or without the variable, that is `print(line)`."""
    out = sys.stdout if out is None else out
    if os.environ.get(MESSAGES_ENV) == "json":
        for message in messages_of(line):
            print(message.json_line(), file=out, flush=True)
    print(line, file=out, flush=True)


def emit(message: Message, out: TextIO | None = None) -> None:
    """Print a coded message to `out` (stdout when none): with SPINE_MESSAGES=json its JSON line
    first, then always its text, each flushed (say)."""
    say(coded_text(message), out)


def parse_line(line: str) -> Message | None:
    """The message of a line that json_line wrote, or None for any other line: no MESSAGE_LINE
    at its start, broken JSON, no str code, or params that are no object of str values."""
    if not line.startswith(MESSAGE_LINE):
        return None
    try:
        data = json.loads(line[len(MESSAGE_LINE):])
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    code, params = data.get("code"), data.get("params")
    if not isinstance(code, str) or not isinstance(params, dict):
        return None
    if not all(isinstance(value, str) for value in params.values()):
        return None
    return Message(code, params)
