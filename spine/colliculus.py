"""Colliculus as Spine reads it: `colli corrections` prints what the user said about the
contradictions of the wikis (one JSON object, `{"version": 1, "corrections": […]}`), and
read_answers gives it per wiki. Only reading, over the CLI, also while Colliculus runs; no token,
no port. The counterpart is `colli corrections` in Colliculus: a change to the format goes to both.
What becomes of an answer is corrections.take_answers' (spine/wiki)."""
from __future__ import annotations

import json
import subprocess
from collections.abc import Callable

from spine.errtext import os_reason
from spine.programs import find_program, no_window
from spine.wiki.chatfile import one_line
from spine.wiki.corrections import Answer

COMMAND = "colli"
TIMEOUT = 10.0           # seconds `colli corrections` may take
VERSION = 1              # the newest version of the format Spine reads
_REASON_CHARS = 200      # of what Colliculus says about its own failure


class ColliculusError(Exception):
    """The answers could not be read from Colliculus; the text is a short English reason."""


def run_corrections() -> bytes:
    """What `colli corrections` prints. Raises ColliculusError when the program is not installed,
    cannot be started, takes longer than TIMEOUT or fails (with the end of what it said)."""
    exe = find_program(COMMAND)
    if exe is None:
        raise ColliculusError(f"Colliculus is not installed (no program {COMMAND})")
    try:
        done = subprocess.run([str(exe), "corrections"], stdin=subprocess.DEVNULL,
                              capture_output=True, check=False, timeout=TIMEOUT, **no_window())
    except subprocess.TimeoutExpired:
        raise ColliculusError(f"{COMMAND} corrections did not end within {TIMEOUT:g} s") from None
    except OSError as exc:
        raise ColliculusError(f"cannot start {COMMAND}: {os_reason(exc)}") from exc
    if done.returncode != 0:
        said = one_line(done.stderr.decode("utf-8", errors="replace"))[-_REASON_CHARS:]
        raise ColliculusError(f"{COMMAND} corrections failed: {said or f'exit {done.returncode}'}")
    return done.stdout


def read_answers(call: Callable[[], bytes] | None = None) -> dict[str, list[Answer]]:
    """The answers Colliculus holds, by the name of their wiki sink, in its order. `call` gives
    the output (default run_corrections; tests hand in their own). Raises ColliculusError, also on
    an output that is not the format: every key of an entry must be there with its type, unknown
    keys are ignored; nothing is taken from a newer version of it."""
    out = (run_corrections if call is None else call)()
    try:
        data = json.loads(out.decode("utf-8"))
    except (ValueError, RecursionError):
        raise ColliculusError(f"{COMMAND} corrections printed no JSON") from None
    version = data.get("version") if isinstance(data, dict) else None
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise _unexpected("version")
    if version > VERSION:
        raise ColliculusError(f"Colliculus speaks a newer format (version {version}, Spine reads "
                              f"{VERSION}); update Spine")
    entries = data.get("corrections")
    if not isinstance(entries, list):
        raise _unexpected("corrections")
    answers: dict[str, list[Answer]] = {}
    for i, entry in enumerate(entries):
        at = f"corrections[{i}]"
        if not isinstance(entry, dict):
            raise _unexpected(at)
        for key in ("id", "wiki", "repo", "topic", "subject", "date"):
            if not isinstance(entry.get(key), str):
                raise _unexpected(f"{at}.{key}")
        sources = entry.get("sources")
        if not isinstance(sources, list) or not all(isinstance(ref, str) for ref in sources):
            raise _unexpected(f"{at}.sources")
        if "text" not in entry or not isinstance(entry["text"], str | None):
            raise _unexpected(f"{at}.text")
        answers.setdefault(entry["wiki"], []).append(Answer(
            id=entry["id"], topic=entry["topic"], subject=entry["subject"],
            sources=tuple(sources), date=entry["date"], text=entry["text"],
            repo=entry["repo"]))
    return answers


def _unexpected(where: str) -> ColliculusError:
    return ColliculusError(f"{COMMAND} corrections printed something unexpected ({where})")
