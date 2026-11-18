"""The language of a request and its texts: the browser's cookie (set by the switcher in the
sidebar, POST /language), else its Accept-Language, else English (i18n.pick_language). t() gives
a text of the request's language, in Python (request code) and in Jinja (a global, with `lang`
for <html lang>).

The choice lives in a cookie of the browser, not in the spine.toml: the switcher must work just
when the spine.toml is broken and the app shows its errors, and the app's write path refuses any
change then. Like every form, the switch passes the guard (security.install_guard)."""
from __future__ import annotations

import logging

import flask
from markupsafe import Markup, escape

from spine_app.i18n import DEFAULT_LANGUAGE, LANGUAGES, MissingKey, catalog, pick_language
from spine_app.instance import Instance
from spine_app.web.state import app_state

log = logging.getLogger(__name__)

COOKIE_MAX_AGE = 31_536_000     # a year: the choice outlives restarts of the browser and the app
# An app.config flag: a missing key fails, as in debug and testing. The app's tests set it, so a
# page that renders a key without a text fails its test (a 500) instead of falling back.
STRICT = "I18N_STRICT"

bp = flask.Blueprint("language", __name__)


def language_cookie(instance: Instance) -> str:
    """The name of the cookie of the instance's language: per instance, as security.cookie_name,
    so two instances on 127.0.0.1 keep their own."""
    return f"spine_lang_{instance.instance_id}"


def current_language() -> str:
    """The language of the current request."""
    if "language" not in flask.g:
        cookie = flask.request.cookies.get(language_cookie(app_state().instance))
        flask.g.language = pick_language(cookie, flask.request.headers.get("Accept-Language"))
    return flask.g.language


def t(key: str, /, count: int | None = None, **params) -> str:
    """The text of `key` in the request's language (Catalog.t). For a key ending in _html it is
    Markup, its parameters escaped first; any other text is plain text, which Jinja escapes.

    A key without a text fails (MissingKey) in debug, testing and with app.config[STRICT], where
    the tests are the loud place; in use the page shows the English text, else the key, and logs
    a warning: the app must not fail over a text."""
    if key.endswith("_html"):
        params = {name: escape(value) for name, value in params.items()}
    lang = current_language()
    try:
        text = catalog(lang).t(key, count, **params)
    except MissingKey:
        app = flask.current_app
        if app.debug or app.testing or app.config.get(STRICT):
            raise
        log.warning("no %s text for %s", lang, key)
        try:
            text = catalog(DEFAULT_LANGUAGE).t(key, count, **params)
        except MissingKey:
            text = key
    return Markup(text) if key.endswith("_html") else text


def template_context() -> dict[str, str]:
    """What every template of a request gets besides the global t(): its language, and where
    the switcher returns to: this page with its query, or the start for a page that a POST
    showed (a GET there would not find it)."""
    request = flask.request
    if request.method != "GET":
        here = "/"
    elif request.query_string:
        here = request.full_path
    else:
        here = request.path
    return {"lang": current_language(), "here": here}


def _local_target(target: str) -> str:
    """`target` when it is a path of this app, else "/": no other host (//host, or /\\host and a
    path with a tab or line break, which browsers turn into //host) and no scheme."""
    if (not target.startswith("/") or target.startswith("//") or "\\" in target
            or any(ord(char) < 0x20 or ord(char) == 0x7f for char in target)):
        return "/"
    return target


@bp.post("/language", endpoint="switch")
def switch():
    # The form of the sidebar: the language and the page it was sent from, where it returns.
    lang = flask.request.form.get("lang")
    if lang not in LANGUAGES:
        flask.abort(400)
    response = flask.redirect(_local_target(flask.request.form.get("next", "/")), code=303)
    response.set_cookie(language_cookie(app_state().instance), lang, max_age=COOKIE_MAX_AGE,
                        path="/", httponly=True, samesite="Strict")
    return response
