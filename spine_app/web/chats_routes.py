"""The page "Chats": every chat of the SSOT (queries.chats, read-only), filtered by title, id or
the text of its summary, and one chat with its summary to correct and its main branch. Saving a
corrected summary runs `spine wiki edit` at once, waited for in the request (actions.run_spine),
as on the approvals page; the app never writes the home wiki or the SSOT itself. Only a chat of
the SSOT that is not deleted is sent, so no id of a form reaches the CLI unchecked; the CLI checks
the rest (the home wiki, the fingerprint, the text).

Deleting (the list's selected chats, or one chat's page) first shows the preview of `spine delete
<ids…>` without --yes, waited for, with the sinks it would delete from (delete_targets) and what
stays everywhere else (chats_delete.html); its button starts `spine delete <ids…> --yes` as a job
of the runner, shown in the run panel of the list. Only chats with events in the SSOT are sent
(deletable), at most MAX_IDS per job. A sink that cannot be built would make the core refuse the
whole deletion: then the button deletes from the reachable sinks only (`--sink` for each), and the
chats stay listed as incompletely deleted until a later run reaches the rest. An instance without
[[sink]] deletes with --ssot-only, which the core asks for there."""
from __future__ import annotations

import logging
import sqlite3

import flask

from spine_app.actions import Busy, Runner, run_spine, start_command
from spine_app.instance import Instance
from spine_app.queries.chats import (MAX_ROWS, ConfigUnusable, deletable, delete_targets,
                                     editable_chat, read_chat_page, read_chats)
from spine_app.web import approvals_routes
from spine_app.web.approvals_routes import MAX_IDS
from spine_app.web.routes import JOB_ERRORS, run_context

log = logging.getLogger(__name__)

DELETE_TITLE = "Löschen"                        # the job's title
DELETE_ASK = "re-run with --yes to delete"      # the last line of the core's preview
DELETE_PREVIEW_TIMEOUT = 60                     # seconds the preview is waited for

# Why nothing was done: the codes of ?error=<code> and their text. The page shows only these
# texts, never text from the address. The codes of a selection are those of the approvals page.
ERRORS = {
    **{code: approvals_routes.ERRORS[code] for code in ("busy", "log", "none", "toomany")},
    "stale": ("Die Chats haben sich inzwischen geändert. Bitte die Seite neu laden und es noch "
              "einmal versuchen."),
    "unavailable": "Die Datenbank lässt sich gerade nicht lesen; es wurde nichts geändert.",
    "noreach": ("Kein Ziel ist erreichbar; es wurde nichts gelöscht. Die Vorschau von „Löschen …“ "
                "nennt bei jedem Ziel den Grund."),
}


def blueprint(instance: Instance, *, runner: Runner) -> flask.Blueprint:
    """The blueprint `chats` of `instance`; saving is refused while `runner` runs a job."""
    chats = flask.Blueprint("chats", __name__)
    config_path = instance.config_path

    def running() -> bool:
        job = runner.current()
        return job is not None and job.state == "running"

    @chats.get("/chats")
    def page():
        args = flask.request.args
        match = args.get("match", "").strip()
        view = read_chats(config_path, match=match or None)
        if view.config_error is not None:
            return flask.redirect(flask.url_for("settings.page"), code=303)
        run_part = run_context(runner.current(), "chats")
        return flask.render_template("chats.html", view=view, match=match, max_rows=MAX_ROWS,
                                     locked=run_part["running"],
                                     error=ERRORS.get(args.get("error", "")), **run_part)

    def render_chat(document_id: str, status: int | None = None, **extra):
        """chat.html of the chat `document_id` with `extra`, with `status` (by default 404 for
        a chat that is missing, else 200); a spine.toml the core rejects leads to the
        settings."""
        chat_page = read_chat_page(config_path, document_id)
        if chat_page.config_error is not None:
            return flask.redirect(flask.url_for("settings.page"), code=303)
        if status is None:
            status = 404 if chat_page.missing is not None else 200
        return flask.render_template("chat.html", chat_page=chat_page, document_id=document_id,
                                     locked=running(), **extra), status

    @chats.get("/chats/chat")
    def chat():
        args = flask.request.args
        return render_chat(args.get("id", ""), saved=args.get("saved") == "1")

    @chats.post("/chats/edit")
    def edit():
        """Save the corrected summary of a chat: `spine wiki edit <id> --fingerprint <fp> --file
        -` with the text on stdin, which writes the home wiki's chat file. Refused while a job
        runs (it may write that file); the core's refusal is shown above the field, which keeps
        the text and the fingerprint it was written against."""
        form = flask.request.form
        document_id = form.get("id", "")
        fingerprint, body = form.get("fingerprint", ""), form.get("body", "")

        def refused(message: str):
            return render_chat(document_id, 422, saved=False, edit_error=message, typed=body,
                               typed_fingerprint=fingerprint)

        if running():
            return refused(JOB_ERRORS["busy"])
        try:
            allowed = editable_chat(config_path, document_id)
        except ConfigUnusable:
            return flask.redirect(flask.url_for("settings.page", error="config"), code=303)
        except (sqlite3.Error, ValueError):
            return _to_page(error="unavailable")
        if not allowed:
            return _to_page(error="stale")
        rc, output = run_spine(config_path, ("wiki", "edit", document_id, "--fingerprint",
                                             fingerprint, "--file", "-"), stdin=body)
        if rc != 0:
            return refused(output.strip() or f"spine wiki edit ended with rc {rc}")
        return flask.redirect(flask.url_for("chats.chat", id=document_id, saved="1"), code=303)

    def checked_ids() -> tuple[list[str], flask.Response | None]:
        """The chats of the form's `id` fields, each once in the order given, or why none is
        sent (the redirect to the list with its error code): none, more than MAX_IDS, one
        without events in the SSOT (deletable), a spine.toml the core rejects, an SSOT that
        cannot be read."""
        ids = list(dict.fromkeys(flask.request.form.getlist("id")))
        if not ids:
            return ids, _to_page(error="none")
        if len(ids) > MAX_IDS:
            return ids, _to_page(error="toomany")
        try:
            allowed = deletable(config_path)
        except ConfigUnusable:
            return ids, flask.redirect(flask.url_for("settings.page", error="config"), code=303)
        except (sqlite3.Error, ValueError):
            return ids, _to_page(error="unavailable")
        if not set(ids) <= allowed:
            return ids, _to_page(error="stale")
        return ids, None

    @chats.post("/chats/delete")
    def delete():
        """The preview of deleting the chats of the form: `spine delete <ids…>` without --yes
        (with --ssot-only on an instance without [[sink]]), waited for, as the core printed it (without its last line, which asks for --yes), the
        sinks with what each does, the limits, and the button that deletes (confirm_delete).
        Refused while a job runs. A preview the core does not end with its question (an error)
        shows its output and no button."""
        ids, refusal = checked_ids()
        if refusal is not None:
            return refusal
        if running():
            return _to_page(error="busy")
        try:
            targets = delete_targets(config_path)
        except ConfigUnusable:
            return flask.redirect(flask.url_for("settings.page", error="config"), code=303)
        # Without [[sink]] the core previews (and deletes) only with --ssot-only.
        ssot_only = () if targets else ("--ssot-only",)
        rc, output = run_spine(config_path, ("delete", *ids, *ssot_only),
                               timeout=DELETE_PREVIEW_TIMEOUT)
        lines = output.strip().splitlines()
        if rc != 2 or not lines or lines[-1] != DELETE_ASK:
            return flask.render_template(
                "chats_delete.html", ids=ids, failed=output.strip()
                or f"spine delete ended with rc {rc}"), 422
        return flask.render_template("chats_delete.html", ids=ids, preview=lines[:-1],
                                     targets=targets,
                                     reach=[t.name for t in targets if t.error is None])

    @chats.post("/chats/delete/confirm")
    def confirm_delete():
        """Start `spine delete <ids…> --yes` as a job: with `--sink <name>` for each reachable
        sink once one cannot be built, with --ssot-only without [[sink]]. The form's `reach`
        names the sinks the preview found reachable: if that changed since, nothing starts (a
        "delete everywhere" never turns into a partial one unseen)."""
        ids, refusal = checked_ids()
        if refusal is not None:
            return refusal
        try:
            targets = delete_targets(config_path)
        except ConfigUnusable:
            return flask.redirect(flask.url_for("settings.page", error="config"), code=303)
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
        try:
            start_command(runner, DELETE_TITLE, ("delete", *ids, "--yes", *sink_args))
        except Busy:
            return _to_page(error="busy")
        except OSError as exc:              # Runner.start's log file
            log.error("cannot create the run's log file: %s", exc)
            return _to_page(error="log")
        return _to_page()

    return chats


def _to_page(**args: str) -> flask.Response:
    return flask.redirect(flask.url_for("chats.page", **args), code=303)
