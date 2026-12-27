"""Starting and stopping a companion app (spine_app.companions) from a page: its switch in the
settings (settings/data.py) and its row on the overview (overview.py) both go through switch, each
with its own headings over a failure, which each page renders its own way (422)."""
from __future__ import annotations

from typing import Literal, NamedTuple

from spine_app.companions import COMPANIONS, Companion, CompanionError
from spine_app.i18n import text_key
from spine_app.web.language import t
from spine_app.web.state import app_state

# The part of a route that names a companion: /thalamus, /colliculus.
COMPANION_ROUTE = f"<any({', '.join(app.key for app in COMPANIONS)}):key>"
# What a failure shows when the app printed nothing: the log to look into.
NO_OUTPUT = text_key("apps.no_output")


class Switched(NamedTuple):
    """What switch did: `outcome` "not_installed" (nothing done), "running" (it runs, started or
    already), "stopped" (a running one stopped), "not_running" (a stop found none that answers:
    nothing stopped) or "failed"; `error` the failure's heading on a line of its own over the app's
    output, in the request's language ("" unless "failed")."""
    outcome: Literal["not_installed", "running", "stopped", "not_running", "failed"]
    error: str = ""


def switch(app: Companion, start: bool, not_started: str, not_stopped: str) -> Switched:
    """Find `app` and start it, a running one taking spine.toml over (`start`, Companion.start), or
    stop the running one (Companion.stop). A start or stop that fails is "failed" with the text of
    the key `not_started` or `not_stopped` over the app's output (NO_OUTPUT when there is none)."""
    exe = app.find()
    if exe is None:
        return Switched("not_installed")
    state = app_state()
    try:
        if start:
            app.start(exe, state.config_path, state.instance.logs_dir)
            return Switched("running")
        return Switched("stopped" if app.stop(exe) else "not_running")
    except CompanionError as exc:
        heading = t(not_started if start else not_stopped, name=app.title)
        output = str(exc) or t(NO_OUTPUT, log=f"logs/{app.log_name}")
        return Switched("failed", f"{heading}\n{output}")
