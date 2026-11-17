"""The routes: the start URL that sets the instance's cookie, the health check the launcher asks,
the overview, the runs ("Jetzt aktualisieren" with its live output, Anhalten, Abbrechen) and
quitting. They only call the queries and the actions and render templates. The settings page,
the approvals page and the chats page have blueprints of their own (settings_routes,
approvals_routes, chats_routes)."""
from __future__ import annotations

import logging
import shlex
from collections.abc import Callable
from datetime import date, datetime

import flask

from spine.enrich.thinking import RAISE_TO
from spine.wiki.repo import RUN_WIKI_INIT
from spine_app.actions import (ActionError, Busy, Job, NoSource, Runner, start_update,
                               update_command, update_progress)
from spine_app.app_table import read_app_settings
from spine_app.instance import HEALTH_NONCE, Instance, health_proof
from spine_app.queries.overview import Overview, RunInfo, read_overview
from spine_app.thinking import (NOTE_HELD, NOTE_MODEL_CHANGED, NOTE_NOT_WRITTEN, NOTE_OFF,
                                NOTE_RAISED)
from spine_app.web.security import matches

COOKIE_MAX_AGE = 31_536_000         # a year: it outlives a restart of the browser, not of the app
RUN_LINES = 200                     # the output lines the page shows of a job

log = logging.getLogger(__name__)

# Why a job did not start (POST /update, the settings' "Prüfen"): the codes of ?error=<code> and
# their text. The pages show only these texts, never text from the address.
JOB_ERRORS = {
    "busy": "Es läuft schon ein Lauf.",
    "config": "Der Lauf ist nicht gestartet: Die spine.toml lässt sich nicht verwenden.",
    "nosource": "Der Lauf ist nicht gestartet: Die spine.toml hat noch keine Quelle.",
    "log": "Der Lauf ist nicht gestartet: Die Logdatei unter logs/ lässt sich nicht anlegen.",
}

# Messages a run panel explains in German, under the output: a part of an output line and the
# hint. Each hint once, however many lines carry its part. RUN_WIKI_INIT is the core's own text,
# the comment at spine.enrich.llm.LENGTH_ERROR keeps the part of cut-off answers, the NOTE_ are
# the app's own lines of the language model's check (spine_app.thinking), and the two after them
# are of that check's [enrich] line (spine.check._thinking_result; tests/test_app_web.py takes
# the lines from there).
# The last part has no comma: the line of a raise ("thinks first, no known way turns it off;
# set …") does not give its hint, NOTE_RAISED gives one.
RUN_HINTS = (
    (RUN_WIKI_INIT,
     "Die Arbeitskopie der Wiki fehlt noch: in den Einstellungen bei der Wiki "
     "„Arbeitskopie anlegen“."),
    ("raise [enrich] max_output_tokens",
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
# buttons): a fixed list, so the address never sends the browser elsewhere; anything else is the
# overview.
RUN_BACK = {"overview": "routes.overview", "settings": "settings.page",
            "approvals": "approvals.page", "chats": "chats.page"}

_WEEKDAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
_MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September",
           "Oktober", "November", "Dezember")


def german_date(day: date) -> str:
    """"Samstag, 14. November": the weekday and month names do not depend on the locale."""
    return f"{_WEEKDAYS[day.weekday()]}, {day.day}. {_MONTHS[day.month - 1]}"


# A forge's name on the pages, by its key in spine.wiki.forge.FORGES.
FORGE_NAMES = {"forgejo": "Forgejo", "gitlab": "GitLab"}
# The forge of a NEW wiki: its form starts on it, and a new wiki sent without the field gets
# it. An existing wiki keeps its own forge (also when sent without the field).
NEW_FORGE = "forgejo"


def forge_name(forge: str) -> str:
    """The name of the forge `forge` (its key in [[sink]] forge); a key without a name in
    FORGE_NAMES shows as it is."""
    return FORGE_NAMES.get(forge, forge)


def pr_term(forge: str | None) -> str:
    """What the forge `forge` calls a pull request: "Merge-Request" on GitLab, else
    "Pull-Request"."""
    return "Merge-Request" if forge == "gitlab" else "Pull-Request"


def german_time(timestamp: str) -> str:
    """An ISO timestamp of the core (UTC) in local time, "14. November 2026, 09:41"; a value
    that is no ISO timestamp as it is."""
    try:
        moment = datetime.fromisoformat(timestamp).astimezone()
    except ValueError:
        return timestamp
    return f"{moment.day}. {_MONTHS[moment.month - 1]} {moment.year}, {moment:%H:%M}"


def cli_command(argv: list[str], config_name: str) -> str:
    """`spine <argv>` as a terminal runs it in the folder of the spine.toml named `config_name`:
    with --config only for a file of another name (spine reads spine.toml there by itself)."""
    command = shlex.join(["spine", *argv])
    if config_name != "spine.toml":
        command += f" --config {shlex.quote(config_name)}"
    return command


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


def run_context(job: Job | None, back: str = "overview") -> dict:
    """What _run.html shows of `job` (the runner's current one, or None), read once: whether it
    runs, its last RUN_LINES lines with the hints they give (run_hints), whether they show
    unfolded (`out_open`), its Progress, the bar of its running step (run_bar) and whether it
    can be stopped after a step ("Anhalten" makes sense only for the portions of
    `run --enrich`; never for `check --enrich`, whose job writes what it found after its step).
    `back` (a key of RUN_BACK) is the page the panel is on and returns to.

    The output is folded while the job runs. Once it ended it is open after an error or a
    cancel, so their messages are in view, and after a check (the settings' "Prüfen"), whose
    output is its result: a line per check, and the app's own lines after `check --enrich`."""
    if job is None:
        return dict(job=None, running=False, back=back, bar=None, out_open=False)
    running = job.state == "running"
    steps = list(job.steps)
    argvs = [step.argv for step in steps] + [job.step_argv or ()]
    lines = job.tail(RUN_LINES)
    checked = bool(steps) and steps[0].argv[:1] == ("check",)
    return dict(job=job, running=running, back=back, lines=lines, hints=run_hints(lines),
                out_open=not running and (job.state == "cancelled" or bool(job.rc) or checked),
                progress=update_progress(job), bar=run_bar(job),
                stoppable=running and any(argv[:1] == ("run",) and "--enrich" in argv
                                          for argv in argvs))


def runs_now(run: RunInfo | None, job: Job | None) -> bool:
    """Whether `run` (the overview's last run) is the one `job` (the runner's current job) runs
    now: the run is unfinished, the job's running step is the run's command, and the run started
    once the job had. Else an unfinished run of before (cancelled, or running in a terminal)
    would pass for the job's: beside a step that records no run (`spine check`), and while a
    step's child has not yet recorded its own. The starts are compared as times (both ISO in
    UTC to the microsecond); a start that is no ISO time with a zone does not count."""
    if (run is None or run.state != "unfinished" or job is None or job.state != "running"
            or (job.step_argv or ())[:1] != (run.command,)):
        return False
    try:
        return datetime.fromisoformat(run.started_at) >= datetime.fromisoformat(job.started_at)
    except (ValueError, TypeError):         # no ISO time; one without a zone (TypeError)
        return False


def blueprint(instance: Instance, *, secret: str, token: str, cookie: str,
              shutdown: Callable[[], None], today: Callable[[], date],
              runner: Runner) -> flask.Blueprint:
    """The blueprint `routes` of `instance`: /start sets the cookie `cookie` to `token`, the
    value of this start of the app, when its key is `secret`; POST /quit calls `shutdown` once
    its page has gone out; `today` dates the overview; `runner` runs the jobs."""
    routes = flask.Blueprint("routes", __name__)
    routes.add_app_template_filter(german_date)
    routes.add_app_template_filter(german_time)
    routes.add_app_template_filter(forge_name)
    routes.add_app_template_filter(pr_term)

    @routes.get("/start")
    def start():
        if not matches(flask.request.args.get("key"), secret):
            flask.abort(403, "key")
        # 303 to the overview: the address bar no longer shows the key.
        response = flask.redirect(flask.url_for("routes.overview"), code=303)
        response.set_cookie(cookie, token, max_age=COOKIE_MAX_AGE, path="/", httponly=True,
                            samesite="Strict")
        return response

    @routes.get("/health")
    def health():
        # The launcher's challenge: with a nonce the answer carries the proof of the secret
        # (never the secret itself), so the launcher hands the start URL only to this app.
        answer = {"app": "spine-app", "instance": instance.instance_id}
        nonce = flask.request.args.get("nonce", "")
        if HEALTH_NONCE.fullmatch(nonce):
            answer["proof"] = health_proof(secret, nonce)
        return answer

    @routes.get("/")
    def overview():
        # The start logic: an instance the core rejects, or one without a source, is not set up
        # yet; the settings page shows why and has the forms. A known error code goes along.
        day = today()
        ov = read_overview(instance.config_path, today=day)
        error = flask.request.args.get("error", "")
        if ov.config_error is not None or not ov.sources:
            args = {"error": error} if error in JOB_ERRORS else {}
            return flask.redirect(flask.url_for("settings.page", **args), code=303)
        settings_error, command = _settings_and_command(ov)
        job = runner.current()
        run_part = run_context(job)
        locked = settings_error is not None or run_part["running"]
        return flask.render_template(
            "overview.html", day=day, config_path=instance.config_path, ov=ov,
            settings_error=settings_error, command=command, locked=locked,
            last_run_runs=runs_now(ov.last_run, job), error=JOB_ERRORS.get(error), **run_part)

    def _settings_and_command(ov: Overview) -> tuple[str | None, str | None]:
        """The message of an [app] table the app cannot use, and the CLI command of "Jetzt
        aktualisieren" (None then). `ov` is of a spine.toml the core accepts."""
        settings = read_app_settings(instance.config_path)
        if settings.error is not None:
            return settings.error, None
        argv = update_command(enrich=ov.enrich, sinks=bool(ov.sinks), batch=settings.enrich_batch)
        return None, cli_command(argv, instance.config_path.name)

    @routes.post("/update")
    def update():
        # Why nothing started goes to the overview as a fixed code: the page reads the
        # spine.toml afresh and shows the core's (or the app's) message from there.
        settings = read_app_settings(instance.config_path)
        if settings.error is not None:      # also a spine.toml that cannot be read at all
            return _to_overview(error="config")
        try:
            start_update(runner, instance.config_path, settings.enrich_batch)
        except Busy:
            code = "busy"
        except NoSource:
            code = "nosource"
        except ActionError:                 # the core's check, reading spine.toml included
            code = "config"
        except OSError as exc:              # Runner.start's log file: logs/ not writable, full
            log.error("cannot create the run's log file: %s", exc)
            code = "log"
        else:
            return _to_overview()
        return _to_overview(error=code)

    @routes.get("/run")
    def run():
        # The part htmx polls every second while a job runs. Once it no longer runs, HX-Redirect
        # has the browser load the page the panel is on (`back`, of RUN_BACK): it then shows the
        # job's result. To the page itself, not a reload: an ?error= of the address would show
        # again.
        back = _back(flask.request.args)
        context = run_context(runner.current(), back)
        response = flask.make_response(flask.render_template("_run.html", **context))
        if not context["running"]:
            response.headers["HX-Redirect"] = flask.url_for(RUN_BACK[back])
        return response

    @routes.post("/run/stop")
    def stop():
        runner.stop()
        return flask.redirect(flask.url_for(RUN_BACK[_back(flask.request.form)]), code=303)

    @routes.post("/run/cancel")
    def cancel():
        runner.cancel()
        return flask.redirect(flask.url_for(RUN_BACK[_back(flask.request.form)]), code=303)

    @routes.post("/quit", endpoint="quit")
    def quit_app():
        # During a run the page asks first; with cancel=1 the run is cancelled, and the
        # launcher's runner.shutdown() waits for its child at the end.
        job = runner.current()
        if flask.request.form.get("cancel") == "1":
            runner.cancel()
        elif job is not None and job.state == "running":
            return flask.render_template("quit_running.html", job=job)
        response = flask.make_response(flask.render_template("bye.html"))
        response.call_on_close(shutdown)    # after the page has gone out, not before
        return response

    return routes


def _back(values) -> str:
    """The key of RUN_BACK that `values` (the query or the form) names as `back`; "overview" for
    anything else."""
    back = values.get("back", "")
    return back if back in RUN_BACK else "overview"


def _to_overview(**args: str) -> flask.Response:
    return flask.redirect(flask.url_for("routes.overview", **args), code=303)
