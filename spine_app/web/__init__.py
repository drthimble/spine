"""The web layer: Flask routes and templates on top of the queries, behind the guards of a web
app on 127.0.0.1. The only part of spine_app that imports Flask at module level.

Each page has a module with its blueprint: `session` (the start URL, the health check, quitting),
`language` (the request's language, its texts t() and the switcher), `overview`, `run_panel`
(the run panel of every page with a job), `approvals`, `facts` (the unconfirmed facts), `chats`
(the list and the one page of a chat) and the package `settings` (its four pages, a blueprint each:
settings.BLUEPRINTS). Their
routes are plain functions that read what the app shares from its AppState (`state`); `filters`
are the templates' filters, `security` the guards."""
from __future__ import annotations

import secrets
from collections.abc import Callable
from datetime import date

import flask

from spine.backup import REPLACED_SUFFIX
from spine_app.actions import Runner
from spine_app.i18n import LANGUAGE_NAMES, text_key
from spine_app.instance import Instance
from spine_app.update_prepare import Update
from spine_app.web import (approvals, chats, facts, language, overview, release, run_panel, session,
                           settings, sidebar)
from spine_app.web.filters import FILTERS
from spine_app.web.security import cookie_name, install_guard
from spine_app.web.state import EXTENSION, AppState

MAX_CONTENT_LENGTH = 512 * 1024 * 1024      # an upload of the settings (an export file) at most

# Why the guard or the start URL refused a request (the 403's description), by the key of the
# text the page says it with: without technique, never with a value of the request.
FORBIDDEN_REASONS = {
    "host": text_key("forbidden.reasons.host"),
    "origin": text_key("forbidden.reasons.origin"),
    "key": text_key("forbidden.reasons.key"),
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

    `runner` runs the app's jobs ("Update now"), by default a Runner of the instance's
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
    app.extensions[EXTENSION] = AppState(instance=instance, runner=runner,
                                         update=Update(instance, runner), secret=secret,
                                         token=token, cookie=cookie, shutdown=shutdown,
                                         today=today)
    for blueprint in (session.bp, language.bp, sidebar.bp, overview.bp, release.bp, run_panel.bp,
                      *settings.BLUEPRINTS, approvals.bp, facts.bp, chats.bp):
        app.register_blueprint(blueprint)
    # The texts of the request's language: t() a global, so imported macros have it as well.
    app.jinja_env.globals["t"] = language.t
    app.jinja_env.globals["core_text"] = language.core_text
    app.jinja_env.globals["preview_text"] = language.preview_text
    app.jinja_env.globals["language_names"] = LANGUAGE_NAMES
    app.context_processor(language.template_context)
    app.context_processor(sidebar.template_context)
    for template_filter in FILTERS:
        app.add_template_filter(template_filter)
    # The name a restore gives the database it replaces (restore.html, chats_delete.html).
    app.jinja_env.globals["replaced_suffix"] = REPLACED_SUFFIX
    app.register_error_handler(403, forbidden)
    app.register_error_handler(413, settings.too_large)
    return app


def forbidden(error):
    """The page of a 403: why the guard or the start URL refused the request (FORBIDDEN_REASONS,
    by the description it carries)."""
    reason = FORBIDDEN_REASONS.get(str(error.description))
    reason = language.t(reason) if reason else None
    return flask.render_template("forbidden.html", reason=reason), 403
