"""The home wiki, set up by the app: once spine.toml has [enrich] (summaries are made), the app
makes sure it has a home wiki, a local one without forge (HOME_SINK), and its working copy, a git
repository the CLI creates without pages (`spine wiki init --pages no`). Further wikis, those with a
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
from spine_app.config_edit import ConfigRejected, edit_config, set_named
from spine_app.queries.ssot import load_checked

HOME_NAME = "home"
# Its table [sinks.home] (HOME_NAME): a local wiki names no connection.
HOME_SINK = {"provider": "wiki", "repo": "wikis/home", "home": True}
NAME_TAKEN = "cannot set up the home wiki: a sink is already named 'home'"
# A wiki's chat files and commits carry the top-level author, and it is a new wiki's maintainer:
# the home wiki waits for it (the settings ask for it).
NEEDS_AUTHOR = "the home wiki waits for an author: set `author` in spine.toml"


def ensure_home_wiki(config_path: Path, *, command: Sequence[str] = SPINE) -> str | None:
    """Set up the home wiki of the spine.toml at `config_path`, as far as it is missing: None
    when there is nothing to do or it is set up now, else why not, in English for the log (the
    settings page names only a code). Nothing to do for a spine.toml the core rejects (the
    settings show why) or one without [enrich]; NEEDS_AUTHOR for one without `author` (a wiki's
    chat files carry it; the core refuses a wiki without it). Without a wiki that has home =
    true, HOME_SINK is added as [sinks.home] (a sink named "home" already, or a change the core
    refuses, is the message instead). Then a home wiki without a connection whose working copy is missing gets
    one from `spine wiki init --sink <name> --pages no` (run with `command`; its _meta/wiki.toml:
    no topic pages); its output is the message when it fails."""
    config_path = Path(config_path)
    cfg, _ = load_checked(config_path)
    if cfg is None or cfg.enrich is None:
        return None
    if cfg.author is None:              # the core refuses any wiki without it: none is there
        return NEEDS_AUTHOR
    if not any(sink.provider == "wiki" and sink.home for sink in cfg.sinks.values()):
        if HOME_NAME in cfg.sinks:
            return NAME_TAKEN
        try:
            edit_config(config_path,
                        lambda doc: set_named(doc, "sinks", HOME_NAME, dict(HOME_SINK)))
        except ConfigRejected as exc:
            return f"cannot set up the home wiki: {exc}"
        except OSError as exc:
            return f"cannot set up the home wiki: {os_reason(exc)}"
        cfg, error = load_checked(config_path)
        if cfg is None:                     # changed by hand meanwhile
            return f"cannot set up the home wiki: {error}"
    home = home_wiki(cfg)
    # As the core's check_repo tells it: a dangling link is not missing.
    if home is None or home.forge is not None or os.path.lexists(home.repo):
        return None
    rc, output, _ = run_spine(config_path, ("wiki", "init", "--sink", home.name, "--pages", "no"),
                              command=command)
    if rc != 0:
        return (f"cannot create the home wiki's working copy: "
                f"{output.strip() or f'spine wiki init ended with rc {rc}'}")
    return None
