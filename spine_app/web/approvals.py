"""The approvals page (plan E2): per sink with approval = "manual" the chats that wait for a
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
from collections.abc import Mapping

import flask

from spine.approval_view import ApprovalError, SinkError
from spine_app.actions import one_step
from spine_app.i18n import text_key
from spine_app.queries.approvals import ApprovalsView, decidable, read_approvals
from spine_app.queries.ssot import DB_ERRORS, ConfigUnusable
from spine_app.web.language import t
from spine_app.web.run_panel import job_error, page_run, start_job
from spine_app.web.state import app_state

log = logging.getLogger(__name__)

bp = flask.Blueprint("approvals", __name__)

MAX_IDS = 200       # the chats one job decides at most

# Why nothing was decided: the codes of ?error=<code> and the keys of their text (error_text).
# The page shows only these texts, never text from the address. The codes of a job that did not
# start (JOB_CODES) have the text of run_panel.job_error.
JOB_CODES = ("busy", "held", "log")
ERRORS = {
    "none": text_key("approvals.errors.none"),
    "toomany": text_key("approvals.errors.toomany"),        # with {max}: MAX_IDS
    "stale": text_key("approvals.errors.stale"),
    "unavailable": text_key("approvals.errors.unavailable"),
}

# The commands of the buttons: the argv's first word and the key of the job's title before the
# sink's name (in the language of the request that starts it).
COMMANDS = {"approve": text_key("approvals.approve"), "reject": text_key("approvals.reject")}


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


def error_text(code: str, errors: Mapping[str, str] = ERRORS) -> str | None:
    """The text of the ?error= code `code` in the request's language: a job's (JOB_CODES) or
    that of its key in `errors` (this page's ERRORS, or the chats page's); None for any other
    code. A text may name MAX_IDS ({max})."""
    if code in JOB_CODES:
        return job_error(code)
    return t(errors[code], max=MAX_IDS) if code in errors else None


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
    code = start_job(f"{t(COMMANDS[command])}: {name}", one_step((command, *ids, "--sink", name)))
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
