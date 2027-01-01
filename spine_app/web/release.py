"""What the pages say of a newer Dr.Thimble (spine_app.release_check) and of the update to it
(spine_app.update_prepare): the card at the end of the overview, the page that shows the update's
steps, and what the card "New versions" of the settings shows (settings/data.py).

The overview shows what is known at once; when a check is due, htmx then asks GET /release, which
waits for it, so the page itself never waits for GitHub. A check that fails says so in the settings
only. Nothing is asked when Spine is not installed from a published Dr.Thimble (installed_build),
and nothing by itself while [app] update_check is off. What became of an update is told in any case
(update_result), until the user has seen it (POST /release/seen).

POST /release/update starts an update and leads to GET /release/progress, which asks GET
/release/step every second. Once the helper is started it is about to stop Spine: from then on
app.js waits until a Spine answers again."""
from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import flask

from spine_app.actions import Busy
from spine_app.app_table import read_app_settings
from spine_app.companions import COMPANIONS, switched_on
from spine_app.i18n import text_key
from spine_app.release_check import (CheckState, Release, due, is_published, newer, read_state,
                                     refresh)
from spine_app.update_data import MANIFEST
from spine_app.update_helper import BACKUP, BACKUP_NEW, RESTORE_TEXT, STATE, shown
from spine_app.update_prepare import LOG_NAME, can_update, clear_result, read_result
from spine_app.version import installed_version, split_version
from spine_app.web.run_panel import busy_code
from spine_app.web.state import app_state

LOG_LINES = 20                      # of the helper's log, below an update that did not work
_LOG_BYTES = 64 * 1024              # read from its end for them

# The sentences of the steps (Update.step) and of why an update did not begin (PrepareError.code).
STEP_TEXTS = {"check": text_key("release.steps.check"),
              "download": text_key("release.steps.download"),
              "unpack": text_key("release.steps.unpack"),
              "helper": text_key("release.steps.helper")}
ERRORS = {"download": text_key("release.errors.download"),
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


def release_card(*, result_only: bool = False) -> dict | None:
    """What the overview shows without asking anyone, None for no card; with `result_only` no
    release, as the settings show it while there is no overview. The `installed` build, the
    newer `release` (None: none known, or none to offer while an update runs or has to be mended),
    whether Spine can update to it by itself (`can_update`) and the names of the apps that would not
    start again after it (`stays_off`), whether a check is `due`, and the `result` of an update
    (update_result)."""
    build, result = installed_build(), update_result()
    look = not result_only and build is not None and check_enabled()
    if result is None and not look:
        return None
    card = {"installed": build, "release": None, "can_update": False, "stays_off": [],
            "due": False, "result": result, "result_only": result_only}
    if look and (result is None or result["status"] in ("updated", "restored", "aborted")):
        instance = app_state().instance
        state = read_state(instance.updates_dir)
        card["due"] = due(state, datetime.now(UTC))
        new = card["release"] = newer(state, build)
        # After "builds" the button would fail again: the card shows the way by hand.
        by_hand = result is not None and result.get("reason") == ERRORS["builds"]
        if new is not None and not by_hand and can_update(instance, build, new):
            card["can_update"] = True
            on = switched_on(read_app_settings(instance.config_path))
            card["stays_off"] = [app.title for app in COMPANIONS if app not in on]
    return card


def update_result() -> dict | None:
    """What there is to tell of an update, None for nothing: its `status`, which is "preparing"
    (with the sentence of its `step`), "finishing" while the helper is at work, or one of
    update_prepare.Result; the build it was to (`new`); the `reason` (a key of ERRORS' texts) and
    what tells this result from another (`id`, for POST /release/seen; none while it runs); the
    `error` in the words of who failed; the `command` that mends it, as the user types it; the
    folder of its `backup` and the file there that holds the command as well (`restore_text`); the
    path of its `log` and the last lines of that (`log_lines`)."""
    instance, update = app_state().instance, app_state().update
    # `step` first: `error` is set before `step` becomes "".
    step, error = update.step, update.error
    if step:
        return {"status": "preparing", "step": STEP_TEXTS[step]}
    if error is not None:           # newer than state.json: a start forgets the one before
        return {"status": "aborted", "reason": ERRORS[error.code], "error": error.detail,
                "id": f"preparation-{id(error)}"}
    result = read_result(instance.updates_dir)
    if result is None:
        return None
    if result.status == "running":
        return {"status": "finishing"}
    told = {"status": result.status, "new": result.new or "–",
            "id": result.at.isoformat() if result.at else ""}
    if result.status == "updated":
        return told
    log = instance.logs_dir / LOG_NAME
    told |= {"error": result.error, "log": log, "log_lines": _last_lines(log)}
    if result.restore:
        backup = Path(result.restore[-1])
        told["backup"] = backup
    else:
        backup = instance.updates_dir / BACKUP_NEW
    if result.status in ("failed", "interrupted"):
        told["restore_text"] = backup / RESTORE_TEXT
        told["command"] = shown(result.restore) if result.restore else None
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
    backup = backup_at = None
    try:
        # The manifest is written last, so its time is the backup's.
        made = (updates / BACKUP / MANIFEST).stat().st_mtime
        backup, backup_at = updates / BACKUP, datetime.fromtimestamp(made, UTC)
    except OSError:
        pass
    return {"on": check_enabled(), "state": state, "release": newer(state, build),
            "backup": backup, "backup_at": backup_at}


def check_now() -> CheckState:
    """What is known after a check made now, whether one is due or switched on or not."""
    return refresh(app_state().instance.updates_dir, force=True)


@bp.get("/release")
def card():
    """The card after a check, made when one is due; empty when there is nothing to tell. With
    ?only=result that of the settings. Always 200, as htmx takes no other answer in."""
    shown_card = release_card(result_only=flask.request.args.get("only") == "result")
    if shown_card is not None and shown_card["due"]:
        refresh(app_state().instance.updates_dir)
        shown_card = release_card()
        if shown_card is not None:
            shown_card["due"] = False       # asked just now, whatever came of it
    return _not_kept(flask.render_template("_release.html", release_card=shown_card))


@bp.post("/release/update")
def start_update():
    """Start the update the card offers; to its page, also when it runs already."""
    state = app_state()
    if state.update.step:
        return _to_progress()
    new = _offered()
    if new is None:                     # a card from before: the overview shows what holds now
        return flask.redirect(_overview(), code=303)
    try:
        state.update.start(new)
    except Busy as exc:
        if state.update.step:           # two clicks at once
            return _to_progress()
        return flask.redirect(flask.url_for("overview.page", error=busy_code(exc)), code=303)
    return _to_progress()


@bp.get("/release/progress")
def progress():
    """The page of the running update; the overview without one, which tells what became of it."""
    running = app_state().update.step
    if not running:
        return flask.redirect(_overview(), code=303)
    instance = app_state().instance
    return _not_kept(flask.render_template(
        "release_update.html", **_step_context(running), log=instance.logs_dir / LOG_NAME,
        state_file=instance.updates_dir / STATE,
        restore_text=instance.updates_dir / BACKUP_NEW / RESTORE_TEXT))


@bp.get("/release/step")
def step():
    """The running step, asked by htmx every second and by app.js while it waits. Without one the
    update is over, before the helper stopped Spine, or this is the Spine after it: HX-Redirect then
    says where to go."""
    running = app_state().update.step
    if not running:
        response = _not_kept("")
        response.headers["HX-Redirect"] = _overview()
        return response
    return _not_kept(flask.render_template("_release_step.html", **_step_context(running)))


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


def _step_context(step: str) -> dict:
    return {"step": STEP_TEXTS[step], "waits": step == "helper", "home": _overview()}


def _overview() -> str:
    return flask.url_for("overview.page", _anchor="release")


def _to_progress() -> flask.Response:
    return flask.redirect(flask.url_for("release.progress"), code=303)


def _not_kept(body: str) -> flask.Response:
    response = flask.make_response(body)
    response.headers["Cache-Control"] = "no-store"
    return response
