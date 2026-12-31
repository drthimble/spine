"""The overview (GET /) with "Update now" (POST /update), which runs as a job in the
page's run panel, and the companion apps (spine_app.companions) whose switch in [app] is on: the
card "Companion apps" with a row for each, which opens, starts (POST /<key>/start) and stops
(POST /<key>/stop) it, and the sidebar's items (companions_nav), which open them through
GET /<key>. An instance the core rejects, or one without a source, is not set up yet: the overview
sends the browser to the settings page."""
from __future__ import annotations

import shlex
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import flask

from spine_app.actions import ActionError, Job, NoSource, update_command, update_plan_for
from spine_app.app_table import read_app_settings
from spine_app.companions import START_TIMEOUT, Companion, companion_of, switched_on
from spine_app.i18n import text_key
from spine_app.queries.overview import Overview, RunInfo, read_overview
from spine_app.web.companion_switch import COMPANION_ROUTE, switch
from spine_app.web.language import t
from spine_app.web.release import release_card
from spine_app.web.run_panel import JOB_ERRORS, job_error, page_run, start_job
from spine_app.web.state import app_state

bp = flask.Blueprint("overview", __name__)

# What the last run did, by its command, on the card "Last run"; a command not named here
# shows as it is.
COMMAND_LABELS = {
    "run": text_key("overview.commands.run"),
    "ingest": text_key("overview.commands.ingest"),
    "sync": text_key("overview.commands.sync"),
    "enrich": text_key("overview.commands.enrich"),
    "delete": text_key("overview.commands.delete"),
    "wiki": text_key("overview.commands.wiki"),
    "approve": text_key("overview.commands.approve"),
    "reject": text_key("overview.commands.reject"),
    "facts": text_key("overview.commands.facts"),
    "import": text_key("overview.commands.import"),
    "restore": text_key("overview.commands.restore"),
}
# Why a sink held chats back, by the precondition's name in the run's n_waiting (the core's
# Precondition.name); a name not here (a newer core's) is held back without a reason
# (overview.sink.held), never shown by its name.
HELD_KEYS = {"enrichment": text_key("overview.sink.held_enrichment"),
             "home wiki": text_key("overview.sink.held_home")}
# The card "Companion apps": the heading over an app's output when a start or stop failed.
NOT_STARTED = text_key("apps.not_started")
NOT_STOPPED = text_key("apps.not_stopped")


@bp.get("/")
def page():
    # No copy in the browser: "back" to an overview of before an update would go on showing the
    # run before it. A page that stayed open is app.js' to load anew (data-reload).
    response = flask.make_response(_overview())
    response.headers["Cache-Control"] = "no-store"
    return response


def _overview(failed: Companion | None = None, why: str = ""):
    """The overview; with `failed`, `why` stands in that app's row of "Companion apps" (422 then: a
    start or stop of it failed). The start logic: an instance the core rejects, or one without a source,
    is not set up yet; the settings page shows why and has the forms. A known error code goes
    along."""
    state = app_state()
    day = state.today()
    ov = read_overview(state.config_path, today=day)
    error = flask.request.args.get("error", "")
    if ov.config_error is not None or not ov.sources:
        args = {"error": error} if error in JOB_ERRORS else {}
        return flask.redirect(flask.url_for("settings.page", **args), code=303)
    settings_error, command, batch = _settings_and_command(ov)
    run = page_run()
    # Why "Update now" is locked, for its title: a running job before an unusable [app].
    locked_reason = ("running" if run["running"]
                     else "config" if settings_error is not None else None)
    html = flask.render_template(
        "overview.html", day=day, config_path=state.config_path, ov=ov,
        settings_error=settings_error, command=command, locked=locked_reason is not None,
        locked_reason=locked_reason, batch=batch,
        command_labels=COMMAND_LABELS, held_keys=HELD_KEYS,
        last_run_runs=runs_now(ov.last_run, run["job"]),
        starting_job=run["job"] if run_starts(ov.last_run, run["job"]) else None,
        error=job_error(error),
        companions=_companion_rows(state.config_path), failed=failed, why=why,
        release_card=release_card())
    return (html, 422) if failed else html


def _companion_rows(config_path: Path) -> list[dict]:
    """The rows of the card "Companion apps", one per app whose switch in [app] is on (none: no
    card, and nothing asked of any app). The apps are asked at the same time: the page waits
    STATUS_TIMEOUT at most, however many do not answer."""
    apps = switched_on(read_app_settings(config_path))
    if not apps:
        return []
    with ThreadPoolExecutor(len(apps)) as pool:
        return list(pool.map(_companion_row, apps))


def _companion_row(app: Companion) -> dict:
    """The row of `app`: whether it is installed, the start URL of the running one (None when it
    does not run or does not answer in time: the row cannot tell the two apart), asked once, and
    whether Spine's own start of it has not ended yet (`starting`: the row says so instead of
    offering "Start", and asks again until it has ended)."""
    exe = app.find()
    # Asked before the URL: a start that ends in between has the row ask again, not offer "Start".
    starting = exe is not None and app.starting()
    return {"app": app, "installed": exe is not None,
            "url": app.running_url(exe) if exe is not None else None, "starting": starting}


def companions_nav() -> list[Companion]:
    """The companion apps the sidebar links to: those whose switch in [app] is on (none for an
    [app] the app cannot use). Read from spine.toml only, never asking an app: the sidebar is on
    every page, GET /<key> asks on the click."""
    return switched_on(read_app_settings(app_state().config_path))


@bp.app_context_processor
def navigation():
    return {"companions_nav": companions_nav}


@bp.get(f"/{COMPANION_ROUTE}")
def open_companion(key: str):
    """The sidebar's item: the start URL of the running app, asked once (at most STATUS_TIMEOUT)
    after Spine's own start of it has ended (waited for up to START_TIMEOUT: the tab is a new one,
    and Spine opens with the app starting); its row on the overview when it is not installed, does
    not run or does not answer, as that shows it and "Start"; the overview while its switch is
    off."""
    app = companion_of(key)
    app.wait_for_start(START_TIMEOUT)
    if app not in companions_nav():
        return _to_page()
    row = _companion_row(app)
    if row["url"] is not None:
        return flask.redirect(row["url"], code=303)
    return _to_page(_anchor=key)


@bp.post(f"/{COMPANION_ROUTE}/start")
def start_companion(key: str):
    """Start the app with spine.toml included (a running one takes it over: Companion.start), back
    to its row."""
    return _companion_action(companion_of(key), start=True)


@bp.post(f"/{COMPANION_ROUTE}/stop")
def stop_companion(key: str):
    """Stop the running app (Companion.stop), back to its row."""
    return _companion_action(companion_of(key), start=False)


def _companion_action(app: Companion, start: bool):
    """Start or stop `app` as its row asks, back to the row. Only while its switch is on, as the
    row exists only then (a page from before the switch went off does nothing). One that fails
    renders the overview at once (422) with the heading over the app's output in the row (switch).
    Without the app nothing happens: the row says it is not installed."""
    if app in companions_nav():
        switched = switch(app, start, NOT_STARTED, NOT_STOPPED)
        if switched.error:
            return _overview(failed=app, why=switched.error)
    return _to_page(_anchor=app.key)


@bp.post("/update")
def update():
    # Why nothing started goes to the overview as a fixed code: the page reads the spine.toml
    # afresh and shows the core's (or the app's) message from there.
    config_path = app_state().config_path
    settings = read_app_settings(config_path)
    if settings.error is not None:      # also a spine.toml that cannot be read at all
        return _to_page(error="config")
    try:
        plan = update_plan_for(config_path, settings.enrich_batch)
    except NoSource:
        return _to_page(error="nosource")
    except ActionError:                 # the core's check, reading spine.toml included
        return _to_page(error="config")
    # The job's title names what it does, as the overview names its run ("Update"), in the
    # language of the request that started it.
    code = start_job(t("overview.commands.run"), plan)
    return _to_page(error=code) if code else _to_page()


def _settings_and_command(ov: Overview) -> tuple[str | None, str | None, int | None]:
    """The message of an [app] table the app cannot use, the CLI command of "Update now" and
    the chats one click summarizes ([app] enrich_batch); both None with that message. `ov` is of
    a spine.toml the core accepts."""
    config_path = app_state().config_path
    settings = read_app_settings(config_path)
    if settings.error is not None:
        return settings.error, None, None
    argv = update_command(enrich=ov.enrich, sinks=bool(ov.sinks), batch=settings.enrich_batch)
    return None, cli_command(argv, config_path.name), settings.enrich_batch


def cli_command(argv: list[str], config_name: str) -> str:
    """`spine <argv>` as a terminal runs it in the folder of the spine.toml named `config_name`:
    with --config only for a file of another name (spine reads spine.toml there by itself)."""
    command = shlex.join(["spine", *argv])
    if config_name != "spine.toml":
        command += f" --config {shlex.quote(config_name)}"
    return command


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
    return _started_since(run, job)


def run_starts(run: RunInfo | None, job: Job | None) -> bool:
    """Whether `job` is an update (`spine run`) whose run is not in the run log yet, so that `run`
    (the overview's last run) is one of before: "Update now" loads the overview at once, faster
    than the job's child records its run, and the page then stays until the job ends. The card
    shows the job instead. A job that has not begun its first step yet counts too."""
    return (job is not None and job.state == "running" and not job.steps
            and (job.step_argv is None or job.step_argv[:1] == ("run",))
            and (run is None or not _started_since(run, job)))


def _started_since(run: RunInfo, job: Job) -> bool:
    """Whether `run` started when `job` did, or later."""
    try:
        return datetime.fromisoformat(run.started_at) >= datetime.fromisoformat(job.started_at)
    except (ValueError, TypeError):         # no ISO time; one without a zone (TypeError)
        return False


def _to_page(**args: str) -> flask.Response:
    return flask.redirect(flask.url_for("overview.page", **args), code=303)
