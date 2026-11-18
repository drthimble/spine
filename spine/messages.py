"""Coded messages: a message of the core with a short, stable code (`wiki.edit.changed`) and its
parameters, besides its English text. The core prints or raises it as that text, as before, so
the terminal sees no change. A caller that sets SPINE_MESSAGES=json (the app, for each child
process) gets one more line before the text: MESSAGE_LINE and the code with its parameters as
one line of JSON, which the app reads (parse_line), hides from the shown output and translates.
A reason nested in a message (os_reason, a TOML error) is a parameter and stays English."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from typing import TextIO

# The prefix of the extra line; the app reads it (spine_app): keep it.
MESSAGE_LINE = "spine-message: "
# The variable that turns the extra lines on, with the value "json"; any other value or none
# leaves the output as it is in the terminal.
MESSAGES_ENV = "SPINE_MESSAGES"

# Code -> English text, with named placeholders only ({name}, never {} or {0}).
CODES: dict[str, str] = {}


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
        """The English text: the code's text with the parameters filled in. A value's braces
        stay as they are (format_map does not format what it fills in)."""
        return CODES[self.code].format_map(self.params)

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


def emit(message: Message, out: TextIO | None = None) -> None:
    """Print a coded message to `out` (stdout when none): with SPINE_MESSAGES=json its JSON line
    first, then always its text, each flushed."""
    out = sys.stdout if out is None else out
    if os.environ.get(MESSAGES_ENV) == "json":
        print(message.json_line(), file=out, flush=True)
    print(message.text, file=out, flush=True)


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
