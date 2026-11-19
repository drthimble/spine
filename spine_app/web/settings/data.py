"""The settings' page Data & instance: the Backup card, which downloads a backup zip of the parts
ticked (the database, the home wiki, the configuration) and restores one, and the Instance card,
where the instance keeps its files (page_context): its folder, spine.toml, the SSOT and the logs,
shown here once.

"Download": `spine backup <zip> --only <the ticked parts>` writes the zip into a file of its own
below the instance's backup_dir, waited for in the request (actions.run_spine, BACKUP_TIMEOUT:
one SQLite copy of a local file and the text files of the wiki and the config), and the page
sends that file as spine-<date>.zip and removes it once the response is closed; copies an app
left (it ended mid-download) go when the app starts (instance.remove_ssot_copies). Without a
tick nothing runs (NO_PART); the tick of the home wiki is greyed with the core's reason when the
instance has none to save (page_context, spine.backup_wiki.backup_home). The core's refusal
stands at the card (422).
"Restore" takes a backup zip as an upload into the instance's restore_dir as RESTORE_FILE (an
earlier one is replaced) and shows the preview of `spine restore` (run_spine, RESTORE_TIMEOUT) of
every part the zip has on a page of its own (restore.html, _show_preview), with a tick per part:
the parts of the zip's stamp (spine.backup_zip.open_backup) ticked as previewed, the others
greyed. "Update preview" (repreview; app.js sends it as a tick changes) shows the preview anew
with `--only <the ticked parts>`, without an upload: the zip is here already. "Restore now"
starts `spine restore <file> --only <the parts previewed> --yes` as a job (actions.restore_plan,
which removes the file after it): its form carries the parts the preview showed, so it restores
what the preview showed, not what a tick says since. A file that is no backup zip is refused at
the card by the core, the file removed; a refusal of a zip's part (a spine.toml that is no valid
config here, say) stands on the preview's page, with its ticks and without "Restore now", so the
part can be unticked. The uploaded zip may hold an old SSOT in full, chats deleted since
included: the job, a refusal at the card and the preview's "Cancel" (cancel_restore, which also
takes the file a cancelled job left) remove it, and the app's start removes restore_dir (a
preview left without either button) and the copy a killed restore job left beside the SSOT
(instance.remove_ssot_copies). "Update preview" and the confirmation are for the upload their
page showed alone: the form carries its fingerprint (upload_fingerprint), and another tab's
upload since is refused as STALE_PREVIEW, kept for its own preview. Upload, update, confirmation
and "Cancel" are refused while a job runs (it may be the restore reading the file); a
confirmation so refused removes the file (its preview may be stale by then) under a hold beside
the job, not when that job is the restore or another action holds the runner (it may be the
upload of a new preview). An upload above MAX_CONTENT_LENGTH says so at this card
(settings.too_large).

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
from spine_app.actions import Busy, Held, restore_plan, run_spine
from spine_app.i18n import text_key
from spine_app.queries.ssot import load_checked
from spine_app.web.language import core_text, run_refusal, t
from spine_app.web.run_panel import busy_code, job_error, start_job
from spine_app.web.settings import NO_FILE, render, upload_limit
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
STALE_PREVIEW = text_key("settings.data.errors.stale_preview")
# A download, an updated preview or a restore without a tick.
NO_PART = text_key("settings.restore.no_part")


@bp.get("/settings/data")
def page():
    return render(part="data")


def page_context() -> dict:
    """What the page shows of the instance (the Instance card): its folder, its spine.toml, its
    SSOT (None while the core rejects spine.toml: its `db` cannot be known) and its logs
    folder; the upload limit of a backup to restore; and why the Backup card's tick of the home
    wiki is greyed (_no_wiki_part), None when it is not."""
    instance = app_state().instance
    cfg, _ = load_checked(instance.config_path)
    return dict(upload_limit=upload_limit(), instance_home=instance.home,
                db_path=None if cfg is None else Path(cfg.db),
                logs_dir=instance.logs_dir, no_wiki_part=_no_wiki_part(cfg))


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
    `parts`; _show_preview), for the upload the page showed alone (_not_previewed); a part the
    page does not offer is refused at the card (_unknown_part). The runner is held for the
    preview. Held by another short action (most likely this page's previous preview: two ticks
    changed in a row), the page stays, its ticks as sent, with the note to try again and without
    "Restore now": there is no other way back to the preview of this upload."""
    path = _upload()
    parts = _parts()
    unknown = _unknown_part(parts)
    if unknown is not None:
        return render(422, "backup", unknown)
    try:
        with app_state().runner.hold("restore preview"):
            return _not_previewed(path) or _show_preview(path, parts)
    except Held as exc:
        in_backup = _parts_in(path)     # read, not written: the holder may be writing it
        if in_backup is None:
            return render(422, "backup", job_error(busy_code(exc)))
        return _preview_page(422, path, in_backup, parts, refusal=job_error(busy_code(exc)),
                             fingerprint=flask.request.form.get("fingerprint", ""))
    except Busy as exc:
        return render(422, "backup", job_error(busy_code(exc)))


def _show_preview(path: Path, parts: tuple[str, ...] | None):
    """The page restore.html for the upload at `path`: the preview of `spine restore` of the
    `parts` (`--only`; None: every part the zip has), its ticks (the parts of the zip's stamp,
    ticked as chosen, the others greyed) and "Restore now" with the parts it shows. A file that
    is no backup zip (open_backup refuses it, or it is gone) is the core's refusal at the card,
    the file removed. A zip's preview that fails (a part the core refuses, no part ticked) is
    the page with the refusal and the ticks, without "Restore now" (422), the upload kept."""
    in_backup = _parts_in(path)
    if parts == ():
        return _preview_page(422, path, in_backup or (), (), refusal=t(NO_PART))
    only = ("--only", ",".join(parts)) if parts is not None else ()
    rc, output, messages = run_spine(app_state().config_path, ("restore", str(path), *only),
                                     timeout=RESTORE_TIMEOUT)
    lines = output.strip().splitlines()
    # A preview is known by the code of its question; the question is its last line (a line
    # after it, say a database error at the end of the run, makes the output no preview), and
    # the preview is the lines before it. A last line that merely reads like it is none.
    shown = rc == 2 and lines and RESTORE_ASK in messages and lines[-1] == RESTORE_ASK.text
    refusal = None if shown else (run_refusal(output, messages)
                                  or f"spine restore ended with rc {rc}")
    if in_backup is None:
        path.unlink(missing_ok=True)
        return render(422, "backup", refusal or t("settings.data.errors.no_upload"))
    chosen = in_backup if parts is None else parts
    if refusal is not None:
        return _preview_page(422, path, in_backup, chosen, refusal=refusal)
    return _preview_page(200, path, in_backup, chosen, preview=lines[:-1])


def _preview_page(status: int, path: Path, in_backup: tuple[str, ...],
                  chosen: tuple[str, ...], *, preview: list[str] | None = None,
                  refusal: str | None = None, fingerprint: str | None = None):
    """restore.html for the upload at `path` whose stamp names the parts `in_backup`, the ticks
    set for `chosen`: the `preview` (its lines), or the `refusal` instead. Its forms carry the
    `fingerprint` (by default the upload's as it is now)."""
    if fingerprint is None:
        fingerprint = upload_fingerprint(path)
    return flask.render_template("restore.html", preview=preview, refusal=refusal,
                                 in_backup=in_backup, chosen=chosen,
                                 fingerprint=fingerprint), status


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
    """Start `spine restore <upload> --only <parts> --yes` as a job (restore_plan, which removes
    the upload after it), of the parts the page previewed (the form's `parts`; none: the card
    says so, NO_PART), for the upload the page previewed alone (_not_previewed). Refused to
    start, the upload goes too (_discard_upload), unless another action holds the runner (it may
    be the upload of a new preview, which writes it)."""
    path = _upload()
    refused = _not_previewed(path)
    if refused is not None:
        return refused
    parts = _parts()
    if not parts:
        return render(422, "backup", t(NO_PART))
    unknown = _unknown_part(parts)
    if unknown is not None:
        return render(422, "backup", unknown)
    code = start_job(t(RESTORE_TITLE), restore_plan(path, parts))
    if code is None:        # to the run panel (the form's anchor is the card's)
        return flask.redirect(flask.url_for("data.page", _anchor="run"), code=303)
    if code != "held":
        _discard_upload(path)
    return render(422, "backup", job_error(code))


def _not_previewed(path: Path):
    """The card's refusal of a form for the upload at `path` that its page did not show (None
    when it did): no upload (no_upload), or the form's `fingerprint` is not the upload's
    (upload_fingerprint): another tab replaced it since, and the card says the preview is out
    of date (STALE_PREVIEW), the new upload kept for its own preview."""
    if not path.is_file():
        return render(422, "backup", t("settings.data.errors.no_upload"))
    previewed = flask.request.form.get("fingerprint", "")
    if not previewed or previewed != upload_fingerprint(path):
        return render(422, "backup", t(STALE_PREVIEW))
    return None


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


def _discard_upload(path: Path) -> None:
    """Remove the upload of a refused confirmation (its preview may be stale by the time a
    job that refused it ends), under a hold beside the job (Runner.hold): left when another
    action holds the runner (the upload of a new preview may be writing it) or the running job
    is a restore (_restores: a second click of the button), which reads it. A file that cannot
    be removed (Windows: open elsewhere) is logged; the app's start removes it."""
    runner = app_state().runner
    try:
        with runner.hold("restore discard", beside_job=True):
            job = runner.current()
            if job is None or job.state != "running" or not _restores(job):
                path.unlink(missing_ok=True)
    except Busy:
        pass
    except OSError as exc:
        log.warning("cannot remove the upload %s: %s", path, os_reason(exc))


def _restores(job) -> bool:
    """Whether `job` runs `spine restore`: its running step's argv or a finished one's, by the
    command, not the title (which keeps its starter's language). Before its first step starts
    (the worker asks the plan) a restore is not known yet: its upload may go, and the job then
    fails loudly on the missing file instead of restoring it."""
    argvs = [step.argv for step in job.steps] + [job.step_argv or ()]
    return any(argv[:1] == ("restore",) for argv in argvs)


@bp.post("/settings/restore/cancel")
def cancel_restore():
    """"Cancel" of the preview: remove the upload (also one a cancelled job left) and go back
    to the card. Refused while a job runs, which may be the restore reading it, and while
    another action holds the runner, which may be the upload of a new preview writing it."""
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


def upload_fingerprint(path: Path) -> str:
    """The upload at `path` as a preview saw it: its size and mtime in ns ("" without a file).
    Another upload replaces the file in place and so changes it: a new mtime, at a file
    system's resolution (ns on APFS, ext4 and NTFS, 100 ns), and mostly a new size too."""
    try:
        stat = path.stat()
    except OSError:
        return ""
    return f"{stat.st_size}-{stat.st_mtime_ns}"
