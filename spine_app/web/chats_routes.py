"""The page "Chats": every chat of the SSOT (queries.chats, read-only), filtered by title, id or
the text of its summary, and one chat with its summary to correct and its main branch. Saving a
corrected summary runs `spine wiki edit` at once, waited for in the request (actions.run_spine),
as on the approvals page; the app never writes the home wiki or the SSOT itself. Only a chat of
the SSOT that is not deleted is sent, so no id of a form reaches the CLI unchecked; the CLI checks
the rest (the home wiki, the fingerprint, the text)."""
from __future__ import annotations

import sqlite3

import flask

from spine_app.actions import Runner, run_spine
from spine_app.instance import Instance
from spine_app.queries.chats import (MAX_ROWS, ConfigUnusable, editable_chat, read_chat_page,
                                     read_chats)
from spine_app.web.routes import JOB_ERRORS

# Why nothing was done: the codes of ?error=<code> and their text. The page shows only these
# texts, never text from the address.
ERRORS = {
    "stale": ("Die Chats haben sich inzwischen geändert. Bitte die Seite neu laden und es noch "
              "einmal versuchen."),
    "unavailable": "Die Datenbank lässt sich gerade nicht lesen; es wurde nichts geändert.",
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
        return flask.render_template("chats.html", view=view, match=match, max_rows=MAX_ROWS,
                                     error=ERRORS.get(args.get("error", "")))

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

    return chats


def _to_page(**args: str) -> flask.Response:
    return flask.redirect(flask.url_for("chats.page", **args), code=303)
