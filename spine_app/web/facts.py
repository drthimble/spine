"""The page of the unconfirmed facts: per wiki sink whose facts this instance decides (facts in
its accepts, its maintainer spine.toml's author) the open proposals for its pages, each with
the evidence of its facts' chats and its edit as a diff (queries.facts, the SSOT read-only) and Yes / No (Match again in place
of Yes when its place changed: release, which writes nothing and puts its facts back for the
next run), and with several facts a box (x) beside each that marks it: "Reject marked" runs
`reject <id> --fact <n>…`, only those facts, the others go back to be matched again. After a
decision the page comes back at the page of the wiki decided on (page_anchor), and so does the
run panel once the job ended (`at`, run_panel.RUN_BACK). Deciding runs
`spine facts confirm|reject|release <ids…> --sink <name>` as a job of the runner, shown in the
run panel of the page; the app never writes the SSOT or the wiki itself. Only ids of open proposals of that sink are sent (at most MAX_IDS per job); the CLI
checks them again. The navigation's item with the number of open proposals comes from here as
well (facts_nav, read once per page load)."""
from __future__ import annotations

import logging

import flask

from spine_app.actions import one_step
from spine_app.i18n import text_key
from spine_app.queries.facts import FactsView, open_ids, read_facts
from spine_app.queries.ssot import DB_ERRORS, ConfigUnusable
from spine_app.web.approvals import MAX_IDS, error_text
from spine_app.web.language import t
from spine_app.web.run_panel import page_run, start_job
from spine_app.web.state import app_state

log = logging.getLogger(__name__)

bp = flask.Blueprint("facts", __name__)

# Why nothing was decided: the codes of ?error=<code> and the keys of their text (the job codes
# are those of the approvals page: approvals.error_text).
ERRORS = {
    "none": text_key("facts.errors.none"),
    "toomany": text_key("facts.errors.toomany"),    # with {max}: MAX_IDS, shared with approvals
    "stale": text_key("facts.errors.stale"),
    "unavailable": text_key("facts.errors.unavailable"),
    "marked": text_key("facts.errors.marked"),      # Yes (or Match again) with marked facts
}

# The commands of the buttons: the CLI's word and the key of the job's title before the sink.
COMMANDS = {"confirm": text_key("facts.confirm"), "reject": text_key("facts.reject"),
            "release": text_key("facts.rematch")}


def facts_nav() -> int | None:
    """The open proposals of all wikis whose facts this instance decides, for the navigation;
    None hides the item (a spine.toml the core rejects, or no such wiki). Read once per page load; an error nothing
    expects is logged and hides the item."""
    view = flask.g.get("facts_view")
    if view is None:
        try:
            view = read_facts(app_state().config_path, with_diffs=False)
        except Exception:
            log.exception("cannot count the open facts")
            view = FactsView()
        flask.g.facts_view = view
    return None if view.config_error is not None or not view.sinks else view.total


@bp.app_context_processor
def navigation():
    return {"facts_nav": facts_nav}


@bp.get("/facts")
def page():
    view = read_facts(app_state().config_path)
    if view.config_error is not None:
        return flask.redirect(flask.url_for("settings.page"), code=303)
    flask.g.facts_view = view
    return flask.render_template(
        "facts.html", view=view, locked=page_run()["running"],
        error=error_text(flask.request.args.get("error", ""), ERRORS))


@bp.post("/facts/<command>")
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
        allowed = open_ids(app_state().config_path, name)
    except ConfigUnusable:
        return flask.redirect(flask.url_for("settings.page", error="config"), code=303)
    except DB_ERRORS:
        return _to_page(error="unavailable")
    if not set(ids) <= allowed:
        return _to_page(error="stale")
    facts = list(dict.fromkeys(form.getlist("fact")))   # the marked facts: reject only these
    if facts and command != "reject":       # Yes is only greyed out (CSS): a key still sends it
        return _to_page(error="marked")
    if facts and (len(ids) != 1 or not all(fact.isascii() and fact.isdigit() for fact in facts)):
        return _to_page(error="stale")
    only = tuple(arg for fact in facts for arg in ("--fact", fact))
    code = start_job(f"{t(COMMANDS[command])}: {name}",
                     one_step(("facts", command, *ids, *only, "--sink", name)))
    if code:
        return _to_page(error=code)
    page = form.get("page")                 # back at the page of the wiki decided on
    if not page:
        return _to_page()
    place = page_anchor(name, page)         # `at`: the run panel takes the place along
    return _to_page(at=place, _anchor=place)


@bp.app_template_global("facts_page_anchor")
def page_anchor(sink: str, page: str) -> str:
    """The id of the proposals of `page` of the wiki sink `sink` on the page (facts.html)."""
    return f"facts-{sink}-{page}"


def _to_page(**args):
    return flask.redirect(flask.url_for("facts.page", **args), code=303)
