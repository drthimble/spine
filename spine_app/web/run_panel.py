"""The run panel (_run.html), which base.html shows under the head of every page: starting a job
(start_job, and why one did not start: JOB_ERRORS, busy_code), what the panel shows of the
runner's job (run_context: its output, the hints the output gives, the bar of its running step;
page_run for the page of the request) and its routes: GET /run, which htmx polls while the job
runs, and "Anhalten" (POST /run/stop) and "Abbrechen" (POST /run/cancel)."""
from __future__ import annotations

import logging

import flask

from spine.enrich.llm import LENGTH_MARK
from spine.enrich.thinking import RAISE_TO
from spine.wiki.repo import RUN_WIKI_INIT
from spine_app.actions import Busy, Held, Job, Plan, update_progress
from spine_app.thinking import (NOTE_HELD, NOTE_MODEL_CHANGED, NOTE_NOT_WRITTEN, NOTE_OFF,
                                NOTE_RAISED)
from spine_app.web.state import app_state

RUN_LINES = 200                     # the output lines the page shows of a job

log = logging.getLogger(__name__)

bp = flask.Blueprint("run", __name__)

# Why a job did not start (POST /update, the settings' "Prüfen"): the codes of ?error=<code> and
# their text. The pages show only these texts, never text from the address. "busy" and "held"
# also refuse a short action that holds the runner (Runner.hold): "held" while another one does.
JOB_ERRORS = {
    "busy": "Es läuft schon ein Lauf.",
    "held": ("Gerade läuft eine andere Aktion (eine Sicherung, eine Vorschau oder das Speichern "
             "einer Zusammenfassung); bitte gleich noch einmal versuchen."),
    "config": "Der Lauf ist nicht gestartet: Die spine.toml lässt sich nicht verwenden.",
    "nosource": "Der Lauf ist nicht gestartet: Die spine.toml hat noch keine Quelle.",
    "log": "Der Lauf ist nicht gestartet: Die Logdatei unter logs/ lässt sich nicht anlegen.",
}

# Messages a run panel explains in German, under the output: a part of an output line and the
# hint. Each hint once, however many lines carry its part. RUN_WIKI_INIT is the core's own text,
# LENGTH_MARK the core's part of cut-off answers, the NOTE_ are the app's own lines of the
# language model's check (spine_app.thinking), and the two after them are of that check's [enrich]
# line (spine.check._thinking_result; tests/test_app_web.py takes the lines from there).
# The last part has no comma: the line of a raise ("thinks first, no known way turns it off;
# set …") does not give its hint, NOTE_RAISED gives one.
RUN_HINTS = (
    (RUN_WIKI_INIT,
     "Die Arbeitskopie der Wiki fehlt noch: in den Einstellungen bei der Wiki "
     "„Arbeitskopie anlegen“."),
    (LENGTH_MARK,
     "Das Sprachmodell hat Antworten abgeschnitten, vermutlich denkt es erst. Beim Sprachmodell "
     "auf „Prüfen“ drücken: Das schaltet den Denkmodus ab oder erhöht die Ausgabegrenze."),
    (NOTE_OFF,
     "Der Denkmodus ist abgeschaltet; die Einstellung steht in der spine.toml unter [enrich] "
     "extra_body."),
    (NOTE_RAISED,
     "Der Denkmodus lässt sich nicht abschalten; max_output_tokens steht jetzt auf "
     f"{RAISE_TO}."),
    (NOTE_MODEL_CHANGED,
     "Nicht eingetragen: Das Modell oder seine Adresse wurde inzwischen geändert; noch einmal "
     "prüfen."),
    (NOTE_HELD, "Die spine.toml enthält diese Einstellung schon; nichts geändert."),
    (NOTE_NOT_WRITTEN,
     "Die spine.toml ließ sich nicht schreiben; der Grund steht in der Zeile darüber. Danach noch "
     "einmal prüfen."),
    ("; answers directly",
     "Das Modell antwortet direkt. Schneidet ein Lauf trotzdem ab, nennt die Hilfe beim "
     "Sprachmodell (unter „Mehr dazu“), was bleibt."),
    ("thinks first and no known way turns it off",
     "Das Modell denkt und lässt sich nicht abschalten; die Hilfe beim Sprachmodell (unter "
     "„Mehr dazu“) nennt, was bleibt."),
)

# The German labels of the core's sections (`--- enrich ---`, `--- sync ---`, `--- archive ---`)
# in a run panel's bar (run_bar): the user reads what the step does, not the core's English name
# for it.
SECTION_LABELS = {"enrich": "Zusammenfassungen", "sync": "Übertragen",
                  "archive": "Rohdaten sichern"}

# The pages a run panel returns to once its job ended (GET /run?back=<page>, the panel's
# buttons): a fixed list of endpoints with the parameters each takes along (a chat's page its
# chat and the sink whose preview it shows), so the address never sends the browser elsewhere;
# anything else is the overview. Each page of the settings (its blueprint) is one of its own.
SETTINGS_PAGES = ("eingang", "verarbeitung", "ziele", "daten")
RUN_BACK = {"overview": ("overview.page", ()), "approvals": ("approvals.page", ()),
            "chats": ("chats.page", ()), "chat": ("chats.chat", ("id", "sink")),
            **{page: (f"{page}.page", ()) for page in SETTINGS_PAGES}}
# The page of RUN_BACK a request shows, by its endpoint (a chat's page, also as a refused save of
# its summary renders it), else by its blueprint; any other (a page of the session) is the
# overview. A page a POST rendered (a preview, a page of the settings after a refused form)
# returns to the page it belongs to.
PAGE_BACK = {"chats.chat": "chat", "chats.edit": "chat", "approvals": "approvals",
             "chats": "chats", **{page: page for page in SETTINGS_PAGES}}


def start_job(title: str, plan: Plan) -> str | None:
    """Start the job of `plan` titled `title` on the app's runner: None once it runs, else why
    not, as a code of JOB_ERRORS: "busy" while a job runs, "held" while a short action holds
    the runner (busy_code), "log" when its log file cannot be created (logged)."""
    try:
        app_state().runner.start(title, plan)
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


def run_hints(lines: list[str]) -> list[str]:
    """The hints of RUN_HINTS whose part is in one of `lines`, in the table's order."""
    return [hint for part, hint in RUN_HINTS if any(part in line for line in lines)]


def run_bar(job: Job) -> dict | None:
    """The bar of the run panel while `job` runs, else None: how far its running step got
    (Job.step_progress), `done` of `total` (both None without a counter) and its `text`, the
    German label of the step's section (SECTION_LABELS; "Übertragen nach <name>" for a
    `sink: <name>`, any other section as it is) with "i von n" once there is a counter. Before
    its first section a `run` or an `ingest` reads the sources; the other commands print no
    sections, so no label. Between two steps the job still holds the last step's numbers, but
    each step starts afresh: no number and no label then."""
    if job.state != "running":
        return None
    argv = job.step_argv
    if argv is None:
        return dict(done=None, total=None, text=None)
    progress = job.step_progress
    section = progress.section
    if section is None:
        label = "Quellen einlesen" if argv[:1] in (("run",), ("ingest",)) else None
    elif section.startswith("sink: "):
        label = "Übertragen nach " + section.removeprefix("sink: ")
    else:
        label = SECTION_LABELS.get(section, section)
    text = label
    if progress.total is not None:
        count = f"{progress.done} von {progress.total}"
        text = f"{label}: {count}" if label else count
    return dict(done=progress.done, total=progress.total, text=text)


def run_context(job: Job | None, back: str = "overview",
                back_args: dict[str, str] | None = None) -> dict:
    """What _run.html shows of `job` (the runner's current one, or None), read once: whether it
    runs, its last RUN_LINES lines with the hints they give (run_hints), whether they show
    unfolded (`out_open`), its Progress, the bar of its running step (run_bar) and whether it
    can be stopped after a step ("Anhalten" makes sense only for the portions of
    `run --enrich`; never for `check --enrich`, whose job writes what it found after its step).
    `back` (a key of RUN_BACK) with `back_args` (its parameters) is the page the panel is on and
    returns to.

    The output is folded while the job runs. Once it ended it is open after an error or a
    cancel, so their messages are in view, and after a check (the settings' "Prüfen"), whose
    output is its result: a line per check, and the app's own lines after `check --enrich`."""
    back_args = back_args or {}
    if job is None:
        return dict(job=None, running=False, back=back, back_args=back_args, bar=None,
                    out_open=False)
    running = job.state == "running"
    steps = list(job.steps)
    argvs = [step.argv for step in steps] + [job.step_argv or ()]
    lines = job.tail(RUN_LINES)
    checked = bool(steps) and steps[0].argv[:1] == ("check",)
    return dict(job=job, running=running, back=back, back_args=back_args, lines=lines,
                hints=run_hints(lines),
                out_open=not running and (job.state == "cancelled" or bool(job.rc) or checked),
                progress=update_progress(job), bar=run_bar(job),
                stoppable=running and any(argv[:1] == ("run",) and "--enrich" in argv
                                          for argv in argvs))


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


@bp.post("/run/stop")
def stop():
    app_state().runner.stop()
    return flask.redirect(back_url(*_back(flask.request.form)), code=303)


@bp.post("/run/cancel")
def cancel():
    app_state().runner.cancel()
    return flask.redirect(back_url(*_back(flask.request.form)), code=303)


def back_url(back: str, args: dict[str, str]) -> str:
    """The address of the page `back` (a key of RUN_BACK) with its parameters `args`."""
    return flask.url_for(RUN_BACK[back][0], **args)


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
