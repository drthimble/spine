"""The overview (GET /) with "Update now" (POST /update), which runs as a job in the
page's run panel. An instance the core rejects, or one without a source, is not set up yet: the
overview sends the browser to the settings page."""
from __future__ import annotations

import shlex
from datetime import datetime

import flask

from spine_app.actions import ActionError, Job, NoSource, update_command, update_plan_for
from spine_app.app_table import read_app_settings
from spine_app.queries.overview import Overview, RunInfo, read_overview
from spine_app.web.language import t
from spine_app.web.run_panel import JOB_ERRORS, job_error, page_run, start_job
from spine_app.web.state import app_state

bp = flask.Blueprint("overview", __name__)


@bp.get("/")
def page():
    # The start logic: an instance the core rejects, or one without a source, is not set up
    # yet; the settings page shows why and has the forms. A known error code goes along.
    state = app_state()
    day = state.today()
    ov = read_overview(state.config_path, today=day)
    error = flask.request.args.get("error", "")
    if ov.config_error is not None or not ov.sources:
        args = {"error": error} if error in JOB_ERRORS else {}
        return flask.redirect(flask.url_for("settings.page", **args), code=303)
    settings_error, command = _settings_and_command(ov)
    run = page_run()
    locked = settings_error is not None or run["running"]
    return flask.render_template(
        "overview.html", day=day, config_path=state.config_path, ov=ov,
        settings_error=settings_error, command=command, locked=locked,
        last_run_runs=runs_now(ov.last_run, run["job"]), error=job_error(error))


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
    # The job's title is the button's text in the language of the request that started it.
    code = start_job(t("overview.update"), plan)
    return _to_page(error=code) if code else _to_page()


def _settings_and_command(ov: Overview) -> tuple[str | None, str | None]:
    """The message of an [app] table the app cannot use, and the CLI command of "Update now"
    (None then). `ov` is of a spine.toml the core accepts."""
    config_path = app_state().config_path
    settings = read_app_settings(config_path)
    if settings.error is not None:
        return settings.error, None
    argv = update_command(enrich=ov.enrich, sinks=bool(ov.sinks), batch=settings.enrich_batch)
    return None, cli_command(argv, config_path.name)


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
    try:
        return datetime.fromisoformat(run.started_at) >= datetime.fromisoformat(job.started_at)
    except (ValueError, TypeError):         # no ISO time; one without a zone (TypeError)
        return False


def _to_page(**args: str) -> flask.Response:
    return flask.redirect(flask.url_for("overview.page", **args), code=303)
