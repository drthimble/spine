"""After "Prüfen" of the language model: `spine check --enrich` asks the model a test question and
prints the setting that keeps it from thinking first as a line of its own (THINKING_LINE and
JSON: the model checked with the way's piece of extra_body, or the max_output_tokens to set). The
core never writes spine.toml. The check's job (check_enrich_plan) does, once the check's step
ended and before the job counts as done: apply_thinking writes the setting into [enrich] through
config_edit.edit_config (comments kept), and the job notes what was done as a line of its output.
The notes are English like the core's lines, and keys of web.routes.RUN_HINTS, which explains
them in German. No Flask here."""
from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from pathlib import Path

from spine.enrich.thinking import RAISE_TO, THINKING_LINE, ThinkingWay, holds_way, toml_inline
from spine_app.actions import BUFFER_LINES, Job, Plan
from spine_app.config_edit import ConfigRejected, edit_config, lay_over

CHECK_ENRICH = ("check", "--enrich")

# What the check's job did with the setting: a line of its output (Job.note).
NOTE_OFF = "spine-app: wrote [enrich] extra_body to spine.toml"
NOTE_RAISED = f"spine-app: raised [enrich] max_output_tokens to {RAISE_TO} in spine.toml"
NOTE_HELD = "spine-app: spine.toml holds it already"
NOTE_MODEL_CHANGED = "spine-app: not written, the model changed since the check"
NOTE_NOT_WRITTEN = "spine-app: spine.toml could not be written: "      # + the reason

log = logging.getLogger(__name__)


class _Unwritten(Exception):
    """Ends a change of edit_config before anything is written; `note` says why."""

    def __init__(self, note: str) -> None:
        super().__init__(note)
        self.note = note


def check_enrich_plan(config_path: Path) -> Plan:
    """The plan of "Prüfen" of the language model for the spine.toml at `config_path`: one step,
    `spine check --enrich`; once it ended, the setting it found goes into spine.toml
    (apply_thinking) and the note of what was done into the job's output (Job.note). A step that
    was cancelled or did not start ends the job before that: the runner asks the plan no more.
    (The run panel offers no "Anhalten" for it, which would end it so too.)"""
    config_path = Path(config_path).resolve()

    def plan(job: Job) -> Sequence[str] | None:
        if not job.steps:
            return CHECK_ENRICH
        note = apply_thinking(config_path, job.tail(BUFFER_LINES))
        if note is not None:
            job.note(note)
        return None

    return plan


def apply_thinking(config_path: Path, lines: Sequence[str]) -> str | None:
    """Write the setting of the last of `lines` that starts with THINKING_LINE into [enrich] of
    the spine.toml at `config_path`, through edit_config, while its `model` is still the model
    checked. `lines` are the check's output as the runner split it, taken as they are: the JSON
    may hold a line separator. A piece of extra_body is laid over [enrich] extra_body as
    spine.enrich.thinking.merged lays it (its keys win, the others stay; a table written by hand
    stays where it is), a max_output_tokens only raises the one set. Returns the note of what
    was done: NOTE_OFF, NOTE_RAISED, or with nothing written NOTE_HELD (spine.toml holds it
    already), NOTE_MODEL_CHANGED, or NOTE_NOT_WRITTEN and the reason (spine.toml cannot be
    read, the core refuses the result, an OSError writing it); None without such a line.
    Raises nothing: a line that is no setting of the core's is None and a warning in the app's
    log."""
    line = next((line for line in reversed(lines) if line.startswith(THINKING_LINE)), None)
    if line is None:
        return None
    setting = _setting(line[len(THINKING_LINE):])
    if setting is None:
        return None
    done = []

    def change(doc) -> None:
        enrich = doc.get("enrich")
        if enrich is not None and not isinstance(enrich, dict):
            raise ConfigRejected("[enrich] must be a table")
        if enrich is None or enrich.unwrap().get("model") != setting["model"]:
            raise _Unwritten(NOTE_MODEL_CHANGED)
        if "extra_body" in setting:
            done.append(_lay_way_over(enrich, setting["way"], setting["extra_body"]))
        else:
            done.append(_raise(enrich, setting["max_output_tokens"]))

    try:
        edit_config(config_path, change)
    except _Unwritten as exc:
        return exc.note
    except ConfigRejected as exc:
        return NOTE_NOT_WRITTEN + str(exc)
    except OSError as exc:
        return NOTE_NOT_WRITTEN + (exc.strerror or str(exc))
    return done[0]


def _setting(text: str) -> dict | None:
    """The data of a THINKING_LINE (spine.check): {"model", "way", "extra_body"} with a piece of
    extra_body that is not empty and TOML can hold (as a way of load_ways), or {"model",
    "max_output_tokens"} of RAISE_TO, the only one the core recommends (the app raises no
    further by itself). None, and a warning in the app's log, for anything else."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as exc:
        log.warning("the check's thinking-setting line is no JSON: %s", exc)
        return None
    if isinstance(data, dict) and isinstance(data.get("model"), str):
        keys = set(data)
        if (keys == {"model", "way", "extra_body"} and isinstance(data["way"], str)
                and isinstance(data["extra_body"], dict) and data["extra_body"]
                and _toml_holds(data["extra_body"])):
            return data
        if (keys == {"model", "max_output_tokens"} and type(data["max_output_tokens"]) is int
                and data["max_output_tokens"] == RAISE_TO):
            return data
    log.warning("the check's thinking-setting line holds no setting the app knows")
    return None


def _toml_holds(table: dict) -> bool:
    try:
        toml_inline(table)
    except TypeError:
        return False
    return True


def _lay_way_over(enrich, way: str, piece: dict) -> str:
    """Lay `piece`, the extra_body of the way named `way`, over extra_body of `enrich` (a table
    of edit_config's document; config_edit.lay_over: a missing extra_body is a new inline table);
    NOTE_HELD when it holds the piece already (holds_way: of the same type, 0 is not false),
    else NOTE_OFF. An extra_body that is no table is a ConfigRejected."""
    extra_body = enrich.get("extra_body")
    if extra_body is not None:
        if not isinstance(extra_body, dict):
            raise ConfigRejected("[enrich] extra_body must be a table")
        if holds_way(extra_body.unwrap(), [ThinkingWay(way, piece)]) is not None:
            raise _Unwritten(NOTE_HELD)
    lay_over(enrich, {"extra_body": piece})
    return NOTE_OFF


def _raise(enrich, max_output_tokens: int) -> str:
    """Set max_output_tokens of `enrich` (a table of edit_config's document) to
    `max_output_tokens` when the one set is lower, none is set (the core's default is lower) or
    it is no integer (which the core refuses); NOTE_HELD when it is that or more, else
    NOTE_RAISED."""
    current = enrich.unwrap().get("max_output_tokens")
    if type(current) is int and current >= max_output_tokens:
        raise _Unwritten(NOTE_HELD)
    enrich["max_output_tokens"] = max_output_tokens
    return NOTE_RAISED
