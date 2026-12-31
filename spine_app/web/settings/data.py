"""The settings' page Data & instance: the Backup card, which downloads a backup zip of the parts
ticked (the database, the home wiki, the configuration) and restores one, a card per
companion app (spine_app.companions), whose switch in [app] starts it with Spine (save_companion),
the card "New versions" (web.release.versions_card: the switch of the check, save_versions, and
"Check now", check_versions), which only a Spine installed from a published Dr.Thimble has, and the
Instance card:
Spine's version (spine_app.version) and where the instance keeps its files (page_context): its
folder, spine.toml, the SSOT and the logs, shown here once.

"Download": `spine backup <zip> --only <the ticked parts>` writes the zip into a file of its own
below the instance's backup_dir, waited for in the request (actions.run_spine, BACKUP_TIMEOUT:
one SQLite copy of a local file and the text files of the wiki and the config), and the page
sends that file as spine-<date>.zip and removes it once the response is closed; copies an app
left (it ended mid-download) go when the app starts (ssot_copies). Without a
tick nothing runs (NO_PART); the tick of the home wiki is greyed with the core's reason when the
instance has none to save (page_context, spine.backup_wiki.backup_home). The core's refusal
stands at the card (422).
"Restore" takes a backup zip as an upload into the instance's restore_dir as RESTORE_FILE (an
earlier one is replaced) and shows the preview of `spine restore` (run_spine, RESTORE_TIMEOUT) of
every part the zip has on a page of its own (restore.html, _show_preview), with a tick per part
of the zip's stamp, all ticked. "Update preview" (repreview, a plain submit) shows the preview
anew with `--only <the ticked parts>`, the ticks as sent. "Restore now" starts `spine restore
<file> --only <the parts previewed> --yes` as a job that cannot be cancelled
(actions.restore_plan, which removes the file after it): a restore killed mid-swap could leave
no database. Its form carries the parts the preview was made of, so a tick changed since
restores nothing that was not previewed. A file that is no backup zip is refused at the card by
the core, the file removed; a refusal of a zip's part (a spine.toml that is no valid config
here, say) stands on the preview's page with the ticks and without "Restore now", so the part
can be unticked. The uploaded zip may hold an old SSOT in full, chats deleted since included:
the job, a refusal at the card and the preview's "Cancel" (cancel_restore) remove it, and the
app's start removes restore_dir (an upload left without either, a confirmation refused while a
job ran, say) and the copy a killed restore left beside the SSOT (ssot_copies).
Upload, update, confirmation and "Cancel" are refused while a job runs (it may be the restore
reading the file) or another short action holds the runner. An upload above MAX_CONTENT_LENGTH
says so at this card (settings.too_large).

The backup, the upload with its preview, its update and "Cancel" are no jobs: each holds the
runner (Runner.hold) while it runs, so it is refused while a job runs or another such action
holds it (job_error, busy_code), and no job starts from another tab meanwhile."""
from __future__ import annotations

import logging
import shutil
import uuid
from datetime import date
from pathlib import Path

import flask

from spine.backup import RESTORE_ASK
from spine.backup_wiki import backup_home
from spine.backup_zip import PARTS, BackupError, open_backup
from spine.config import Config
from spine.errtext import os_reason
from spine.messages import Message, coded_text
from spine.wiki.git import WikiRepoError
from spine_app.actions import Busy, restore_plan, run_spine
from spine_app.app_table import read_app_settings
from spine_app.companions import COMPANIONS, companion_of
from spine_app.config_edit import app_table
from spine_app.i18n import text_key
from spine_app.queries.ssot import load_checked
from spine_app.version import installed_version, split_version
from spine_app.web.companion_switch import COMPANION_ROUTE, switch
from spine_app.web.language import core_text, question_preview, run_refusal, t
from spine_app.web.release import check_now, versions_card
from spine_app.web.run_panel import busy_code, job_error, start_job
from spine_app.web.settings import (NO_FILE, _edit, render, saved, settings_url,
                                    upload_limit)
from spine_app.web.state import app_state

bp = flask.Blueprint("data", __name__)

log = logging.getLogger(__name__)

BACKUP_TIMEOUT = 600
# "Restore": the file of the upload in restore_dir (one at a time), how long the page waits for
# the preview, and the key of the job's title (a job keeps the title of the language it was
# started in).
RESTORE_FILE = "upload.zip"
RESTORE_TIMEOUT = 120
RESTORE_TITLE = text_key("settings.data.restore")
# A download, an updated preview or a restore without a tick.
NO_PART = text_key("settings.restore.no_part")
# A companion app is not installed (its row on the overview says so too).
NOT_INSTALLED = text_key("apps.not_installed")
# The heading over the app's output when a start or stop failed (the switch is saved).
NOT_STARTED = text_key("settings.apps.not_started")
NOT_STOPPED = text_key("settings.apps.not_stopped")
# The card's confirmation (settings.DONE) by what companion_switch.switch did.
SWITCH_DONE = {"not_installed": "saved", "running": "started", "stopped": "stopped",
               "not_running": "not_running"}


@bp.get("/settings/data")
def page():
    return render(part="data")


def page_context() -> dict:
    """What the page shows of the instance (the Instance card): Spine's release and the build
    number of its package (`spine_release`, `spine_build`: None without metadata, the build
    also when run from the source code), its folder, its spine.toml, its SSOT (None while the
    core rejects spine.toml: its `db` cannot be known) and its logs folder; the upload limit
    of a backup to restore; why the Backup card's tick of the home wiki is greyed
    (_no_wiki_part), None when it is not; and per companion app (`companions`) whether its
    switch in [app] is on (off while [app] is unusable) and whether it is installed; and the card
    of new versions (`versions`, None: none)."""
    instance = app_state().instance
    cfg, _ = load_checked(instance.config_path)
    settings = read_app_settings(instance.config_path)
    version = installed_version()
    spine_release, spine_build = (None, None) if version is None else split_version(version)
    return dict(spine_release=spine_release, spine_build=spine_build,
                upload_limit=upload_limit(), instance_home=instance.home,
                db_path=None if cfg is None else Path(cfg.db),
                logs_dir=instance.logs_dir, no_wiki_part=_no_wiki_part(cfg),
                companions=[{"app": app, "on": getattr(settings, app.key),
                             "installed": app.find() is not None} for app in COMPANIONS],
                versions=versions_card())


def _no_wiki_part(cfg: Config | None) -> str | None:
    """Why a backup of the instance with the config `cfg` (None: the core rejects it) has no
    part `wiki`, in the page's language: the core's reason (backup_home: no home wiki, its
    forge keeps it, no working copy; a working copy that is no repo top, as git says); None
    when it has one. A home wiki without a file git sees is not told here: the core leaves the
    part out and says so in its output."""
    try:
        _, why = backup_home(cfg)
    except WikiRepoError as exc:
        return core_text(str(exc))
    return None if why is None else core_text(coded_text(why))


@bp.post(f"/settings/{COMPANION_ROUTE}")
def save_companion(key: str):
    """The switch of a companion app (`on`, sent only while ticked): on, [app] <key> = true is
    written and the app started (a running one takes spine.toml over); off, the key goes (and [app]
    with it when nothing else is left in it) and a running app is stopped (companion_switch). The
    confirmation says which, and that none was stopped when none runs or answers. A start or stop
    that fails leaves the switch saved (the next start of Spine tries again) and shows the app's
    output at the card under its heading (422). Switching on without the app installed is refused
    at the card (the card greys the box then); switching off works without it."""
    companion = companion_of(key)
    on = "on" in flask.request.form
    if on and companion.find() is None:
        return render(422, key, t(NOT_INSTALLED, name=companion.title))

    def change(doc) -> None:
        app = app_table(doc, create=on)
        if on:
            app[key] = True
        elif app is not None:
            app.pop(key, None)
            if not app:
                del doc["app"]

    refused = _edit(key, change, {})
    if refused is not None:
        return refused
    switched = switch(companion, on, NOT_STARTED, NOT_STOPPED)
    if switched.error:
        return render(422, key, switched.error)
    return saved(key, SWITCH_DONE[switched.outcome])


@bp.post("/settings/versions")
def save_versions():
    """The switch of the check for new versions (`on`, sent only while ticked): off, [app]
    update_check = false is written; on, the default, the key goes (and [app] with it when nothing
    else is left in it)."""
    if versions_card() is None:
        flask.abort(404)
    on = "on" in flask.request.form

    def change(doc) -> None:
        app = app_table(doc, create=not on)
        if not on:
            app["update_check"] = False
        elif app is not None:
            app.pop("update_check", None)
            if not app:
                del doc["app"]

    return _edit("versions", change, {}) or saved("versions")


@bp.post("/settings/versions/check")
def check_versions():
    """"Check now": back to the card, which shows what is known, or why GitHub gave no answer (no
    confirmation then)."""
    if versions_card() is None:
        flask.abort(404)
    if check_now().error is None:
        return saved("versions", "checked")
    return flask.redirect(settings_url("versions", open="versions"), code=303)


@bp.post("/settings/backup")
def backup():
    """The parts ticked (the form's `parts`, each once) as the download spine-<date>.zip:
    `spine backup <zip> --only <parts>` into a new file below the instance's backup_dir, sent
    and removed once the response is closed. Without a part the card says so (NO_PART); a part
    the card does not offer it refuses before the core runs (_unknown_part). The runner is held
    until the zip is made; sending it reads the zip alone."""
    parts = _parts()
    if not parts:
        return render(422, "backup", t(NO_PART))
    unknown = _unknown_part(parts)
    if unknown is not None:
        return render(422, "backup", unknown)
    try:
        with app_state().runner.hold("backup"):
            return _backup(parts)
    except Busy as exc:
        return render(422, "backup", job_error(busy_code(exc)))


def _backup(parts: tuple[str, ...]):
    state = app_state()
    folder = state.instance.backup_dir
    try:
        folder.mkdir(exist_ok=True)
    except OSError as exc:
        return render(422, "backup", t("settings.data.errors.no_backup",
                                       reason=os_reason(exc)))
    out = folder / f"{uuid.uuid4().hex}.zip"
    rc, output, messages = run_spine(state.config_path,
                                     ("backup", str(out), "--only", ",".join(parts)),
                                     timeout=BACKUP_TIMEOUT)
    if rc != 0:
        out.unlink(missing_ok=True)
        return render(422, "backup", run_refusal(output, messages)
                      or f"spine backup ended with rc {rc}")
    response = flask.send_file(out, as_attachment=True,
                               download_name=f"spine-{date.today():%Y-%m-%d}.zip")
    # A passed-through response never calls its close functions (Werkzeug hands the server the
    # file wrapper alone), so the copy would stay; streamed, closing the response closes the
    # file first, then removes it (on Windows too).
    response.direct_passthrough = False
    response.call_on_close(lambda: out.unlink(missing_ok=True))
    return response


@bp.post("/settings/restore")
def restore():
    """Take the backup zip sent as `file` into the upload (_upload) and show the preview of
    `spine restore` of every part it has (_show_preview). The runner is held from the upload to
    the preview."""
    try:
        with app_state().runner.hold("restore preview"):
            return _restore()
    except Busy as exc:
        return render(422, "backup", job_error(busy_code(exc)))


def _restore():
    upload = flask.request.files.get("file")    # above MAX_CONTENT_LENGTH: too_large
    if upload is None or not upload.filename:
        return render(422, "backup", t(NO_FILE))
    path = _upload()
    try:
        path.parent.mkdir(exist_ok=True)
        with open(path, "wb") as out:       # an earlier upload is replaced
            shutil.copyfileobj(upload.stream, out, 1024 * 1024)
    except OSError as exc:
        try:
            path.unlink(missing_ok=True)
        except OSError as gone:             # restore_dir no folder, or the file open elsewhere
            log.warning("cannot remove the upload %s: %s", path, os_reason(gone))
        return render(422, "backup", t("settings.file_not_saved", reason=os_reason(exc)))
    return _show_preview(path, None)


@bp.post("/settings/restore/preview")
def repreview():
    """"Update preview": the preview of the upload anew, of the parts ticked (the form's
    `parts`; _show_preview). No upload, or a part the page does not offer (_unknown_part), is
    refused at the card. The runner is held for the preview."""
    path = _upload()
    parts = _parts()
    unknown = _unknown_part(parts)
    if unknown is not None:
        return render(422, "backup", unknown)
    try:
        with app_state().runner.hold("restore preview"):
            if not path.is_file():
                return render(422, "backup", t("settings.data.errors.no_upload"))
            return _show_preview(path, parts)
    except Busy as exc:
        return render(422, "backup", job_error(busy_code(exc)))


def _show_preview(path: Path, parts: tuple[str, ...] | None):
    """The page restore.html for the upload at `path`: the preview of `spine restore` of the
    `parts` (`--only`; None: every part the zip has), a tick per part of the zip's stamp,
    ticked as chosen, what is missing after it by the parts chosen, and "Restore now" with
    those parts. A file that is no backup zip (open_backup refuses it, or it is gone) is the
    core's refusal at the card, the file removed. A zip's preview that fails (a part the core
    refuses) or no part ticked (NO_PART, the core not run) is the page with the refusal and the
    ticks, without "Restore now" (422), the upload kept."""
    in_backup = _parts_in(path)
    if parts == () and in_backup is not None:
        return _preview_page(in_backup, (), refusal=t(NO_PART))
    only = () if parts is None else ("--only", ",".join(parts))
    rc, output, messages = run_spine(app_state().config_path, ("restore", str(path), *only),
                                     timeout=RESTORE_TIMEOUT)
    preview = question_preview(rc, output, messages, RESTORE_ASK)
    refusal = None if preview is not None else (run_refusal(output, messages)
                                                or f"spine restore ended with rc {rc}")
    if in_backup is None:
        path.unlink(missing_ok=True)
        return render(422, "backup", refusal or t("settings.data.errors.no_upload"))
    chosen = in_backup if parts is None else parts
    return _preview_page(in_backup, chosen, preview=preview, refusal=refusal)


def _preview_page(in_backup: tuple[str, ...], chosen: tuple[str, ...], *,
                  preview: list[str] | None = None, refusal: str | None = None):
    """restore.html for a zip whose stamp names the parts `in_backup`, the ticks set for
    `chosen`: the `preview` (its lines, 200), or the `refusal` instead (422)."""
    return (flask.render_template("restore.html", preview=preview, refusal=refusal,
                                  in_backup=in_backup, chosen=chosen),
            422 if refusal else 200)


def _parts_in(path: Path) -> tuple[str, ...] | None:
    """The parts the stamp of the backup zip at `path` names; None for a file open_backup
    refuses or cannot open."""
    try:
        with open_backup(path) as z:
            return z.stamp.parts
    except (BackupError, OSError):
        return None


@bp.post("/settings/restore/confirm")
def confirm_restore():
    """Start `spine restore <upload> --only <parts> --yes` as a job that cannot be cancelled
    (restore_plan, which removes the upload after it), of the parts the page previewed (the
    form's hidden `parts`; none: NO_PART, a part the page does not offer: _unknown_part, both at
    the card). Refused to start (a job runs, another action holds the runner), the upload stays
    for the preview's "Cancel" or the app's next start."""
    path = _upload()
    if not path.is_file():
        return render(422, "backup", t("settings.data.errors.no_upload"))
    parts = _parts()
    if not parts:
        return render(422, "backup", t(NO_PART))
    unknown = _unknown_part(parts)
    if unknown is not None:
        return render(422, "backup", unknown)
    code = start_job(t(RESTORE_TITLE), restore_plan(path, parts), cancellable=False)
    if code is None:        # to the run panel (the form's anchor is the card's)
        return flask.redirect(flask.url_for("data.page", _anchor="run"), code=303)
    return render(422, "backup", job_error(code))


def _parts() -> tuple[str, ...]:
    """The parts the form ticked (its `parts`), each once, in their order."""
    return tuple(dict.fromkeys(flask.request.form.getlist("parts")))


def _unknown_part(parts: tuple[str, ...]) -> str | None:
    """The refusal of the first of `parts` that is not one of PARTS (the core's text of
    `backup.unknown_part`, in the page's language), None when all are: a part the page does not
    offer is refused, never left out quietly."""
    unknown = next((part for part in parts if part not in PARTS), None)
    if unknown is None:
        return None
    return core_text(coded_text(Message("backup.unknown_part",
                                        {"part": unknown, "parts": ", ".join(PARTS)})))


@bp.post("/settings/restore/cancel")
def cancel_restore():
    """"Cancel" of the preview: remove the upload and go back to the card. Refused while a job
    runs, which may be the restore reading it, and while another action holds the runner, which
    may be the upload of a new preview writing it."""
    try:
        with app_state().runner.hold("restore cancel"):
            _upload().unlink(missing_ok=True)
    except Busy as exc:
        return render(422, "backup", job_error(busy_code(exc)))
    except OSError as exc:
        return render(422, "backup", t("settings.data.errors.not_removed",
                                       reason=os_reason(exc)))
    return flask.redirect(flask.url_for("data.page", open="backup", _anchor="backup"),
                          code=303)


def _upload() -> Path:
    """Where the backup to restore lands: RESTORE_FILE in the instance's restore_dir."""
    return app_state().instance.restore_dir / RESTORE_FILE

