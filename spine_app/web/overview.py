"""The overview (GET /) with "Update now" (POST /update), which runs as a job in the
page's run panel, and, while [app] thalamus is on, the card "Companion apps", whose row Thalamus
opens, starts (POST /thalamus/start) and stops (POST /thalamus/stop) it, and the sidebar's item
"Thalamus" (thalamus_nav), which opens it through GET /thalamus. An instance the core rejects, or
one without a source, is not set up yet: the overview sends the browser to the settings page."""
from __future__ import annotations

import shlex
from datetime import datetime
from pathlib import Path

import flask

from spine_app import thalamus
from spine_app.actions import ActionError, Job, NoSource, update_command, update_plan_for
from spine_app.app_table import read_app_settings
from spine_app.i18n import text_key
from spine_app.queries.overview import Overview, RunInfo, read_overview
from spine_app.web.language import t
from spine_app.web.run_panel import JOB_ERRORS, job_error, page_run, start_job
from spine_app.web.state import app_state
from spine_app.web.thalamus_switch import switch_thalamus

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
    "import": text_key("overview.commands.import"),
    "restore": text_key("overview.commands.restore"),
}
# Why a sink held chats back, by the precondition's name in the run's n_waiting (the core's
# Precondition.name); a name not here (a newer core's) is held back without a reason
# (overview.sink.held), never shown by its name.
HELD_KEYS = {"enrichment": text_key("overview.sink.held_enrichment"),
             "home wiki": text_key("overview.sink.held_home")}
# The card "Agent access": the heading over Thalamus' output when a start or stop failed.
THALAMUS_NOT_STARTED = text_key("thalamus.not_started")
THALAMUS_NOT_STOPPED = text_key("thalamus.not_stopped")


@bp.get("/")
def page():
    return _overview()


def _overview(thalamus_error: str = ""):
    """The overview, with `thalamus_error` in Thalamus' row of "Companion apps" (422 then: a start or stop
    of Thalamus failed). The start logic: an instance the core rejects, or one without a source,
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
        thalamus=_thalamus_card(state.config_path), thalamus_error=thalamus_error)
    return (html, 422) if thalamus_error else html


def _thalamus_card(config_path: Path) -> dict | None:
    """Thalamus' row of the card "Companion apps": None while [app] thalamus is off (nothing asked of Thalamus then);
    else whether Thalamus is installed, the start URL of the running one (None when it does
    not run or does not answer in time: the card cannot tell the two apart), asked once, and
    whether the app's own start of it has not ended yet (`starting`, thalamus.starting: the card
    says so instead of offering "Start", and asks again until it has ended)."""
    if not read_app_settings(config_path).thalamus:
        return None
    exe = thalamus.find_thalamus()
    return {"installed": exe is not None,
            "url": thalamus.running_url(exe) if exe is not None else None,
            "starting": exe is not None and thalamus.starting()}


def thalamus_nav() -> bool:
    """Whether the sidebar has the item "Thalamus": [app] thalamus is on (off for an [app] the
    app cannot use). Read from spine.toml only, never asking Thalamus: the sidebar is on every
    page, GET /thalamus asks on the click."""
    return read_app_settings(app_state().config_path).thalamus


@bp.app_context_processor
def navigation():
    return {"thalamus_nav": thalamus_nav}


@bp.get("/thalamus", endpoint="thalamus")
def open_thalamus():
    """The sidebar's item: the running Thalamus' start URL, asked once (at most
    thalamus.STATUS_TIMEOUT) after the app's own start of it has ended (waited for up to
    thalamus.START_TIMEOUT: the tab is a new one, and the app opens with Thalamus starting); the
    card "Agent access" when it is not installed, does not run or does not answer, as it shows
    that and "Start"; the overview while [app] thalamus is off."""
    thalamus.wait_for_start()
    card = _thalamus_card(app_state().config_path)
    if card is None:
        return _to_page()
    if card["url"] is not None:
        return flask.redirect(card["url"], code=303)
    return _to_page(_anchor="thalamus")


@bp.post("/thalamus/start")
def start_thalamus():
    """Start Thalamus with spine.toml included (a running one takes it over:
    thalamus.start), back to the card."""
    return _thalamus_action(start=True)


@bp.post("/thalamus/stop")
def stop_thalamus():
    """Stop the running Thalamus (thalamus.stop), back to the card."""
    return _thalamus_action(start=False)


def _thalamus_action(start: bool):
    """Start or stop Thalamus as the card asks, back to the card. Only while [app] thalamus is
    on, as the card exists only then (a page from before the switch went off does nothing).
    One that fails renders the overview at once (422) with the card's heading over Thalamus'
    output in the card (switch_thalamus). Without Thalamus nothing happens: the card says it is
    not installed."""
    if read_app_settings(app_state().config_path).thalamus:
        switched = switch_thalamus(start, THALAMUS_NOT_STARTED, THALAMUS_NOT_STOPPED)
        if switched.error:
            return _overview(thalamus_error=switched.error)
    return _to_page(_anchor="thalamus")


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
