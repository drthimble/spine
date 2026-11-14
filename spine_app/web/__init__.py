"""The web layer: Flask routes and templates on top of the queries, behind the guards of a web
app on 127.0.0.1. The only part of spine_app that imports Flask at module level."""
from __future__ import annotations

from collections.abc import Callable
from datetime import date

import flask

from spine_app.instance import Instance
from spine_app.web import routes
from spine_app.web.security import cookie_name, install_guard

MAX_CONTENT_LENGTH = 64 * 1024      # the app takes no uploads, only small forms


def create_app(instance: Instance, *, secret: str, port: int, shutdown: Callable[[], None],
               today: Callable[[], date] = date.today) -> flask.Flask:
    """The app of `instance` with the app's `secret`. The guard allows the Host 127.0.0.1 or
    localhost on app.config["PORT"], which starts as `port`; a server that learns its port only
    later (port 0) sets it. `shutdown` runs once the page of POST /quit has gone out; `today`
    dates the overview.

    The app logs no request URL, since the start URL carries the secret: it adds no logging, and
    Flask itself logs only a failing request, by its path without the query string."""
    app = flask.Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH
    app.config["PORT"] = port
    cookie = cookie_name(instance)
    install_guard(app, secret=secret, cookie=cookie)
    app.register_blueprint(routes.blueprint(instance, secret=secret, cookie=cookie,
                                            shutdown=shutdown, today=today))
    return app
