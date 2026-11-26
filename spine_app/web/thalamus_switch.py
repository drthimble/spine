"""Starting and stopping Thalamus from a page: the settings' switch (settings/data.py) and the
overview's card "Agent access" (overview.py) both go through switch_thalamus, each with its own
headings over a failure, which each page renders its own way (422)."""
from __future__ import annotations

from typing import Literal, NamedTuple

from spine_app import thalamus
from spine_app.i18n import text_key
from spine_app.web.language import t
from spine_app.web.state import app_state

# What a failure shows when Thalamus printed nothing: the log to look into.
NO_OUTPUT = text_key("thalamus.no_output")


class Switched(NamedTuple):
    """What switch_thalamus did: `outcome` "not_installed" (nothing done), "running" (it runs,
    started or already), "stopped" (a running one stopped), "not_running" (a stop found none
    that answers: nothing stopped) or "failed"; `error` the failure's heading on a line of its
    own over Thalamus' output, in the request's language ("" unless "failed")."""
    outcome: Literal["not_installed", "running", "stopped", "not_running", "failed"]
    error: str = ""


def switch_thalamus(start: bool, not_started: str, not_stopped: str) -> Switched:
    """Find Thalamus and start it, a running one taking spine.toml over (`start`,
    thalamus.ensure_running), or stop the running one (thalamus.stop). A start or stop that
    fails is "failed" with the text of the key `not_started` or `not_stopped` over Thalamus'
    output (NO_OUTPUT when there is none)."""
    exe = thalamus.find_thalamus()
    if exe is None:
        return Switched("not_installed")
    state = app_state()
    try:
        if start:
            thalamus.ensure_running(exe, state.config_path, state.instance.logs_dir)
            return Switched("running")
        return Switched("stopped" if thalamus.stop(exe) else "not_running")
    except thalamus.ThalamusError as exc:
        heading = t(not_started if start else not_stopped)
        output = str(exc) or t(NO_OUTPUT, log=f"logs/{thalamus.LOG_NAME}")
        return Switched("failed", f"{heading}\n{output}")
