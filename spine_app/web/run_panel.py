"""The run panel (_run.html), which base.html shows under the head of every page: starting a job
(start_job, and why one did not start: JOB_ERRORS, busy_code, job_error), what the panel shows
of the runner's job (run_context: its output, how it ended (job_outcome), the hints its messages
and notes give, the bar of its running step; page_run for the page of the request) and its
routes: GET /run, which htmx polls while the job runs, and "Cancel" (POST /run/cancel; a job
that is not cancellable, a restore, runs on). Its texts are in the request's language, so what
makes them (run_context) runs in a request."""
from __future__ import annotations

import logging

import flask

from spine.enrich.thinking import RAISE_TO
from spine_app.actions import Busy, Held, Job, Plan, update_progress
from spine_app.i18n import text_key
from spine_app.queries.overview import chat_titles, run_outcome
from spine_app.queries.settings import thinking_off
from spine_app.thinking import (NOTE_HELD, NOTE_MODEL_CHANGED, NOTE_NOT_WRITTEN, NOTE_OFF,
                                NOTE_RAISED)
from spine_app.web.language import t
from spine_app.web.state import app_state

RUN_LINES = 200                     # the output lines the page shows of a job

log = logging.getLogger(__name__)

bp = flask.Blueprint("run", __name__)

# Why a job did not start (POST /update, the settings' "Check"): the codes of ?error=<code> and
# the keys of their texts (job_error). The pages show only these texts, never text from the
# address. "busy" and "held" also refuse a short action that holds the runner (Runner.hold):
# "held" while another one does.
JOB_ERRORS = {
    "busy": text_key("run.errors.busy"),
    "held": text_key("run.errors.held"),
    "config": text_key("run.errors.config"),
    "nosource": text_key("run.errors.nosource"),
    "log": text_key("run.errors.log"),
}

# What a run panel explains under the output, in the page's language, and the key of the hint:
# a code of the core's messages (spine.messages; the job's `messages`) or a note of the app's
# own lines (Job.notes: the NOTE_ of the language model's check, spine_app.thinking). Never the
# text of a line. Each hint once, however often the job has its code or note, in this order;
# two codes may share a hint (a wiki's missing working copy, which leaves its tags out too).
# The check's line of a raise has no code: NOTE_RAISED explains it.
RUN_HINTS = {
    "wiki.no_working_copy": text_key("run.hints.wiki_init"),
    "sink.home.no_working_copy": text_key("run.hints.wiki_init"),
    "tags.sink.no_copy": text_key("run.hints.wiki_init"),
    "enrich.answer_cut": text_key("run.hints.cut_off"),
    NOTE_OFF: text_key("run.hints.thinking_off"),
    NOTE_RAISED: text_key("run.hints.raised"),
    NOTE_MODEL_CHANGED: text_key("run.hints.model_changed"),
    NOTE_HELD: text_key("run.hints.held"),
    NOTE_NOT_WRITTEN: text_key("run.hints.not_written"),
    "check.thinking.direct": text_key("run.hints.direct"),
    "check.thinking.forced": text_key("run.hints.stuck"),
}
# The hint of "enrich.answer_cut" while spine.toml turns the model's thinking off already: then
# the check finds nothing to do, and the model most likely repeated itself up to the limit.
CUT_OFF = RUN_HINTS["enrich.answer_cut"]
CUT_OFF_LOOP = text_key("run.hints.cut_off_loop")

# The labels of the core's sections (`--- enrich ---`, `--- sync ---`, `--- archive ---`,
# `--- rewrite ---`) in a run panel's bar (run_bar), by the keys of their texts: the user reads
# what the step does, not the core's name for it.
SECTION_LABELS = {"enrich": text_key("run.sections.enrich"),
                  "sync": text_key("run.sections.sync"),
                  "archive": text_key("run.sections.archive"),
                  "rewrite": text_key("run.sections.rewrite")}

# What a section's counter counts (`[i/n]`), by the keys of its "i of n": chats when summarizing,
# sending and rewriting their chat files, files when archiving. A `sink: <name>` sends chats too;
# any other section counts without a noun (run.count).
COUNT_KEYS = {"enrich": text_key("run.count_chats"),
              "sync": text_key("run.count_chats"),
              "archive": text_key("run.count_files"),
              "rewrite": text_key("run.count_chats")}

# The pages a run panel returns to once its job ended (GET /run?back=<page>, the panel's
# buttons): a fixed list of endpoints with the parameters each takes along (a chat's page its
# chat and the sink whose preview it shows), so the address never sends the browser elsewhere;
# anything else is the overview. Each page of the settings (its blueprint) is one of its own.
# `at` is no parameter of its page but the place on it (an element's id) the browser returns to
# (back_url): the facts page comes back at the proposals of the page decided on.
SETTINGS_PAGES = ("sources", "processing", "sinks", "data")
RUN_BACK = {"overview": ("overview.page", ()), "approvals": ("approvals.page", ()),
            "facts": ("facts.page", ("at",)),
            "chats": ("chats.page", ()), "chat": ("chats.chat", ("id", "sink")),
            **{page: (f"{page}.page", ()) for page in SETTINGS_PAGES}}
# The page of RUN_BACK a request shows, by its endpoint (a chat's page, also as a refused save of
# its summary renders it), else by its blueprint; any other (a page of the session) is the
# overview. A page a POST rendered (a preview, a page of the settings after a refused form)
# returns to the page it belongs to.
PAGE_BACK = {"chats.chat": "chat", "chats.edit": "chat", "approvals": "approvals",
             "facts": "facts", "chats": "chats", **{page: page for page in SETTINGS_PAGES}}


def start_job(title: str, plan: Plan, *, cancellable: bool = True) -> str | None:
    """Start the job of `plan` titled `title` on the app's runner (Runner.start, `cancellable`
    as given): None once it runs, else why not, as a code of JOB_ERRORS: "busy" while a job
    runs, "held" while a short action holds the runner (busy_code), "log" when its log file
    cannot be created (logged)."""
    try:
        app_state().runner.start(title, plan, cancellable=cancellable)
    except Busy as exc:
        return busy_code(exc)
    except OSError as exc:              # Runner.start's log file: logs/ not writable, full
        log.error("cannot create the run's log file: %s", exc)
        return "log"
    return None


def busy_code(exc: Busy) -> str:
    """The code of JOB_ERRORS of a refused job start or hold: "held" while a short action holds
    the runner (Held), else "busy" (a job runs)."""
    return "held" if isinstance(exc, Held) else "busy"


def job_error(code: str) -> str | None:
    """The text of the JOB_ERRORS code `code` in the request's language; None for any other
    code."""
    return t(JOB_ERRORS[code]) if code in JOB_ERRORS else None


def run_hints(job: Job) -> list[str]:
    """The hints of RUN_HINTS whose code is one of `job`'s messages or whose note one of its
    notes, in the table's order, each once, in the request's language. A code the table does not
    have (one of a newer core, say) gives none: its line shows as the core printed it. RAISE_TO
    is the parameter of the hint of NOTE_RAISED; the others have none. Cut-off answers have
    CUT_OFF_LOOP instead while thinking is off (thinking_off, spine.toml as it is now)."""
    given = {message.code for message in list(job.messages)} | set(job.notes)
    keys = dict.fromkeys(key for name, key in RUN_HINTS.items() if name in given)
    if CUT_OFF in keys and thinking_off(app_state().config_path):
        keys = [CUT_OFF_LOOP if key == CUT_OFF else key for key in keys]
    return [t(key, raise_to=RAISE_TO) for key in keys]


def run_bar(job: Job) -> dict | None:
    """The bar of the run panel while `job` runs, else None: how far its running step got
    (Job.step_progress), `done` of `total` (both None without a counter) and its `text`, in the
    request's language: the label of the step's section (SECTION_LABELS; "Sending to <name>"
    for a `sink: <name>`, any other section as it is) with "i of n chats" or "i of n files" once
    there is a counter (COUNT_KEYS; a section it does not name "i of n"). Before
    its first section a `run` or an `ingest` reads the sources; any other command has no label
    before its first section (`enrich` and `wiki rewrite` print one of their own, a check
    none). Between two steps the job still holds the last step's numbers, but each step starts
    afresh: no number and no label then."""
    if job.state != "running":
        return None
    argv = job.step_argv
    if argv is None:
        return dict(done=None, total=None, text=None)
    progress = job.step_progress
    section = progress.section
    if section is None:
        label = t("run.sections.read") if argv[:1] in (("run",), ("ingest",)) else None
    elif section.startswith("sink: "):
        label = t("run.sections.sink", name=section.removeprefix("sink: "))
    else:
        label = t(SECTION_LABELS[section]) if section in SECTION_LABELS else section
    text = label
    if progress.total is not None:
        if section in COUNT_KEYS:
            key = COUNT_KEYS[section]
        elif section is not None and section.startswith("sink: "):
            key = COUNT_KEYS["sync"]
        else:
            key = text_key("run.count")
        count = t(key, done=progress.done, total=progress.total)
        text = f"{label}: {count}" if label else count
    return dict(done=progress.done, total=progress.total, text=text)


def job_outcome(job: Job) -> str:
    """How a job that ended (done) went, in the words of the overview's last run
    (queries.overview.run_outcome): "ok" with rc 0; else "warnings" when each step that failed
    (rc not 0) wrote a run record that names only warnings, and "errors" when one of them wrote
    none (it crashed, or never started) or one that names an error. A job whose rc no step
    explains (its plan or the worker failed) has "errors" too: nothing says it was only a
    warning."""
    if job.rc == 0:
        return "ok"
    failed = [step for step in list(job.steps) if step.rc not in (0, None)]
    if not failed or any(step.run is None or run_outcome(step.rc, step.run.details) == "errors"
                         for step in failed):
        return "errors"
    return "warnings"


def run_context(job: Job | None, back: str = "overview",
                back_args: dict[str, str] | None = None) -> dict:
    """What _run.html shows of `job` (the runner's current one, or None), read once: whether it
    runs, its last RUN_LINES lines and the hints of its messages and notes (run_hints), whether
    the lines show unfolded (`out_open`), its Progress, the bar of its running step (run_bar),
    how it went once it is done (`outcome`, job_outcome; None while it runs or once cancelled)
    and the titles of the chats that failed to summarize once it ended (`failure_titles`, by
    document_id; one the SSOT does not hold, or all while it runs, is missing: the panel names
    it by its id). `back` (a key of RUN_BACK) with `back_args` (its parameters) is the page the
    panel is on and returns to.

    The output is folded while the job runs. Once it ended it is open after an error or a
    cancel, so their messages are in view, and after a check (the settings' "Check"), whose
    output is its result: a line per check, and the app's own lines after `check --enrich`."""
    back_args = back_args or {}
    if job is None:
        return dict(job=None, running=False, back=back, back_args=back_args, bar=None,
                    out_open=False, outcome=None, failure_titles={})
    state = job.state
    running = state == "running"
    steps = list(job.steps)
    lines = job.tail(RUN_LINES)
    checked = bool(steps) and steps[0].argv[:1] == ("check",)
    progress = update_progress(job)
    titles: dict[str, str] = {}
    if not running and progress is not None and progress.failures:
        titles = chat_titles(app_state().config_path, [doc for doc, _ in progress.failures])
    return dict(job=job, running=running, back=back, back_args=back_args, lines=lines,
                hints=run_hints(job),
                out_open=not running and (state == "cancelled" or bool(job.rc) or checked),
                progress=progress, bar=run_bar(job),
                outcome=job_outcome(job) if state == "done" else None, failure_titles=titles)


def page_run() -> dict:
    """run_context of the runner's current job on the page of this request (page_back), read
    once per request: base.html shows it, and a page that locks its buttons while a job runs
    reads `running` from the same read."""
    run = flask.g.get("page_run")
    if run is None:
        run = flask.g.page_run = run_context(app_state().runner.current(), *page_back())
    return run


@bp.app_context_processor
def run_slot():
    return {"page_run": page_run}


def page_back() -> tuple[str, dict[str, str]]:
    """The page of this request as a key of RUN_BACK (PAGE_BACK) with its parameters, from the
    request's values. A page without parameters reads none (a refused upload's body is never
    read again)."""
    request = flask.request
    key = (PAGE_BACK.get(request.endpoint or "") or PAGE_BACK.get(request.blueprint or "")
           or "overview")
    return key, _back_args(key, request.values if RUN_BACK[key][1] else {})


@bp.get("/run")
def panel():
    # The part htmx polls every second while a job runs. Once it no longer runs, HX-Redirect
    # has the browser load the page the panel is on (`back`, of RUN_BACK): it then shows the
    # job's result. To the page itself, not a reload: an ?error= of the address would show
    # again.
    back, args = _back(flask.request.args)
    run = run_context(app_state().runner.current(), back, args)
    panel_macro = flask.get_template_attribute("_run.html", "run_panel")
    response = flask.make_response(panel_macro(run))
    if not run["running"]:
        response.headers["HX-Redirect"] = back_url(back, args)
    return response


@bp.post("/run/cancel")
def cancel():
    app_state().runner.cancel()
    return flask.redirect(back_url(*_back(flask.request.form)), code=303)


def back_url(back: str, args: dict[str, str]) -> str:
    """The address of the page `back` (a key of RUN_BACK) with its parameters `args`; `at`
    among them is the place on the page, the address's fragment, and no parameter."""
    args = dict(args)
    return flask.url_for(RUN_BACK[back][0], _anchor=args.pop("at", None), **args)


def _back(values) -> tuple[str, dict[str, str]]:
    """The key of RUN_BACK that `values` (the query or the form) names as `back` ("overview" for
    anything else), with its parameters from `values`."""
    back = values.get("back", "")
    back = back if back in RUN_BACK else "overview"
    return back, _back_args(back, values)


def _back_args(back: str, values) -> dict[str, str]:
    """The parameters the page `back` takes along (RUN_BACK), those `values` has (a chat's page
    without a sink has none)."""
    return {name: values[name] for name in RUN_BACK[back][1] if values.get(name)}
