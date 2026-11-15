"""The routes of stage A: the start URL that sets the instance's cookie, the health check the
launcher asks, the overview and quitting. They only call the queries and render templates."""
from __future__ import annotations

import shlex
from collections.abc import Callable
from datetime import date, datetime

import flask

from spine_app.instance import HEALTH_NONCE, Instance, health_proof
from spine_app.queries.overview import read_overview
from spine_app.web.security import matches

COOKIE_MAX_AGE = 31_536_000         # a year: it outlives a restart of the browser, not of the app

_WEEKDAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
_MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September",
           "Oktober", "November", "Dezember")


def german_date(day: date) -> str:
    """"Samstag, 14. November": the weekday and month names do not depend on the locale."""
    return f"{_WEEKDAYS[day.weekday()]}, {day.day}. {_MONTHS[day.month - 1]}"


def german_time(timestamp: str) -> str:
    """An ISO timestamp of the core (UTC) in local time, "14. November 2026, 09:41"; a value
    that is no ISO timestamp as it is."""
    try:
        moment = datetime.fromisoformat(timestamp).astimezone()
    except ValueError:
        return timestamp
    return f"{moment.day}. {_MONTHS[moment.month - 1]} {moment.year}, {moment:%H:%M}"


def run_command(instance: Instance) -> str:
    """The command that fills the instance until stage B runs it: `spine run` in the folder of
    its spine.toml, since the CLI reads relative [[knowledge]] paths against the current folder;
    with --config only for a file of another name (spine run reads spine.toml there by itself).
    Quoted for a shell: the default instance on macOS lies below "Application Support"."""
    folder, name = instance.config_path.parent, instance.config_path.name
    command = f"cd {shlex.quote(str(folder))} && spine run"
    return command if name == "spine.toml" else f"{command} --config {shlex.quote(name)}"


def blueprint(instance: Instance, *, secret: str, token: str, cookie: str,
              shutdown: Callable[[], None], today: Callable[[], date]) -> flask.Blueprint:
    """The blueprint `routes` of `instance`: /start sets the cookie `cookie` to `token`, the
    value of this start of the app, when its key is `secret`; POST /quit calls `shutdown` once
    its page has gone out; `today` dates the overview."""
    routes = flask.Blueprint("routes", __name__)
    routes.add_app_template_filter(german_date)
    routes.add_app_template_filter(german_time)

    @routes.get("/start")
    def start():
        if not matches(flask.request.args.get("key"), secret):
            flask.abort(403)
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
        day = today()
        return flask.render_template("overview.html", day=day, config_path=instance.config_path,
                                     run_command=run_command(instance),
                                     ov=read_overview(instance.config_path, today=day))

    @routes.post("/quit", endpoint="quit")
    def quit_app():
        response = flask.make_response(flask.render_template("bye.html"))
        response.call_on_close(shutdown)    # after the page has gone out, not before
        return response

    return routes
