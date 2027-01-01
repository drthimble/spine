"""What the pages say of a newer Dr.Thimble (spine_app.release_check) and of the update to it
(spine_app.update_prepare): the card on the overview, the page of the update, and what the card "New
versions" of the settings shows (settings/data.py).

The overview shows what is known at once; when a check is due, htmx then asks GET /release, which
waits for it, so the page itself never waits for GitHub. A check that fails says so in the settings
only. Nothing is asked when Spine is not installed from a published Dr.Thimble (installed_build),
and nothing by itself while [app] update_check is off. What became of an update is told in any case
(update_result), until the user has seen it (POST /release/seen).

GET /release/update is the page of an update, with the button that starts it (POST) and then its
state, which app.js asks GET /health for (update_status), as the update stops Spine and starts a new
one. The same page is saved into the backup as RESTORE.html."""
from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import flask

from spine_app.actions import Busy
from spine_app.app_table import read_app_settings
from spine_app.i18n import text_key
from spine_app.release_check import (CheckState, Release, due, is_published, newer, read_state,
                                     refresh)
from spine_app.update_data import MANIFEST
from spine_app.update_helper import RESTORE_PAGE, backup_folder, restore_command, shown
from spine_app.update_prepare import LOG_NAME, can_update, clear_result, read_result
from spine_app.version import installed_version, split_version
from spine_app.web.run_panel import busy_code
from spine_app.web.state import app_state

LOG_LINES = 20                      # of the helper's log, below an update that did not work
_LOG_BYTES = 64 * 1024              # read from its end for them

# Why an update did not begin (PrepareError.code).
ERRORS = {"download": text_key("release.errors.download"),
          "tools": text_key("release.errors.tools"),
          "checksum": text_key("release.errors.checksum"),
          "zip": text_key("release.errors.zip"),
          "space": text_key("release.errors.space"),
          "builds": text_key("release.errors.builds"),
          "list": text_key("release.errors.list"),
          "write": text_key("release.errors.write")}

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
    """What the overview shows without asking anyone, None for no card: the `installed` build, the
    newer `release` (None: none known, or none to offer while an update runs), whether Spine can
    update to it by itself (`can_update`), whether a check is `due`, and the `result` of an update
    (update_result)."""
    build, result = installed_build(), update_result()
    look = build is not None and check_enabled()
    if result is None and not look:
        return None
    card = {"installed": build, "release": None, "can_update": False, "due": False,
            "result": result}
    if look and (result is None or result["status"] != "running"):
        instance = app_state().instance
        state = read_state(instance.updates_dir)
        card["due"] = due(state, datetime.now(UTC))
        new = card["release"] = newer(state, build)
        # After "builds" the button would fail again: the card shows the way by hand.
        by_hand = result is not None and result.get("reason") == ERRORS["builds"]
        card["can_update"] = (new is not None and not by_hand
                              and can_update(instance, build, new))
    return card


def update_status() -> str | None:
    """How the update is, as one word: "running", "refused" (the preparation failed), or the status
    of update_prepare.Result; None without one."""
    update = app_state().update
    if update.running:
        return "running"
    if update.error is not None:
        return "refused"
    result = read_result(app_state().instance.updates_dir)
    return None if result is None else result.status


def update_result() -> dict | None:
    """What there is to tell of an update, None for nothing: its `status` ("running" or one of
    update_prepare.Result); the build it was to (`new`); the `reason` (a key of ERRORS' texts) and
    what tells this result from another (`id`, for POST /release/seen; none while it runs); the
    `error` in the words of who failed; the `command` that mends it, as the user types it, and the
    file that holds it as well (`saved`); the path of its `log` and the last lines of that
    (`log_lines`)."""
    instance, update = app_state().instance, app_state().update
    # `running` first: `error` is set before it ends.
    if update.running:
        return {"status": "running"}
    if update.error is not None:    # newer than state.json: a start forgets the one before
        return {"status": "aborted", "reason": ERRORS[update.error.code],
                "error": update.error.detail, "id": f"preparation-{id(update.error)}"}
    result = read_result(instance.updates_dir)
    if result is None:
        return None
    if result.status == "running":
        return {"status": "running"}
    told = {"status": result.status, "new": result.new or "–", "id": result.at.isoformat()}
    if result.status != "updated":
        log = instance.logs_dir / LOG_NAME
        told |= {"error": result.error, "log": log, "log_lines": _last_lines(log)}
    if result.status in ("failed", "interrupted"):
        told |= {"command": shown(result.restore), "saved": Path(result.restore[-1], RESTORE_PAGE)}
    return told


def _last_lines(path: Path) -> list[str]:
    try:
        with path.open("rb") as file:
            file.seek(max(0, file.seek(0, os.SEEK_END) - _LOG_BYTES))
            return file.read().decode("utf-8", "replace").splitlines()[-LOG_LINES:]
    except OSError:
        return []


def versions_card() -> dict | None:
    """What the settings show: whether the app looks by itself (`on`), what the last check found
    (`state`, a CheckState), the newer `release` (None: none known), and the folder of the last
    update's `backup` (None: none) with when it was made (`backup_at`); None without
    installed_build."""
    build = installed_build()
    if build is None:
        return None
    updates = app_state().instance.updates_dir
    state = read_state(updates)
    # The manifest is written last, so its time is the backup's.
    made = {path.stat().st_mtime: path.parent for path in updates.glob(f"backup-*/{MANIFEST}")}
    backup = made[max(made)] if made else None
    backup_at = datetime.fromtimestamp(max(made), UTC) if made else None
    return {"on": check_enabled(), "state": state, "release": newer(state, build),
            "backup": backup, "backup_at": backup_at}


def check_now() -> CheckState:
    """What is known after a check made now, whether one is due or switched on or not."""
    return refresh(app_state().instance.updates_dir, force=True)


@bp.get("/release")
def card():
    """The card after a check, made when one is due; empty when there is nothing to tell. Always
    200, as htmx takes no other answer in."""
    shown_card = release_card()
    if shown_card is not None and shown_card["due"]:
        refresh(app_state().instance.updates_dir)
        shown_card = release_card()
        if shown_card is not None:
            shown_card["due"] = False       # asked just now, whatever came of it
    return _not_kept(flask.render_template("_release.html", release_card=shown_card))


@bp.get("/release/update")
def update_page():
    """The page of the update that runs or can be started; the overview without either."""
    update = app_state().update
    if update.running:
        return _not_kept(_render(update.release, update.backup, running=True))
    new = _offered()
    if new is None:
        return flask.redirect(_overview(), code=303)
    error = update.error
    return _not_kept(_render(new, _backup(new), error=error and error.detail,
                             reason=error and ERRORS[error.code]))


@bp.post("/release/update")
def start_update():
    """Start the update; to its page, also when it runs already."""
    update, new = app_state().update, _offered()
    if not update.running:
        if new is None:                 # a page from before: the overview shows what holds now
            return flask.redirect(_overview(), code=303)
        backup = _backup(new)
        static = Path(flask.current_app.static_folder)
        css = "".join((static / name).read_text(encoding="utf-8") for name in ("base.css", "app.css"))
        try:
            update.start(new, backup, _render(new, backup, css=css))
        except Busy as exc:
            if not update.running:      # else two clicks at once
                return flask.redirect(flask.url_for("overview.page", error=busy_code(exc)),
                                      code=303)
    return flask.redirect(flask.url_for("release.update_page"), code=303)


@bp.post("/release/seen")
def seen():
    """The user has read what became of the update: forget it, unless another one has ended since
    the page was made (`id`)."""
    update, result = app_state().update, update_result()
    sent = flask.request.form.get("id")
    if result is not None and sent is not None and sent == result.get("id"):
        update.error = None
        clear_result(app_state().instance.updates_dir)
    return flask.redirect(flask.url_for("overview.page"), code=303)


def _offered() -> Release | None:
    """The release Spine can update to by itself."""
    build, instance = installed_build(), app_state().instance
    new = newer(read_state(instance.updates_dir), build)
    return new if new is not None and can_update(instance, build, new) else None


def _backup(new: Release) -> Path:
    return backup_folder(app_state().instance.updates_dir.absolute(), new.build)


def _render(new: Release, backup: Path, **more: object) -> str:
    return flask.render_template("release_update.html", new=new, installed=installed_build(),
                                 command=shown(restore_command(backup)),
                                 saved=backup / RESTORE_PAGE, **more)


def _overview() -> str:
    return flask.url_for("overview.page", _anchor="release")


def _not_kept(body: str) -> flask.Response:
    response = flask.make_response(body)
    response.headers["Cache-Control"] = "no-store"
    return response
