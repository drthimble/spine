"""The page "Chats": every chat of the SSOT (queries.chats, read-only), filtered by title, id or
the text of its summary, and one chat's page (GET /chats/chat?id=<id>, the one page of a chat):
its head, its state for each sink with approval = "manual" with "Approve" and "Reject" (they
post to web.approvals.decide, which comes back here), what one of those sinks would get
(`&sink=<name>`, where the approvals page's "View" leads), its summary to correct with that
summary's earlier versions, its main branch and "Delete …". Saving a corrected summary runs
`spine wiki edit` (edit); the app never writes the home wiki or the SSOT itself. "Put
into the field" of an earlier version (take) only shows the page again, that version in the
field. Only a chat of the SSOT that is not deleted is sent, so no id of a form reaches the CLI
unchecked; the CLI checks the rest (the home wiki, the fingerprint, the text).

Deleting (the list's selected chats, or one chat's page) first shows the preview of `spine delete
<ids…>` without --yes, waited for, with the sinks it would delete from (delete_targets) and what
stays everywhere else (chats_delete.html); its button starts `spine delete <ids…> --yes` as a job
of the runner, shown in the run panel of the list. Only chats with events in the SSOT are sent
(deletable), at most MAX_IDS per job. A sink that cannot be built would make the core refuse the
whole deletion: then the button deletes from the reachable sinks only (`--sink` for each), and the
chats stay listed as incompletely deleted until a later run reaches the rest. An instance without
a sink deletes with --ssot-only, which the core asks for there."""
from __future__ import annotations

from dataclasses import dataclass

import flask

from spine.delete import DELETE_ASK
from spine_app.actions import Busy, one_step, run_spine
from spine_app.app_table import read_app_settings
from spine_app.i18n import text_key
from spine_app.queries.chats import (ChatPage, deletable, delete_targets, editable_chat,
                                     read_chat_page, read_chats)
from spine_app.queries.ssot import DB_ERRORS, ConfigUnusable
from spine_app.web import approvals
from spine_app.web.approvals import MAX_IDS
from spine_app.web.language import run_refusal, t
from spine_app.web.run_panel import busy_code, job_error, page_run, start_job
from spine_app.web.state import app_state

bp = flask.Blueprint("chats", __name__)

DELETE_PREVIEW_TIMEOUT = 60                     # seconds the preview is waited for

# Why nothing was done: the codes of ?error=<code> and the keys of their text (approvals.error_text
# with this table). The page shows only these texts, never text from the address. A selection's
# codes have the approvals page's texts; a job's (approvals.JOB_CODES) run_panel.job_error's.
ERRORS = {
    "none": approvals.ERRORS["none"],
    "toomany": approvals.ERRORS["toomany"],
    "stale": text_key("chats.errors.stale"),
    "unavailable": text_key("chats.errors.unavailable"),
    "noreach": text_key("chats.errors.noreach"),
}

# The kind of an earlier version of a summary (spine.wiki.versions.version_kind): the keys of
# its text.
VERSION_KINDS = {
    "edit": text_key("chats.chat.version_kinds.edit"),
    "keep": text_key("chats.chat.version_kinds.keep"),
    "restore": text_key("chats.chat.version_kinds.restore"),
    "run": text_key("chats.chat.version_kinds.run"),
}


@bp.get("/chats")
def page():
    args = flask.request.args
    match = args.get("match", "").strip()
    view = read_chats(app_state().config_path, match=match or None)
    if view.config_error is not None:
        return flask.redirect(flask.url_for("settings.page"), code=303)
    return flask.render_template("chats.html", view=view, match=match,
                                 locked=page_run()["running"],
                                 error=approvals.error_text(args.get("error", ""), ERRORS))


@bp.get("/chats/chat")
def chat():
    args = flask.request.args
    return _render_chat(args.get("id", ""), args.get("sink", ""), saved=args.get("saved") == "1",
                        error=approvals.error_text(args.get("error", "")))


@dataclass(frozen=True)
class SummaryEdit:
    """The corrected summary a form sent: the chat, the fingerprint of the chat file it was
    written against, and the text."""
    document_id: str
    fingerprint: str
    body: str

    @classmethod
    def of(cls, form) -> SummaryEdit:
        return cls(form.get("id", ""), form.get("fingerprint", ""), form.get("body", ""))

    def refused(self, message: str) -> dict:
        """What the page of a refused save shows: `message` above the field, which keeps the
        text and the fingerprint."""
        return dict(saved=False, edit_error=message, typed=self.body,
                    typed_fingerprint=self.fingerprint)


@bp.post("/chats/edit")
def edit():
    """Save the corrected summary of a chat: `spine wiki edit <id> --fingerprint <fp> --file -`
    with the text on stdin, which writes the home wiki's chat file and commits it (every sink of
    summaries takes it from there). It runs at once, waited for in the request (run_spine), not
    as a job: it takes a moment, and the page shows the saved text or the core's message right
    after it. It holds the runner (Runner.hold) from its check to its end: refused while a job
    runs (it may write that file) or another short action holds the runner, and no job starts
    meanwhile. A refusal (that, or the core's: the chat changed since, an empty text, a commit
    that failed after the file was written, …) is shown above the field, which keeps the text
    and the fingerprint it was written against. The page keeps the sink whose preview it showed
    (`sink`)."""
    summary = SummaryEdit.of(flask.request.form)
    sink = flask.request.form.get("sink", "")
    try:
        with app_state().runner.hold("summary save"):
            return _save_summary(summary, sink)
    except Busy as exc:
        return _render_chat(summary.document_id, sink, 422,
                            **summary.refused(job_error(busy_code(exc))))


def _save_summary(summary: SummaryEdit, sink: str):
    state = app_state()
    try:
        allowed = editable_chat(state.config_path, summary.document_id)
    except ConfigUnusable:
        return _to_settings()
    except DB_ERRORS:
        return _to_page(error="unavailable")
    if not allowed:
        return _to_page(error="stale")
    rc, output, messages = run_spine(state.config_path, ("wiki", "edit", summary.document_id,
                                                         "--fingerprint", summary.fingerprint,
                                                         "--file", "-"), stdin=summary.body)
    if rc != 0:
        return _render_chat(summary.document_id, sink, 422, **summary.refused(
            run_refusal(output, messages) or f"spine wiki edit ended with rc {rc}"))
    return flask.redirect(chat_url(summary.document_id, sink, saved="1"), code=303)


@bp.post("/chats/take")
def take():
    """The button "Put into the field" of an earlier version of the summary (the form's
    `version`, a commit): the page again, that version's body in the field, not saved, with the
    fingerprint of the form (what the field was written against), so "Save" still goes through
    `spine wiki edit --fingerprint`. It only reads, also while a job runs. A version no longer
    among the earlier ones (the summary changed since) is refused: the field keeps the text
    sent."""
    summary = SummaryEdit.of(flask.request.form)
    sink = flask.request.form.get("sink", "")
    commit = flask.request.form.get("version", "")
    versions = _chat_page(summary.document_id).versions
    found = [v for v in (versions.versions if versions else ()) if v.commit == commit]
    if not found:
        return _render_chat(summary.document_id, sink, 422,
                            **summary.refused(t("chats.chat.version_gone")))
    [version] = found
    return _render_chat(summary.document_id, sink, typed=version.body,
                        typed_fingerprint=summary.fingerprint, taken=version.when)


@bp.post("/chats/delete")
def delete():
    """The preview of deleting the chats of the form: `spine delete <ids…>` without --yes (with
    --ssot-only on an instance without a sink), waited for, as the core printed it (without its
    last line, which asks for --yes), the sinks with what each does, the limits, and the button
    that deletes (confirm_delete). It holds the runner (Runner.hold): refused while a job runs
    or another short action holds it. A preview the core does not end with its question (an
    error) shows its output and no button. "Cancel" goes back to the chat's page for the form
    of that page (`back=chat`, one chat), else to the list."""
    ids, refusal = _checked_ids()
    if refusal is not None:
        return refusal
    cancel = (chat_url(ids[0]) if flask.request.form.get("back") == "chat" and len(ids) == 1
              else flask.url_for("chats.page"))
    try:
        with app_state().runner.hold("delete preview"):
            return _delete_preview(ids, cancel)
    except Busy as exc:
        return _to_page(error=busy_code(exc))


def _delete_preview(ids: list[str], cancel: str):
    state = app_state()
    try:
        targets = delete_targets(state.config_path)
    except ConfigUnusable:
        return _to_settings()
    # Without a sink the core previews (and deletes) only with --ssot-only.
    ssot_only = () if targets else ("--ssot-only",)
    rc, output, messages = run_spine(state.config_path, ("delete", *ids, *ssot_only),
                                     timeout=DELETE_PREVIEW_TIMEOUT)
    lines = output.strip().splitlines()
    # A preview is known by the code of its question; the question is its last line (a line
    # after it, say a database error at the end of the run, makes the output no preview), and
    # the preview is the lines before it. A last line that merely reads like it is none.
    if rc != 2 or not lines or DELETE_ASK not in messages or lines[-1] != DELETE_ASK.text:
        return flask.render_template(
            "chats_delete.html", ids=ids, cancel=cancel, failed=run_refusal(output, messages)
            or f"spine delete ended with rc {rc}"), 422
    return flask.render_template("chats_delete.html", ids=ids, cancel=cancel, preview=lines[:-1],
                                 targets=targets,
                                 reach=[t.name for t in targets if t.error is None])


@bp.post("/chats/delete/confirm")
def confirm_delete():
    """Start `spine delete <ids…> --yes` as a job: with `--sink <name>` for each reachable sink
    once one cannot be built, with --ssot-only without a sink. The form's `reach` names the
    sinks the preview found reachable: if that changed since, nothing starts (a "delete
    everywhere" never turns into a partial one unseen)."""
    ids, refusal = _checked_ids()
    if refusal is not None:
        return refusal
    try:
        targets = delete_targets(app_state().config_path)
    except ConfigUnusable:
        return _to_settings()
    reach = [t.name for t in targets if t.error is None]
    if targets and not reach:
        return _to_page(error="noreach")
    if flask.request.form.getlist("reach") != reach:
        return _to_page(error="stale")
    if not targets:
        sink_args: tuple[str, ...] = ("--ssot-only",)
    elif len(reach) < len(targets):
        sink_args = tuple(arg for name in reach for arg in ("--sink", name))
    else:
        sink_args = ()
    # The job's title is in the language of the request that starts it.
    code = start_job(t("chats.delete"), one_step(("delete", *ids, "--yes", *sink_args)))
    return _to_page(error=code) if code else _to_page()


def chat_url(document_id: str, sink: str = "", **args: str) -> str:
    """The address of the chat's page, with the sink whose preview it shows (none for "")."""
    return flask.url_for("chats.chat", id=document_id, **({"sink": sink} if sink else {}),
                         **args)


def _render_chat(document_id: str, sink: str, status: int | None = None, **extra):
    """chat.html of the chat `document_id`, with the preview of the manual sink `sink` (none for
    "") and `extra`, with `status` (by default 404 for a chat that is missing, else 200); a
    spine.toml the core rejects leads to the settings. It lists as many earlier versions of the
    summary as [app] summary_versions says."""
    chat_page = _chat_page(document_id, sink)
    if chat_page.config_error is not None:
        return flask.redirect(flask.url_for("settings.page"), code=303)
    if status is None:
        status = 404 if chat_page.missing is not None else 200
    return flask.render_template("chat.html", chat_page=chat_page, document_id=document_id,
                                 sink=sink, locked=page_run()["running"],
                                 version_kinds=VERSION_KINDS, **extra), status


def _chat_page(document_id: str, sink: str = "") -> ChatPage:
    """read_chat_page of the chat `document_id` with the preview of the manual sink `sink` (none
    for ""), with as many earlier versions of the summary as [app] summary_versions says."""
    config_path = app_state().config_path
    return read_chat_page(config_path, document_id, sink or None,
                          versions_limit=read_app_settings(config_path).summary_versions)


def _checked_ids() -> tuple[list[str], flask.Response | None]:
    """The chats of the form's `id` fields, each once in the order given, or why none is sent
    (the redirect to the list with its error code): none, more than MAX_IDS, one without events
    in the SSOT (deletable), a spine.toml the core rejects, an SSOT that cannot be read."""
    ids = list(dict.fromkeys(flask.request.form.getlist("id")))
    if not ids:
        return ids, _to_page(error="none")
    if len(ids) > MAX_IDS:
        return ids, _to_page(error="toomany")
    try:
        allowed = deletable(app_state().config_path)
    except ConfigUnusable:
        return ids, _to_settings()
    except DB_ERRORS:
        return ids, _to_page(error="unavailable")
    if not set(ids) <= allowed:
        return ids, _to_page(error="stale")
    return ids, None


def _to_settings() -> flask.Response:
    """To the settings page, which says why the core rejects spine.toml."""
    return flask.redirect(flask.url_for("settings.page", error="config"), code=303)


def _to_page(**args: str) -> flask.Response:
    return flask.redirect(flask.url_for("chats.page", **args), code=303)
