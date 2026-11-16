"""The page "Freigaben" (plan E2): per sink with approval = "manual" the chats that wait for a
decision (queries.approvals, the SSOT read-only), what the sink would get for one chat, and
deciding. Deciding runs `spine approve|reject <ids…> --sink <name>` as a job of the runner, shown
in the run panel of the page; the app never writes the SSOT itself. Only chats the sink lists are
sent (at most MAX_IDS per job), so no text of a form reaches the CLI unchecked; the CLI checks
them again. The navigation's item with the number of open chats comes from here as well
(approvals_nav, read once per page load), and so does each manual sink's count on the overview
and the settings page (approvals_open, from the same counts)."""
from __future__ import annotations

import logging
import sqlite3

import flask

from spine.approval_view import ApprovalError, SinkError
from spine_app.actions import Busy, Runner, start_command
from spine_app.instance import Instance
from spine_app.queries.approvals import (MAX_ROWS, ApprovalsView, ConfigUnusable, decidable,
                                         read_approvals, read_chat)
from spine_app.web.routes import JOB_ERRORS, run_context

log = logging.getLogger(__name__)

MAX_IDS = 200       # the chats one job decides at most

# Why nothing was decided: the codes of ?error=<code> and their text. The page shows only these
# texts, never text from the address.
ERRORS = {
    "busy": JOB_ERRORS["busy"],
    "log": JOB_ERRORS["log"],
    "none": "Es ist kein Chat ausgewählt.",
    "toomany": f"Höchstens {MAX_IDS} Chats auf einmal.",
    "stale": ("Die Freigaben haben sich inzwischen geändert. Bitte die Seite neu laden und es noch "
              "einmal versuchen."),
    "unavailable": ("Die Freigaben dieses Ziels lassen sich gerade nicht lesen (der Grund steht "
                    "unten); es wurde nichts entschieden."),
}

# The commands of the buttons: the argv's first word and the job's title before the sink's name.
COMMANDS = {"approve": "Freigeben", "reject": "Ablehnen"}


def blueprint(instance: Instance, *, runner: Runner) -> flask.Blueprint:
    """The blueprint `approvals` of `instance`; deciding runs on `runner`."""
    approvals = flask.Blueprint("approvals", __name__)
    config_path = instance.config_path

    def view_of_request() -> ApprovalsView:
        """The counts of this request (one approval_view.open_counts per page load): the page's
        own view, else the counts alone. Every page's navigation asks for them: an error
        read_approvals does not expect is logged and gives no counts (the item hidden, no chip
        with a number), never a page that fails."""
        view = flask.g.get("approvals_view")
        if view is None:
            try:
                view = read_approvals(config_path, with_chats=False)
            except Exception:
                log.exception("cannot count the open approvals")
                view = ApprovalsView()
            flask.g.approvals_view = view
        return view

    @approvals.app_context_processor
    def navigation():
        def approvals_nav() -> int | None:
            """The open chats of the manual sinks; None hides the item (a spine.toml the core
            rejects, or none with approval = "manual"). Called by base.html only, so the run
            panel's poll counts nothing."""
            view = view_of_request()
            return None if view.config_error is not None or not view.sinks else view.total

        def approvals_open(name: str) -> int | str | None:
            """The open chats of the manual sink `name` for its chip on the overview and the
            settings page, or why they cannot be counted; None: the counts do not know it
            (ApprovalsView.open_of)."""
            return view_of_request().open_of(name)
        return {"approvals_nav": approvals_nav, "approvals_open": approvals_open}

    @approvals.get("/approvals")
    def page():
        args = flask.request.args
        match = args.get("match", "").strip()
        include_decided = args.get("all") == "1"
        view = read_approvals(config_path, match=match or None, include_decided=include_decided)
        if view.config_error is not None:
            return flask.redirect(flask.url_for("settings.page"), code=303)
        flask.g.approvals_view = view
        run_part = run_context(runner.current(), "approvals")
        return flask.render_template(
            "approvals.html", view=view, match=match, include_decided=include_decided,
            max_rows=MAX_ROWS, locked=run_part["running"],
            error=ERRORS.get(args.get("error", "")), **run_part)

    @approvals.get("/approvals/chat")
    def chat():
        args = flask.request.args
        name, document_id = args.get("sink", ""), args.get("id", "")
        chat_view = read_chat(config_path, name, document_id)
        if chat_view.config_error is not None:
            return flask.redirect(flask.url_for("settings.page"), code=303)
        job = runner.current()
        status = 404 if chat_view.missing is not None or chat_view.db_missing else 200
        return flask.render_template(
            "approval.html", chat_view=chat_view, sink=name, document_id=document_id,
            locked=job is not None and job.state == "running"), status

    @approvals.post("/approvals/<command>")
    def decide(command: str):
        if command not in COMMANDS:
            flask.abort(404)
        form = flask.request.form
        name = form.get("sink", "")
        ids = list(dict.fromkeys(form.getlist("id")))     # each once, in the order given
        if not ids:
            return _to_page(error="none")
        if len(ids) > MAX_IDS:
            return _to_page(error="toomany")
        try:
            allowed = decidable(config_path, name)
        except ConfigUnusable:
            return flask.redirect(flask.url_for("settings.page", error="config"), code=303)
        except (SinkError, sqlite3.Error, ValueError):
            return _to_page(error="unavailable")
        except ApprovalError:               # no manual sink of that name (any more)
            return _to_page(error="stale")
        if not set(ids) <= allowed:
            return _to_page(error="stale")
        try:
            start_command(runner, f"{COMMANDS[command]}: {name}",
                          (command, *ids, "--sink", name))
        except Busy:
            return _to_page(error="busy")
        except OSError as exc:              # Runner.start's log file
            log.error("cannot create the run's log file: %s", exc)
            return _to_page(error="log")
        return _to_page()

    return approvals


def _to_page(**args: str) -> flask.Response:
    return flask.redirect(flask.url_for("approvals.page", **args), code=303)
