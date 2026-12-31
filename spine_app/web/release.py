"""What the pages say of a newer Dr.Thimble (spine_app.release_check): the card at the end of the
overview, and what the card "New versions" of the settings shows (settings/data.py). The overview
shows what is known at once; when a check is due, htmx then asks GET /release, which waits for it,
so the page itself never waits for GitHub. A check that fails says so in the settings only. Nothing
is asked or shown when Spine is not installed from a published Dr.Thimble (installed_build), and
nothing by itself while [app] update_check is off."""
from __future__ import annotations

from datetime import UTC, datetime

import flask

from spine_app.app_table import read_app_settings
from spine_app.release_check import (CheckState, due, is_published, newer, read_state,
                                     refresh)
from spine_app.version import installed_version, split_version
from spine_app.web.state import app_state

bp = flask.Blueprint("release", __name__)


def installed_build() -> str | None:
    """The build of the published Dr.Thimble Spine is installed from; None from PyPI, from the
    source code or from a package built for development."""
    version = installed_version()
    build = None if version is None else split_version(version)[1]
    return build if is_published(build) else None


def check_enabled() -> bool:
    """Whether the app looks for a newer version by itself; not while it cannot use [app]."""
    settings = read_app_settings(app_state().config_path)
    return settings.error is None and settings.update_check


def release_card() -> dict | None:
    """What the overview shows without asking anyone: the `installed` build, the newer `release`
    (None: none known) and whether a check is `due`; None when there is nothing to look for."""
    build = installed_build()
    if build is None or not check_enabled():
        return None
    state = read_state(app_state().instance.updates_dir)
    return {"installed": build, "release": newer(state, build),
            "due": due(state, datetime.now(UTC))}


def versions_card() -> dict | None:
    """What the settings show: whether the app looks by itself (`on`), what the last check found
    (`state`, a CheckState) and the newer `release` (None: none known); None without
    installed_build."""
    build = installed_build()
    if build is None:
        return None
    state = read_state(app_state().instance.updates_dir)
    return {"on": check_enabled(), "state": state, "release": newer(state, build)}


def check_now() -> CheckState:
    """What is known after a check made now, whether one is due or switched on or not."""
    return refresh(app_state().instance.updates_dir, force=True)


@bp.get("/release")
def card():
    """The card after a check, made when one is due; empty when there is nothing new. Always 200,
    as htmx takes no other answer in."""
    shown = release_card()
    if shown is not None:
        state = refresh(app_state().instance.updates_dir)
        shown |= {"release": newer(state, shown["installed"]), "due": False}
    response = flask.make_response(flask.render_template("_release.html", release_card=shown))
    response.headers["Cache-Control"] = "no-store"
    return response
