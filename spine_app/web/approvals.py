"""The page "Freigaben" (plan E2): per sink with approval = "manual" the chats that wait for a
decision (queries.approvals, the SSOT read-only), and deciding, here for the chats checked and on
a chat's page (web.chats) for that chat. Deciding runs `spine approve|reject <ids…> --sink <name>`
as a job of the runner, shown in the run panel of the page; the app never writes the SSOT itself.
Only chats the sink lists are sent (at most MAX_IDS per job), so no text of a form reaches the CLI
unchecked; the CLI checks them again. The page a decision returns to is the list, or the chat's
page for a form of that page (`back=chat`, one chat). What a sink would get for a chat, and
correcting its summary, are on the chat's page. The navigation's item with the number of open
chats comes from here as well (approvals_nav, read once per page load), and so does each manual
sink's count on the overview and the settings page (approvals_open, from the same counts)."""
from __future__ import annotations

import logging

import flask

from spine.approval_view import ApprovalError, SinkError
from spine_app.actions import one_step
from spine_app.queries.approvals import ApprovalsView, decidable, read_approvals
from spine_app.queries.ssot import DB_ERRORS, ConfigUnusable
from spine_app.web.run_panel import job_error, page_run, start_job
from spine_app.web.state import app_state

log = logging.getLogger(__name__)

bp = flask.Blueprint("approvals", __name__)

MAX_IDS = 200       # the chats one job decides at most

# Why nothing was decided: the codes of ?error=<code> and their text (error_text). The page shows
# only these texts, never text from the address. The codes of a job that did not start
# (JOB_CODES) have the text of run_panel.job_error.
JOB_CODES = ("busy", "held", "log")
ERRORS = {
    "none": "Es ist kein Chat ausgewählt.",
    "toomany": f"Höchstens {MAX_IDS} Chats auf einmal.",
    "stale": ("Die Freigaben haben sich inzwischen geändert. Bitte die Seite neu laden und es noch "
              "einmal versuchen."),
    "unavailable": ("Die Freigaben dieses Ziels lassen sich gerade nicht lesen (der Grund steht "
                    "unten); es wurde nichts entschieden."),
}

# The commands of the buttons: the argv's first word and the job's title before the sink's name.
COMMANDS = {"approve": "Freigeben", "reject": "Ablehnen"}


def view_of_request() -> ApprovalsView:
    """The counts of this request (one approval_view.open_counts per page load): the page's own
    view, else the counts alone. Every page's navigation asks for them: an error read_approvals
    does not expect is logged and gives no counts (the item hidden, no chip with a number), never
    a page that fails."""
    view = flask.g.get("approvals_view")
    if view is None:
        try:
            view = read_approvals(app_state().config_path, with_chats=False)
        except Exception:
            log.exception("cannot count the open approvals")
            view = ApprovalsView()
        flask.g.approvals_view = view
    return view


def approvals_nav() -> int | None:
    """The open chats of the manual sinks; None hides the item (a spine.toml the core rejects,
    or none with approval = "manual"). Called by base.html only, so the run panel's poll counts
    nothing."""
    view = view_of_request()
    return None if view.config_error is not None or not view.sinks else view.total


def approvals_open(name: str) -> int | str | None:
    """The open chats of the manual sink `name` for its chip on the overview and the settings
    page, or why they cannot be counted; None: the counts do not know it
    (ApprovalsView.open_of)."""
    return view_of_request().open_of(name)


@bp.app_context_processor
def navigation():
    return {"approvals_nav": approvals_nav, "approvals_open": approvals_open}


@bp.get("/approvals")
def page():
    args = flask.request.args
    match = args.get("match", "").strip()
    include_decided = args.get("all") == "1"
    view = read_approvals(app_state().config_path, match=match or None,
                          include_decided=include_decided)
    if view.config_error is not None:
        return flask.redirect(flask.url_for("settings.page"), code=303)
    flask.g.approvals_view = view
    return flask.render_template(
        "approvals.html", view=view, match=match, include_decided=include_decided,
        locked=page_run()["running"], error=error_text(args.get("error", "")))


def error_text(code: str) -> str | None:
    """The text of the ?error= code `code`: a job's (JOB_CODES) or ERRORS's; None for any
    other code."""
    return job_error(code) if code in JOB_CODES else ERRORS.get(code)


@bp.post("/approvals/<command>")
def decide(command: str):
    if command not in COMMANDS:
        flask.abort(404)
    form = flask.request.form
    name = form.get("sink", "")
    ids = list(dict.fromkeys(form.getlist("id")))     # each once, in the order given
    back = _to_page
    if form.get("back") == "chat" and len(ids) == 1:
        def back(**args: str) -> flask.Response:
            return flask.redirect(flask.url_for("chats.chat", id=ids[0], sink=name, **args),
                                  code=303)
    if not ids:
        return back(error="none")
    if len(ids) > MAX_IDS:
        return back(error="toomany")
    allowed, refusal = _decidable(name, back)
    if refusal is not None:
        return refusal
    if not set(ids) <= allowed:
        return back(error="stale")
    code = start_job(f"{COMMANDS[command]}: {name}", one_step((command, *ids, "--sink", name)))
    return back(error=code) if code else back()


def _decidable(name: str, back) -> tuple[frozenset[str], flask.Response | None]:
    """The chats the manual sink `name` lists (decidable), or why none may be sent: the redirect
    of `back` with its error code (a sink or an SSOT that cannot be read, no manual sink of that
    name any more), or to the settings for a spine.toml the core rejects."""
    try:
        return decidable(app_state().config_path, name), None
    except ConfigUnusable:
        return frozenset(), flask.redirect(flask.url_for("settings.page", error="config"),
                                           code=303)
    except (SinkError, *DB_ERRORS):
        return frozenset(), back(error="unavailable")
    except ApprovalError:
        return frozenset(), back(error="stale")


def _to_page(**args: str) -> flask.Response:
    return flask.redirect(flask.url_for("approvals.page", **args), code=303)
