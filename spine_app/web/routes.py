"""The routes of stage A: the start URL that sets the instance's cookie, the health check the
launcher asks, the overview and quitting. They only call the queries and render templates."""
from __future__ import annotations

import shlex
from collections.abc import Callable
from datetime import date, datetime

import flask

from spine_app.instance import Instance
from spine_app.queries.overview import read_overview
from spine_app.web.security import matches

COOKIE_MAX_AGE = 31_536_000         # a year: bookmarks keep working, also across restarts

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


def blueprint(instance: Instance, *, secret: str, cookie: str, shutdown: Callable[[], None],
              today: Callable[[], date]) -> flask.Blueprint:
    """The blueprint `routes` of `instance`: /start sets the cookie `cookie` when its key is
    `secret`; POST /quit calls `shutdown` once its page has gone out; `today` dates the
    overview."""
    routes = flask.Blueprint("routes", __name__)
    routes.add_app_template_filter(german_date)
    routes.add_app_template_filter(german_time)

    @routes.get("/start")
    def start():
        if not matches(flask.request.args.get("key"), secret):
            flask.abort(403)
        # 303 to the overview: the address bar no longer shows the key.
        response = flask.redirect(flask.url_for("routes.overview"), code=303)
        response.set_cookie(cookie, secret, max_age=COOKIE_MAX_AGE, path="/", httponly=True,
                            samesite="Strict")
        return response

    @routes.get("/health")
    def health():
        return {"app": "spine-app", "instance": instance.instance_id}

    @routes.get("/")
    def overview():
        day = today()
        # Until stage B runs it, the overview names the command (quoted for a shell: the
        # default instance on macOS lies below "Application Support").
        run_command = f"spine run --config {shlex.quote(str(instance.config_path))}"
        return flask.render_template("overview.html", day=day, config_path=instance.config_path,
                                     run_command=run_command,
                                     ov=read_overview(instance.config_path, today=day))

    @routes.post("/quit", endpoint="quit")
    def quit_app():
        response = flask.make_response(flask.render_template("bye.html"))
        response.call_on_close(shutdown)    # after the page has gone out, not before
        return response

    return routes
