"""The home wiki, set up by the app: once spine.toml has [enrich] (summaries are made), the app
makes sure it has a home wiki, a local one without forge and without pages (HOME_SINK), and its
working copy, a git repository the CLI creates (`spine wiki init`). Further wikis, those with a
forge, and the summary banks copy from it. The app writes spine.toml through
config_edit.edit_config and leaves the repository to the CLI (actions.run_spine). No Flask here:
the launcher calls this at the start, the settings after saving the language model."""
from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path

from spine.config import home_wiki
from spine.errtext import os_reason
from spine_app.actions import SPINE, run_spine
from spine_app.config_edit import ConfigRejected, append_table, edit_config
from spine_app.queries.ssot import load_checked

HOME_NAME = "home"
HOME_SINK = {"name": HOME_NAME, "provider": "wiki", "repo": "wikis/home", "home": True,
             "maintain_pages": False}
NAME_TAKEN = "Die eigene Wiki lässt sich nicht anlegen: ein Ziel heißt schon „home“."


def ensure_home_wiki(config_path: Path, *, command: Sequence[str] = SPINE) -> str | None:
    """Set up the home wiki of the spine.toml at `config_path`, as far as it is missing: None
    when there is nothing to do or it is set up now, else why not (German, for the log or the
    page). Nothing to do for a spine.toml the core rejects (the settings show why) or one
    without [enrich]. Without a wiki that has home = true, HOME_SINK is appended (a sink named
    "home" already, or a change the core refuses, is the message instead). Then a home wiki
    without forge whose working copy is missing gets one from `spine wiki init --sink <name>`
    (run with `command`); its output is the message when it fails."""
    config_path = Path(config_path)
    cfg, _ = load_checked(config_path)
    if cfg is None or cfg.enrich is None:
        return None
    if not any(sink.provider == "wiki" and sink.home for sink in cfg.sinks.values()):
        if HOME_NAME in cfg.sinks:
            return NAME_TAKEN
        try:
            edit_config(config_path, lambda doc: append_table(doc, "sink", dict(HOME_SINK)))
        except ConfigRejected as exc:
            return f"Die eigene Wiki lässt sich nicht anlegen: {exc}"
        except OSError as exc:
            return f"Die eigene Wiki lässt sich nicht anlegen: {os_reason(exc)}"
        cfg, error = load_checked(config_path)
        if cfg is None:                     # changed by hand meanwhile
            return f"Die eigene Wiki lässt sich nicht anlegen: {error}"
    home = home_wiki(cfg)
    # As the core's check_repo tells it: a dangling link is not missing.
    if home is None or home.forge is not None or os.path.lexists(home.repo):
        return None
    rc, output = run_spine(config_path, ("wiki", "init", "--sink", home.name), command=command)
    if rc != 0:
        return (f"Die Arbeitskopie der eigenen Wiki lässt sich nicht anlegen: "
                f"{output.strip() or f'spine wiki init endete mit {rc}'}")
    return None
