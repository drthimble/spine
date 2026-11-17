"""The web layer: Flask routes and templates on top of the queries, behind the guards of a web
app on 127.0.0.1. The only part of spine_app that imports Flask at module level."""
from __future__ import annotations

import secrets
from collections.abc import Callable
from datetime import date

import flask

from spine_app.actions import Runner
from spine_app.instance import Instance
from spine_app.web import approvals_routes, chats_routes, routes, settings_routes
from spine_app.web.security import cookie_name, install_guard

MAX_CONTENT_LENGTH = 512 * 1024 * 1024      # an upload of the settings (an export file) at most

# Why the guard or the start URL refused a request (the 403's description), as the page says it:
# without technique, never with a value of the request.
FORBIDDEN_REASONS = {
    "host": "Sie ging nicht an die Adresse der App, sondern an einen anderen Namen.",
    "origin": "Sie kam nicht von einer Seite der App. Eine fremde Webseite darf die App nicht "
              "bedienen; es wurde nichts geändert.",
    "key": "Der Schlüssel im Aufruf passt nicht zu dieser App.",
}


def create_app(instance: Instance, *, secret: str, port: int, shutdown: Callable[[], None],
               today: Callable[[], date] = date.today,
               launch_token: str | None = None, runner: Runner | None = None) -> flask.Flask:
    """The app of `instance` with the app's `secret`. The guard allows the Host 127.0.0.1 or
    localhost on app.config["PORT"], which starts as `port`; a server that learns its port only
    later (port 0) sets it. `shutdown` runs once the page of POST /quit has gone out; `today`
    dates the overview.

    `launch_token` is the cookie's value for this start of the app, by default a fresh random
    one: the start URL checks the key against `secret` and sets the cookie to `launch_token`,
    so the secret is in no cookie, and the cookie of an earlier start no longer lets in.

    `runner` runs the app's jobs ("Jetzt aktualisieren"), by default a Runner of the instance's
    spine.toml and logs/; whoever serves the app shuts it down at the end.

    The app logs no request URL, since the start URL carries the secret: it adds no logging, and
    Flask itself logs only a failing request, by its path without the query string."""
    app = flask.Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH
    app.config["PORT"] = port
    cookie = cookie_name(instance)
    token = launch_token if launch_token is not None else secrets.token_urlsafe(32)
    install_guard(app, token=token, cookie=cookie)
    if runner is None:
        runner = Runner(instance.config_path, instance.logs_dir)
    app.register_blueprint(routes.blueprint(instance, secret=secret, token=token, cookie=cookie,
                                            shutdown=shutdown, today=today, runner=runner))
    app.register_blueprint(settings_routes.blueprint(instance, runner=runner))
    app.register_blueprint(approvals_routes.blueprint(instance, runner=runner))
    app.register_blueprint(chats_routes.blueprint(instance, runner=runner))

    @app.errorhandler(403)
    def forbidden(error):
        reason = FORBIDDEN_REASONS.get(str(error.description))
        return flask.render_template("forbidden.html", reason=reason), 403

    return app
